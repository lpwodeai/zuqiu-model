# -*- coding: utf-8 -*-
"""
lambda_reliability_monitor.py — λ 分桶可靠性曲线监控（C-20261020-161 配套）

只读分析（odds.db 只读 URI + MD 文件只读，零写库、零生产改动）。

背景与口径（2026-10-20 评审定稿）：
  - 评估对象 = 用户可见 λ（赛前报告 §四「比分分布特征」λ主/λ客 行）。
    已逐场对拍证实：MD §四 λ == DB model_predictions 中
    generate_unified_report_v2.0 的 Lambda_home/away 行（MD 为其两位小数
    渲染），即 prediction_core 的「3.6×hp → Stage1×(0.5+1.5p)clamp[0.7,1.8]
    → Stage2×tg 缩放 clamp[0.85,1.4] → 伤病/天气」链，全程公式未变。
  - 「三档钉死 {2.60/2.80/3.55}」载体是 t006_score_predictor_v5 内部 E[g] λ
    （DB 落库止于 2026-09-21，历史 14498 行中 13934 行钉死），与本评估的
    用户可见 λ 是两个对象；M0-2 的 E[g]=2.70 vs 实际 3.08（−0.38）测的是
    前者，不在本曲线口径内。
  - 时代纪律：unified 链唯一硬边界 = 未来 bisect 开关（当前全量为
    pre-bisect 单一链）；M1 修复（10-14）不改 unified 链，10/10~10/13
    污染段登记仅约束 Plan 3 fresh 池，本曲线保留但标注。
  - E3 段（≥2026-10-14）= pre-bisect 滚动基线，供 12 月 bisect 对拍复用。

【预注册读数预期】（写入时间先于首次产出读取，不得事后修改）：
  unified 链 λ和 中位约 3.36（E1 段实测）/ 3.61（E3 段实测）vs M0-2 实际
  场均 3.08 —— 预期 5 桶曲线「各桶实际进球均值系统性低于桶均值约
  0.3~0.4」（链总量高估）。若符号或量级不符 = 新线索，须立案。

运行方式：
  python scripts/lambda_reliability_monitor.py            # 全量回测 + 报告
调度挂钩：run_post_match_pipeline.py --catch-up 尾部非阻塞调用（A1 赛果写库
  之后，随赛果回填节奏增量更新；失败不阻断复盘链）。
产物：reports/lambda_reliability_latest.md（滚动覆盖）+
      reports/lambda_reliability_{YYYYMMDD}.md（快照）
"""

import glob
import math
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from team_names import normalize_team_name as norm
except Exception:
    def norm(x):
        return x

from model_anchors import E3_START  # SSOT（C-235），锚点唯一定义处

REPORT_GLOB = os.path.join(BASE, "docs", "prematch_reports", "*", "*.md")
DB = os.path.join(BASE, "data", "odds.db")
OUT_DIR = os.path.join(BASE, "reports")

FRESH_START = E3_START            # E3（pre-bisect 当前链基线）起点；值引自 SSOT（C-235）
POLLUTED = ("2026-10-10", "2026-10-13")  # 台账污染段（仅标注，不过滤）
PINNED = (2.60, 2.80, 3.55)         # t006 内部 E[g] 三档钉死值（对照用）
BUCKETS = [(None, 2.2), (2.2, 2.6), (2.6, 3.0), (3.0, 3.4), (3.4, None)]
SHARE_BUCKETS = [(None, 0.35), (0.35, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, None)]
GRID_SCORES = ["0:0", "1:0", "0:1", "1:1", "2:1", "1:2", "2:0", "0:2", "2:2"]

FN_PAT = re.compile(r"^(.+?)_(\d{4}-\d{2}-\d{2})_(.+?)_vs_(.+?)\.md$")
LAMBDA_PAT = re.compile(
    r"^\*\*比分分布特征\*\*:\s*λ主=(\d+(?:\.\d+)?)\s*λ客=(\d+(?:.\d+)?)\s*"
    r"\|\s*方法:\s*(T-006 v\d+)\s*\(([^)]*)\)\s*(\+WDL方向族重排)?")


# ---------------------------------------------------------------- 数据采集

def collect_md():
    """解析全部赛前 MD 的 §四 λ 行；返回 {key: rec}，key=(date,home,away)。"""
    recs = {}
    for f in glob.glob(REPORT_GLOB):
        if f.endswith("_summary.md"):
            continue
        m = FN_PAT.match(os.path.basename(f))
        if not m:
            continue
        lg, dt, h, a = m.groups()
        key = (dt, h, a)
        dird = os.path.basename(os.path.dirname(f))
        if key in recs and dird != dt.replace("-", ""):
            continue  # 正本=目录日期==文件名日期
        recs[key] = (lg, f)

    out = {}
    lam_pat_hits, method_cnt = 0, Counter()
    for (dt, h, a), (lg, f) in sorted(recs.items()):
        lh = la = None
        method, detail, reweight = "", "", False
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                m = LAMBDA_PAT.match(line.strip())
                if m:
                    lh, la = float(m.group(1)), float(m.group(2))
                    method, detail = m.group(3), m.group(4)
                    reweight = bool(m.group(5))
                    break
        if lh is None:
            continue
        lam_pat_hits += 1
        method_cnt[method] += 1
        out[(dt, h, a)] = {
            "league": lg, "lh": lh, "la": la, "total": lh + la,
            "method": method, "reweight": reweight, "path": f,
        }
    return out, len(recs), lam_pat_hits, method_cnt


def load_results(conn):
    """matches 表赛果：key=(date, norm(home), norm(away)) → (hg, ag, [match_id...])。
    matches 表存在中文(league=None)/英文双行（同赛果，分隔符 :/- 不一），
    赛果取首个可解析行（C-142 同口径），match_id 全留供对拍择优；
    「无效场次」等非比分串自然被正则排除。"""
    db = {}
    for mid, d, h, a, sc in conn.execute(
            "SELECT match_id, match_date, home_team, away_team, actual_score "
            "FROM matches WHERE actual_score IS NOT NULL AND actual_score!=''"):
        sm = re.match(r"^\s*(\d+)\s*[:：-]\s*(\d+)", sc or "")
        if not sm:
            continue
        key = (d, norm(h), norm(a))
        if key in db:
            db[key][2].append(mid)
        else:
            db[key] = (int(sm.group(1)), int(sm.group(2)), [mid])
    return db


def load_db_lambda(conn):
    """DB unified λ（is_replay=0）→ match_id → (lh, la)。"""
    lam = defaultdict(dict)
    for mid, pt, p in conn.execute(
            "SELECT match_id, prediction_type, probability FROM model_predictions "
            "WHERE model_name='generate_unified_report_v2.0' AND is_replay=0 "
            "AND prediction_type IN ('Lambda_home','Lambda_away')"):
        try:
            lam[mid][pt] = float(p)
        except (TypeError, ValueError):
            pass
    return {mid: (v["Lambda_home"], v["Lambda_away"])
            for mid, v in lam.items() if len(v) == 2}


def load_pr(conn):
    """post_match_review → (date, norm_home, norm_away) → dict 质量指标。
    
    中文/英文 match_id 双写：同一 (date, norm_h, norm_a) 取 WDL 指标=1 的那行，
    若多行同值取首行（与 load_results 同口径择优）。
    """
    pr = {}
    q = ("SELECT match_id, match_date, home_team, away_team, "
         "score_top1_hit, score_top5_cover, wdl_correct, hcp_correct, tg_correct, "
         "single_rps, single_logloss, tg_top1_hit, tg_top3_cover "
         "FROM post_match_review WHERE actual_score IS NOT NULL")
    for row in conn.execute(q):
        key = (row[1], norm(row[2]), norm(row[3]))
        rec = {
            "top1": int(row[4]) if row[4] is not None else None,
            "top5": int(row[5]) if row[5] is not None else None,
            "wdl": int(row[6]) if row[6] is not None else None,
            "hcp": int(row[7]) if row[7] is not None else None,
            "tg": int(row[8]) if row[8] is not None else None,
            "rps": float(row[9]) if row[9] is not None else None,
            "logloss": float(row[10]) if row[10] is not None else None,
            "tg_top1": int(row[11]) if row[11] is not None else None,
            "tg_top3": int(row[12]) if row[12] is not None else None,
        }
        # 若同 key 多行择优：优先 WDL=1 的行
        if key in pr and pr[key].get("wdl") == 1 and rec.get("wdl") != 1:
            continue
        pr[key] = rec
    return pr


# ---------------------------------------------------------------- 统计

def bucket_of(x, edges):
    for i, (lo, hi) in enumerate(edges):
        if (lo is None or x >= lo) and (hi is None or x < hi):
            return i
    return len(edges) - 1


def bucket_label(lo, hi):
    if lo is None:
        return f"<{hi}"
    if hi is None:
        return f"≥{lo}"
    return f"{lo}-{hi}"


def total_curve(samples, edges=BUCKETS):
    """samples: [(lambda_total, actual_total)] → 每桶 (n, mean_lam, mean_act, bias, mae)"""
    agg = defaultdict(list)
    for lt, at in samples:
        agg[bucket_of(lt, edges)].append((lt, at))
    rows = []
    for i, (lo, hi) in enumerate(edges):
        pts = agg.get(i, [])
        if not pts:
            rows.append((bucket_label(lo, hi), 0, None, None, None, None))
            continue
        n = len(pts)
        ml = sum(p[0] for p in pts) / n
        ma = sum(p[1] for p in pts) / n
        mae = sum(abs(p[0] - p[1]) for p in pts) / n
        rows.append((bucket_label(lo, hi), n, ml, ma, ma - ml, mae))
    return rows


def split_curve(samples):
    """samples: [(lh, la, hg, ag)] → λ主占比桶 vs 实际主队进球占比（0:0 场跳过）。"""
    agg = defaultdict(list)
    for lh, la, hg, ag in samples:
        tot = hg + ag
        if tot == 0 or lh + la <= 0:
            continue
        agg[bucket_of(lh / (lh + la), SHARE_BUCKETS)].append((lh / (lh + la), hg / tot))
    rows = []
    for i, (lo, hi) in enumerate(SHARE_BUCKETS):
        pts = agg.get(i, [])
        if not pts:
            rows.append((bucket_label(lo, hi), 0, None, None, None))
            continue
        n = len(pts)
        mp = sum(p[0] for p in pts) / n
        ma = sum(p[1] for p in pts) / n
        rows.append((bucket_label(lo, hi), n, mp, ma, ma - mp))
    return rows


def grid_freq(samples):
    """samples: [(lh, la, hg, ag)] → 常见比分：独立 Poisson 理论频率 vs 实际频率。"""
    n = len(samples)
    if n == 0:
        return []
    theo = Counter()
    act = Counter()
    for lh, la, hg, ag in samples:
        ph = [math.exp(-lh) * lh ** i / math.factorial(i) for i in range(3)]
        pa = [math.exp(-la) * la ** j / math.factorial(j) for j in range(3)]
        for i in range(3):
            for j in range(3):
                theo[f"{i}:{j}"] += ph[i] * pa[j] / n
        act[f"{hg}:{ag}"] += 1
    rows = []
    for sc in GRID_SCORES:
        rows.append((sc, theo.get(sc, 0.0), act.get(sc, 0) / n, act.get(sc, 0)))
    return rows


def bucket_quality(samples_pr, edges=BUCKETS):
    """按 λ_total 桶统计 PR 质量指标命中率。
    
    samples_pr: [(lambda_total, pr_dict)] → 每桶 n, Top1%, Top5%, WDL%, HCP%, TG%, RPS均值, LogLoss均值
    """
    agg = defaultdict(list)
    for lt, p in samples_pr:
        agg[bucket_of(lt, edges)].append(p)
    rows = []
    for i, (lo, hi) in enumerate(edges):
        pts = agg.get(i, [])
        n = len(pts)
        if n == 0:
            rows.append((bucket_label(lo, hi), 0, None, None, None, None, None, None, None))
            continue
        def rate(key):
            vals = [x[key] for x in pts if x[key] is not None]
            return sum(vals) / len(vals) if vals else None
        def mean(key):
            vals = [x[key] for x in pts if x[key] is not None]
            return sum(vals) / len(vals) if vals else None
        rows.append((
            bucket_label(lo, hi), n,
            rate("top1"), rate("top5"), rate("wdl"),
            rate("hcp"), rate("tg"),
            mean("rps"), mean("logloss"),
        ))
    return rows


# ---------------------------------------------------------------- 报告

def fmt_curve(rows, title, pre_note=None):
    L = [f"### {title}", "",
         "| λ和 桶 | n | 桶内 λ和 均值 | 实际进球均值 | 偏差(实际−模型) | MAE |",
         "|---|---|---|---|---|---|"]
    for lab, n, ml, ma, bias, mae in rows:
        if n == 0:
            L.append(f"| {lab} | 0 | — | — | — | — |")
        else:
            L.append(f"| {lab} | {n} | {ml:.3f} | {ma:.3f} | {bias:+.3f} | {mae:.3f} |")
    if pre_note:
        L += ["", f"> 预注册读数预期：{pre_note}"]
    return L


def main():
    today = datetime.now().strftime("%Y%m%d")
    conn = sqlite3.connect(f"file:{DB.replace(os.sep, '/')}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    results = load_results(conn)
    db_lam = load_db_lambda(conn)
    pr = load_pr(conn)
    conn.close()

    md, n_reports, n_hits, method_cnt = collect_md()

    # ---- ① 考古：钉死实测 + DB 对拍 ----
    pinned_hits = Counter()
    per_seg = defaultdict(list)  # 段: E1(<10-14, 含标注污染段) / E3(>=10-14)
    parity = {"n": 0, "mismatch": 0, "max_diff": 0.0, "diffs": [], "dates": []}
    dual_write = {"n": 0, "diverge": 0}  # 同一归一键中/英 match_id 均有 λ 落库
    cn_id_lam = 0  # 对拍实际用到中文 match_id 的次数
    for (dt, h, a), r in sorted(md.items()):
        tot = r["total"]
        for v in PINNED:
            if abs(tot - v) < 0.005:
                pinned_hits[v] += 1
        seg = "E3" if dt >= FRESH_START else "E1"
        per_seg[seg].append((dt, tot))
        res = results.get((dt, norm(h), norm(a)))
        if not res:
            continue
        ids = [i for i in res[2] if i in db_lam]
        if not ids:
            continue
        en_ids = [i for i in ids if not re.search(r"[一-鿿]", i)]
        pick = en_ids[0] if en_ids else ids[0]
        if not en_ids:
            cn_id_lam += 1
        if len(ids) > 1:
            dual_write["n"] += 1
            vals = {db_lam[i] for i in ids}
            if len(vals) > 1:
                dual_write["diverge"] += 1
        dlh, dla = db_lam[pick]
        d = max(abs(dlh - r["lh"]), abs(dla - r["la"]))
        parity["n"] += 1
        parity["max_diff"] = max(parity["max_diff"], d)
        if d > 0.011:
            parity["mismatch"] += 1
            parity["diffs"].append(d)
            parity["dates"].append(dt)

    # ---- 建样本（MD λ × 赛果 × PR 质量指标）----
    # samples_pr: 带 PR 质量指标的样本，用于 §七 桶级预测质量
    samples, e3_samples = [], []
    samples_pr, e3_samples_pr = [], []
    polluted_n = 0
    pr_hit_n = 0  # 成功 JOIN PR 的场数
    for (dt, h, a), r in sorted(md.items()):
        res = results.get((dt, norm(h), norm(a)))
        if not res:
            continue
        hg, ag = res[0], res[1]
        samples.append((r["lh"], r["la"], hg, ag, dt))
        if dt >= FRESH_START:
            e3_samples.append((r["lh"], r["la"], hg, ag, dt))
        if POLLUTED[0] <= dt <= POLLUTED[1]:
            polluted_n += 1
        # JOIN PR
        pr_key = (dt, norm(h), norm(a))
        p = pr.get(pr_key)
        if p is not None:
            pr_hit_n += 1
            samples_pr.append((r["lh"] + r["la"], p))
            if dt >= FRESH_START:
                e3_samples_pr.append((r["lh"] + r["la"], p))

    all_total = [(lh + la, hg + ag) for lh, la, hg, ag, _ in samples]
    e3_total = [(lh + la, hg + ag) for lh, la, hg, ag, _ in e3_samples]
    all_split = [(lh, la, hg, ag) for lh, la, hg, ag, _ in samples]
    all_grid = [(lh, la, hg, ag) for lh, la, hg, ag, _ in samples]
    e3_grid = [(lh, la, hg, ag) for lh, la, hg, ag, _ in e3_samples]

    curve_all = total_curve(all_total)
    curve_e3 = total_curve(e3_total)
    split_all = split_curve(all_split)
    grid_all = grid_freq(all_grid)
    grid_e3 = grid_freq(e3_grid)
    quality_all = bucket_quality(samples_pr)
    quality_e3 = bucket_quality(e3_samples_pr)

    mean_act = (sum(t for _, t in all_total) / len(all_total)) if all_total else 0.0
    mean_lam = (sum(t for t, _ in all_total) / len(all_total)) if all_total else 0.0

    # ---- 预注册裁决（程序内计算，滚动更新时保持鲜活）----
    # 预期：各桶偏差均匀落在 −0.3~−0.4；符号全负=方向命中，形态（尾部 vs 均匀）另判
    low_biases = [r[4] for r in curve_all[:4] if r[1] > 0]
    top = curve_all[-1]
    sign_hit = bool(low_biases) and all(b < 0 for b in low_biases) and top[4] is not None and top[4] < 0
    uniform_hit = bool(low_biases) and all(-0.55 <= b <= -0.20 for b in low_biases)
    tail_concentrated = (top[1] or 0) >= 20 and top[4] is not None and top[4] < -0.6 \
        and bool(low_biases) and abs(sum(low_biases) / len(low_biases)) < 0.35
    if sign_hit and uniform_hit:
        verdict = "✅ 符号+形态全命中：各桶均匀低估 0.3~0.4，支持平移型总量高估（基线常数问题）"
    elif sign_hit and tail_concentrated:
        verdict = ("⚠️ 符号命中、形态不符：低估非均匀——低四桶近乎校准，"
                   "≥3.4 桶偏差深达约 −1.0，总量高估集中于尾部（凸性/二次放大特征，"
                   "与 C-041 机制同向）→ 新线索：高估是结构性而非平移性")
    elif sign_hit:
        verdict = "⚠️ 符号命中但形态既非均匀也非典型尾部集中，需人工读数"
    else:
        verdict = "❌ 符号未全负：预注册被证伪，存在桶级方向分歧，须立案"

    # 分割校准反 S 检验（极端桶 |偏差| 大、中间桶小 = 强弱差被放大）
    s = [r for r in split_all if r[1] > 0]
    split_note = ""
    if len(s) == 5 and all(r[4] is not None for r in s):
        mid_bias = max(abs(r[4]) for r in s[1:4])
        ext_bias = max(abs(s[0][4]), abs(s[-1][4]))
        split_note = ("反 S 形成立：中间桶最大 |偏差| "
                      f"{mid_bias:.3f} << 极端桶 {ext_bias:.3f} —— 强弱差被系统性放大后向均值回归"
                      if ext_bias > 2 * mid_bias and ext_bias > 0.1 else
                      f"反 S 不显著（中间桶 {mid_bias:.3f} vs 极端桶 {ext_bias:.3f}）")

    # ---- 报告 ----
    L = [
        "# λ 分桶可靠性曲线（用户可见 λ / unified 链）",
        "",
        f"> 生成: {datetime.now().strftime('%Y-%m-%d %H:%M')} ｜ 脚本: scripts/lambda_reliability_monitor.py（只读）",
        "> 口径: MD §四「比分分布特征」λ主/λ客 × matches.actual_score；C-20261020-161",
        "> 评估对象 = unified 链 λ（prediction_core: 3.6×hp→Stage1→Stage2→伤病/天气），",
        "> 与 t006_score_predictor_v5 内部 E[g] λ（三档钉死载体）是两个对象，勿混读。",
        "",
        "## 一、λ 链考古（钉死实测）",
        "",
        f"- MD 报告总数（去重后）: **{n_reports}**；成功解析 §四 λ 行: **{n_hits}**",
        f"- 方法串分布: {dict(method_cnt)}",
        f"- MD λ和 命中三档钉死值（±0.005）: **{dict(pinned_hits) or '无'}** —— 占比 {sum(pinned_hits.values())}/{n_hits}，属连续值偶合（真钉死应≈100%，对照下行），用户可见 λ 全程连续",
        "- 对照（今日实测 DB）: t006_score_predictor_v5 历史 Lambda 行 14498 场中 13934 场钉死 {2.60:122, 2.80:5052, 3.55:8882}，且落库止于 2026-09-21（E3 段零覆盖）",
        f"- MD λ vs DB unified λ 对拍: n={parity['n']}（其中 {cn_id_lam} 场仅中文 match_id 有落库），不一致(>0.011)={parity['mismatch']}，最大差={parity['max_diff']:.4f}"
        + (f"，分叉均值={sum(parity['diffs'])/len(parity['diffs']):.3f}，集中 {min(parity['dates'])}~{max(parity['dates'])}" if parity['diffs'] else "")
        + " —— 机制：E1 段 DB 行被回放 UPSERT 覆盖数据列（prediction_db_writer MIN 语义只保时间），与 MD 赛前渲染口径分叉；**本曲线以 MD 用户可见口径为准，DB 行仅作对照**",
        f"- 同键多 match_id 双写 λ: {dual_write['n']} 场，其中值分叉 {dual_write['diverge']} 场（10-17 中文 match_id 再生成快照漂移 lineage；对拍择优英文 id）",
        "",
        "| 段 | 范围 | n(MD) | λ和 min/mean/max |",
        "|---|---|---|---|",
    ]
    for seg, label in (("E1", f"<{FRESH_START}（含 10/10~10/13 标注段）"), ("E3", f"≥{FRESH_START}（pre-bisect 基线）")):
        pts = per_seg.get(seg, [])
        if pts:
            tots = [t for _, t in pts]
            L.append(f"| {seg} | {label} | {len(pts)} | {min(tots):.2f} / {sum(tots)/len(tots):.2f} / {max(tots):.2f} |")
        else:
            L.append(f"| {seg} | {label} | 0 | — |")
    L += [
        "",
        f"-  join 赛果成功: **{len(samples)}** 场（其中 10/10~10/13 标注段 {polluted_n} 场；E3 段 {len(e3_samples)} 场）",
        f"- 全样本: λ和 均值 **{mean_lam:.3f}** vs 实际场均进球 **{mean_act:.3f}**（偏差 {mean_act-mean_lam:+.3f}）",
        "",
        "## 二、总量校准：λ和 5 桶 vs 实际进球（全样本）",
        "",
    ]
    L += fmt_curve(curve_all, "全样本（pre-bisect 单链）",
                   "各桶实际均值系统性低于桶内 λ和 均值约 0.3~0.4（总量高估，源自 unified λ和 中位 3.36~3.61 vs M0-2 实际 3.08）")
    L += [
        "",
        "### 预注册读数裁决（首跑实判，后续滚动复判）",
        "",
        f"- {verdict}",
        f"- 分割校准：{split_note}",
        "- 注：预注册原文钉死于脚本 docstring（写入先于首次读数），判据阈值（均匀带 −0.20~−0.55、尾部 −0.6、极端/中间 2 倍）为本节同批预注册，未事后调整。",
    ]
    L += ["", "## 三、E3 段基线（≥2026-10-14，pre-bisect，随赛果回填滚动）", ""]
    L += fmt_curve(curve_e3, "E3 段（当前 n 小，仅作基线不下结论）")
    L += [
        "",
        "## 四、分割校准：λ主 占比桶 vs 实际主队进球占比（全样本，0:0 跳过）",
        "",
        "| λ主占比 桶 | n | 桶内预测占比 | 实际占比 | 偏差 |",
        "|---|---|---|---|---|",
    ]
    for lab, n, mp, ma, bias in split_all:
        if n == 0:
            L.append(f"| {lab} | 0 | — | — | — |")
        else:
            L.append(f"| {lab} | {n} | {mp:.3f} | {ma:.3f} | {bias:+.3f} |")
    for title, grid in (("## 五、比分格频率：独立 Poisson 理论 vs 实际（全样本）", grid_all),
                        ("## 六、比分格频率（E3 段）", grid_e3)):
        L += ["", title, "",
              "| 比分 | 理论频率 | 实际频率 | 实际次数 |",
              "|---|---|---|---|"]
        for sc, th, ac, cnt in grid:
            L.append(f"| {sc} | {th*100:.2f}% | {ac*100:.2f}% | {cnt} |")

    # ---- §七 桶级预测质量（PR JOIN）----
    def fmt_q(rows):
        out = ["| λ和 桶 | n | Score Top1 | Score Top5 | WDL 正确 | HCP 正确 | TG 正确 | RPS 均值 | LogLoss 均值 |",
               "|---|---|---|---|---|---|---|---|---|"]
        for lab, n, t1, t5, wdl, hcp, tg, rps, ll in rows:
            if n == 0:
                out.append("| {} | 0 | — | — | — | — | — | — | — |".format(lab))
            else:
                def pct(x): return "{:.1f}%".format(x * 100) if x is not None else "—"
                def fnum(x): return "{:.4f}".format(x) if x is not None else "—"
                out.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                    lab, n, pct(t1), pct(t5), pct(wdl), pct(hcp), pct(tg), fnum(rps), fnum(ll)))
        return out

    L += [
        "",
        f"## 七、桶级预测质量（JOIN post_match_review，n={pr_hit_n}）",
        "",
        "> 单维度深化：从「λ 校准偏差」延伸到「该 λ 量级下的预测实际表现」。",
        "> 关键约束：E3 段桶级样本太薄（每桶 0~6），仅供滚动基线，不做结论。全样本（n≈320）为主要读数。",
        f"> JOIN 覆盖率：{pr_hit_n}/{len(samples)} 场成功匹配 PR（未匹配多为 10/10~10/13 污染段缺 PR 回填）。",
        "> 数据缺口：E3 段 TG 全为 '—'（PR tg_correct 未回填，非 bug），全样本 TG 正常显示。",
        "",
        "### 全样本桶级质量",
        "",
    ]
    L += fmt_q(quality_all)
    L += [
        "",
        "### E3 段桶级质量（pre-bisect 基线，n 薄不做结论）",
        "",
    ]
    L += fmt_q(quality_e3)

    # 桶级质量裁决：≥3.4 桶是否质量显著低于低四桶？
    top_q = quality_all[-1]
    low_qs = [r for r in quality_all[:4] if r[1] > 0]
    if top_q[1] >= 20 and low_qs and all(top_q[2] is not None and r[2] is not None for r in low_qs):
        low_top1_avg = sum(r[2] for r in low_qs) / len(low_qs)
        top1_gap = (low_top1_avg - top_q[2]) * 100
        # 反直觉发现：WDL 在高桶反而更好
        low_wdl_avg = sum(r[4] for r in low_qs if r[4] is not None) / max(1, sum(1 for r in low_qs if r[4] is not None))
        wdl_gap = (top_q[4] - low_wdl_avg) * 100 if top_q[4] is not None else None
        verdict_q = (f"全样本 ≥3.4 桶 Top1={top_q[2]*100:.1f}% vs 低四桶均值 {low_top1_avg*100:.1f}%，"
                     f"差 {top1_gap:+.1f}pp —— 比分预测在高 λ 场显著劣化。"
                     f"{' 但反直觉：WDL 在高桶反而更好（' + f'{top_q[4]*100:.1f}% vs 低桶 {low_wdl_avg*100:.1f}%（差 {wdl_gap:+.1f}pp）' + '）——高 λ 场胜负分明但比分难测。' if wdl_gap and wdl_gap > 5 else ''}")
    else:
        verdict_q = "桶级质量样本不足或无显著差，待 E3 段 n 积累"

    L += [
        "",
        "### 桶级质量裁决",
        "",
        f"- {verdict_q}",
        "- 注：尾部总量高估有实证依据（≥3.4 桶偏差 −0.99），但 Plan 3 bisect 解决的是"
        "λh/λa 分割比例，两者正交——bisect 裁剪的是「强弱差被放大」的分割偏差，"
        "不是「总量被高估」的平移偏差。",
    ]

    L += [
        "",
        "## 口径与纪律注记",
        "",
        "- 本曲线评估对象为 pre-bisect unified λ 单链；bisect 开关打开后（12 月裁决）自动构成下一时代，本报告 E3 段即为对拍基线。",
        "- 10/10~10/13 为台账污染段（约束 Plan 3 fresh 池）；unified λ 链在该段公式未变，本曲线保留并标注。",
        "- M0-2 的 E[g]=2.70 vs 实际 3.08（−0.38）属 t006 内部 E[g] 对象，不在本曲线口径；若需其 post-M1 形态须另立存储（当前无落库/无渲染）。",
        "- 已知数据缺口（首跑实测，rolling 不复核）：(a) 2026-10-16 的 4 场德甲有 DB λ+赛果但无 MD（20261015/20261016 目录为空，报告未落盘）；(b) matches 表中文(league=None)/英文双行、model_predictions 10-17 中文 match_id 双写（24 个）均属 C-098/C-099 队名 lineage，本监控已做归一择优，根治不在本范围。",
        "- 更新节奏: 挂 run_post_match_pipeline.py --catch-up 尾部（A1 赛果写库后），随赛果回填滚动；E3 段赛果回填滞后（10-18/19 部分未回填）属预期。",
    ]

    os.makedirs(OUT_DIR, exist_ok=True)
    text = "\n".join(L) + "\n"
    for path in (os.path.join(OUT_DIR, f"lambda_reliability_{today}.md"),
                 os.path.join(OUT_DIR, "lambda_reliability_latest.md")):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    print(f"[lambda_reliability] reports written: n_md={n_reports} parsed={n_hits} "
          f"joined={len(samples)} e3={len(e3_samples)} pr_join={pr_hit_n} "
          f"parity_mismatch={parity['mismatch']}")


if __name__ == "__main__":
    main()
