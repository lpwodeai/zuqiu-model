# -*- coding: utf-8 -*-
"""Step-1 只读诊断：按联赛用 MLE 估 Dixon-Coles ρ，对照现有硬编码口径。

定位：只读分析脚本。不写 odds.db、不改 serving、不改训练配置、不改 config.yaml。
      产出 JSON 诊断文件 + 控制台报告，供后续「证伪优先」评审使用。

λ 口径（与生产同源）
    t006_score_predictor_v5.solve_lambda_core —— 去水 WDL 解 λ 差 + 总量守恒；
    total 先验用 TG 八档去水隐含 E[g]（7+ 按 7 计），与 tg_implied_expected 同口径。
    WDL / TG 均取该场 timestamp 最新快照。

ρ 口径（固定 λ，只估 ρ）
    log L(ρ) = Σ [ log τ(observed; λ, ρ) − log Z(λ, ρ) ]
    τ 只作用于 (0,0)/(0,1)/(1,0)/(1,1) 四格；Z 在同一 0..7 截断网格上计算，
    与 serving 的 build_league_grid → 除法归一 完全一致。
    约束：四格 τ 必须 > 0，可行域由样本 λ 决定，报告里会给出被 λ 卡死的边界值。

用法
    python scripts/estimate_dc_rho.py
    python scripts/estimate_dc_rho.py --since 2021-07-01
    python scripts/estimate_dc_rho.py --out reports/dc_rho_estimate_test.json --self-check
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

import numpy as np
from scipy.optimize import brentq, minimize_scalar
from scipy.stats import poisson

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "odds.db")
DEFAULT_OUT = os.path.join(BASE_DIR, "reports", "dc_rho_estimate.json")

MAXG = 7
LEAGUES = ["英超", "西甲", "意甲", "德甲", "法甲"]

# 与 t006_score_predictor_v5 完全一致的 λ 查表
_LAM_GRID = np.arange(0.15, 6.01, 0.05)
_PMF = np.vstack([poisson.pmf(g, _LAM_GRID) for g in range(MAXG + 1)])  # (MAXG+1, len)

# 当前生产 / 训练口径（只用于对照，不参与估计）
CURRENT = {
    "serving_LEAGUE_RHO": {"英超": -0.08, "西甲": -0.12, "意甲": -0.15, "德甲": -0.05, "法甲": -0.10},
    "train_scenario_rho": {"λ和<1.5": -0.40, "1.5~2.0": -0.35, "2.0~3.0": -0.30, "λ和≥3.0": -0.25},
    "train_default_rho": -0.15,
    "config_rho_grid": [-0.25, -0.30, -0.35, -0.40, -0.45],
}

# 四格观测编码：0=其它，1=(0,0)，2=(0,1)，3=(1,0)，4=(1,1)
CODE_OTHER, CODE_00, CODE_01, CODE_10, CODE_11 = 0, 1, 2, 3, 4


def _pmf_idx(lam: float) -> int:
    return int(np.clip(np.round((lam - 0.15) / 0.05), 0, len(_LAM_GRID) - 1))


def _win_diff(d: float, total: float) -> float:
    """P(主胜) − P(客胜)，λ 由 (total, d) 决定。向量化版，逐位对齐 t006 标量实现。"""
    lh = max(0.15, (total + d) / 2.0)
    la = max(0.15, (total - d) / 2.0)
    m = np.outer(_PMF[:, _pmf_idx(lh)], _PMF[:, _pmf_idx(la)])
    lower = np.tril_indices(MAXG + 1, -1)  # x > y → 主胜
    upper = np.triu_indices(MAXG + 1, 1)   # y > x → 客胜
    return float(m[lower].sum() - m[upper].sum())


def solve_lambda(p_home: float, p_away: float, total: float) -> tuple[float, float]:
    """与 t006_score_predictor_v5.solve_lambda_core 同解：45 步二分，边界随总量自适应。"""
    target = max(-0.999, min(0.999, p_home - p_away))
    _total = max(0.3, float(total))
    d_max = max(0.3, _total - 0.30)
    lo, hi = -d_max, d_max
    for _ in range(45):
        mid = (lo + hi) / 2.0
        if _win_diff(mid, _total) > target:
            hi = mid
        else:
            lo = mid
    d = (lo + hi) / 2.0
    return (max(0.15, min(6.0, (_total + d) / 2.0)),
            max(0.15, min(6.0, (_total - d) / 2.0)))


def de_vig(w_a: float, w_d: float, w_b: float) -> tuple[float, float, float]:
    ia, id_, ib = 1.0 / w_a, 1.0 / w_d, 1.0 / w_b
    s = ia + id_ + ib
    return ia / s, id_ / s, ib / s


def tg_implied_total(g: list[float]) -> float | None:
    """TG 八档（goals_0..goals_7_plus 赔率）去水 → 隐含 E[g]，7+ 按 7 计。"""
    if not g or any((v is None) or (float(v) <= 0) for v in g):
        return None
    inv = [1.0 / float(v) for v in g]
    s = sum(inv)
    if s <= 0:
        return None
    return sum(k * iv / s for k, iv in enumerate(inv[:7])) + 7 * inv[7] / s


# ---------------------------------------------------------------- 数据装载
def load_samples(conn: sqlite3.Connection, since: str | None, until: str | None):
    cur = conn.cursor()
    cur.execute("""
        SELECT match_id, league, match_date, actual_score, home_goals, away_goals
        FROM matches
        WHERE actual_score IS NOT NULL AND actual_score <> ''
    """)
    rows = cur.fetchall()

    cur.execute("""
        SELECT match_id, win_a, draw, win_b FROM (
            SELECT match_id, win_a, draw, win_b,
                   ROW_NUMBER() OVER (PARTITION BY match_id ORDER BY timestamp DESC) rn
            FROM wdl_history
        ) WHERE rn = 1
    """)
    wdl = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}

    cur.execute("""
        SELECT match_id, goals_0, goals_1, goals_2, goals_3,
               goals_4, goals_5, goals_6, goals_7_plus FROM (
            SELECT match_id, goals_0, goals_1, goals_2, goals_3,
                   goals_4, goals_5, goals_6, goals_7_plus,
                   ROW_NUMBER() OVER (PARTITION BY match_id ORDER BY timestamp DESC) rn
            FROM total_goals_history
        ) WHERE rn = 1
    """)
    tg = {r[0]: list(r[1:]) for r in cur.fetchall()}

    samples, skipped = [], {"no_wdl": 0, "no_tg": 0, "no_score": 0, "date_filter": 0}
    for mid, league, mdate, ascore, hg, ag in rows:
        if since and (mdate or "") < since:
            skipped["date_filter"] += 1
            continue
        if until and (mdate or "") > until:
            skipped["date_filter"] += 1
            continue
        if league not in LEAGUES:
            continue
        w = wdl.get(mid)
        if not w or any((v is None) or (float(v) <= 0) for v in w):
            skipped["no_wdl"] += 1
            continue
        total = tg_implied_total(tg.get(mid))
        if total is None:
            skipped["no_tg"] += 1
            continue
        try:
            h, a = [int(x) for x in str(ascore).split(":")]
        except Exception:
            if hg is None or ag is None:
                skipped["no_score"] += 1
                continue
            h, a = int(hg), int(ag)
        ph, pd_, pa = de_vig(float(w[0]), float(w[1]), float(w[2]))
        lh, la = solve_lambda(ph, pa, total)
        code = (CODE_00 if (h, a) == (0, 0) else
                CODE_01 if (h, a) == (0, 1) else
                CODE_10 if (h, a) == (1, 0) else
                CODE_11 if (h, a) == (1, 1) else CODE_OTHER)
        samples.append({
            "match_id": mid, "league": league, "date": mdate,
            "season": _season(mdate), "h": h, "a": a, "code": code,
            "lh": lh, "la": la, "total": total,
            "p_market": (ph, pd_, pa),
        })
    return samples, skipped


def _season(d: str) -> str:
    try:
        y, mo = int(d[:4]), int(d[5:7])
    except Exception:
        return "?"
    return f"{y}-{y+1}" if mo >= 7 else f"{y-1}-{y}"


# ---------------------------------------------------------------- 似然
class LeagueLikelihood:
    """固定 λ，只对 ρ 最大化；Z 在 0..7 截断网格上算，与 serving 归一化一致。"""

    def __init__(self, rows: list[dict]):
        self.lh = np.array([r["lh"] for r in rows], dtype=float)
        self.la = np.array([r["la"] for r in rows], dtype=float)
        self.code = np.array([r["code"] for r in rows], dtype=int)
        # 四格独立泊松概率（与 τ 无关，预先算好）
        self.p00 = np.array([_pmf00(x["lh"], x["la"]) for x in rows])
        self.p01 = np.array([_pmf01(x["lh"], x["la"]) for x in rows])
        self.p10 = np.array([_pmf10(x["lh"], x["la"]) for x in rows])
        self.p11 = np.array([_pmf11(x["lh"], x["la"]) for x in rows])
        # 可行域：四格 τ 全为正
        self.lb = float(-1.0 / self.lh.max()) if self.lh.max() > 0 else -1.0
        self.lb = max(self.lb, float(-1.0 / self.la.max()) if self.la.max() > 0 else -1.0)
        self.ub = float(min(1.0, np.min(1.0 / (self.lh * self.la))))

    def loglik(self, rho: float) -> float:
        t00 = 1.0 - self.lh * self.la * rho
        t01 = 1.0 + self.lh * rho
        t10 = 1.0 + self.la * rho
        t11 = 1.0 - rho
        if min(float(np.min(t00)), float(np.min(t01)),
               float(np.min(t10)), float(np.min(t11))) <= 1e-9:
            return -np.inf
        tau_obs = np.select(
            [self.code == CODE_00, self.code == CODE_01,
             self.code == CODE_10, self.code == CODE_11],
            [t00, t01, t10, t11], default=1.0)
        z = 1.0 + (t00 - 1) * self.p00 + (t01 - 1) * self.p01 \
                + (t10 - 1) * self.p10 + (t11 - 1) * self.p11
        if z.min() <= 1e-9:
            return -np.inf
        return float(np.sum(np.log(tau_obs) - np.log(z)))

    def neg(self, rho: float) -> float:
        v = self.loglik(rho)
        return np.inf if not np.isfinite(v) else -v

    def fit(self) -> dict:
        res = minimize_scalar(self.neg, bounds=(self.lb + 1e-6, self.ub - 1e-6),
                              method="bounded", options={"xatol": 1e-8})
        rho_hat = float(res.x)
        ll_max = float(-res.fun)
        ll_zero = self.loglik(0.0)
        # 剖面似然 95% CI（Δ=1.9207 单侧，双侧 3.8415）
        ci_lo, ci_hi = self._profile_ci(rho_hat, ll_max)
        # 似然比检验：H0 ρ=0
        lr = 2.0 * (ll_max - ll_zero) if np.isfinite(ll_zero) else np.inf
        return {
            "n": int(len(self.lh)),
            "rho_hat": rho_hat,
            "ci95": [ci_lo, ci_hi],
            "loglik": ll_max,
            "loglik_rho0": ll_zero if np.isfinite(ll_zero) else None,
            "lr_stat": float(lr),
            "lr_pvalue": float(1.0 - chi2_cdf(lr)),
            "feasible": [self.lb, self.ub],
            "at_boundary": bool(abs(rho_hat - self.lb) < 1e-4 or abs(rho_hat - self.ub) < 1e-4),
            "lambda_max": float(max(self.lh.max(), self.la.max())),
            "_ll": (ll_max, self.ll_curve),
        }

    @property
    def ll_curve(self):
        return lambda r: self.loglik(r)

    def _profile_ci(self, rho_hat: float, ll_max: float):
        crit = 3.84145882

        def gap(r):
            v = self.loglik(r)
            return (2.0 * (ll_max - v) - crit) if np.isfinite(v) else 1e9

        out = []
        for lo, hi in ((self.lb + 1e-6, rho_hat), (rho_hat, self.ub - 1e-6)):
            try:
                if gap(lo) * gap(hi) > 0:
                    out.append(lo if abs(lo - rho_hat) > abs(hi - rho_hat) else hi)
                else:
                    out.append(float(brentq(gap, lo, hi, xtol=1e-7)))
            except Exception:
                out.append(None)
        return out


def _pmf00(lh, la):
    return float(_PMF[0, _pmf_idx(lh)] * _PMF[0, _pmf_idx(la)])


def _pmf01(lh, la):
    return float(_PMF[0, _pmf_idx(lh)] * _PMF[1, _pmf_idx(la)])


def _pmf10(lh, la):
    return float(_PMF[1, _pmf_idx(lh)] * _PMF[0, _pmf_idx(la)])


def _pmf11(lh, la):
    return float(_PMF[1, _pmf_idx(lh)] * _PMF[1, _pmf_idx(la)])


def chi2_cdf(x: float, df: int = 1) -> float:
    from scipy.stats import chi2
    return float(chi2.cdf(x, df))


# ---------------------------------------------------------------- 诊断指标
def draw_diagnostics(rows: list[dict], rho: float) -> dict:
    """实际平局率 vs 独立泊松 vs DC 修正后，全部走同一 0..7 截断网格。"""
    n = len(rows)
    actual_draw = sum(1 for r in rows if r["h"] == r["a"]) / n
    ind, dc = 0.0, 0.0
    for r in rows:
        lh, la = r["lh"], r["la"]
        ind += _grid_draw(lh, la, 0.0)
        dc += _grid_draw(lh, la, rho)
    return {"n": n, "actual_draw_rate": actual_draw,
            "poisson_draw_rate": ind / n, "dc_draw_rate": dc / n}


def _grid_draw(lh: float, la: float, rho: float) -> float:
    gh = _PMF[:, _pmf_idx(lh)]
    ga = _PMF[:, _pmf_idx(la)]
    m = np.outer(gh, ga)
    if rho != 0.0:
        m[0, 0] *= (1.0 - lh * la * rho)
        m[0, 1] *= (1.0 + lh * rho)
        m[1, 0] *= (1.0 + la * rho)
        m[1, 1] *= (1.0 - rho)
    s = m.sum()
    return float(np.trace(m) / s) if s > 0 else 0.0


def cell_distortion(rows: list[dict], rho: float) -> dict:
    """低比分四格在给定 ρ 下相对独立泊松的平均缩放（含归一化）。

    τ ≤ 0 的场次（该 ρ 对本场不可行）直接剔除并单独计数，避免负概率污染均值。
    """
    acc = {"0:0": 0.0, "1:0": 0.0, "0:1": 0.0, "1:1": 0.0}
    used = 0
    for r in rows:
        lh, la = r["lh"], r["la"]
        if min(1.0 - lh * la * rho, 1.0 + lh * rho, 1.0 + la * rho, 1.0 - rho) <= 0:
            continue
        gh = _PMF[:, _pmf_idx(lh)]
        ga = _PMF[:, _pmf_idx(la)]
        m0 = np.outer(gh, ga)
        m1 = m0.copy()
        m1[0, 0] *= (1.0 - lh * la * rho)
        m1[0, 1] *= (1.0 + lh * rho)
        m1[1, 0] *= (1.0 + la * rho)
        m1[1, 1] *= (1.0 - rho)
        s0, s1 = m0.sum(), m1.sum()
        acc["0:0"] += (m1[0, 0] / s1) / (m0[0, 0] / s0) - 1.0
        acc["1:0"] += (m1[1, 0] / s1) / (m0[1, 0] / s0) - 1.0
        acc["0:1"] += (m1[0, 1] / s1) / (m0[0, 1] / s0) - 1.0
        acc["1:1"] += (m1[1, 1] / s1) / (m0[1, 1] / s0) - 1.0
        used += 1
    out = {k: (v / used if used else float("nan")) for k, v in acc.items()}
    out["n_used"] = used
    out["n_total"] = len(rows)
    return out


def feasibility_probe(rows: list[dict], rho: float) -> dict:
    """给定 ρ，检查每场四格 τ 是否仍 > 0（负概率即该 ρ 对这场不可行）。"""
    bad = 0
    worst = None
    for r in rows:
        lh, la = r["lh"], r["la"]
        taus = [1.0 - lh * la * rho, 1.0 + lh * rho, 1.0 + la * rho, 1.0 - rho]
        mn = min(taus)
        if mn <= 0:
            bad += 1
        if worst is None or mn < worst[0]:
            worst = (mn, r["match_id"], lh, la)
    return {"rho": rho, "invalid_matches": bad, "total": len(rows),
            "min_tau": worst[0] if worst else None,
            "min_tau_match": worst[1] if worst else None,
            "min_tau_lambda": [worst[2], worst[3]] if worst else None}


# ---------------------------------------------------------------- 报告
def build_report(samples, skipped, by_league, per_season, elapsed) -> dict:
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "scope": "只读诊断：不写库、不改 serving、不改训练配置",
        "lambda_source": "t006_score_predictor_v5.solve_lambda_core + TG 八档去水 E[g]",
        "rho_method": "固定 λ 的 1 维 MLE，剖面似然 95% CI",
        "sample": {
            "total": len(samples),
            "per_league": {lg: sum(1 for s in samples if s["league"] == lg) for lg in LEAGUES},
            "date_range": [min(s["date"] for s in samples), max(s["date"] for s in samples)],
            "skipped": skipped,
            "lambda_p50": float(np.median([max(s["lh"], s["la"]) for s in samples])),
            "lambda_p95": float(np.percentile([max(s["lh"], s["la"]) for s in samples], 95)),
            "lambda_max": float(max(max(s["lh"], s["la"]) for s in samples)),
        },
        "current_baseline": CURRENT,
        "per_league": {},
        "per_season": per_season,
        "elapsed_sec": round(elapsed, 1),
    }
    for lg, info in by_league.items():
        report["per_league"][lg] = info
    return report


def print_report(rep: dict) -> None:
    print("=" * 84)
    print("Dixon-Coles ρ MLE 只读诊断  (λ 与 serving 同源)")
    print("=" * 84)
    s = rep["sample"]
    print(f"样本总数 {s['total']} 场  区间 {s['date_range'][0]} ~ {s['date_range'][1]}")
    print("  分联赛：" + "  ".join(f"{k} {v}" for k, v in s["per_league"].items()))
    print(f"  λ_max 分布  p50={s['lambda_p50']:.2f}  p95={s['lambda_p95']:.2f}  max={s['lambda_max']:.2f}")
    print(f"  跳过：{s['skipped']}")
    print()

    print("-" * 84)
    print(f"{'联赛':<6}{'N':>6}{'ρ_MLE':>9}{'95% CI':>20}{'LR p':>9}{'可行域下界':>12}")
    print("-" * 84)
    for lg, info in rep["per_league"].items():
        lo, hi = info["ci95"]
        ci = f"[{lo:+.3f}, {hi:+.3f}]" if (lo is not None and hi is not None) else "   n/a"
        print(f"{lg:<6}{info['n']:>6}{info['rho_hat']:>+9.3f}{ci:>20}"
              f"{info['lr_pvalue']:>9.4f}{info['feasible'][0]:>12.3f}")
    print()

    print("-" * 84)
    print("对照现有硬编码口径（同联赛）")
    print("-" * 84)
    print(f"{'联赛':<6}{'生产 LEAGUE_RHO':>18}{'MLE 估计':>12}{'差值':>10}{'估计是否落在 CI 外':>20}")
    for lg, info in rep["per_league"].items():
        cur = rep["current_baseline"]["serving_LEAGUE_RHO"].get(lg)
        lo, hi = info["ci95"]
        outside = "" if (lo is None or hi is None) else ("是 ★" if not (lo <= cur <= hi) else "否")
        print(f"{lg:<6}{cur:>18.2f}{info['rho_hat']:>+12.3f}{info['rho_hat'] - cur:>+10.3f}{outside:>20}")
    print()

    print("-" * 84)
    print("平局率诊断（同一 λ，0..7 截断网格）")
    print("-" * 84)
    print(f"{'联赛':<6}{'实际':>9}{'独立泊松':>11}{'缺口':>10}{'DC@MLE':>10}{'DC 补回':>10}")
    for lg, info in rep["per_league"].items():
        d = info["draw"]
        gap = d["actual_draw_rate"] - d["poisson_draw_rate"]
        rec = d["dc_draw_rate"] - d["poisson_draw_rate"]
        print(f"{lg:<6}{d['actual_draw_rate']:>9.1%}{d['poisson_draw_rate']:>11.1%}"
              f"{gap:>+10.1%}{d['dc_draw_rate']:>10.1%}{rec:>+10.1%}")
    print()

    print("-" * 84)
    print("现有 ρ 取值的可行性探针（四格 τ 必须 > 0）")
    print("-" * 84)
    for lg, info in rep["per_league"].items():
        print(f"[{lg}] " + "  ".join(
            f"ρ={p['rho']:+.2f}→非法{p['invalid_matches']}场/minτ={p['min_tau']:.3f}"
            for p in info["probe"]))
    print()

    print("-" * 84)
    print("低比分格缩放（相对独立泊松，正值=放大）")
    print("-" * 84)
    print(f"{'联赛/ρ':<12}{'ρ':>8}{'0:0':>10}{'1:0':>10}{'0:1':>10}{'1:1':>10}{'可用场次':>12}")
    for lg, info in rep["per_league"].items():
        for tag, rho, dist in (("MLE", info["rho_hat"], info["distortion_mle"]),
                               ("-0.40", -0.40, info["distortion_m40"])):
            cov = f"{dist['n_used']}/{dist['n_total']}"
            print(f"{lg + ' ' + tag:<12}{rho:>+8.2f}"
                  f"{dist['0:0']:>+10.1%}{dist['1:0']:>+10.1%}"
                  f"{dist['0:1']:>+10.1%}{dist['1:1']:>+10.1%}{cov:>12}")
    print()

    print("-" * 84)
    print("分赛季 ρ 稳定性（仅列样本 ≥80 的赛季）")
    print("-" * 84)
    for lg, seasons in rep["per_season"].items():
        cells = [f"{sn}:{v['rho_hat']:+.3f}(n={v['n']})"
                 for sn, v in sorted(seasons.items()) if v["n"] >= 80]
        if cells:
            print(f"[{lg}] " + "  ".join(cells))
    print()
    print(f"耗时 {rep['elapsed_sec']}s")
    print("=" * 84)


# ---------------------------------------------------------------- 自检
def self_check(samples) -> None:
    """抽样对比 t006 标量实现。

    判定不看 λ 绝对差，而看两侧 λ 各自复现的胜负差是否命中 target：
    λ 走的是 0.05 步长查表，二分在临界点可能落到相邻格，λ 差 ≤ 一个步长属等价解。
    """
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from t006_score_predictor_v5 import solve_lambda_core
    except Exception as exc:
        print(f"[self-check] 跳过：无法导入 t006_score_predictor_v5（{exc}）")
        return

    def achieved(lh, la):
        gh = _PMF[:, _pmf_idx(lh)]
        ga = _PMF[:, _pmf_idx(la)]
        m = np.outer(gh, ga)
        return float(m[np.tril_indices(MAXG + 1, -1)].sum()
                     - m[np.triu_indices(MAXG + 1, 1)].sum())

    rng = np.random.default_rng(0)
    idx = rng.choice(len(samples), size=min(300, len(samples)), replace=False)
    worst_lam, worst_gap, worst_res = 0.0, 0.0, 0.0
    for i in idx:
        s = samples[i]
        ph, _, pa = s["p_market"]
        target = max(-0.999, min(0.999, ph - pa))
        a = solve_lambda(ph, pa, s["total"])
        b = solve_lambda_core(ph, pa, s["total"])
        worst_lam = max(worst_lam, abs(a[0] - b[0]), abs(a[1] - b[1]))
        # 等价性看两侧复现的胜负差之差；残差绝对值只反映截断网格的天花板，另列
        worst_gap = max(worst_gap, abs(achieved(*a) - achieved(*b)))
        worst_res = max(worst_res, abs(achieved(*a) - target))
    ok = (worst_lam <= 0.0501) and (worst_gap <= 1e-9)
    print(f"[self-check] λ 反演：最大 λ 偏差 {worst_lam:.4f}（查表步长 0.05），"
          f"两侧胜负差之差 {worst_gap:.2e} → {'PASS' if ok else 'FAIL'}"
          f"；截断网格天花板残差 max {worst_res:.4f}（>0 表示部分大热门被物理封顶）")
    if not ok:
        raise SystemExit("λ 反演与 t006 不等价，停止估计")


def main() -> None:
    ap = argparse.ArgumentParser(description="Dixon-Coles ρ MLE 只读诊断")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--since", default=None, help="起始日期 YYYY-MM-DD（含）")
    ap.add_argument("--until", default=None, help="截止日期 YYYY-MM-DD（含）")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--min-matches", type=int, default=200)
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    t0 = datetime.now()
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        samples, skipped = load_samples(conn, args.since, args.until)
    finally:
        conn.close()
    if not samples:
        raise SystemExit("无可用样本")

    print(f"装载 {len(samples)} 场（跳过 {skipped}）")
    if args.self_check:
        self_check(samples)

    by_league, per_season = {}, {}
    for lg in LEAGUES:
        rows = [s for s in samples if s["league"] == lg]
        if len(rows) < args.min_matches:
            continue
        lk = LeagueLikelihood(rows)
        fit = lk.fit()
        fit.pop("_ll", None)
        fit["draw"] = draw_diagnostics(rows, fit["rho_hat"])
        fit["distortion_mle"] = cell_distortion(rows, fit["rho_hat"])
        fit["distortion_m40"] = cell_distortion(rows, -0.40)
        fit["probe"] = [feasibility_probe(rows, p) for p in
                        (fit["rho_hat"], -0.15, -0.25, -0.30, -0.35, -0.40)]
        by_league[lg] = fit

        per_season[lg] = {}
        for sn in sorted({s["season"] for s in rows}):
            sub = [s for s in rows if s["season"] == sn]
            if len(sub) < 30:
                continue
            r = LeagueLikelihood(sub)
            f = r.fit()
            per_season[lg][sn] = {"n": f["n"], "rho_hat": f["rho_hat"],
                                  "ci95": f["ci95"], "feasible_lb": f["feasible"][0]}

    rep = build_report(samples, skipped, by_league, per_season,
                       (datetime.now() - t0).total_seconds())
    print_report(rep)
    if not args.no_write:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print(f"JSON → {args.out}")


if __name__ == "__main__":
    main()
