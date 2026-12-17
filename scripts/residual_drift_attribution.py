# -*- coding: utf-8 -*-
"""
残余漂移归因（只读，冻结期合规）
================================
背景：C-20261215-006 记录「OOF 0.1989 → 线上交付 0.2067，漂移 +0.0078」；
C-20261215-007 剥离 G19 后仍余 ~60% 未解释。本脚本量化残余漂移的真实来源。

结论要点（详见 JSON / change_log C-20261215-008）：
  1) 基线口径修正：`rps_oof_full=0.19888` 是 LR-meta **样本内自评**（clf 用全量 y_all 拟合）；
     真·折外为 `rps_oof_holdout=0.20238`，训练运行实测 val_rps 0.2036–0.2045。
     → C-006 的 +0.0078「漂移」约 0.0035 是样本内乐观假象，非真实退化。
  2) 模型版本期：样本横跨 2026-08-16~12-14，active 子模型为 2026-10-07 重训版；
     旧模型期(<10-07)交付 RPS 明显更差 → 部分是「旧模型」而非当前模型的问题。
  3) LR-meta 过拟合：干净新模型子集(317)上，固定权重 Stacking RPS 0.1985 显著优于 LR-meta 0.2041。
  4) 对市场：新模型∩市场(203) 上固定权重≈LR-meta≈市场（几乎打平）；交付值落后 +0.0035 = 冷门调整层(G23)。
合规：DB mode=ro；零代码/零配置/零库写。
"""
import sqlite3, os, json, math

ROOT = r"f:\zuqiu\五大联赛专属模型\五大联赛专属模型"
DB = os.path.join(ROOT, "data", "odds.db")
META_PATH = os.path.join(ROOT, "assets", "stacking_meta_learner.json")
OUT = os.path.join(ROOT, "reports", "residual_drift_attribution_20261215.json")
RETRAIN_DATE = "2026-10-07"  # active 子模型 (model_versions id 6-9) 上线日

con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
con.row_factory = sqlite3.Row
cur = con.cursor(); q = con.cursor()

# ---- 工具 ----
def norm(w):
    return {'胜':'home','主胜':'home','主':'home','平':'draw','平局':'draw',
            '负':'away','客胜':'away','客':'away'}.get(w)
def _n3(p):
    t = sum(p); return (p[0]/t, p[1]/t, p[2]/t) if t > 0 else p
def rps3(p, y):
    yh = 1.0 if y=='home' else 0.0; yd = 1.0 if y=='draw' else 0.0
    return 0.5*((p[0]-yh)**2 + ((p[0]+p[1])-(yh+yd))**2)
def acc3(p, y):
    return ['home','draw','away'][p.index(max(p))] == y
def ev(pairs):
    n = len(pairs)
    if n == 0: return {'n':0}
    return {'n':n,
            'rps': sum(rps3(p,y) for p,y in pairs)/n,
            'acc': sum(1 for p,y in pairs if acc3(p,y))/n}

# ---- 5 子模型 / 固定权重 / LR-meta ----
W = {'dixonColes':0.30,'xgboost':0.30,'lightgbm':0.25,'elo':0.15,'bayesian':0.20}
TW = sum(W.values())
META = json.load(open(META_PATH, encoding='utf-8'))
FEAT, COEF, INT = META['feature_names'], META['coef_'], META['intercept_']
CMAP = {'win':'home','draw':'draw','lose':'away'}

def load_sub(mid):
    tagmap = {'XGB':'xgboost','LGB':'lightgbm','Elo':'elo','DC':'dixonColes','Bayes':'bayesian'}
    out = {}
    for tag, name in tagmap.items():
        v = {}
        ok = True
        for side in ('home','draw','away'):
            r = q.execute("SELECT probability FROM model_predictions WHERE match_id=? AND prediction_type=?",
                          (mid, f"Submodel_{tag}_{side}")).fetchone()
            if not r or r[0] is None: ok = False; break
            v[side] = float(r[0])
        if ok: out[name] = v
    return out if len(out) == 5 else None

def fixed_p(s):
    return _n3(tuple(sum(W[m]*s[m][k] for m in W)/TW for k in ('home','draw','away')))
def meta_p(s):
    x = []
    for name in FEAT:
        if '__' in name:
            mm, cl = name.rsplit('__',1); x.append(s[mm][CMAP[cl]])
        else: x.append(0.0)
    lg = [INT[k] + sum(COEF[k][j]*x[j] for j in range(len(x))) for k in range(3)]
    mx = max(lg); z = [math.exp(t-mx) for t in lg]; t = sum(z); pr = [v/t for v in z]
    return (pr[2], pr[1], pr[0])  # win,draw,lose -> home,draw,away

def mkt(mid):
    r = q.execute("SELECT win_a,draw,win_b,timestamp FROM wdl_history WHERE match_id=? AND win_a>0 AND draw>0 AND win_b>0 ORDER BY timestamp DESC LIMIT 1",(mid,)).fetchone()
    if not r: return None, None
    ih,idd,ia = 1/r[0],1/r[1],1/r[2]; s = ih+idd+ia
    return (ih/s, idd/s, ia/s), r[3][:10]

# ---- 656 子集 ----
rows = cur.execute("""
SELECT m.match_id, m.match_date, a.prediction actual,
       ph.probability hp, pd.probability dp, pa.probability ap
FROM matches m
JOIN model_predictions ph ON ph.match_id=m.match_id AND ph.prediction_type='WDL_home'
JOIN model_predictions pd ON pd.match_id=m.match_id AND pd.prediction_type='WDL_draw'
JOIN model_predictions pa ON pa.match_id=m.match_id AND pa.prediction_type='WDL_away'
LEFT JOIN model_predictions a ON a.match_id=m.match_id AND a.prediction_type='actual_wdl'
WHERE m.match_type LIKE '%2026-2027%'
""").fetchall()
sub = [r for r in rows if norm(r['actual']) and r['hp'] is not None and r['dp'] is not None and r['ap'] is not None]

# 金子集（存全 5 子模型，= 新模型期/完整链路）
gold = []
for r in sub:
    s = load_sub(r['match_id'])
    if s: gold.append((r, norm(r['actual']), s))

# ---- 指标 ----
per_model = {m: ev([(_n3(tuple(s[m][k] for k in ('home','draw','away'))), y) for r,y,s in gold])
             for m in ['dixonColes','elo','xgboost','lightgbm','bayesian']}
stack_live = {
    'fixed': ev([(fixed_p(s), y) for r,y,s in gold]),
    'lr_meta': ev([(meta_p(s), y) for r,y,s in gold]),
    'delivered': ev([(_n3((r['hp'],r['dp'],r['ap'])), y) for r,y,s in gold]),
}

# 金子集∩市场
g_mkt = [(r,y,s) for r,y,s in gold if mkt(r['match_id'])[0] is not None]
mkt_cmp = {
    'n': len(g_mkt),
    'fixed': ev([(fixed_p(s), y) for r,y,s in g_mkt]),
    'lr_meta': ev([(meta_p(s), y) for r,y,s in g_mkt]),
    'delivered': ev([(_n3((r['hp'],r['dp'],r['ap'])), y) for r,y,s in g_mkt]),
    'market': ev([(mkt(r['match_id'])[0], y) for r,y,s in g_mkt]),
}

# 全 656 市场（最新任意 / 严格赛前 ts<date）
def market_full(mode):
    pairs = []
    for r in sub:
        p, d = mkt(r['match_id'])
        if p is None: continue
        if mode == 'pre' and not (d < r['match_date']):
            # 回退为严格赛前查询
            rr = q.execute("SELECT win_a,draw,win_b FROM wdl_history WHERE match_id=? AND win_a>0 AND draw>0 AND win_b>0 AND substr(timestamp,1,10)<? ORDER BY timestamp DESC LIMIT 1",
                           (r['match_id'], r['match_date'])).fetchone()
            if not rr: continue
            ih,idd,ia = 1/rr[0],1/rr[1],1/rr[2]; ss = ih+idd+ia; p = (ih/ss, idd/ss, ia/ss)
        pairs.append((p, norm(r['actual'])))
    return ev(pairs)

full_mkt = {
    'any': market_full('any'),
    'pre': market_full('pre'),
    'delivered_same_as_any': ev([(_n3((r['hp'],r['dp'],r['ap'])), norm(r['actual']))
                                 for r in sub if mkt(r['match_id'])[0] is not None]),
}

# 模型版本期切分
win_split = {}
for tag, cond in [('pre_retrain', lambda d: d < RETRAIN_DATE), ('post_retrain', lambda d: d >= RETRAIN_DATE)]:
    ss = [r for r in sub if cond(r['match_date'])]
    win_split[tag] = {
        'n': len(ss),
        'delivered': ev([(_n3((r['hp'],r['dp'],r['ap'])), norm(r['actual'])) for r in ss]),
        'market': ev([(mkt(r['match_id'])[0], norm(r['actual'])) for r in ss if mkt(r['match_id'])[0] is not None]),
    }

# ---- 基线 & 漂移分解 ----
baselines = {
    'rps_oof_full_IN_SAMPLE': META['rps_oof_full'],       # 样本内，clf 用全量拟合自评
    'rps_oof_holdout': META['rps_oof_holdout'],           # 真·折外
    'acc_oof_holdout': META['acc_oof_holdout'],
    'rps_fixed_full_IN_SAMPLE': META['rps_fixed_full'],
    'training_runs_val_rps': [0.2036, 0.2041, 0.2045],    # 三次成功全量训练验证 RPS
}
drift = {
    'note': 'C-006 报 +0.0078 漂移 = 交付(0.2071) − rps_oof_full(0.1989)；但因 rps_oof_full 为样本内，应改用 holdout/val 为基线',
    'apparent_drift_vs_in_sample_full': 0.20708 - META['rps_oof_full'],
    'true_drift_vs_holdout': 0.20708 - META['rps_oof_holdout'],
    'in_sample_optimism_artifact': META['rps_oof_holdout'] - META['rps_oof_full'],
    'live_lr_meta_vs_holdout': stack_live['lr_meta']['rps'] - META['rps_oof_holdout'],
    'live_fixed_vs_holdout': stack_live['fixed']['rps'] - META['rps_oof_holdout'],
}

result = {
    'note': '残余漂移归因（只读）。656 场 / 金子集 317（新模型期，存全 5 子模型）/ 金子集∩市场 203。DB mode=ro。',
    'subset': {'n_656': len(sub), 'n_gold_317': len(gold), 'n_gold_market_203': len(g_mkt),
               'retrain_date': RETRAIN_DATE},
    'baselines': baselines,
    'drift_decomposition': drift,
    'per_submodel_live_gold': per_model,
    'stacking_live_gold': stack_live,
    'market_compare_gold': mkt_cmp,
    'market_full_656': full_mkt,
    'window_split_by_model_version': win_split,
}
with open(OUT, 'w', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)

# ---- 控制台摘要 ----
def line(lab, m): print(f"  {lab:<20} n={m.get('n',0):<4} RPS={m.get('rps',0):.6f} acc={m.get('acc',0):.4f}")
print("== 6 子模型/集成 live（金子集） ==")
for m,mm in per_model.items(): line(m, mm)
line('固定权重Stacking', stack_live['fixed']); line('LR-meta', stack_live['lr_meta']); line('交付(含调整)', stack_live['delivered'])
print("\n== 金子集∩市场 203 ==")
for k in ['fixed','lr_meta','delivered','market']: line(k, mkt_cmp[k])
print("\n== 全 656 市场 ==")
print('  any:', full_mkt['any'], '\n  pre:', full_mkt['pre'])
print("\n== 模型版本期 交付 ==")
for k,v in win_split.items(): print(f"  {k} n={v['n']} delivered={v['delivered']['rps']:.6f} market={v['market'].get('rps')}")
print("\n== 漂移分解 ==")
for k,v in drift.items(): print(f"  {k}: {v}")
print(f"\n报告: {OUT}")
con.close()
