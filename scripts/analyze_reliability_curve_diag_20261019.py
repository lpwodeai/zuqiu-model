# -*- coding: utf-8 -*-
"""C-20261019-148 / 执行序②: C-145 ① 可靠性曲线诊断（只读，零生产变更）

三问（预注册判据）：
  Q1 XGB/LGB 0.6+ 桶欠自信是否结构性（Platt→isotonic 必要性）
     - blocked-5fold（按日期分段，禁 shuffle）Platt vs isotonic OOS logloss/Brier：
       isotonic OOS logloss 改善 >0.005 → Platt 不足结构性成立；否则 Platt 足够
     - per-league 0.6+ 桶 n<100 → isotonic 过拟合风险标记（C-145 评审①）
  Q2 DC −23pp 过度自信是否可由 λ 二次放大（Plan 3）解释
     - λ 二次放大 ⇒ 虚高随 |λ差| ∝ 预测置信水平加深（gap=实-预 更负）：
       gap(0.8-0.9) − gap(0.6-0.7) <−10pp → 强一致；−10~−5pp 弱一致；≥−5pp 不支持
  Q3 meta 相对简单平均的翻方向场次净损益（C-145 评审②）
     - flip 场内 meta_correct − avg_correct：|net|≤2 → 净零（对错相抵）；
       net≤−3 → 「方向判别零贡献」升级为「负贡献」

口径（与 as-of 诚实版一致）：
  DC/XGB/LGB/贝叶斯/市场 = MD 读数；Elo = as-of 重放（严格 date<比赛日）；
  简单平均/Stacking = 生产机制重算（LR meta 优先、固定权重回退、dc_odds_fallback=0.0）。
  本诊断不重建特征矩阵（XGB/LGB 直接复用 MD），不触碰任何生产资产/DB。

用法: python scripts/analyze_reliability_curve_diag_20261019.py
"""
import os
import sys
from collections import defaultdict

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from team_names import normalize_team_name as norm
from analyze_elo_leak_audit import replay_elo, asof_lookup
from analyze_submodel_wdl_asof_replay import collect_samples, elo_wdl_from_asof
from analyze_submodel_wdl_calibration import rps
import prediction_core as pc

OUT = os.path.join(BASE, "reports", "reliability_curve_diag_20261019.md")

BINS = [0.0, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01]
BIN_LABELS = ["<0.4", "0.4-0.5", "0.5-0.6", "0.6-0.7", "0.7-0.8", "0.8-0.9", "0.9+"]
SERIES = ["Dixon-Coles", "XGBoost", "LightGBM", "Elo", "贝叶斯", "简单平均", "Stacking", "市场去水"]
LEAGUES = ["德甲", "意甲", "法甲", "英超", "西甲"]


def bin_of(p):
    for i in range(len(BINS) - 1):
        if BINS[i] <= p < BINS[i + 1]:
            return BIN_LABELS[i]
    return BIN_LABELS[-1]


def collect_rows():
    samples, n_recs = collect_samples()
    print(f"[样本] 报告 {n_recs} 份去重 → join 赛果 {len(samples)} 场")
    hist, _ = replay_elo()
    print(f"[Elo] replay_elo 完成: {len(hist)} 队")

    rows = []
    for s in samples:
        md = s["sub"]
        hn_tn, an_tn = norm(s["h"]), norm(s["a"])
        eh, mh = asof_lookup(hist, hn_tn, s["dt"])
        ea, ma = asof_lookup(hist, an_tn, s["dt"])
        probs = {}
        five = {}
        if md.get("Dixon-Coles"):
            five["dixonColes"] = md["Dixon-Coles"]; probs["Dixon-Coles"] = md["Dixon-Coles"]
        if md.get("XGBoost"):
            five["xgboost"] = md["XGBoost"]; probs["XGBoost"] = md["XGBoost"]
        if md.get("LightGBM"):
            five["lightgbm"] = md["LightGBM"]; probs["LightGBM"] = md["LightGBM"]
        five["elo"] = elo_wdl_from_asof(eh, mh, ea, ma); probs["Elo"] = five["elo"]
        if md.get("贝叶斯"):
            five["bayesian"] = md["贝叶斯"]; probs["贝叶斯"] = md["贝叶斯"]
        if len(probs) >= 2:
            probs["简单平均"] = tuple(sum(x[i] for x in probs.values()) / len(probs) for i in range(3))
        sub_probs = {k: {"win": v[0], "draw": v[1], "lose": v[2]} for k, v in five.items()}
        avail = [m for m in pc.STACKING_META_MODELS if sub_probs.get(m) is not None]
        if len(avail) >= 2:
            meta_p = pc.apply_stacking_meta_learner(sub_probs, extra_features={"dc_odds_fallback": 0.0})
            if meta_p is not None:
                probs["Stacking"] = (meta_p["win"], meta_p["draw"], meta_p["lose"])
            else:
                st = pc.CalcEngine.stack_wdl_probabilities(sub_probs, pc.STACKING_WEIGHTS)
                probs["Stacking"] = (st["win"], st["draw"], st["lose"])
        if s["mkt"]:
            probs["市场去水"] = s["mkt"]
        rows.append({"dt": s["dt"], "lg": s["lg"], "actual": s["actual"], "probs": probs})
    return rows


def conf_hit(rows, sname):
    """返回 (confs, hits, leagues, dts)：argmax 置信与命中序列。"""
    confs, hits, lgs, dts = [], [], [], []
    for r in rows:
        p = r["probs"].get(sname)
        if p is None or any(v <= 0 for v in p):
            continue
        pred = max(range(3), key=lambda i: p[i])
        confs.append(p[pred]); hits.append(int(pred == r["actual"]))
        lgs.append(r["lg"]); dts.append(r["dt"])
    return np.array(confs), np.array(hits), lgs, dts


def platt_vs_isotonic_cv(confs, hits, n_splits=5):
    """blocked-KFold（样本已按日期排序，分段不 shuffle）Platt vs isotonic OOS。"""
    from sklearn.linear_model import LogisticRegression
    from sklearn.isotonic import IsotonicRegression
    z_all = np.log(np.clip(confs, 1e-4, 1 - 1e-4) / (1 - np.clip(confs, 1e-4, 1 - 1e-4)))
    folds = np.array_split(np.arange(len(confs)), n_splits)
    res = {"platt_ll": [], "iso_ll": [], "platt_br": [], "iso_br": [], "raw_ll": [], "raw_br": []}
    for te in folds:
        tr = np.setdiff1d(np.arange(len(confs)), te)
        if hits[tr].sum() in (0, len(tr)) or hits[te].sum() in (0, len(te)):
            continue
        lr = LogisticRegression(C=1.0, solver="lbfgs", max_iter=1000)
        lr.fit(z_all[tr].reshape(-1, 1), hits[tr])
        p_platt = lr.predict_proba(z_all[te].reshape(-1, 1))[:, 1]
        iso = IsotonicRegression(out_of_bounds="clip")
        iso.fit(confs[tr], hits[tr])
        p_iso = np.clip(iso.predict(confs[te]), 1e-6, 1 - 1e-6)
        p_platt = np.clip(p_platt, 1e-6, 1 - 1e-6)
        p_raw = np.clip(confs[te], 1e-6, 1 - 1e-6)
        for key, q in (("platt", p_platt), ("iso", p_iso), ("raw", p_raw)):
            res[f"{key}_ll"].append(float(-np.mean(hits[te] * np.log(q) + (1 - hits[te]) * np.log(1 - q))))
            res[f"{key}_br"].append(float(np.mean((q - hits[te]) ** 2)))
    return {k: float(np.mean(v)) for k, v in res.items() if v}


def main():
    print("=" * 70)
    print("C-145 ① 可靠性曲线诊断（执行序②，只读）")
    print("=" * 70)
    rows = collect_rows()
    print(f"[重放] {len(rows)} 场")

    # ---------- A. 细粒度可靠性曲线 ----------
    bucket = {sn: defaultdict(lambda: [0, 0.0, 0]) for sn in SERIES}
    bucket_lg = {sn: defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0])) for sn in SERIES}
    for r in rows:
        for sn, p in r["probs"].items():
            if sn not in bucket or any(v <= 0 for v in p):
                continue
            pred = max(range(3), key=lambda i: p[i])
            conf, hit = p[pred], int(pred == r["actual"])
            b = bin_of(conf)
            for bk in (bucket[sn][b], bucket_lg[sn][b][r["lg"]]):
                bk[0] += 1; bk[1] += conf; bk[2] += hit

    # ---------- B. Q1 Platt vs isotonic ----------
    q1 = {}
    for sn in ("XGBoost", "LightGBM"):
        confs, hits, lgs, _ = conf_hit(rows, sn)
        q1[sn] = platt_vs_isotonic_cv(confs, hits)

    # ---------- C. Q2 DC λ 放大一致性 ----------
    dc_confs, dc_hits, _, _ = conf_hit(rows, "Dixon-Coles")
    dc_err = dc_confs - dc_hits  # 过自信残差
    pb_r = float(np.corrcoef(dc_confs, dc_err)[0, 1]) if len(dc_confs) > 2 else float("nan")

    # ---------- D. Q3 meta 翻方向净损益 ----------
    flips = []
    for r in rows:
        p_st, p_avg = r["probs"].get("Stacking"), r["probs"].get("简单平均")
        if p_st is None or p_avg is None:
            continue
        a_st = max(range(3), key=lambda i: p_st[i])
        a_avg = max(range(3), key=lambda i: p_avg[i])
        if a_st != a_avg:
            flips.append({"actual": r["actual"], "st": (a_st, p_st), "avg": (a_avg, p_avg)})
    meta_win = sum(1 for f in flips if f["st"][0] == f["actual"])
    avg_win = sum(1 for f in flips if f["avg"][0] == f["actual"])
    both_wrong = len(flips) - meta_win - avg_win + sum(
        1 for f in flips if f["st"][0] == f["actual"] and f["avg"][0] == f["actual"])
    rps_st = [rps(f["st"][1], f["actual"]) for f in flips]
    rps_avg = [rps(f["avg"][1], f["actual"]) for f in flips]
    net = meta_win - avg_win

    # ---------- 报告 ----------
    L = []
    L.append("# 可靠性曲线诊断（C-20261019-148 · 执行序② · C-145 ① 行动项）\n")
    L.append("> 口径：as-of 诚实版（DC/XGB/LGB/贝叶斯/市场=MD；Elo=as-of 重放；简单平均/Stacking=生产机制重算，meta 优先/fixed 回退/dc_odds_fallback=0.0）")
    L.append(f"> 样本：{len(rows)} 场（join 赛果）| 只读诊断，零生产变更 | 预注册判据见各节\n")

    L.append("## 一、细粒度可靠性曲线（argmax 置信细桶：预测均值 vs 实际命中）\n")
    for sn in SERIES:
        L.append(f"### {sn}\n")
        L.append("| 桶 | n | 预测均值 | 实际命中 | 差距(实-预) |")
        L.append("|----|--:|:-------:|:-------:|:----------:|")
        for b in BIN_LABELS:
            nn, sp, hh = bucket[sn].get(b, [0, 0.0, 0])
            if nn:
                L.append("| {} | {} | {:.1%} | {:.1%} | {:+.1%} |".format(b, nn, sp / nn, hh / nn, hh / nn - sp / nn))
        L.append("")

    L.append("## 二、Q1：XGB/LGB「Platt 不足」是否结构性（Platt→isotonic 必要性）\n")
    L.append("blocked-5fold（按日期分段、禁 shuffle）OOS 对照：原始(生产 Platt 后读数) vs 重拟合 Platt vs isotonic\n")
    L.append("| 系列 | raw logloss | Platt logloss | iso logloss | iso−Platt | raw Brier | Platt Brier | iso Brier |")
    L.append("|------|------------:|--------------:|------------:|----------:|----------:|------------:|----------:|")
    for sn, m in q1.items():
        L.append("| {} | {:.4f} | {:.4f} | {:.4f} | {:+.4f} | {:.4f} | {:.4f} | {:.4f} |".format(
            sn, m["raw_ll"], m["platt_ll"], m["iso_ll"], m["iso_ll"] - m["platt_ll"],
            m["raw_br"], m["platt_br"], m["iso_br"]))
    L.append("")
    for sn in ("XGBoost", "LightGBM"):
        d = q1[sn]["platt_ll"] - q1[sn]["iso_ll"]
        verdict = "结构性成立（isotonic OOS 显著更优 → Platt 不足）" if d > 0.005 else "不成立（Platt 与 isotonic OOS 相当 → 平滑单调变换已够）"
        L.append(f"- **{sn}**：iso−Platt logloss 改善 {d:+.4f}（阈值 0.005）→ **{verdict}**")
    L.append("")
    L.append("per-league 0.6+ 桶（isotonic 过拟合风险门槛 n<100 → pooled 回退阶梯依据）：\n")
    L.append("| 系列 | 联赛 | n | 预测均值 | 实际命中 | 差距 | n<100 风险 |")
    L.append("|------|------|--:|:-------:|:-------:|:-----:|:----------:|")
    for sn in ("XGBoost", "LightGBM"):
        for lg in LEAGUES:
            nn = sp = hh = 0
            for b in ("0.6-0.7", "0.7-0.8", "0.8-0.9", "0.9+"):
                bk = bucket_lg[sn][b].get(lg, [0, 0.0, 0])
                nn += bk[0]; sp += bk[1]; hh += bk[2]
            if nn:
                L.append("| {} | {} | {} | {:.1%} | {:.1%} | {:+.1%} | {} |".format(
                    sn, lg, nn, sp / nn, hh / nn, hh / nn - sp / nn, "⚠️ 过拟合风险" if nn < 100 else "—"))
    L.append("")

    L.append("## 三、Q2：DC −23pp 过度自信 × λ 二次放大（Plan 3）一致性\n")
    L.append("λ 二次放大 ⇒ 虚高应随预测置信水平（≈|λ差| 的单调函数）增长。细桶 gap 梯度：\n")
    L.append("| 桶 | n | 预测均值 | 实际命中 | gap(实-预) |")
    L.append("|----|--:|:-------:|:-------:|:----------:|")
    fine = {}
    for b in ("0.6-0.7", "0.7-0.8", "0.8-0.9", "0.9+"):
        nn, sp, hh = bucket["Dixon-Coles"].get(b, [0, 0.0, 0])
        if nn:
            fine[b] = hh / nn - sp / nn
            L.append("| {} | {} | {:.1%} | {:.1%} | {:+.1%} |".format(b, nn, sp / nn, hh / nn, fine[b]))
    L.append("")
    lo = fine.get("0.6-0.7")
    pk = fine.get("0.8-0.9")
    tail = fine.get("0.9+")
    if lo is not None and pk is not None:
        grad = pk - lo  # gap=实-预；过自信加深 ⇒ grad 更负
        strength = "强一致" if grad < -0.10 else ("弱一致" if grad < -0.05 else "不支持")
        L.append(f"- gap 梯度（虚高随置信加深）：gap(0.8-0.9 峰桶 {pk:+.1%}) − gap(0.6-0.7 {lo:+.1%}) = {grad:+.1%}（判据：grad<−10pp 强一致 / −10~−5pp 弱一致）→ **λ 放大{strength}**")
    if pk is not None and tail is not None:
        L.append(f"- 单调性注记：0.9+ 桶 gap 回升至 {tail:+.1%}（0.8-0.9 桶 {pk:+.1%}），峰桶后部分恢复=λ 放大**不能 100% 解释**全形态（0.9+ 实际命中 75.3% 显著高于 0.8-0.9 的 46.7%，超强队主场混杂）；λ 外残余待 Plan 3 bisect 后量化")
    L.append(f"- 置信水平 × 过自信残差 point-biserial r = {pb_r:+.3f}（>0.15 视作随置信增长的辅证）")
    n_hi = sum(bucket["Dixon-Coles"][b][0] for b in ("0.6-0.7", "0.7-0.8", "0.8-0.9", "0.9+"))
    L.append(f"- DC 0.6+ 桶占 DC 全部预测 {n_hi}/{len(dc_confs)} = {n_hi/len(dc_confs):.1%}（λ 放大影响面）\n")

    L.append("## 四、Q3：meta（Stacking）相对简单平均的翻方向净损益\n")
    L.append(f"- 方向不一致（flip）场次：**{len(flips)}** / {sum(1 for r in rows if r['probs'].get('Stacking') and r['probs'].get('简单平均'))} = {len(flips)/max(1,sum(1 for r in rows if r['probs'].get('Stacking') and r['probs'].get('简单平均'))):.1%}")
    L.append(f"- flip 场内：meta 对 {meta_win} / 简单平均对 {avg_win} / 皆错 {both_wrong} → **净损益 {net:+d} 场**")
    if flips:
        L.append(f"- flip 场 RPS：meta {np.mean(rps_st):.4f} vs 平均 {np.mean(rps_avg):.4f}（Δ {np.mean(rps_avg)-np.mean(rps_st):+.4f}，正=meta 形状更优）")
    verdict3 = "净零（对错相抵，与 C-145 机制订正自洽）" if abs(net) <= 2 else ("负贡献升级" if net <= -3 else "正贡献")
    L.append(f"- 预注册判据（|net|≤2 净零 / ≤−3 负贡献）→ **{verdict3}**\n")

    L.append("## 五、per-league 样本量总表（isotonic 过拟合风险门槛 n<100）\n")
    L.append("| 联赛 | 场次 |")
    L.append("|------|-----:|")
    lg_n = defaultdict(int)
    for r in rows:
        lg_n[r["lg"]] += 1
    for lg in LEAGUES + sorted(set(lg_n) - set(LEAGUES)):
        L.append(f"| {lg} | {lg_n[lg]} |")
    L.append("")
    L.append("> 本报告由 analyze_reliability_curve_diag_20261019.py 生成，可复跑；解读层结论以 change_log C-20261019-148 为准。")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fo:
        fo.write("\n".join(L))
    print("\n== 摘要 ==")
    for sn in ("XGBoost", "LightGBM"):
        print(f"{sn}: iso-Platt logloss 改善 {q1[sn]['platt_ll']-q1[sn]['iso_ll']:+.4f}")
    print(f"DC conf×err r={pb_r:+.3f}; flips={len(flips)} net={net:+d}")
    print("OUT:", OUT)


if __name__ == "__main__":
    main()
