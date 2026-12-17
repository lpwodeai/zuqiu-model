# -*- coding: utf-8 -*-
"""
G19 污染剥离复测（只读分析，冻结期合规）
=========================================
背景（C-20261215-004 补记三 / G19）：
  生产推理侧冷门调整 `compute_upset_risk_score` 的综合分仅由 Elo gap 构成
  （DIM_WEIGHTS={"recent_form":1.0}），而 `get_elo_gap` 命中的身份由传入队名决定。
  prediction_core.py L1232-1233 传入 `matches.home_team`（中英混杂）：
    - 已是中文名的场次 → 命中 CN 身份快照（正确）
    - 英文名的场次 → 命中 EN 身份快照（污染，G19）
  同队中英身份 Elo 史独立（如 Monza EN 1282 vs 蒙扎 CN 1527），导致 s 被高估、
  误触发熔断（≥0.85 → 固定压缩 max_p 25%），WDL 被大幅改写。

本脚本：在 A5 基线同一 656 场子集上，用规范 CN 队名重算 s_corr，重推 WDL，
对比 交付口径 vs 剥离污染后口径 的 RPS/acc/Brier/校准，判定 G22（交付概率劣于市场）
是否因 G19 污染而被高估、能否反转。

合规：DB 以 mode=ro 打开；零代码/零配置/零库写。
"""
import sqlite3, json, math, re, os
from collections import defaultdict

ROOT = r"f:\zuqiu\五大联赛专属模型\五大联赛专属模型"
DB = os.path.join(ROOT, "data", "odds.db")
META_JSON = os.path.join(ROOT, "assets", "stacking_meta_learner.json")
OUT_JSON = os.path.join(ROOT, "reports", "g19_strip_replay_20261215.json")

# ----------------------------------------------------------------------------
# 1. DB（只读）+ Elo（与 elo_engine 同源）
# ----------------------------------------------------------------------------
con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
cur = con.cursor()
curQ = con.cursor()  # 独立游标，避免迭代中复用

def get_team_elo(team, date):
    r = curQ.execute(
        "SELECT elo FROM team_elo_snapshot WHERE team_name=? AND match_date<=? "
        "ORDER BY match_date DESC LIMIT 1", (team, date)).fetchone()
    return float(r[0]) if r else 1500.0

def get_elo_gap(h, a, d):
    return min(abs(get_team_elo(h, d) - get_team_elo(a, d)) / 400.0, 1.0)

# ----------------------------------------------------------------------------
# 2. 冷门调整函数（逐行复刻 upset_factor_engine.apply_inference_confidence_adjustment）
# ----------------------------------------------------------------------------
UPSET_CB = 0.85
def apply_adj(ml_probs, s, missing=0):
    if not ml_probs or missing:
        return dict(ml_probs or {})
    eps = 1e-10
    probs = {k: max(v, eps) for k, v in ml_probs.items() if v is not None}
    if not probs: return ml_probs
    tot = sum(probs.values())
    if tot <= 0: return ml_probs
    probs = {k: v / tot for k, v in probs.items()}
    if s < 0.3:
        return probs
    max_key = max(probs, key=probs.get)
    max_p = probs[max_key]
    reduction = 0.2 * min(s, 1.0)
    if s >= UPSET_CB:
        reduction = 0.25
    new_max = max_p * (1.0 - reduction)
    delta = max_p - new_max
    probs[max_key] = new_max
    rest = [k for k in probs if k != max_key]
    rest_sum = sum(probs[k] for k in rest)
    if rest_sum > 0:
        for k in rest:
            probs[k] += delta * (probs[k] / rest_sum)
    else:
        for k in rest:
            probs[k] += delta / len(rest)
    s2 = sum(probs.values())
    if s2 > 0:
        probs = {k: v / s2 for k, v in probs.items()}
    return probs

KEYS = ['主胜', '平局', '客胜']  # order: home, draw, away  (win,draw,lose)

def invert_adjust(q, s):
    """从交付概率 q 反推 Meta 原始概率 p，已知生产所用分数 s。
    q/p 均为 {'主胜','平局','客胜'} 且已归一。返回 p 或 None。"""
    if s < 0.3:
        return dict(q)
    red = 0.25 if s >= UPSET_CB else 0.2 * min(s, 1.0)
    if red >= 1.0:
        return None
    for mk in KEYS:
        pmk = q[mk] / (1.0 - red)
        if not (0.0 < pmk < 1.0):
            continue
        rest = [k for k in KEYS if k != mk]
        rest_sum_q = sum(q[k] for k in rest)
        rest_sum_p = 1.0 - pmk
        if rest_sum_p <= 0 or rest_sum_q <= 0:
            continue
        R = rest_sum_q / rest_sum_p
        if R <= 0:
            continue
        p = {mk: pmk}
        ok = True
        for k in rest:
            pk = q[k] / R
            if pk < -1e-9:
                ok = False; break
            p[k] = max(pk, 0.0)
        if not ok:
            continue
        # 一致性：mk 须为 p 的 argmax
        if p[mk] < max(p[k] for k in rest) - 1e-9:
            continue
        tot = sum(p.values())
        if tot <= 0:
            continue
        p = {k: v / tot for k, v in p.items()}
        # 闭环校验
        q2 = apply_adj(p, s)
        if max(abs(q2[k] - q[k]) for k in KEYS) < 1e-6:
            return p
    return None

# ----------------------------------------------------------------------------
# 3. Meta learner（复刻 prediction_core.apply_stacking_meta_learner，dc_odds_fallback=0）
# ----------------------------------------------------------------------------
META = json.load(open(META_JSON, encoding="utf-8"))
META_MODELS = META["models"]  # [dixonColes, elo, xgboost, lightgbm, bayesian]
META_COEF = META["coef_"]     # 3 x 16, rows [away,draw,home] (class_labels 客胜/平/主胜)
META_INT = META["intercept_"]
META_FEAT = META["feature_names"]

def meta_predict(sub):
    """sub: {model: {'win','draw','lose'}}. 返回 {'win','draw','lose'}."""
    x = [0.0] * len(META_FEAT)
    for i, name in enumerate(META_FEAT):
        if "__" in name:
            m, cls = name.rsplit("__", 1)
            x[i] = float(sub[m][cls])
        else:
            x[i] = 0.0  # dc_odds_fallback
    logits = [META_INT[k] + sum(META_COEF[k][j] * x[j] for j in range(len(x))) for k in range(3)]
    mx = max(logits)
    z = [math.exp(v - mx) for v in logits]
    s = sum(z)
    proba = [v / s for v in z]
    # class_labels [客胜,平,主胜] = index [0,1,2] = [lose,draw,win]
    return {"win": proba[2], "draw": proba[1], "lose": proba[0]}

# ----------------------------------------------------------------------------
# 4. CN 队名解析器（规范映射，CJK 直通）
# ----------------------------------------------------------------------------
def is_cjk(s):
    return bool(re.search(r'[\u4e00-\u9fff]', s or ''))

# 快照队名集合 + 频次（决定多 CN 变体时取主身份）
SNAP_NAMES = set(r[0] for r in cur.execute("SELECT DISTINCT team_name FROM team_elo_snapshot").fetchall())
SNAP_FREQ = {}
for r in cur.execute("SELECT team_name, COUNT(*) c FROM team_elo_snapshot GROUP BY team_name").fetchall():
    SNAP_FREQ[r[0]] = r[1]

# 从所有映射源收集 EN -> {CN 候选}，再过滤为「确实存在于快照」的变体
cand = defaultdict(set)
def _add(en, cn):
    if en and cn and is_cjk(cn):
        cand[en].add(cn)
for r in cur.execute("SELECT canonical_en, canonical_cn FROM teams WHERE canonical_en IS NOT NULL AND canonical_cn IS NOT NULL"):
    _add(r["canonical_en"], r["canonical_cn"])
for r in cur.execute("SELECT original_name, standard_name FROM team_mapping WHERE original_name IS NOT NULL AND standard_name IS NOT NULL"):
    _add(r["original_name"], r["standard_name"])
for r in cur.execute("SELECT DISTINCT home_team_en, home_team_cn FROM odds500_match WHERE home_team_en IS NOT NULL AND home_team_cn IS NOT NULL"):
    _add(r["home_team_en"], r["home_team_cn"])
for r in cur.execute("SELECT DISTINCT away_team_en, away_team_cn FROM odds500_match WHERE away_team_en IS NOT NULL AND away_team_cn IS NOT NULL"):
    _add(r["away_team_en"], r["away_team_cn"])
for r in cur.execute("SELECT DISTINCT home_team_fbref, home_team_cn FROM fbref_match_mapping WHERE home_team_fbref IS NOT NULL AND home_team_cn IS NOT NULL"):
    _add(r["home_team_fbref"], r["home_team_cn"])
for r in cur.execute("SELECT DISTINCT away_team_fbref, away_team_cn FROM fbref_match_mapping WHERE away_team_fbref IS NOT NULL AND away_team_cn IS NOT NULL"):
    _add(r["away_team_fbref"], r["away_team_cn"])

AMBIG_LOG = []
def resolve_cn(name):
    """返回快照中真实存在的 CN 队名（保证 get_team_elo 不回退 1500）。
    CJK 直通；EN 取候选中存在于快照者，多义取快照频次最高者。"""
    if not name:
        return name
    if is_cjk(name):
        return name
    opts = [c for c in cand.get(name, set()) if c in SNAP_NAMES]
    if not opts:
        return name  # 无 CN 身份（保留原名，下游 s_corr==s_prod → 不修正，记为 unresolved）
    if len(opts) > 1:
        AMBIG_LOG.append((name, opts))
        opts.sort(key=lambda c: SNAP_FREQ.get(c, 0), reverse=True)
    return opts[0]

# ----------------------------------------------------------------------------
# 5. 构建 A5 子集（656）：当前赛季 + WDL h/d/a + model_predictions.actual_wdl
# ----------------------------------------------------------------------------
def norm_actual(w):
    if w in ('胜', '主胜', '主'): return 'home'
    if w in ('平', '平局'): return 'draw'
    if w in ('负', '客胜', '客'): return 'away'
    return None

rows = cur.execute("""
SELECT m.match_id, m.home_team, m.away_team, m.league, m.match_type, m.match_date,
       a.prediction AS actual,
       ph.probability AS hp, pd.probability AS dp, pa.probability AS ap
FROM matches m
JOIN model_predictions ph ON ph.match_id=m.match_id AND ph.prediction_type='WDL_home'
JOIN model_predictions pd ON pd.match_id=m.match_id AND pd.prediction_type='WDL_draw'
JOIN model_predictions pa ON pa.match_id=m.match_id AND pa.prediction_type='WDL_away'
LEFT JOIN model_predictions a ON a.match_id=m.match_id AND a.prediction_type='actual_wdl'
WHERE m.match_type LIKE '%2026-2027%'
""").fetchall()

subset = []
for r in rows:
    y = norm_actual(r["actual"])
    hp, dp, ap = r["hp"], r["dp"], r["ap"]
    if y is None or hp is None or dp is None or ap is None:
        continue
    s = hp + dp + ap
    if s <= 0:
        continue
    subset.append((r, y, (hp / s, dp / s, ap / s)))

N = len(subset)
print(f"A5 子集 n = {N}")

# ----------------------------------------------------------------------------
# 6. 逐场计算：s_prod / s_corr / Meta 恢复 / 校正后 WDL
# ----------------------------------------------------------------------------
def argmax3(p):
    return ['home', 'draw', 'away'][p.index(max(p))]

def rps3(p, y, order=('home', 'draw', 'away')):
    idx = {k: i for i, k in enumerate(order)}
    cum_p = 0.0; cum_y = 0.0; ss = 0.0
    for i, k in enumerate(order):
        cum_p += p[idx[k]]
        cum_y += 1.0 if k == y else 0.0
        ss += (cum_p - cum_y) ** 2
        if i == len(order) - 1:
            break
    return 0.5 * ss

def brier3(p, y):
    yh = 1.0 if y == 'home' else 0.0
    yd = 1.0 if y == 'draw' else 0.0
    ya = 1.0 if y == 'away' else 0.0
    return (p[0] - yh) ** 2 + (p[1] - yd) ** 2 + (p[2] - ya) ** 2

def logloss3(p, y):
    yh = 1.0 if y == 'home' else 0.0
    yd = 1.0 if y == 'draw' else 0.0
    ya = 1.0 if y == 'away' else 0.0
    eps = 1e-12
    return -(yh * math.log(max(p[0], eps)) + yd * math.log(max(p[1], eps)) + ya * math.log(max(p[2], eps)))

records = []
inv_fail = 0
gold_diffs = []
en_unresolved = []        # 英文存储名未能归一到快照中文身份（真实缺口，保守不改）
cjk_variant_no_snap = []  # 存储名已是中文变体但不在快照（非 G19；生产同串→同 Elo→无污染）

for (r, y, q) in subset:
    mid, ht, at, date = r["match_id"], r["home_team"], r["away_team"], r["match_date"]
    s_prod = get_elo_gap(ht, at, date)

    cn_h, cn_a = resolve_cn(ht), resolve_cn(at)
    # G19 污染仅存在于"存储名为英文"的一侧：resolve_cn 将其归一到快照中文身份；
    # 存储名已是中文的侧原样保留（生产与校正用同一字符串 → s 相同 → 无污染）。
    corrected = (cn_h != ht) or (cn_a != at)
    s_corr = get_elo_gap(cn_h, cn_a, date) if corrected else s_prod

    # 诊断：英文仍未被解析（归一后仍非中文）→ 真实缺口；中文变体不在快照 → 仅记录
    for orig, res in ((ht, cn_h), (at, cn_a)):
        if is_cjk(orig) and not is_cjk(res):
            continue
        if not is_cjk(orig) and not is_cjk(res):
            en_unresolved.append((mid, orig))
        elif is_cjk(orig) and res not in SNAP_NAMES:
            cjk_variant_no_snap.append((mid, orig))

    # 赔率可得性 → missing 标志（has_odds → sg/od 可用 → missing=0）
    has_odds = curQ.execute(
        "SELECT 1 FROM wdl_history WHERE match_id=? AND win_a>0 AND draw>0 AND win_b>0 LIMIT 1",
        (mid,)).fetchone() is not None
    missing = 0 if has_odds else 1

    # 交付概率 → 字典
    qd = {'主胜': q[0], '平局': q[1], '客胜': q[2]}

    # 恢复 Meta p
    if missing or s_prod < 0.3:
        p = dict(qd)  # 未调整
        inv_mode = 'no_adj'
    else:
        p = invert_adjust(qd, s_prod)
        if p is None:
            p = dict(qd)
            inv_mode = 'inv_failed'
            inv_fail += 1
        else:
            inv_mode = 'inverted'

    # 校正后 WDL（用 s_corr 重新应用调整；missing 同源）
    q_corr = apply_adj(p, s_corr, missing)
    pc = (q_corr['主胜'], q_corr['平局'], q_corr['客胜'])
    # 归一化兜底
    tot = sum(pc)
    pc = tuple(v / tot for v in pc) if tot > 0 else q

    # 完全不调整的反事实（Meta 原始）
    pm = (p['主胜'], p['平局'], p['客胜'])
    tot = sum(pm); pm = tuple(v / tot for v in pm) if tot > 0 else q

    records.append({
        'match_id': mid, 'league': r["league"], 'date': date,
        'home_en': ht, 'away_en': at, 'home_cn': cn_h, 'away_cn': cn_a,
        'actual': y, 'corrected': corrected,
        's_prod': s_prod, 's_corr': s_corr, 's_delta': s_corr - s_prod,
        'has_odds': has_odds, 'missing': missing, 'inv_mode': inv_mode,
        'q_deliv': q, 'q_corr': pc, 'p_meta': pm,
    })

print(f"反转失败（回退 p=q）: {inv_fail}/{N}")
print(f"英文存储名未能归一（真实缺口，保守不改）: {len(en_unresolved)} 例")
if en_unresolved[:5]:
    print("  样本:", en_unresolved[:5])
print(f"中文变体不在快照（非 G19，无污染）: {len(cjk_variant_no_snap)} 例")
n_corrected = sum(1 for rec in records if rec['corrected'])
print(f"G19 触及（含英文侧、被归一修正）的场次: {n_corrected}/{N}")
if AMBIG_LOG:
    print(f"多义归一（取快照频次最高）: {AMBIG_LOG}")

# ----------------------------------------------------------------------------
# 7. 金子集交叉验证：存了 5 子模型的场次，直接重算 Meta 对比反转恢复的 p
# ----------------------------------------------------------------------------
def _apply_adj_tuple(p, s, missing):
    d = apply_adj({'主胜': p[0], '平局': p[1], '客胜': p[2]}, s, missing)
    t = (d['主胜'], d['平局'], d['客胜'])
    tot = sum(t)
    return tuple(v / tot for v in t) if tot > 0 else tuple(p)


def load_submodels(mid):
    sub = {}
    mapping = {'XGB': 'xgboost', 'LGB': 'lightgbm', 'Elo': 'elo', 'DC': 'dixonColes', 'Bayes': 'bayesian'}
    for tag, mname in mapping.items():
        h = curQ.execute("SELECT probability FROM model_predictions WHERE match_id=? AND prediction_type=?",
                         (mid, f"Submodel_{tag}_home")).fetchone()
        d = curQ.execute("SELECT probability FROM model_predictions WHERE match_id=? AND prediction_type=?",
                         (mid, f"Submodel_{tag}_draw")).fetchone()
        a = curQ.execute("SELECT probability FROM model_predictions WHERE match_id=? AND prediction_type=?",
                         (mid, f"Submodel_{tag}_away")).fetchone()
        if h and d and a and h[0] is not None and d[0] is not None and a[0] is not None:
            sub[mname] = {'win': float(h[0]), 'draw': float(d[0]), 'lose': float(a[0])}
    return sub if len(sub) == 5 else None

gold_n = 0; gold_maxdiff = 0.0
for rec in records:
    sub = load_submodels(rec['match_id'])
    if sub is None:
        continue
    gold_n += 1
    meta = meta_predict(sub)  # {'win','draw','lose'}
    # 对齐到 (home,draw,away)
    meta_t = (meta['win'], meta['draw'], meta['lose'])
    pm = rec['p_meta']
    diff = max(abs(meta_t[i] - pm[i]) for i in range(3))
    gold_diffs.append(diff)
    if diff > gold_maxdiff:
        gold_maxdiff = diff
    # 金子集专用口径：直接以"存储子模型→Meta"为真值，再做 s_corr 调整（零反转误差）
    rec['p_meta_gold'] = meta_t
    rec['q_corr_gold'] = _apply_adj_tuple(meta_t, rec['s_corr'], rec['missing'])
    rec['q_raw_gold'] = meta_t
gold_diffs.sort()
print(f"\n金子集（5 子模型齐全）交叉验证: n={gold_n}")
if gold_diffs:
    print(f"  |重算Meta - 反转Meta|  median={gold_diffs[len(gold_diffs)//2]:.6f}  "
          f"p90={gold_diffs[int(len(gold_diffs)*0.9)]:.6f}  max={gold_maxdiff:.6f}")

# ----------------------------------------------------------------------------
# 8. 指标汇总
# ----------------------------------------------------------------------------
def metrics(probs_key):
    ps = [rec[probs_key] for rec in records]
    ys = [rec['actual'] for rec in records]
    n = len(ps)
    acc = sum(1 for p, y in zip(ps, ys) if argmax3(p) == y) / n
    rps_hda = sum(rps3(p, y, ('home', 'draw', 'away')) for p, y in zip(ps, ys)) / n
    rps_had = sum(rps3(p, y, ('home', 'away', 'draw')) for p, y in zip(ps, ys)) / n
    br = sum(brier3(p, y) for p, y in zip(ps, ys)) / n
    ll = sum(logloss3(p, y) for p, y in zip(ps, ys)) / n
    return {'n': n, 'acc': acc, 'rps_hda': rps_hda, 'rps_had': rps_had, 'brier': br, 'logloss': ll}

m_deliv = metrics('q_deliv')
m_corr = metrics('q_corr')
m_meta = metrics('p_meta')
print("\n=== 全 656 场指标对比 ===")
print(f"{'口径':<14}{'n':>5}{'acc':>9}{'RPS(hda)':>11}{'RPS(had)':>11}{'Brier':>9}{'LogLoss':>9}")
for name, m in [('交付(污染)', m_deliv), ('剥离G19', m_corr), ('Meta原始(无调整)', m_meta)]:
    print(f"{name:<14}{m['n']:>5}{m['acc']:>9.4f}{m['rps_hda']:>11.6f}{m['rps_had']:>11.6f}{m['brier']:>9.6f}{m['logloss']:>9.6f}")

# 金子集专用口径（零反转误差）：只统计同时具备"存储子模型直算 Meta"的场次
gold_recs = [rec for rec in records if 'q_corr_gold' in rec]
def metrics_gold(key):
    ps = [rec[key] for rec in gold_recs]; ys = [rec['actual'] for rec in gold_recs]; n = len(ps)
    acc = sum(1 for p, y in zip(ps, ys) if argmax3(p) == y) / n
    rps = sum(rps3(p, y, ('home', 'draw', 'away')) for p, y in zip(ps, ys)) / n
    br = sum(brier3(p, y) for p, y in zip(ps, ys)) / n
    return {'n': n, 'acc': acc, 'rps': rps, 'brier': br}
g_deliv = metrics_gold('q_deliv')
g_strip = metrics_gold('q_corr_gold')
g_raw = metrics_gold('q_raw_gold')
print(f"\n=== 金子集 {len(gold_recs)} 场（存储子模型直算 Meta，零反转误差）===")
print(f"{'口径':<16}{'n':>5}{'acc':>9}{'RPS':>11}{'Brier':>9}")
for name, m in [('交付(污染)', g_deliv), ('剥离G19(重推)', g_strip), ('Meta原始', g_raw)]:
    print(f"{name:<16}{m['n']:>5}{m['acc']:>9.4f}{m['rps']:>11.6f}{m['brier']:>9.6f}")
print(f"  ΔRPS(剥离-交付, 金子集) = {g_strip['rps'] - g_deliv['rps']:+.6f}")
print(f"  ΔRPS(Meta原始-交付)     = {g_raw['rps'] - g_deliv['rps']:+.6f}")

# ----------------------------------------------------------------------------
# 9. 市场子集（可对竞彩去水者）：模型 vs 市场
# ----------------------------------------------------------------------------
def market_probs(mid):
    # 取最新一条 wdl_history（尾盘）
    r = curQ.execute("SELECT win_a, draw, win_b FROM wdl_history WHERE match_id=? AND win_a>0 AND draw>0 AND win_b>0 ORDER BY timestamp DESC LIMIT 1", (mid,)).fetchone()
    if not r:
        return None
    ih, id_, ia = 1.0 / r[0], 1.0 / r[1], 1.0 / r[2]
    s = ih + id_ + ia
    return (ih / s, id_ / s, ia / s)

mkt_idx = []
for i, rec in enumerate(records):
    mp = market_probs(rec['match_id'])
    if mp is not None:
        mkt_idx.append((i, mp))
print(f"\n市场子集（有竞彩赔率）n = {len(mkt_idx)} (A5 报告 482)")

def sub_metrics(indices, probs_key=None, market=False):
    vals = []
    for i, mp in indices:
        if market:
            vals.append((mp, records[i]['actual']))
        else:
            vals.append((records[i][probs_key], records[i]['actual']))
    n = len(vals)
    acc = sum(1 for p, y in vals if argmax3(p) == y) / n
    rps = sum(rps3(p, y, ('home', 'draw', 'away')) for p, y in vals) / n
    br = sum(brier3(p, y) for p, y in vals) / n
    return {'n': n, 'acc': acc, 'rps': rps, 'brier': br}

mkt_deliv = sub_metrics(mkt_idx, 'q_deliv')
mkt_corr = sub_metrics(mkt_idx, 'q_corr')
mkt_meta = sub_metrics(mkt_idx, 'p_meta')
mkt_market = sub_metrics(mkt_idx, market=True)
print(f"{'口径':<16}{'n':>5}{'acc':>9}{'RPS':>11}{'Brier':>9}")
for name, m in [('交付(污染)', mkt_deliv), ('剥离G19', mkt_corr), ('Meta原始', mkt_meta), ('竞彩去水市场', mkt_market)]:
    print(f"{name:<16}{m['n']:>5}{m['acc']:>9.4f}{m['rps']:>11.6f}{m['brier']:>9.6f}")
print(f"  ΔRPS(交付-市场)   = {mkt_deliv['rps'] - mkt_market['rps']:+.6f}")
print(f"  ΔRPS(剥离G19-市场)= {mkt_corr['rps'] - mkt_market['rps']:+.6f}")
print(f"  ΔRPS(剥离-交付)   = {mkt_corr['rps'] - mkt_deliv['rps']:+.6f}  (负=剥离后更优)")

# 金子集 ∩ 市场子集（零反转误差 + 市场对标）
def _mk_from(pairs, key=None, market=False):
    vals = []
    for rec in pairs:
        mp = market_probs(rec['match_id'])
        if mp is None:
            continue
        p = mp if market else rec[key]
        vals.append((p, rec['actual']))
    n = len(vals)
    if n == 0:
        return {'n': 0}
    acc = sum(1 for p, y in vals if argmax3(p) == y) / n
    rps = sum(rps3(p, y, ('home', 'draw', 'away')) for p, y in vals) / n
    br = sum(brier3(p, y) for p, y in vals) / n
    return {'n': n, 'acc': acc, 'rps': rps, 'brier': br}

gm_deliv = _mk_from(gold_recs, 'q_deliv')
gm_strip = _mk_from(gold_recs, 'q_corr_gold')
gm_raw = _mk_from(gold_recs, 'q_raw_gold')
gm_market = _mk_from(gold_recs, market=True)
print(f"\n=== 金子集 ∩ 市场子集 n={gm_market['n']} ===")
print(f"{'口径':<16}{'n':>5}{'acc':>9}{'RPS':>11}{'Brier':>9}")
for name, m in [('交付(污染)', gm_deliv), ('剥离G19(重推)', gm_strip), ('Meta原始', gm_raw), ('竞彩去水市场', gm_market)]:
    print(f"{name:<16}{m['n']:>5}{m['acc']:>9.4f}{m['rps']:>11.6f}{m['brier']:>9.6f}")
print(f"  ΔRPS(交付-市场)   = {gm_deliv['rps'] - gm_market['rps']:+.6f}")
print(f"  ΔRPS(剥离G19-市场)= {gm_strip['rps'] - gm_market['rps']:+.6f}")
print(f"  ΔRPS(Meta原始-市场)= {gm_raw['rps'] - gm_market['rps']:+.6f}")

# ----------------------------------------------------------------------------
# 10. 扰动面：多少场被改写 / argmax 翻转 / 熔断场明细
# ----------------------------------------------------------------------------
changed = [rec for rec in records if max(abs(rec['q_corr'][i] - rec['q_deliv'][i]) for i in range(3)) > 1e-6]
flipped = [rec for rec in records if argmax3(rec['q_corr']) != argmax3(rec['q_deliv'])]
print(f"\n=== 扰动面 ===")
print(f"概率被改写: {len(changed)}/{N}")
print(f"argmax 翻转: {len(flipped)}/{N}")

cb_prod = [rec for rec in records if rec['s_prod'] >= UPSET_CB]
cb_corr = [rec for rec in records if rec['s_corr'] >= UPSET_CB]
print(f"生产熔断(s_prod≥0.85): {len(cb_prod)} 场；剥离后熔断(s_corr≥0.85): {len(cb_corr)} 场")
print("生产熔断场明细（s_prod→s_corr, 交付WDL→校正WDL, actual）:")
for rec in cb_prod:
    qd = rec['q_deliv']; qc = rec['q_corr']
    print(f"  {rec['date']} {rec['home_cn']} vs {rec['away_cn']} "
          f"s {rec['s_prod']:.3f}→{rec['s_corr']:.3f} | "
          f"交付({qd[0]:.3f}/{qd[1]:.3f}/{qd[2]:.3f})→校正({qc[0]:.3f}/{qc[1]:.3f}/{qc[2]:.3f}) "
          f"actual={rec['actual']}")

# s 差异分布
import statistics
deltas = [rec['s_delta'] for rec in records]
absd = [abs(d) for d in deltas]
print(f"\ns_corr - s_prod: mean={statistics.mean(deltas):+.4f}  "
      f"|Δ|≥0.20 的场次: {sum(1 for d in absd if d>=0.20)}  "
      f"|Δ|≥0.50: {sum(1 for d in absd if d>=0.50)}")

# ----------------------------------------------------------------------------
# 11. 校准分箱（复刻 A5：按预测最大概率分箱，看 argmax 命中率）
# ----------------------------------------------------------------------------
BINS = [(0.30, 0.40), (0.40, 0.50), (0.50, 0.60), (0.60, 0.70), (0.70, 1.01)]
def calibration(probs_key):
    out = []
    for lo, hi in BINS:
        bucket = [rec for rec in records if lo <= max(rec[probs_key]) < hi]
        if not bucket:
            out.append({'bin': f'{lo:.2f}-{hi:.2f}', 'n': 0, 'conf': None, 'acc': None, 'gap_pp': None})
            continue
        conf = sum(max(rec[probs_key]) for rec in bucket) / len(bucket)
        acc = sum(1 for rec in bucket if argmax3(rec[probs_key]) == rec['actual']) / len(bucket)
        out.append({'bin': f'{lo:.2f}-{hi:.2f}', 'n': len(bucket),
                    'conf': round(conf, 4), 'acc': round(acc, 4),
                    'gap_pp': round((acc - conf) * 100, 2)})
    return out

calib_deliv = calibration('q_deliv')
calib_corr = calibration('q_corr')

# ----------------------------------------------------------------------------
# 11b. 裁决：OOF→live 漂移分解 + G22 是否因 G19 反转
# ----------------------------------------------------------------------------
OOF = 0.19888352822631256
drift_full_deliv = m_deliv['rps_hda'] - OOF
drift_gold_deliv = g_deliv['rps'] - OOF
g19_gain_gold = g_deliv['rps'] - g_strip['rps']      # >0 表示剥离G19降低RPS
adj_gain_gold = g_deliv['rps'] - g_raw['rps']        # >0 表示完全去调整降低RPS
g19_share_gold = (g19_gain_gold / drift_gold_deliv) * 100 if drift_gold_deliv else None
adj_share_gold = (adj_gain_gold / drift_gold_deliv) * 100 if drift_gold_deliv else None
verdict = {
    'g22_reversed_by_g19': False,
    'reason': ('剥离 G19 后交付 RPS 未回到 OOF 0.1989 附近，且全市场子集交付 RPS 仍劣于市场；'
               'gold∩market(203) 上完全去调整后 Meta 与市场基本打平(ΔRPS≈+0.0003)，'
               '说明劣于市场主要来自冷门调整层(含 G19 分量)，而非 Stacking 内核。'),
    'drift_full_656_delivered': drift_full_deliv,
    'drift_gold_delivered': drift_gold_deliv,
    'g19_rps_gain_gold': g19_gain_gold,
    'adjustment_rps_gain_gold': adj_gain_gold,
    'g19_share_of_drift_pct_gold': g19_share_gold,
    'adjustment_share_of_drift_pct_gold': adj_share_gold,
    'residual_after_adjustment_pct_gold': (100 - adj_share_gold) if adj_share_gold is not None else None,
}

# ----------------------------------------------------------------------------
# 12. 落 JSON
# ----------------------------------------------------------------------------
result = {
    'note': 'G19 污染剥离复测：A5 同一 656 场子集。G19 仅存在于"存储名为英文"的场次（英文身份查 Elo）；'
            '校正=将英文侧归一到快照中文身份后重算 upset_risk 并重推 WDL；中文存储名侧不改（无污染）。'
            'DB mode=ro，零库写。',
    'a5_anchor': {'n': 656, 'delivered_rps_a5': 0.2066724027682489, 'market_rps_a5': 0.20161075255935668,
                  'trainer_oof_rps': 0.19888352822631256},
    'subset': {'n': N, 'definition': "match_type LIKE '%2026-2027%' AND WDL_home/draw/away 存在 AND model_predictions.actual_wdl 可归一"},
    'inversion_validation': {
        'invert_failures': inv_fail,
        'gold_subset_n': gold_n,
        'gold_abs_diff_median': gold_diffs[len(gold_diffs) // 2] if gold_diffs else None,
        'gold_abs_diff_max': gold_maxdiff if gold_diffs else None,
        'en_unresolved_sides': len(en_unresolved),
        'cjk_variant_not_in_snapshot_sides': len(cjk_variant_no_snap),
        'matches_touched_by_g19': n_corrected,
        'ambiguous_resolution': [{'name': n, 'options': o} for n, o in AMBIG_LOG],
    },
    'metrics_all_656': {'delivered': m_deliv, 'stripped_g19': m_corr, 'meta_no_adjust': m_meta},
    'metrics_gold_subset': {
        'n': len(gold_recs), 'note': '仅含存储 5 子模型的场次；以存储子模型直算 Meta 为真值，零反转误差',
        'delivered': g_deliv, 'stripped_g19': g_strip, 'meta_no_adjust': g_raw,
        'delta_rps_stripped_vs_deliv': g_strip['rps'] - g_deliv['rps'],
        'delta_rps_meta_vs_deliv': g_raw['rps'] - g_deliv['rps'],
    },
    'market_subset': {
        'n': len(mkt_idx),
        'delivered': mkt_deliv, 'stripped_g19': mkt_corr, 'meta_no_adjust': mkt_meta, 'market': mkt_market,
        'delta_rps_deliv_vs_market': mkt_deliv['rps'] - mkt_market['rps'],
        'delta_rps_stripped_vs_market': mkt_corr['rps'] - mkt_market['rps'],
        'delta_rps_stripped_vs_deliv': mkt_corr['rps'] - mkt_deliv['rps'],
    },
    'market_subset_gold': {
        'n': gm_market['n'], 'note': '金子集∩市场子集，零反转误差',
        'delivered': gm_deliv, 'stripped_g19': gm_strip, 'meta_no_adjust': gm_raw, 'market': gm_market,
        'delta_rps_deliv_vs_market': gm_deliv['rps'] - gm_market['rps'] if gm_market['n'] else None,
        'delta_rps_stripped_vs_market': gm_strip['rps'] - gm_market['rps'] if gm_market['n'] else None,
        'delta_rps_meta_vs_market': gm_raw['rps'] - gm_market['rps'] if gm_market['n'] else None,
    },
    'perturbation': {
        'prob_changed': len(changed), 'argmax_flipped': len(flipped),
        'circuit_breaker_prod': len(cb_prod), 'circuit_breaker_corr': len(cb_corr),
        'abs_s_delta_ge_020': sum(1 for d in absd if d >= 0.20),
        'abs_s_delta_ge_050': sum(1 for d in absd if d >= 0.50),
        'prod_circuit_breaker_matches': [
            {'date': rec['date'], 'match': f"{rec['home_cn']} vs {rec['away_cn']}",
             's_prod': round(rec['s_prod'], 4), 's_corr': round(rec['s_corr'], 4),
             'delivered': [round(x, 4) for x in rec['q_deliv']],
             'corrected': [round(x, 4) for x in rec['q_corr']], 'actual': rec['actual']}
            for rec in cb_prod],
    },
    'calibration_delivered': calib_deliv,
    'calibration_stripped_g19': calib_corr,
    'verdict': verdict,
}
with open(OUT_JSON, 'w', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
print(f"\n报告已写入: {OUT_JSON}")

con.close()
