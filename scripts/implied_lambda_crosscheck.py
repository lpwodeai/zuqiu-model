# -*- coding: utf-8 -*-
"""
隐含概率对拍脚本 — 四任务误差共线性量化（C-182 修订版）
变更单: C-20261021-182（修订 C-20261021-178）
前置: 零前置（纯只读，不写任何生产表）
冻结期纪律: 本脚本只在 fresh 池 n≥200 后实跑，当前仅做设计+可执行代码留存

SSOT 交叉引用（runtime_state_SSOT.md）:
  L-2/L-3  生产 λ = 3.6×hp（NEW_SEASON_FIRST_ROUND_AVG_GOALS），不是 2.6
  P-1/P-2  生产比分走 v4 ScorePredictor + unified_engine（无 IPF）
  L-6      DB t006 shadow λ 落库止于 2026-10-06，但 shadow 双算仍每场执行

核心修正（C-182）: 四通道拆为两组
  独立信息组（裁决只看这组）:
    Ch1 Stacking WDL 反推 λ  vs  生产 λ 链
      → WDL 从 Stacking 融合输出（5 子模型加权），λ 链从赔率 calc_lambda_from_odds
        两者信息源不同 → Δλ ≠ 0 是真实误差
    Ch2 让球反推 λ  vs  生产 λ 链
      → 让球隐含强度差（h+line > a）与 λ 链 WDL 隐含强度差方向可能不同
        → Δλ ≠ 0 是真实独立误差

  恒等 tripwire 组（只做一致性告警，不做互证）:
    Ch3 TG 反推 λ
      → TG 分布 = Σ P(h=a) for h+a=tg，独立泊松下 E[TG]=λh+λa
        反推 λ_total 必然 ≈ λh+λa → Δλ ≈ 0 是恒等式，不是互证
        只作为一致性告警：如果 Δλ 显著非零 → TG 市场隐含与模型 λ 总量不一致
    Ch4 比分 Top5 反推 λ
      → Top5 比分从 λ 网格派生 → 用同一 λ 反推必然 ≈ 原 λ
        Δλ ≈ 0 是恒等式，不是互证
        只作为一致性告警：如果 Δλ 显著非零 → 比分网格 ρ 参数可能漂移

物理意义:
  独立组 Ch1/Ch2 的 Δλ 如果高度共线（PC1 ≥ 0.7）→ 病灶2 实锤（四任务误差同根）
  恒等组 Ch3/Ch4 的 Δλ 应该 ≈ 0；如果偏离 → 一致性告警触发

用法（冻结期后实跑）:
  python scripts/implied_lambda_crosscheck.py --db path/to/odds.db --shadow-dir path/to/shadows/
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np


# ==================== 生产同源函数（从生产脚本 import 失败则用 fallback） ====================

def _poisson_pmf(lam: float, k: int) -> float:
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def _build_grid(lh: float, la: float, rho: float = -0.30, max_g: int = 7) -> Dict[Tuple[int, int], float]:
    """比分网格（默认 ρ=-0.30，对齐 SSOT §三 P-7 生产比分 ρ）。"""
    def _dc_tau(h: int, a: int) -> float:
        if h <= 1 and a <= 1:
            if h == 0 and a == 0: return 1.0 - lh * la * rho
            if h == 0 and a == 1: return 1.0 + lh * rho
            if h == 1 and a == 0: return 1.0 + la * rho
            return 1.0 - rho
        return 1.0
    grid = {}
    for h in range(max_g + 1):
        for a in range(max_g + 1):
            grid[(h, a)] = _poisson_pmf(lh, h) * _poisson_pmf(la, a) * _dc_tau(h, a)
    s = sum(grid.values())
    return {k: v / s for k, v in grid.items()} if s > 0 else grid


# ==================== 独立信息组（裁决依据） ====================

def implied_lambda_from_stack_wdl(p_win: float, p_draw: float, p_lose: float,
                                  total_guess: float = 3.6,
                                  max_iter: int = 50) -> Tuple[float, float]:
    """独立组 Ch1: 从 Stacking WDL 隐含概率二分法反推 (λh, λa)。

    注意 total_guess 默认 3.6（对齐 SSOT L-2 生产 NEW_SEASON_FIRST_ROUND_AVG_GOALS）。
    λ 链从赔率 calc_lambda_from_odds 来（同样用 3.6×hp），Stacking WDL 是 5 子模型融合输出——
    两者信息源不同，Δλ 非零 = 真实误差。
    """
    target = max(-0.999, min(0.999, (p_win - p_lose)))
    lo, hi = -2.0, 2.0

    def win_diff(d: float) -> float:
        lh = max(0.15, (total_guess + d) / 2.0)
        la = max(0.15, (total_guess - d) / 2.0)
        ph = 0.0
        for h in range(8):
            for a in range(8):
                ph += (h > a) * _poisson_pmf(lh, h) * _poisson_pmf(la, a)
        return ph - (1 - ph)

    for _ in range(max_iter):
        mid = (lo + hi) / 2.0
        if win_diff(mid) > target: hi = mid
        else: lo = mid
    d = (lo + hi) / 2.0
    lh = max(0.15, min(6.0, (total_guess + d) / 2.0))
    la = max(0.15, min(6.0, (total_guess - d) / 2.0))
    return lh, la


def implied_lambda_from_handicap(p_hwin: float, p_hlose: float, handicap_line: int,
                                 total_guess: float = 3.6) -> Tuple[float, float]:
    """独立组 Ch2: 从让球隐含概率反推 λ。

    让球 h+line > a 的胜负差 = P(h > a-line) - P(h < a-line)。
    信息源：让球盘口隐含强度差 vs λ 链 WDL 隐含强度差——独立信息。
    """
    target = max(-0.999, min(0.999, (p_hwin - p_hlose)))
    lo, hi = -2.0, 2.0

    def handicap_diff(d: float) -> float:
        lh = max(0.15, (total_guess + d) / 2.0)
        la = max(0.15, (total_guess - d) / 2.0)
        phwin = 0.0
        for h in range(8):
            for a in range(8):
                if h + handicap_line > a:
                    phwin += _poisson_pmf(lh, h) * _poisson_pmf(la, a)
        return phwin - (1 - phwin)

    for _ in range(50):
        mid = (lo + hi) / 2.0
        if handicap_diff(mid) > target: hi = mid
        else: lo = mid
    d = (lo + hi) / 2.0
    lh = max(0.15, min(6.0, (total_guess + d) / 2.0))
    la = max(0.15, min(6.0, (total_guess - d) / 2.0))
    return lh, la


# ==================== 恒等 tripwire 组（只做一致性告警） ====================

def implied_lambda_from_tg(tg_dist: Dict[int, float]) -> Tuple[float, float]:
    """恒等组 Ch3: 从 TG 分布反推 λh+λa 的对称估计。

    物理洞察: 独立泊松下 E[TG] = λh + λa。
    反推 λ_total = Σ tg × P(tg)，然后对称拆分 (total/2, total/2)。

    恒等性: 如果 TG 分布来自以同一 λh, λa 构建的泊松卷积，
    则 E[TG] 必然 = λh+λa → 反推必然等于原 λ_total。
    Δλ ≈ 0 是恒等式，不是互证。

    tripwire 用法: 如果 Δλ_total 显著非零（|Δ| > 0.3）→
    市场 TG 隐含的总量 λ 与模型 λ 总量不一致 → 一致性告警触发。
    """
    e_tg = sum(tg * p for tg, p in tg_dist.items())
    half = max(0.15, e_tg / 2.0)
    return half, half


def implied_lambda_from_top_scores(top_scores: List[Tuple[str, float]],
                                   rho: float = -0.30) -> Tuple[float, float]:
    """恒等组 Ch4: 从 Top5 比分反推 λ（最大似然法）。

    物理洞察: Top5 比分网格由 λh, λa, ρ 构建（IPF 锁 WDL 不锁网格排序）。
    如果 Top5 来自同一 λ 构建的网格，用该 λ 反推必然 ≈ 原 λ。

    恒等性: 给定 λ, ρ → grid → Top5（从 grid 取概率最大的 5 个比分）
    再用 Top5 + ρ 反推 λ → 必然 ≈ 原 λ（因为 Top5 就是原 λ 网格里概率最大的）。
    Δλ ≈ 0 是恒等式，不是互证。

    tripwire 用法: 如果 Δλ 显著非零（|Δ| > 0.5）→
    Top5 里隐含的 ρ 参数或 λ 与模型不一致 → 一致性告警触发（ρ 漂移？）。
    """
    candidates = [(lh, la) for lh in np.arange(0.3, 4.0, 0.1)
                  for la in np.arange(0.3, 4.0, 0.1)]
    best_ll = -float('inf')
    best = (2.0, 1.5)

    scores = []
    for sc_str, _ in top_scores:
        h, a = map(int, sc_str.split(':'))
        scores.append((h, a))

    for lh, la in candidates:
        grid = _build_grid(lh, la, rho=rho)
        ll = 0.0
        for (h, a) in scores:
            p = grid.get((h, a), 1e-10)
            ll += math.log(p)
        if ll > best_ll:
            best_ll = ll
            best = (lh, la)
    return best


# ==================== 对拍引擎 ====================

def crosscheck_single_match(
    match_id: str,
    model_lambdas: Tuple[float, float],
    wdl_probs: Dict[str, float],
    handicap_probs: Dict[int, Dict[str, float]],
    top_scores: List[Tuple[str, float]],
    tg_dist: Dict[int, float],
    rho: float = -0.30,
) -> Dict:
    """对拍单场比赛四任务的隐含 λ。

    输出按独立组 vs 恒等组分组，裁决只看 independent 组的 Δλ 共线性。
    """
    lh_model, la_model = model_lambdas
    model_total = lh_model + la_model

    # ===== 独立信息组（裁决依据）=====
    lh_wdl, la_wdl = implied_lambda_from_stack_wdl(
        wdl_probs.get('win', 0.4), wdl_probs.get('lose', 0.3))
    hcp0 = handicap_probs.get(0, {'win': 0.4, 'lose': 0.3})
    lh_hcp, la_hcp = implied_lambda_from_handicap(
        hcp0.get('win', 0.4), hcp0.get('lose', 0.3), handicap_line=0)

    # ===== 恒等 tripwire 组（只做一致性告警）=====
    lh_score, la_score = implied_lambda_from_top_scores(top_scores, rho=rho)
    lh_tg, la_tg = implied_lambda_from_tg(tg_dist)

    def d(implied, model): return implied - model

    return {
        'match_id': match_id,
        'model_lambda': {'home': lh_model, 'away': la_model, 'total': model_total},
        'independent_group': {
            # Ch1: Stacking WDL 反推 vs λ链
            'wdl_vs_lambda_chain': {
                'implied': {'home': lh_wdl, 'away': la_wdl},
                'delta': {'home': d(lh_wdl, lh_model), 'away': d(la_wdl, la_model)},
                'note': '独立信息：Stacking 5子模型融合 vs λ链 calc_lambda_from_odds',
            },
            # Ch2: 让球反推 vs λ链
            'handicap_vs_lambda_chain': {
                'implied': {'home': lh_hcp, 'away': la_hcp},
                'delta': {'home': d(lh_hcp, lh_model), 'away': d(la_hcp, la_model)},
                'note': '独立信息：让球盘口隐含 vs λ链 WDL隐含',
            },
        },
        'identity_tripwire_group': {
            # Ch3: TG 总量反推（恒等）
            'tg_total_identity': {
                'implied_total': lh_tg + la_tg,
                'model_total': model_total,
                'delta_total': (lh_tg + la_tg) - model_total,
                'is_identity': True,
                'tripwire_triggered': abs((lh_tg + la_tg) - model_total) > 0.3,
                'note': '恒等式：独立泊松 E[TG]=λh+λa → 反推必然≈总量。非零=一致性告警',
            },
            # Ch4: Top5 比分反推（恒等）
            'top5_identity': {
                'implied': {'home': lh_score, 'away': la_score},
                'delta': {'home': d(lh_score, lh_model), 'away': d(la_score, la_model)},
                'is_identity': True,
                'tripwire_triggered': max(abs(d(lh_score, lh_model)), abs(d(la_score, la_model))) > 0.5,
                'note': '恒等式：Top5 从λ网格派生 → 反推必然≈原λ。非零=ρ参数漂移',
            },
        },
    }


# ==================== 共线性量化（只看独立组） ====================

def compute_collinearity(crosschecks: List[Dict]) -> Dict:
    """对 N 场的独立组 Δλ 做 PCA，量化误差共线性强度。

    只看 independent_group（Ch1 + Ch2），恒等组的 Δλ 不进 PCA。
    """
    n = len(crosschecks)
    if n < 20:
        return {'error': f'n={n} 太少，需要 ≥20 场才能做 PCA'}

    # 只取独立组 Δλ：(n, 4) — [Ch1 home, Ch1 away, Ch2 home, Ch2 away]
    E = np.zeros((n, 4))
    for i, cc in enumerate(crosschecks):
        E[i, 0] = cc['independent_group']['wdl_vs_lambda_chain']['delta']['home']
        E[i, 1] = cc['independent_group']['wdl_vs_lambda_chain']['delta']['away']
        E[i, 2] = cc['independent_group']['handicap_vs_lambda_chain']['delta']['home']
        E[i, 3] = cc['independent_group']['handicap_vs_lambda_chain']['delta']['away']

    E_centered = E - E.mean(axis=0, keepdims=True)
    U, S, Vt = np.linalg.svd(E_centered, full_matrices=False)
    explained = (S ** 2) / (S ** 2).sum()
    pc1_var_ratio = float(explained[0])
    pc1_loadings = Vt[0]

    # 独立组两任务的两两相关
    wdl_home = np.array([cc['independent_group']['wdl_vs_lambda_chain']['delta']['home'] for cc in crosschecks])
    wdl_away = np.array([cc['independent_group']['wdl_vs_lambda_chain']['delta']['away'] for cc in crosschecks])
    hcp_home = np.array([cc['independent_group']['handicap_vs_lambda_chain']['delta']['home'] for cc in crosschecks])
    hcp_away = np.array([cc['independent_group']['handicap_vs_lambda_chain']['delta']['away'] for cc in crosschecks])
    corr_wh = float(np.corrcoef(wdl_home, hcp_home)[0, 1]) if np.std(wdl_home) > 0 and np.std(hcp_home) > 0 else 0.0
    corr_wa = float(np.corrcoef(wdl_away, hcp_away)[0, 1]) if np.std(wdl_away) > 0 and np.std(hcp_away) > 0 else 0.0

    # 恒等 tripwire 统计
    tg_triggered = sum(1 for cc in crosschecks
                       if cc['identity_tripwire_group']['tg_total_identity']['tripwire_triggered'])
    top5_triggered = sum(1 for cc in crosschecks
                         if cc['identity_tripwire_group']['top5_identity']['tripwire_triggered'])

    return {
        'n_matches': n,
        'only_independent_group': True,
        'pc1_variance_ratio': pc1_var_ratio,
        'pc1_interpretation': {
            'pc1 ≥ 0.7': '独立组两任务误差高度共线 → 病灶2实锤',
            '0.5 ≤ pc1 < 0.7': '中等共线',
            'pc1 < 0.5': '低共线（好信号，病灶2不显著）',
        },
        'task_corr_independent': {
            'wdl_hcp_home_delta': corr_wh,
            'wdl_hcp_away_delta': corr_wa,
        },
        'independent_delta_summary': {
            'ch1_wdl_vs_lambda': {
                'mean_home': float(np.mean(wdl_home)), 'std_home': float(np.std(wdl_home)),
                'mean_away': float(np.mean(wdl_away)), 'std_away': float(np.std(wdl_away)),
            },
            'ch2_hcp_vs_lambda': {
                'mean_home': float(np.mean(hcp_home)), 'std_home': float(np.std(hcp_home)),
                'mean_away': float(np.mean(hcp_away)), 'std_away': float(np.std(hcp_away)),
            },
        },
        'identity_tripwire_summary': {
            'tg_triggered_count': tg_triggered,
            'tg_triggered_rate': tg_triggered / n if n > 0 else 0,
            'top5_triggered_count': top5_triggered,
            'top5_triggered_rate': top5_triggered / n if n > 0 else 0,
            'note': '恒等组 Δλ≈0 是数学必然；triggered>10% 则一致性告警（ρ漂移或市场隐含偏离）',
        },
    }


# ==================== 数据源 ====================

def load_from_db(db_path: str, cutoff: Optional[str] = None) -> List[Dict]:
    """从 odds.db 加载历史预测（冻结期后实跑时启用）。

    SSOT L-5/L-6: 生产 λ 来自 generate_unified_report_v2.0，
                  shadow v5 λ 来自 t006_score_predictor_v5（止于 2026-10-06）。
    本脚本优先取生产 λ（model_name='generate_unified_report_v2.0', is_replay=0）。
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # 生产 λ
    ts_filter = f"AND timestamp >= '{cutoff}'" if cutoff else ""
    lam_rows = conn.execute(f"""
        SELECT match_id, prediction_type, probability
        FROM model_predictions
        WHERE model_name='generate_unified_report_v2.0' AND is_replay=0
          AND prediction_type IN ('Lambda_home','Lambda_away')
          {ts_filter}
    """).fetchall()
    lambdas = defaultdict(dict)
    for r in lam_rows:
        try: lambdas[r['match_id']][r['prediction_type']] = float(r['probability'])
        except: pass

    # Stacking WDL
    wdl_rows = conn.execute(f"""
        SELECT match_id, prediction_type, prediction_json
        FROM model_predictions
        WHERE model_name='generate_unified_report_v2.0' AND is_replay=0
          AND prediction_type='WDL_probs' {ts_filter}
    """).fetchall()
    wdls = {}
    for r in wdl_rows:
        try: wdls[r['match_id']] = json.loads(r['prediction_json'])
        except: pass

    conn.close()

    merged = []
    for mid, lam in lambdas.items():
        if len(lam) != 2 or mid not in wdls: continue
        w = wdls[mid]
        merged.append({
            'match_id': mid,
            'model_lambdas': (lam['Lambda_home'], lam['Lambda_away']),
            'wdl_probs': {'win': float(w.get('home', 0.4)), 'draw': float(w.get('draw', 0.3)), 'lose': float(w.get('away', 0.3))},
            'handicap_probs': {},   # 实跑时从 handicap_history 加载
            'top_scores': [],       # 实跑时从 DB Score_top1/top5 加载
            'tg_dist': {},          # 实跑时从 tg_odds 加载
        })
    return merged


# ==================== 主入口 ====================

def main():
    parser = argparse.ArgumentParser(description='隐含概率对拍 v2（独立组/恒等组分离，C-182 修订）')
    parser.add_argument('--db', type=str, help='odds.db 路径')
    parser.add_argument('--shadow-dir', type=str, help='shadow jsonl 目录')
    parser.add_argument('--cutoff', type=str, default=None)
    parser.add_argument('--output', type=str, default=None)
    args = parser.parse_args()

    if not args.db:
        print("[FROZEN] 冻结期：本脚本仅留存代码，实跑需等 fresh 池 n≥200。")
        print("        C-182 修订：独立组（Stacking WDL + 让球 vs λ链）裁决依据；")
        print("                  恒等组（TG + Top5）一致性告警。")
        print("        交叉 SSOT: L-2/L-3 生产λ=3.6×hp，L-6 v5 shadow λ 10-06 停产。")
        return

    matches = load_from_db(args.db, args.cutoff)
    print(f"[LOAD] 生产λ + WDL 完整: {len(matches)} 场（恒等组需补充让球/比分/TG数据）")

    if len(matches) < 20:
        print(f"[WARN] n={len(matches)} < 20，PCA 不可靠")
        return

    crosschecks = []
    for m in matches:
        try:
            cc = crosscheck_single_match(
                match_id=m['match_id'],
                model_lambdas=m['model_lambdas'],
                wdl_probs=m['wdl_probs'],
                handicap_probs=m['handicap_probs'],
                top_scores=m['top_scores'],
                tg_dist=m['tg_dist'],
                rho=-0.30,  # SSOT P-7 生产比分 ρ
            )
            crosschecks.append(cc)
        except Exception as e:
            print(f"[SKIP] {m['match_id']}: {e}")

    print(f"[CROSSCHECK] 对拍完成: {len(crosschecks)} 场")

    # 共线性（只看独立组）
    coll = compute_collinearity(crosschecks)

    # 输出
    result = {
        'collinearity': coll,
        'crosschecks_sample': crosschecks[:5],
        'n_total': len(crosschecks),
        'revision': 'C-182 — independent_group vs identity_tripwire_group split',
        'ssot_refs': ['L-2/L-3 production_lambda=3.6×hp', 'P-2 prod_score_no_IPF', 'L-6 v5_shadow_stopped_10-06'],
    }

    out_str = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        with open(args.output, 'w', encoding='utf-8') as f: f.write(out_str)
        print(f"[OUTPUT] {args.output}")
    else:
        print(out_str)


if __name__ == '__main__':
    main()
