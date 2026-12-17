# -*- coding: utf-8 -*-
"""时间衰减档位核实（只读）：当前 sample_time_decay 实际落在 profile_c 还是 profile_d。

复刻 advanced_model_trainer.py L876-1010 的 auto_mode 决策逻辑：
  1. ref_date      = 训练样本最新 match_date
  2. recent_1yr    = df_meta 中 (ref_date − date).days ≤ 365 的样本数
  3. ref_month     = **脚本执行当天**月份（不是 ref_date 月份，代码如此写死）
  4. calendar_ready = ref_month ≥ 12 或 ≤ 5（五大联赛赛季下半段）
  5. sample_ready   = recent_1yr ≥ mid_season_sample_threshold
  6. 两者同时成立且 profile_d.enabled → profile_d；否则 profile_c
  7. manual.enabled 为真时直接覆盖（当前为 false）

训练侧 df_meta 在训练进程内构建、不落盘，本脚本用三套可复算口径近似：
  D1 全量有赛果      —— matches 中 actual_score 非空
  D2 有赛果+WDL 赔率 —— 再加 wdl_history 命中（训练可用行）
  D3 有赛果+WDL+TG   —— 再加 total_goals_history（λ 可用行，最接近实训练输入）
三套都算，看结论是否随口径翻转。

只读：sqlite mode=ro；不写库、不改 config、不碰 serving。

用法
    python scripts/check_time_decay_profile.py
    python scripts/check_time_decay_profile.py --ref-date 2026-12-14
    python scripts/check_time_decay_profile.py --out reports/time_decay_profile_check.json
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import date, datetime

import numpy as np
import yaml

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "odds.db")
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")
DEFAULT_OUT = os.path.join(BASE_DIR, "reports", "time_decay_profile_check.json")

LEAGUES = ("英超", "西甲", "意甲", "德甲", "法甲")

# 消费方审计目标：谁真正读 sample_time_decay / 谁在做时间衰减
AUDIT_IMPL_FILE = "scripts/advanced_model_trainer.py"   # 唯一实现方
AUDIT_FILES = (
    AUDIT_IMPL_FILE,
    "scripts/train_models.py",            # 生产训练入口
    "scripts/auto_train.py",              # 自动重训
    "scripts/train_stacking_meta.py",     # meta 层训练
    "scripts/multitask_trainer.py",       # 多任务训练
    "pipeline/training_orchestrator.py",  # 训练编排器
)
AUDIT_TOKENS = ("sample_time_decay", "half_life", "time_decay")


def _sd(cfg):
    """sample_time_decay 在 config.yaml 的 training: 段下。"""
    t = cfg.get("training") or {}
    return t.get("sample_time_decay") or cfg.get("sample_time_decay") or {}


def audit_consumers():
    """逐文件扫关键词并给出命中行号，用于判定配置是否有真实消费方。"""
    out = {}
    for rel in AUDIT_FILES:
        path = os.path.join(BASE_DIR, rel)
        hits = {}
        if not os.path.exists(path):
            out[rel] = {"exists": False}
            continue
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                for tk in AUDIT_TOKENS:
                    if tk in line and not line.lstrip().startswith("#"):
                        hits.setdefault(tk, []).append(i)
        out[rel] = {"exists": True, "hits": hits,
                    "total": sum(len(v) for v in hits.values())}
    return out


def load_dates(conn):
    """返回三套口径的 (match_id, date) 列表。"""
    q1 = """
        SELECT match_id, match_date FROM matches
        WHERE actual_score IS NOT NULL AND actual_score <> ''
          AND match_date IS NOT NULL
    """
    d1 = [(r[0], str(r[1])[:10]) for r in conn.execute(q1)]

    q2 = """
        SELECT m.match_id, m.match_date FROM matches m
        WHERE m.actual_score IS NOT NULL AND m.actual_score <> ''
          AND m.match_date IS NOT NULL
          AND EXISTS(SELECT 1 FROM wdl_history w WHERE w.match_id = m.match_id)
    """
    d2 = [(r[0], str(r[1])[:10]) for r in conn.execute(q2)]

    q3 = """
        SELECT m.match_id, m.match_date FROM matches m
        WHERE m.actual_score IS NOT NULL AND m.actual_score <> ''
          AND m.match_date IS NOT NULL
          AND EXISTS(SELECT 1 FROM wdl_history w WHERE w.match_id = m.match_id)
          AND EXISTS(SELECT 1 FROM total_goals_history t WHERE t.match_id = m.match_id)
    """
    d3 = [(r[0], str(r[1])[:10]) for r in conn.execute(q3)]
    return {"D1_全量有赛果": d1, "D2_有赛果+WDL": d2, "D3_有赛果+WDL+TG": d3}


def kish_n(dates, ref_date, hl, mh, minw):
    """按 trainer 的权重规则算 Kish 有效样本量（归一化前不影响 Kish）。"""
    w = []
    for _, ds in dates:
        try:
            diff = (ref_date - date(int(ds[:4]), int(ds[5:7]), int(ds[8:10]))).days
        except Exception:
            continue
        if diff < 0:
            diff = 0
        if diff > mh:
            w.append(0.0)
        else:
            w.append(max(float(np.exp(-max(diff, 0.001) * np.log(2) / hl)), minw))
    a = np.array(w, dtype=float)
    pos = a > 0
    if not pos.any():
        return 0.0
    s, s2 = a[pos].sum(), (a[pos] ** 2).sum()
    return float(s * s / s2) if s2 > 1e-12 else 0.0


def decide(cfg, recent_1yr, ref_month):
    """复刻 L912-934 的分支。"""
    sd = _sd(cfg)
    threshold = int(sd.get("mid_season_sample_threshold", 1000))
    manual = sd.get("manual") or {}
    in_mid = ref_month >= 12 or ref_month <= 5

    if manual.get("enabled", False):
        active, prof = manual, "manual"
        reason = "manual.enabled=true 直接覆盖"
    elif sd.get("auto_mode", False):
        sample_ready = recent_1yr >= threshold
        cal_ready = in_mid
        if sample_ready and cal_ready and (sd.get("profile_d") or {}).get("enabled", True):
            active, prof = sd["profile_d"], "D_balanced"
            reason = f"样本门({recent_1yr}≥{threshold}) 且 日历门(月={ref_month}∈下半段) 同时成立"
        elif (sd.get("profile_c") or {}).get("enabled", True):
            active, prof = sd["profile_c"], "C_mild"
            miss = []
            if recent_1yr < threshold:
                miss.append(f"样本门未过({recent_1yr}<{threshold})")
            if not cal_ready:
                miss.append(f"日历门未过(月={ref_month}不属下半段)")
            reason = "auto_mode 回退 profile_c：" + ("、".join(miss) if miss else "profile_d 被禁用")
        else:
            active, prof = {"half_life_days": 365, "max_history_days": 1095,
                            "min_weight": 0.01, "decay_type": "exponential"}, "fallback"
            reason = "两档均禁用，走代码内置 fallback"
    else:
        active, prof = sd.get("profile_c") or {}, "C_mild"
        reason = "auto_mode=false，固定 profile_c"

    return {
        "profile": prof,
        "reason": reason,
        "half_life_days": int(active.get("half_life_days", 365)),
        "max_history_days": int(active.get("max_history_days", 1095)),
        "min_weight": float(active.get("min_weight", 0.01)),
        "decay_type": active.get("decay_type", "exponential"),
        "in_mid_season_half": in_mid,
        "sample_ready": recent_1yr >= threshold,
        "threshold": threshold,
    }


def main():
    ap = argparse.ArgumentParser(description="时间衰减档位核实（只读）")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--config", default=CONFIG_PATH)
    ap.add_argument("--ref-date", default=None, help="覆盖 ref_date（YYYY-MM-DD），默认取样本最新日期")
    ap.add_argument("--month", type=int, default=None, help="覆盖执行月，默认取今天")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        sets = load_dates(conn)
    finally:
        conn.close()

    ref_month = args.month if args.month else date.today().month
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "scope": "只读核实：不写库、不改 config",
           "today": date.today().isoformat(), "ref_month": ref_month,
           "results": {}, "consumer_audit": audit_consumers()}

    print("=" * 88)
    print("sample_time_decay 档位核实（复刻 advanced_model_trainer.py L876-1010）")
    print("=" * 88)
    print(f"执行日 {date.today().isoformat()}  执行月 {ref_month}  "
          f"日历门(月∈{{12..5}}) = {'开' if (ref_month >= 12 or ref_month <= 5) else '关'}")
    print()

    for name, dates in sets.items():
        ref = args.ref_date
        if ref:
            ref_date = date(int(ref[:4]), int(ref[5:7]), int(ref[8:10]))
        else:
            ref_date = max(date(int(d[:4]), int(d[5:7]), int(d[8:10])) for _, d in dates)
        recent = sum(1 for _, d in dates
                     if 0 <= (ref_date - date(int(d[:4]), int(d[5:7]), int(d[8:10]))).days <= 365)
        dec = decide(cfg, recent, ref_month)

        # 两档各自的 Kish 有效样本量（同一日期分布下对比）
        pc = _sd(cfg).get("profile_c") or {}
        pd_ = _sd(cfg).get("profile_d") or {}
        kish_c = kish_n(dates, ref_date, int(pc.get("half_life_days", 365)),
                        int(pc.get("max_history_days", 1095)), float(pc.get("min_weight", 0.01)))
        kish_d = kish_n(dates, ref_date, int(pd_.get("half_life_days", 180)),
                        int(pd_.get("max_history_days", 730)), float(pd_.get("min_weight", 0.01)))

        out["results"][name] = {
            "n_total": len(dates), "ref_date": ref_date.isoformat(),
            "recent_1yr": recent, "decision": dec,
            "kish_profile_c": kish_c, "kish_profile_d": kish_d,
        }

        print("-" * 88)
        print(f"[{name}]  总样本 {len(dates)}  ref_date {ref_date.isoformat()}")
        print(f"  近一年样本 {recent}  vs 阈值 {dec['threshold']}  → "
              f"样本门 {'过' if dec['sample_ready'] else '未过'}")
        print(f"  生效档位 **{dec['profile']}**  half_life={dec['half_life_days']}d  "
              f"max_history={dec['max_history_days']}d  min_weight={dec['min_weight']}")
        print(f"  判定依据：{dec['reason']}")
        print(f"  Kish 有效样本量：profile_c(365d)={kish_c:.0f}  profile_d(180d)={kish_d:.0f}  "
              f"→ 切换损失 {(1 - kish_d / kish_c) * 100:.1f}%")

    print()
    print("-" * 88)
    print("消费方审计（sample_time_decay / half_life / time_decay 关键词命中行号）")
    for rel, info in out["consumer_audit"].items():
        if not info.get("exists"):
            print(f"  {rel}: 文件不存在")
            continue
        detail = "  ".join(f"{k}@{v}" for k, v in info["hits"].items()) or "全文件 0 命中"
        print(f"  {rel}: 命中 {info['total']} 处 —— {detail}")
    tm = out["consumer_audit"].get("scripts/train_models.py", {})
    if tm.get("exists") and tm.get("total", 0) == 0:
        print("  ⚠ 生产训练入口 train_models.py 零命中 → **生产训练侧不存在任何时间衰减项**")
    print("  说明：关键词审计无法识别“内联指数衰减”（如 w=np.exp(-days/k) 不改名）；"
          "train_models.py L1814-1820 已人工核对，权重三项为 anomaly/L3/B4，无日期项")

    print()
    print("=" * 88)
    profiles = {v["decision"]["profile"] for v in out["results"].values()}
    impl = out["consumer_audit"].get(AUDIT_IMPL_FILE, {})
    others = {k: v for k, v in out["consumer_audit"].items()
              if k != AUDIT_IMPL_FILE and v.get("exists")}
    all_zero = all(v.get("total", 0) == 0 for v in others.values()) if others else False
    if len(profiles) == 1:
        print(f"配置层判定（假设被消费）：**{profiles.pop()}**")
    else:
        print(f"配置层判定各口径不一致：{profiles}，需按实训练 df_meta 复核")
    if all_zero:
        print(f"实际生效层：**无** —— 除唯一实现方外，{len(others)} 个训练入口全部 0 命中")
        print(f"（{AUDIT_IMPL_FILE} 命中 {impl.get('total', 0)} 处，"
              "但其 _default_config() 不含该键，.get() 恒 None；且无外部脚本实例化该类）")
    else:
        hit = {k: v.get("total", 0) for k, v in others.items() if v.get("total", 0) > 0}
        print(f"实际生效层：**需人工确认** —— 以下入口有命中：{hit}")

    if not args.no_write:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        print(f"JSON → {args.out}")


if __name__ == "__main__":
    main()
