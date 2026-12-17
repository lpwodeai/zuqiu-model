# -*- coding: utf-8 -*-
"""平局缺口口径归因（只读）：把「网格低估平局」拆成 市场价差 / 模型损失 / 真缺口。

定位：只读分析。不写 odds.db、不改 serving、不改 config、不碰 fresh 池。

═══ 为什么要拆 ═══
「T-006 网格平局低 1.9~3.3pp」这句话混了三个不同来源，量级与责任方都不同：

  dW   WDL 盘去水平局概率        ← 胜平负市场对平局的定价
  dS   比分盘对角带去水平局带    ← 比分市场对平局的定价（6×6 截断）
  dP   独立泊松（λ 由 dW + TG 反演）
  dDC  DC τ 修正后的网格（生产 ρ 口径，τ 截断 [0.1,3.0]）
  dA   实际平局率

恒等式（逐场成立，故均值也成立）：
  dA − dP = (dA − dS) + (dS − dW) + (dW − dP)
            真缺口      市场口径价差   模型构造损失

口径纪律：
  1. 时间锚点 noon = 比赛日 12:04:00 之前最后一个快照，WDL / 比分盘 / TG 共用，
     与 market_caliber_draw_diag.py 一致，消除快照时点漂移。
  2. 比分盘 6×6 截断 + 缺失格哨兵 1/100 + n_cov≥10 门槛，与 market_caliber_draw_diag.py 一致。
  3. λ 反演复用 estimate_dc_rho.solve_lambda（已自检与 t006 标量实现等价）。
  4. DC τ 用 [0.1, 3.0] 截断，对齐 unified_prediction_engine._dc_correction（生产比分网格）。
  5. 裁决基线按《统一ρ口径》§4.2 规则 5：看 dDC 而非 dP（dP 仅作构造项）。

═══ 重要边界（务必连同结论一起读）═══
本脚本量化的是**构造阶段**的平局概率。生产最终比分分布还要过
prediction_core L2304-2354 的 WDL 重要性重加权，该步把 WDL 三向边缘**精确钉到
Stacking p_draw**（ratio 后归一，draw 边缘恒等于 wdl_probs['draw']）。
即：构造阶段缺的平局，在链路末端会被补过头，方向反转。
故本脚本的三层分量不能直接当作「生产输出偏差」，只能当作「各环节对平局的贡献」。

用法
    python scripts/dc_draw_gap_attribution.py
    python scripts/dc_draw_gap_attribution.py --since 2021-07-01 --no-write
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from estimate_dc_rho import (  # noqa: E402  同源复用，禁止另复制算法
    _PMF, _pmf_idx, de_vig, solve_lambda, tg_implied_total,
)

PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
DB_PATH = os.path.join(PROJECT_DIR, "data", "odds.db")
DEFAULT_OUT = os.path.join(PROJECT_DIR, "reports", "dc_draw_gap_attribution.json")

NOON_CUT = "12:04:00"
LEAGUES = ("英超", "西甲", "意甲", "德甲", "法甲")
MAXG = 7                  # 生产比分网格口径
SCORE_TRUNC = 5           # 比分盘 6×6（h,a ≤ 5）
MIN_ODDS_FLOOR = 1 / 100  # 比分盘缺失格哨兵，同 market_caliber_draw_diag
MIN_SCORE_COV = 10        # 比分盘最少覆盖格数
TAU_LO, TAU_HI = 0.1, 3.0  # unified_prediction_engine._dc_correction 截断

# 生产 ρ 口径（只用于对照，不参与估计）
RHO_PROD = -0.30
LEAGUE_RHO = {"英超": -0.08, "西甲": -0.12, "意甲": -0.15, "德甲": -0.05, "法甲": -0.10}
LAMBDA_SUM_BUCKETS = [(0.0, 2.6), (2.6, 3.2), (3.2, 99.0)]  # 对齐 G15 §4 S2


# ---------------------------------------------------------------- 装载
def load_market(conn, since: str | None):
    ph = ",".join("?" * len(LEAGUES))
    base_where = (
        f"m.league IN ({ph}) AND m.actual_score IS NOT NULL AND m.actual_score <> ''")
    args = list(LEAGUES)
    if since:
        base_where += " AND m.match_date >= ?"
        args.append(since)

    cur = conn.cursor()

    # matches
    cur.execute(
        f"SELECT match_id, league, match_date, home_goals, away_goals, actual_score "
        f"FROM matches m WHERE {base_where}", args)
    matches = {}
    for mid, lg, d, hg, ag, ascore in cur.fetchall():
        try:
            h, a = [int(x) for x in str(ascore).split(":")]
        except Exception:
            if hg is None or ag is None:
                continue
            h, a = int(hg), int(ag)
        matches[mid] = {"league": lg, "date": str(d)[:10], "h": h, "a": a}

    # WDL 盘
    cur.execute(f"""
        WITH cand AS (
            SELECT s.match_id, s.win_a, s.draw, s.win_b, s.timestamp,
                   MAX(s.timestamp) OVER (PARTITION BY s.match_id) AS mt
            FROM wdl_history s JOIN matches m ON m.match_id = s.match_id
            WHERE {base_where} AND s.timestamp IS NOT NULL
              AND s.timestamp <= m.match_date || ' {NOON_CUT}'
        )
        SELECT match_id, win_a, draw, win_b FROM cand WHERE timestamp = mt
    """, args)
    wdl = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}

    # 比分盘
    cur.execute(f"""
        WITH cand AS (
            SELECT s.match_id, s.score, s.odds, s.timestamp,
                   MAX(s.timestamp) OVER (PARTITION BY s.match_id) AS mt
            FROM score_history s JOIN matches m ON m.match_id = s.match_id
            WHERE {base_where} AND s.odds > 1 AND s.timestamp IS NOT NULL
              AND s.timestamp <= m.match_date || ' {NOON_CUT}'
        )
        SELECT match_id, score, odds, timestamp FROM cand WHERE timestamp = mt
    """, args)
    score = {}
    for mid, sc, o, ts in cur.fetchall():
        score.setdefault(mid, []).append((sc, o))

    # TG 八档
    cur.execute(f"""
        WITH cand AS (
            SELECT s.match_id, s.goals_0, s.goals_1, s.goals_2, s.goals_3,
                   s.goals_4, s.goals_5, s.goals_6, s.goals_7_plus, s.timestamp,
                   MAX(s.timestamp) OVER (PARTITION BY s.match_id) AS mt
            FROM total_goals_history s JOIN matches m ON m.match_id = s.match_id
            WHERE {base_where} AND s.timestamp IS NOT NULL
              AND s.timestamp <= m.match_date || ' {NOON_CUT}'
        )
        SELECT match_id, goals_0, goals_1, goals_2, goals_3,
               goals_4, goals_5, goals_6, goals_7_plus FROM cand WHERE timestamp = mt
    """, args)
    tg = {r[0]: list(r[1:]) for r in cur.fetchall()}

    return matches, wdl, score, tg


SCORE_RE = re.compile(r"^(\d+)\s*[:：-]\s*(\d+)$")


def score_market_draw(cells):
    """比分盘对角带平局概率，返回 (floor口径, strict口径)。

    floor  ：缺失格填 1/100 哨兵后整体归一（market_caliber_draw_diag 原口径，C-174 基线用此）
    strict ：只用已覆盖格归一，不引入哨兵（更接近市场真实定价）
    哨兵格数 × 0.01 可占到总权重的两成，会把对角带系统压低，故两者必须并列看。
    """
    n = SCORE_TRUNC + 1
    g = np.full((n, n), MIN_ODDS_FLOOR)
    gs = np.zeros((n, n))
    n_cov = 0
    for sc, odds in cells:
        m = SCORE_RE.match(str(sc).strip())
        if not m:
            continue
        h, a = int(m.group(1)), int(m.group(2))
        if h <= SCORE_TRUNC and a <= SCORE_TRUNC:
            inv = 1.0 / float(odds)
            g[h, a] = inv
            gs[h, a] = inv
            n_cov += 1
    if n_cov < MIN_SCORE_COV or gs.sum() <= 0:
        return None
    return float(np.trace(g / g.sum())), float(np.trace(gs / gs.sum()))


def _tau(h, a, lh, la, rho):
    if h == 0 and a == 0:
        t = 1.0 - lh * la * rho
    elif h == 0 and a == 1:
        t = 1.0 + lh * rho
    elif h == 1 and a == 0:
        t = 1.0 + la * rho
    elif h == 1 and a == 1:
        t = 1.0 - rho
    else:
        return 1.0
    return max(TAU_LO, min(TAU_HI, t))


def grid_draw(lh: float, la: float, rho: float, trunc: int = MAXG) -> float:
    """0..trunc 截断网格的平局概率；rho=0 即独立泊松。"""
    gh = _PMF[:, _pmf_idx(lh)][: trunc + 1]
    ga = _PMF[:, _pmf_idx(la)][: trunc + 1]
    m = np.outer(gh, ga)
    if rho != 0.0 and trunc >= 1:
        for i in (0, 1):
            for j in (0, 1):
                m[i, j] *= _tau(i, j, lh, la, rho)
    s = m.sum()
    return float(np.trace(m) / s) if s > 0 else 0.0


# ---------------------------------------------------------------- 主流程
def build_rows(matches, wdl, score_cells, tg):
    rows, skip = [], {"no_wdl": 0, "no_score": 0, "no_tg": 0, "bad_odds": 0}
    for mid, meta in matches.items():
        w = wdl.get(mid)
        if not w or any((v is None) or (float(v) <= 1) for v in w):
            skip["no_wdl"] += 1
            continue
        dm = score_market_draw(score_cells.get(mid, []))
        if dm is None:
            skip["no_score"] += 1
            continue
        dS_floor, dS = dm
        total = tg_implied_total(tg.get(mid))
        if total is None:
            skip["no_tg"] += 1
            continue
        ph, dW, pa = de_vig(float(w[0]), float(w[1]), float(w[2]))
        lh, la = solve_lambda(ph, pa, total)
        rows.append({
            "match_id": mid, "league": meta["league"], "date": meta["date"],
            "h": meta["h"], "a": meta["a"],
            "dW": dW, "dS": dS, "dS_floor": dS_floor,
            "dP": grid_draw(lh, la, 0.0),
            "dP6": grid_draw(lh, la, 0.0, trunc=SCORE_TRUNC),
            "dDC_prod": grid_draw(lh, la, RHO_PROD),
            "dDC_league": grid_draw(lh, la, LEAGUE_RHO.get(meta["league"], -0.15)),
            "lam_sum": lh + la, "lh": lh, "la": la,
            "draw": 1.0 if meta["h"] == meta["a"] else 0.0,
        })
    return rows, skip


def decompose(rows):
    """三层分解 + DC 杠杆。返回 dict（含 bootstrap CI）。"""
    n = len(rows)
    dA = np.array([r["draw"] for r in rows])
    dS = np.array([r["dS"] for r in rows])
    dSf = np.array([r["dS_floor"] for r in rows])
    dW = np.array([r["dW"] for r in rows])
    dP = np.array([r["dP"] for r in rows])
    dDCp = np.array([r["dDC_prod"] for r in rows])
    dDCl = np.array([r["dDC_league"] for r in rows])

    comp = {
        "actual": dA.mean(),
        "dS_score_market": dS.mean(),
        "dW_wdl_market": dW.mean(),
        "dP_poisson": dP.mean(),
        "dDC_prod": dDCp.mean(),
        "dDC_league": dDCl.mean(),
    }
    # 三层分量（逐场差，再取均值）
    real_gap = dA - dS        # 真缺口（比分口径）
    caliber = dS - dW         # 市场口径价差（比分盘 − WDL 盘）
    model_loss = dW - dP      # 模型构造损失（相对自身 WDL 输入）
    dc_gain = dDCp - dP       # DC(生产 ρ) 补回
    dc_gain_lg = dDCl - dP
    resid = dA - dDCp         # DC 后残余

    def boot(x, B=1000, seed=7):
        rng = np.random.default_rng(seed)
        idx = rng.integers(0, len(x), size=(B, len(x)))
        mu = x[idx].mean(axis=1)
        return [float(np.quantile(mu, 0.025)), float(np.quantile(mu, 0.975))]

    out = {"n": n, "levels": {k: float(v) for k, v in comp.items()}}
    for name, arr in (("real_gap", real_gap), ("caliber_spread", caliber),
                      ("model_loss", model_loss), ("dc_gain_prod", dc_gain),
                      ("dc_gain_league", dc_gain_lg), ("residual_after_dc", resid)):
        out[name] = {"mean": float(arr.mean()), "ci95": boot(arr)}
    # 恒等式校验：三层之和 == 总缺口
    total = dA - dP
    out["total_gap"] = float(total.mean())
    out["identity_residual"] = float(abs(total.mean() - (real_gap.mean() + caliber.mean()
                                                        + model_loss.mean())))
    # 哨兵敏感性：floor 口径（C-174 基线）vs strict 口径（仅覆盖格）
    out["sentinel_sensitivity"] = {
        "dS_floor": float(dSf.mean()),
        "dS_strict": float(dS.mean()),
        "floor_minus_strict": float((dSf - dS).mean()),
        "real_gap_floor": float((dA - dSf).mean()),
        "real_gap_strict": float((dA - dS).mean()),
    }
    return out


def agg(rows, key_fn):
    groups = {}
    for r in rows:
        groups.setdefault(key_fn(r), []).append(r)
    return {k: decompose(v) for k, v in groups.items() if len(v) >= 30}


def print_report(rep):
    def pp(x):
        return f"{x * 100:+.2f}"

    print("=" * 92)
    print("平局缺口口径归因（只读）—— 构造阶段，非生产最终输出")
    print("=" * 92)
    s = rep["sample"]
    print(f"样本 {s['n']} 场  {s['date_range'][0]} ~ {s['date_range'][1]}  跳过 {s['skipped']}")
    print()

    print("-" * 92)
    print("三层分解（单位 pp；恒等式 总缺口 = 真缺口 + 市场价差 + 模型损失）")
    print("-" * 92)
    print(f"{'联赛':<6}{'n':>6}{'实际':>8}{'比分盘':>8}{'WDL盘':>8}{'泊松':>8}"
          f"{'总缺口':>9}{'真缺口':>9}{'市场价差':>10}{'模型损失':>10}")
    for lg, d in list(rep["per_league"].items()) + [("全样本", rep["overall"])]:
        L = d["levels"]
        print(f"{lg:<6}{d['n']:>6}{L['actual']*100:>8.1f}{L['dS_score_market']*100:>8.1f}"
              f"{L['dW_wdl_market']*100:>8.1f}{L['dP_poisson']*100:>8.1f}"
              f"{pp(d['total_gap']):>9}{pp(d['real_gap']['mean']):>9}"
              f"{pp(d['caliber_spread']['mean']):>10}{pp(d['model_loss']['mean']):>10}")
    print()

    print("-" * 92)
    print("分量占比（占总缺口绝对值的份额，便于看谁是大头）")
    print("-" * 92)
    for lg, d in list(rep["per_league"].items()) + [("全样本", rep["overall"])]:
        parts = {"真缺口": d["real_gap"]["mean"],
                 "市场价差": d["caliber_spread"]["mean"],
                 "模型损失": d["model_loss"]["mean"]}
        denom = sum(abs(v) for v in parts.values()) or 1e-9
        txt = "  ".join(f"{k}={abs(v) / denom:.0%}" for k, v in parts.items())
        print(f"[{lg:<4}] 总缺口 {pp(d['total_gap'])}pp | {txt}")
    print()

    print("-" * 92)
    print("DC 杠杆（相对独立泊松的平局增量，pp）")
    print("-" * 92)
    print(f"{'联赛':<6}{'DC@ρ=-0.30':>14}{'95% CI':>20}{'DC@联赛ρ':>12}{'DC 后残余':>12}")
    for lg, d in list(rep["per_league"].items()) + [("全样本", rep["overall"])]:
        g = d["dc_gain_prod"]
        lo, hi = g["ci95"]
        print(f"{lg:<6}{pp(g['mean']):>14}{f'[{lo * 100:+.2f},{hi * 100:+.2f}]':>20}"
              f"{pp(d['dc_gain_league']['mean']):>12}{pp(d['residual_after_dc']['mean']):>12}")
    print()

    print("-" * 92)
    print("按 λ 和分桶（对齐 G15 §4 S2）")
    print("-" * 92)
    print(f"{'桶':<14}{'n':>6}{'总缺口':>9}{'真缺口':>9}{'市场价差':>10}{'模型损失':>10}")
    for b, d in rep["per_lambda_bucket"].items():
        print(f"{b:<14}{d['n']:>6}{pp(d['total_gap']):>9}{pp(d['real_gap']['mean']):>9}"
              f"{pp(d['caliber_spread']['mean']):>10}{pp(d['model_loss']['mean']):>10}")
    print()
    print("-" * 92)
    print("比分盘哨兵敏感性（缺失格 1/100 会压低对角带；strict 只用已覆盖格归一）")
    print("-" * 92)
    print(f"{'联赛':<6}{'dS floor':>11}{'dS strict':>11}{'哨兵压低':>11}"
          f"{'真缺口 floor':>14}{'真缺口 strict':>14}")
    for lg, d in list(rep["per_league"].items()) + [("全样本", rep["overall"])]:
        s = d["sentinel_sensitivity"]
        print(f"{lg:<6}{s['dS_floor']*100:>11.1f}{s['dS_strict']*100:>11.1f}"
              f"{pp(s['floor_minus_strict']):>11}"
              f"{pp(s['real_gap_floor']):>14}{pp(s['real_gap_strict']):>14}")
    print()
    print(f"恒等式残差 {rep['overall']['identity_residual']:.2e}（应 ≈ 0）")
    print("=" * 92)


def main():
    ap = argparse.ArgumentParser(description="平局缺口口径归因（只读）")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--since", default=None)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    t0 = datetime.now()
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        matches, wdl, score_cells, tg = load_market(conn, args.since)
    finally:
        conn.close()

    print(f"候选场次 {len(matches)}（WDL {len(wdl)} / 比分盘 {len(score_cells)} / TG {len(tg)}）")
    rows, skip = build_rows(matches, wdl, score_cells, tg)
    if not rows:
        raise SystemExit("无可用样本")
    print(f"可用 {len(rows)} 场，跳过 {skip}")

    per_league = agg(rows, lambda r: r["league"])
    buckets = {}
    for lo, hi in LAMBDA_SUM_BUCKETS:
        sub = [r for r in rows if lo <= r["lam_sum"] < hi]
        if len(sub) >= 30:
            buckets[f"[{lo},{hi if hi < 90 else '∞'})"] = decompose(sub)

    rep = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "scope": "只读归因：不写库、不改 serving、不改 config",
        "anchor": f"noon ≤ 比赛日 {NOON_CUT}，WDL/比分盘/TG 共用",
        "baseline_note": "裁决看 dDC（DC τ 已修），dP 仅作构造项；符合《统一ρ口径》§4.2 规则 5",
        "caveat": "构造阶段量；生产末端 WDL 重要性重加权会把 draw 边缘钉到 Stacking p_draw，方向反转",
        "sample": {
            "n": len(rows),
            "date_range": [min(r["date"] for r in rows), max(r["date"] for r in rows)],
            "skipped": skip,
            "per_league_n": {lg: sum(1 for r in rows if r["league"] == lg) for lg in LEAGUES},
        },
        "overall": decompose(rows),
        "per_league": per_league,
        "per_lambda_bucket": buckets,
        "elapsed_sec": round((datetime.now() - t0).total_seconds(), 1),
    }
    print_report(rep)

    if not args.no_write:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print(f"JSON → {args.out}")


if __name__ == "__main__":
    main()
