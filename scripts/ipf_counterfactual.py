# -*- coding: utf-8 -*-
"""
IPF 反证实验 v3 — 病灶3（偏差传导）验证 + TG 市场对照臂
变更单: C-20261021-178 (v1) → C-20261021-182 (v3)
前置: 零前置（纯只读，不碰生产 λ，不改任何代码）

实验设计:
  Δ_model:
    正向 IPF 锁 WDL → grid_fwd; 反向 IPF 锁 HCP draw → grid_rev (用 matches.handicap 正确值)
    Δ_model = |wdl_rev - wdl_fwd| 平均 → 锁 HCP draw 导致 WDL 偏离的幅度

  Δ_market-TG (市场对照臂, 干净):
    从 WDL 隐含概率反推 λ_total
    从 TG 隐含概率 E[TG]=Σ k×P(k) 反推 λ_tg_total
    Δ_market = 逐场平均 |λ_wdl_total - λ_tg_total|

  裁决:
    比值 = Δ_model / (Δ_market × 经验系数)
    < 1.2 → 病灶3 降级（IPF 折中偏离≈市场分歧能解释）
    1.2~2.0 → 病灶3 存疑
    > 2.0 → 病灶3 实锤

参数: ρ=-0.30 (SSOT P-7), λ_prior=3.6 (SSOT L-2)

用法:
  python scripts/ipf_counterfactual.py [--db data/odds.db] [--limit 200]
  或直接 python scripts/ipf_counterfactual.py (硬编码默认值)
"""
from __future__ import annotations
import sys, os, math, sqlite3
import numpy as np

# ============ 参数 ============
DB = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "odds.db")
LIMIT = 200
RHO = -0.30          # SSOT P-7 生产 ρ fallback
LAMBDA_PRIOR = 3.6   # SSOT L-2 NEW_SEASON_FIRST_ROUND_AVG_GOALS

# 可选命令行覆盖
for i, a in enumerate(sys.argv):
    if a == '--db' and i+1 < len(sys.argv): DB = sys.argv[i+1]
    if a == '--limit' and i+1 < len(sys.argv): LIMIT = int(sys.argv[i+1])

# ============ import ============
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
try:
    from t006_score_predictor_v5 import solve_lambda_core
except ImportError:
    print("[WARN] t006_score_predictor_v5 not found, falling back to WDL-only solver")
    def solve_lambda_core(p_home, p_away, total):
        """简化替代: 按隐含强度比例分配 total 为 lh/la。"""
        p_draw = 1.0 - p_home - p_away
        # home_strength = p_home / (p_home + p_away + p_draw*0.5)
        home_strength = p_home / max(p_home + p_away, 1e-6)
        away_strength = p_away / max(p_home + p_away, 1e-6)
        return total * home_strength, total * away_strength


# ============ 工具函数 ============
def _poisson_pmf(lam, k):
    if lam <= 0: return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)

def _dc_tau(h, a, lh, la, rho=RHO):
    if h <= 1 and a <= 1:
        if h == 0 and a == 0: return 1.0 - lh * la * rho
        if h == 0 and a == 1: return 1.0 + lh * rho
        if h == 1 and a == 0: return 1.0 + la * rho
        return 1.0 - rho
    return 1.0

def _build_grid(lh, la, rho=RHO, max_g=7):
    grid = {}
    for h in range(max_g + 1):
        for a in range(max_g + 1):
            p = _poisson_pmf(lh, h) * _poisson_pmf(la, a) * _dc_tau(h, a, lh, la, rho)
            grid[(h, a)] = p
    s = sum(grid.values())
    return {k: v/s for k, v in grid.items()} if s > 0 else grid

def _weighted_sum(grid, pred):
    return sum(v for (h,a), v in grid.items() if pred(h,a))

def _ipf_reweight(grid, w, d, l, iters=30):
    gh = dict(grid)
    for _ in range(iters):
        zh = _weighted_sum(gh, lambda h,a: h>a) + 1e-12
        for ka in gh: gh[ka] *= w/zh if ka[0]>ka[1] else 1.0
        zd = _weighted_sum(gh, lambda h,a: h==a) + 1e-12
        for ka in gh: gh[ka] *= d/zd if ka[0]==ka[1] else 1.0
        za = _weighted_sum(gh, lambda h,a: a>h) + 1e-12
        for ka in gh: gh[ka] *= l/za if ka[1]>ka[0] else 1.0
    s = sum(gh.values())
    return {k:v/s for k,v in gh.items()} if s > 0 else gh

def _ipf_lock_draw(grid, target, hc=0, iters=30):
    gh = dict(grid)
    for _ in range(iters):
        zd = sum(v for (h,a),v in gh.items() if h+hc==a) + 1e-12
        for (h,a) in gh:
            if h+hc==a: gh[(h,a)] *= target/zd
        s = sum(gh.values())
        if s > 0: gh = {k:v/s for k,v in gh.items()}
    return gh

def _odds_to_prob(o1, o2, o3):
    r1, r2, r3 = 1.0/o1, 1.0/o2, 1.0/o3
    s = r1 + r2 + r3
    return r1/s, r2/s, r3/s

def _tg_to_lambda_total(goals_dict):
    keys = ['goals_0','goals_1','goals_2','goals_3','goals_4','goals_5','goals_6','goals_7_plus']
    probs = []
    for i, k in enumerate(keys):
        o = goals_dict.get(k)
        probs.append(1.0/o if o and o != 0 else 0)
    s = sum(probs)
    if s == 0: return None
    probs = [p/s for p in probs]
    return sum(i * p for i, p in enumerate(probs))


def main():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(f"""
        SELECT pr.match_id, pr.actual_score, m.handicap as hc_val,
               MAX(w.win_a) as win_a, MAX(w.draw) as draw, MAX(w.win_b) as win_b,
               MAX(h.hcp_win) as hcp_win, MAX(h.hcp_draw) as hcp_draw, MAX(h.hcp_lose) as hcp_lose,
               MAX(t.goals_0) as g0, MAX(t.goals_1) as g1, MAX(t.goals_2) as g2,
               MAX(t.goals_3) as g3, MAX(t.goals_4) as g4, MAX(t.goals_5) as g5,
               MAX(t.goals_6) as g6, MAX(t.goals_7_plus) as g7p
        FROM post_match_review pr
        JOIN matches m ON pr.match_id = m.match_id
        JOIN wdl_history w ON pr.match_id = w.match_id
        LEFT JOIN handicap_history h ON pr.match_id = h.match_id
        LEFT JOIN total_goals_history t ON pr.match_id = t.match_id
        WHERE pr.actual_score IS NOT NULL
        GROUP BY pr.match_id, pr.actual_score, m.handicap
        ORDER BY pr.match_id DESC
        LIMIT {LIMIT}
    """).fetchall()

    results = []
    for r in rows:
        try:
            ph, pd_, pa = _odds_to_prob(float(r['win_a']), float(r['draw']), float(r['win_b']))
            lh, la = solve_lambda_core(ph, pa, LAMBDA_PRIOR)
            grid_raw = _build_grid(lh, la)

            grid_fwd = _ipf_reweight(grid_raw, ph, pd_, pa)
            wdl_fwd = (_weighted_sum(grid_fwd, lambda h,a: h>a),
                       _weighted_sum(grid_fwd, lambda h,a: h==a),
                       _weighted_sum(grid_fwd, lambda h,a: a>h))

            hc_val = r['hc_val'] if r['hc_val'] is not None else 0
            hcp_draw_target = 0.25
            if r['hcp_win'] and r['hcp_draw'] and r['hcp_lose']:
                _, hcp_draw_target, _ = _odds_to_prob(float(r['hcp_win']), float(r['hcp_draw']), float(r['hcp_lose']))

            grid_rev = _ipf_lock_draw(grid_raw, hcp_draw_target, hc_val)
            wdl_rev = (_weighted_sum(grid_rev, lambda h,a: h>a),
                       _weighted_sum(grid_rev, lambda h,a: h==a),
                       _weighted_sum(grid_rev, lambda h,a: a>h))

            wdl_delta_pp = (abs(wdl_fwd[0]-wdl_rev[0]) + abs(wdl_fwd[1]-wdl_rev[1]) + abs(wdl_fwd[2]-wdl_rev[2])) / 3 * 100

            lambda_tg = None
            if all([r['g0'], r['g1'], r['g2'], r['g3'], r['g4'], r['g5'], r['g6'], r['g7p']]):
                lambda_tg = _tg_to_lambda_total({
                    'goals_0': float(r['g0']), 'goals_1': float(r['g1']), 'goals_2': float(r['g2']),
                    'goals_3': float(r['g3']), 'goals_4': float(r['g4']), 'goals_5': float(r['g5']),
                    'goals_6': float(r['g6']), 'goals_7_plus': float(r['g7p'])
                })

            results.append({
                'match_id': r['match_id'], 'hc_val': hc_val,
                'lambda_wdl_total': lh + la, 'lambda_tg_total': lambda_tg,
                'wdl_delta_pp': wdl_delta_pp,
            })
        except Exception as e:
            continue

    conn.close()
    n = len(results)
    if n == 0:
        print("[WARN] 无可评估比赛")
        return

    wdl_deltas = [r['wdl_delta_pp'] for r in results]
    print("=" * 60, flush=True)
    print(f"IPF 反证 v3 — 病灶3 + TG 市场对照", flush=True)
    print(f"样本数: {n}, ρ={RHO}, λ_prior={LAMBDA_PRIOR}", flush=True)
    print("=" * 60, flush=True)

    print(f"\nΔ_model: mean={np.mean(wdl_deltas):.2f}pp, median={np.median(wdl_deltas):.2f}pp", flush=True)

    tg_results = [r for r in results if r['lambda_tg_total'] is not None]
    if tg_results:
        per_match = np.mean([abs(r['lambda_wdl_total'] - r['lambda_tg_total']) for r in tg_results])
        print(f"\nΔ_market-TG (n={len(tg_results)}): 逐场平均 |Δλ|={per_match:.3f}", flush=True)

        implied_pp = per_match * 15.0
        ratio = np.mean(wdl_deltas) / implied_pp if implied_pp > 0 else float('inf')
        print(f"\n综合裁决: Δ_model={np.mean(wdl_deltas):.2f}pp vs Δ_market×15≈{implied_pp:.1f}pp, 比值={ratio:.2f}", flush=True)
        if ratio < 1.2:
            print(f"✅ 病灶3 降级: IPF 折中的偏离≈市场跨任务分歧能解释", flush=True)
        elif ratio < 2.0:
            print(f"⚠ 病灶3 存疑: 比值在灰色区", flush=True)
        else:
            print(f"❌ 病灶3 实锤", flush=True)

        print(f"\n样例 5 场:", flush=True)
        for r in results[:5]:
            extra = f" TG-λ={r['lambda_tg_total']:.2f}" if r['lambda_tg_total'] else ""
            print(f"  {r['match_id'][:30]} hc={r['hc_val']} Δ={r['wdl_delta_pp']:.1f}pp WDL-λ={r['lambda_wdl_total']:.2f}{extra}", flush=True)


if __name__ == '__main__':
    main()
