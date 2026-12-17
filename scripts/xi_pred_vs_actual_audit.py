# -*- coding: utf-8 -*-
"""首发预测准确率复盘 · 只读取证 → 全量落库 → 月度报告（P2 输入质量审计）

背景与边界（用户 2026-12-02 裁决）：
  用途仅三类——① pa 特征输入质量审计 ② 独立台账（不碰归因引擎）③ Plan 3 旁证。
  禁止演化成特征提案：不写特征表、不改 pa_* 计算、不改 λ/模型/预测/调度。

口径（已裁决）：
  - 主 |∩|/11；副 |∩|/实际人数；confirmed=1 的 29 场单列、仅描述、不进均值；
  - 主口径 = 推算 XI（predict_xi_players，pa 特征真实输入）vs 实际 XI；
    次口径 = SofaScore 预测 XI（match_predicted_lineups）vs 实际 XI；
  - xG A = 两侧 XI 的「赛前历史加权 avg_xg 之和」（与 pa_xi_xg 同口径，Plan 3 用）；
    xG B = 实际 XI 本场 xg 之和（进攻产出，仅描述）。

数据卫生（实测 2026-12-02）：
  - fbref_match_mapping.fbref_score 对预测场次全空 → 用 match_date 判完赛；
  - match_lineups 对未赛场次也写 is_starter=1 → 必须 match_date < 今天 + 取最新快照；
  - 单队首发偶见 12 人（多快照叠加）→ 取最新快照后 over_11=0。

用法：
  python scripts/xi_pred_vs_actual_audit.py --sample 5                # 只读打印（默认）
  python scripts/xi_pred_vs_actual_audit.py --write --dry-run         # 落库演练（不写）
  python scripts/xi_pred_vs_actual_audit.py --write                   # 全量落库（单事务）
  python scripts/xi_pred_vs_actual_audit.py --report --month 2026-12  # 生成月度报告
  python scripts/xi_pred_vs_actual_audit.py --auto                    # PostMatch 非阻断钩子
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean, median
from typing import Any, Dict, List, Optional, Set, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "odds.db"
REPORT_DIR = PROJECT_ROOT / "reports"
STATE_FILE = PROJECT_ROOT / "data" / "xi_accuracy_auto_state.json"
XI = 11

DDL_REVIEW = """
CREATE TABLE IF NOT EXISTS player_xi_accuracy_review (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT,
    fbref_match_id TEXT,
    team TEXT NOT NULL,
    side TEXT,
    league TEXT,
    match_date TEXT,
    source TEXT NOT NULL,
    confirmed INTEGER DEFAULT 0,
    predicted_xi TEXT,
    actual_xi TEXT,
    hit_cnt INTEGER,
    actual_cnt INTEGER,
    hit_rate REAL,
    hit_rate_act REAL,
    jaccard REAL,
    pred_snapshot TEXT,
    act_snapshot TEXT,
    xi_xg_pred REAL,
    xi_xg_act_pre REAL,
    xi_xg_gap REAL,
    xi_xg_act_match REAL,
    reviewed_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(fbref_match_id, source, side)
)
"""

DDL_COVERAGE = """
CREATE TABLE IF NOT EXISTS xi_accuracy_coverage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT,
    match_date TEXT,
    league TEXT,
    side TEXT,
    team TEXT,
    reason TEXT,
    reviewed_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(match_id, side)
)
"""


# ==================== 姓名归一 ====================

def norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower().strip()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def surname(name: str) -> str:
    parts = norm_name(name).split()
    return parts[-1] if parts else ""


def match_sets(pred: Set[str], actual: Set[str]) -> Set[str]:
    hit = pred & actual
    rest = pred - hit
    act_sur = {surname(a) for a in (actual - hit)}
    hit_sur = {p for p in rest if surname(p) in act_sur}
    return hit | hit_sur


# ==================== 数据结构 ====================

@dataclass
class SideResult:
    match_id: str
    fbref_match_id: str
    league: str
    match_date: str
    side: str
    team: str
    source: str
    confirmed: int = 0
    predicted: List[str] = field(default_factory=list)
    actual: List[str] = field(default_factory=list)
    pred_snapshot: str = ""
    act_snapshot: str = ""
    xi_xg_pred: Optional[float] = None
    xi_xg_act_pre: Optional[float] = None
    xi_xg_act_match: Optional[float] = None

    @property
    def hit(self) -> int:
        return len(match_sets({norm_name(x) for x in self.predicted},
                              {norm_name(x) for x in self.actual}))

    @property
    def hit_rate(self) -> float:
        return self.hit / XI

    @property
    def hit_rate_act(self) -> float:
        return self.hit / len(self.actual) if self.actual else float("nan")

    @property
    def jaccard(self) -> float:
        p = {norm_name(x) for x in self.predicted}
        a = {norm_name(x) for x in self.actual}
        return len(p & a) / len(p | a) if (p | a) else float("nan")

    @property
    def gap(self) -> Optional[float]:
        if self.xi_xg_act_pre is None or self.xi_xg_pred is None:
            return None
        return self.xi_xg_act_pre - self.xi_xg_pred


# ==================== 数据读取 ====================

def load_predicted(conn: sqlite3.Connection, match_id: str) -> Dict[str, Tuple[str, List[str], str]]:
    rows = conn.execute(
        "SELECT side, team, player_name, is_starter, collected_at, confirmed "
        "FROM match_predicted_lineups WHERE match_id=? ORDER BY side, collected_at",
        (match_id,),
    ).fetchall()
    out: Dict[str, Tuple[str, List[str], str]] = {}
    for side in ("home", "away"):
        srows = [r for r in rows if r[0] == side]
        if not srows:
            continue
        snap = max((r[4] or "") for r in srows)
        names = [r[2] for r in srows if r[4] == snap and r[3] == 1]
        out[side] = (srows[0][1], names, snap)
    return out


def load_actual(conn: sqlite3.Connection, match_id: str, team: str) -> Tuple[List[str], str]:
    rows = conn.execute(
        "SELECT player_name, is_starter, collected_at FROM match_lineups "
        "WHERE match_id=? AND team=? ORDER BY collected_at",
        (match_id, team),
    ).fetchall()
    if not rows:
        return [], ""
    snap = max((r[2] or "") for r in rows)
    names = [r[0] for r in rows if r[2] == snap and r[1] == 1]
    return names, snap


def load_actual_match_xg(conn: sqlite3.Connection, match_id: str, team: str,
                         actual_names: List[str]) -> Optional[float]:
    """B 口径：实际 XI 本场 xg 之和（match_player_stats.xg）。"""
    names = {norm_name(x) for x in actual_names}
    rows = conn.execute(
        "SELECT player_name, COALESCE(xg, expected_goals) FROM match_player_stats "
        "WHERE match_id=? AND team=?",
        (match_id, team),
    ).fetchall()
    vals = [float(r[1]) for r in rows if r[1] is not None and norm_name(r[0]) in names]
    return sum(vals) if vals else None


def load_confirmed(conn: sqlite3.Connection, match_id: str) -> int:
    row = conn.execute(
        "SELECT MAX(confirmed) FROM match_predicted_lineups WHERE match_id=?", (match_id,)
    ).fetchone()
    return int(row[0] or 0) if row else 0


def candidate_matches(conn: sqlite3.Connection, today: str, since: Optional[str] = None) -> List[sqlite3.Row]:
    sql = (
        "SELECT p.match_id, MAX(m.match_date) match_date, MAX(m.league) league, "
        "       MAX(m.fbref_match_id) fbref_match_id "
        "FROM match_predicted_lineups p "
        "LEFT JOIN fbref_match_mapping m ON m.odds_match_id = p.match_id "
        "GROUP BY p.match_id HAVING MAX(m.match_date) < ? "
    )
    params: List[Any] = [today]
    if since:
        sql += "AND MAX(m.match_date) >= ? "
        params.append(since)
    sql += "ORDER BY match_date DESC, p.match_id"
    return conn.execute(sql, params).fetchall()


# ==================== 生成器（复用生产口径，只读） ====================

def build_generator(db_path: Path):
    sys.path.insert(0, str(PROJECT_ROOT))
    from features.player_availability_features import PlayerAvailabilityFeatures  # noqa: E402
    return PlayerAvailabilityFeatures(db_path=db_path)


def _xg_sums(ps, names: List[str]) -> Optional[float]:
    if ps is None or ps.empty or not names:
        return None
    sub = ps[ps["player_name"].isin(set(names))]
    return float(sub["avg_xg"].sum()) if not sub.empty else None


def collect_rows(conn: sqlite3.Connection, matches: List[sqlite3.Row],
                 db_path: Path) -> Tuple[List[SideResult], List[dict], dict]:
    gen = build_generator(db_path)
    out: List[SideResult] = []
    coverage: List[dict] = []
    stats = {"matches": len(matches), "sides": 0, "no_actual": 0, "no_pred": 0, "no_ps": 0}
    try:
        for i, m in enumerate(matches, 1):
            mid, league, mdate = m["match_id"], m["league"] or "", m["match_date"] or ""
            ev = m["fbref_match_id"] or ""
            pred = load_predicted(conn, mid)
            if not pred:
                stats["no_pred"] += 1
                continue
            confirmed = load_confirmed(conn, mid)
            for side, (team, pnames, psnap) in pred.items():
                stats["sides"] += 1
                anames, asnap = load_actual(conn, mid, team)
                if not anames:
                    stats["no_actual"] += 1
                    coverage.append({"match_id": mid, "match_date": mdate, "league": league,
                                     "side": side, "team": team, "reason": "missing_actual"})
                    continue

                prepared = gen._prepare_recent(team, mdate)  # noqa: SLF001 只读复用生产口径
                ps = prepared[2] if prepared else None
                if ps is None:
                    stats["no_ps"] += 1
                xi_inf: List[str] = []
                if prepared is not None:
                    xi_df = gen._predict_starting_xi(ps, prepared[1], 5)  # noqa: SLF001
                    xi_inf = list(xi_df["player_name"])

                xg_match = load_actual_match_xg(conn, mid, team, anames)
                act_pre = _xg_sums(ps, anames)

                for source, pnames_src in (("sofascore", pnames), ("inferred", xi_inf)):
                    if source == "inferred" and not pnames_src:
                        continue
                    out.append(SideResult(
                        match_id=mid, fbref_match_id=ev, league=league, match_date=mdate,
                        side=side, team=team, source=source, confirmed=confirmed,
                        predicted=pnames_src, actual=anames,
                        pred_snapshot=psnap, act_snapshot=asnap,
                        xi_xg_pred=_xg_sums(ps, pnames_src),
                        xi_xg_act_pre=act_pre,
                        xi_xg_act_match=xg_match,
                    ))
            if i % 50 == 0:
                print(f"  ... {i}/{len(matches)} 场", file=sys.stderr)
    finally:
        gen.close()
    return out, coverage, stats


# ==================== 落库（单事务） ====================

def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(DDL_REVIEW)
    conn.execute(DDL_COVERAGE)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_xi_review_match ON player_xi_accuracy_review(match_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_xi_review_date ON player_xi_accuracy_review(match_date)")
    conn.commit()


def write_all(conn: sqlite3.Connection, rows: List[SideResult], coverage: List[dict]) -> None:
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(
            """INSERT OR REPLACE INTO player_xi_accuracy_review
               (match_id, fbref_match_id, team, side, league, match_date, source, confirmed,
                predicted_xi, actual_xi, hit_cnt, actual_cnt, hit_rate, hit_rate_act, jaccard,
                pred_snapshot, act_snapshot, xi_xg_pred, xi_xg_act_pre, xi_xg_gap, xi_xg_act_match)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(r.match_id, r.fbref_match_id, r.team, r.side, r.league, r.match_date, r.source,
              r.confirmed, json.dumps(r.predicted, ensure_ascii=False),
              json.dumps(r.actual, ensure_ascii=False), r.hit, len(r.actual),
              r.hit_rate, r.hit_rate_act, r.jaccard, r.pred_snapshot, r.act_snapshot,
              r.xi_xg_pred, r.xi_xg_act_pre, r.gap, r.xi_xg_act_match) for r in rows],
        )
        conn.executemany(
            """INSERT OR REPLACE INTO xi_accuracy_coverage
               (match_id, match_date, league, side, team, reason)
               VALUES (?,?,?,?,?,?)""",
            [(c["match_id"], c["match_date"], c["league"], c["side"], c["team"], c["reason"])
             for c in coverage],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ==================== 月度报告 ====================

def _load_table(conn: sqlite3.Connection, month: str) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM player_xi_accuracy_review WHERE substr(match_date,1,7)=?",
        (month,),
    ).fetchall()


def _agg(rows: List[sqlite3.Row], key: str) -> List[Tuple[str, int, float]]:
    buckets: Dict[str, List[float]] = {}
    for r in rows:
        buckets.setdefault(r[key] or "—", []).append(float(r["hit_rate"]))
    out = [(k, len(v), mean(v)) for k, v in buckets.items()]
    out.sort(key=lambda x: -x[2])
    return out


def _plan3(conn: sqlite3.Connection, month_rows: List[sqlite3.Row]) -> dict:
    """Plan 3 旁证：A 口径总缺口 vs λ 总量缺口（attribution_json.expected_total）。"""
    # EN→CN 映射（team_mapping）
    en2cn = {r[0]: r[1] for r in conn.execute(
        "SELECT original_name, standard_name FROM team_mapping")}
    gaps, lam_gaps, used = [], [], 0
    by_match: Dict[str, List[float]] = {}
    for r in month_rows:
        if r["source"] != "inferred" or r["xi_xg_gap"] is None:
            continue
        by_match.setdefault(r["match_id"], []).append(float(r["xi_xg_gap"]))
    for mid, vals in by_match.items():
        if len(vals) != 2:
            continue
        row = conn.execute(
            "SELECT home_team, away_team, actual_tg, attribution_json FROM post_match_review "
            "WHERE match_date=? AND home_team=? AND away_team=? LIMIT 1",
            (mid[:10], en2cn.get(mid.split("_")[1], ""), en2cn.get(mid.split("_")[2], "")),
        ).fetchone()
        if not row or not row[3]:
            continue
        m = re.search(r'"expected_total"\s*:\s*([0-9.]+)', row[3])
        if not m:
            continue
        lam_gap = float(m.group(1)) - float(row[2] or 0)
        gaps.append(sum(vals))
        lam_gaps.append(lam_gap)
        used += 1
    if used < 5:
        return {"n": used, "r": None}
    n = len(gaps)
    mx, my = mean(gaps), mean(lam_gaps)
    cov = sum((g - mx) * (l - my) for g, l in zip(gaps, lam_gaps))
    vx = sum((g - mx) ** 2 for g in gaps) ** 0.5
    vy = sum((l - my) ** 2 for l in lam_gaps) ** 0.5
    return {"n": n, "r": (cov / (vx * vy)) if vx and vy else None}


def build_report(conn: sqlite3.Connection, month: str) -> str:
    rows = _load_table(conn, month)
    if not rows:
        return f"# 首发预测准确率月报 {month}\n\n> 本月无落库数据。\n"
    main = [r for r in rows if not r["confirmed"]]
    confirmed = [r for r in rows if r["confirmed"]]
    cov = conn.execute(
        "SELECT league, COUNT(*) n FROM xi_accuracy_coverage WHERE substr(match_date,1,7)=? GROUP BY league",
        (month,),
    ).fetchall()

    L: List[str] = []
    L.append(f"# 首发预测准确率月报 · {month}\n")
    L.append(f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}")
    L.append(f"- 落库队次：{len(rows)}（主样本 {len(main)} / confirmed=1 单列 {len(confirmed)}）")
    L.append("- 口径：主 `|∩|/11`，副 `|∩|/实际人数`；confirmed=1 仅描述、不进均值\n")
    L.append("> 术语注记：复盘归因里的「阵容异动归因」实际测的是 **match_lineups 与 post_data 缓存两个实际源之间的漂移**，"
             "不是「预测 vs 实际」。本报告才是预测-实际口径，两者不可混读（C-215 家族）。\n")

    L.append("## 一、主口径总览\n")
    L.append("| 口径（source） | 队次 | 均值 | 中位数 | 副均值(实际人数) | Jaccard |")
    L.append("|---|---|---|---|---|---|")
    for src in ("inferred", "sofascore"):
        sub = [r for r in main if r["source"] == src]
        if not sub:
            continue
        hrs = [float(r["hit_rate"]) for r in sub]
        sub_act = [float(r["hit_rate_act"]) for r in sub if r["hit_rate_act"] is not None]
        jac = [float(r["jaccard"]) for r in sub if r["jaccard"] is not None]
        L.append(f"| {src} | {len(sub)} | {mean(hrs):.2%} | {median(hrs):.2%} | "
                 f"{(mean(sub_act) if sub_act else float('nan')):.2%} | "
                 f"{(mean(jac) if jac else float('nan')):.3f} |")
    L.append("")

    inf = [float(r["hit_rate"]) for r in main if r["source"] == "inferred"]
    if inf:
        cur = mean(inf)
        L.append(f"> 预警线：推算 XI 均值 < 50% 触发重评。本月 **{cur:.2%}** → "
                 f"{'⚠️ 已触发' if cur < 0.50 else '正常'}\n")

    L.append("## 二、命中人数分布（|∩|/11）\n")
    L.append("| 口径 | 11 | 10 | 9 | 8 | 7 | 6 | <6 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for src in ("inferred", "sofascore"):
        sub = [r for r in main if r["source"] == src]
        if not sub:
            continue
        n = len(sub)
        cells = [f"{sum(1 for r in sub if r['hit_cnt'] == k)/n:.1%}" for k in (11, 10, 9, 8, 7, 6)]
        cells.append(f"{sum(1 for r in sub if r['hit_cnt'] < 6)/n:.1%}")
        L.append(f"| {src} | " + " | ".join(cells) + " |")
    L.append("")

    L.append("## 三、分联赛（主口径 = inferred）\n")
    L.append("| 联赛 | 队次 | 均值 |")
    L.append("|---|---|---|")
    for k, n, v in _agg([r for r in main if r["source"] == "inferred"], "league"):
        L.append(f"| {k} | {n} | {v:.2%} |")
    L.append("")

    L.append("## 四、推算最不稳球队（n≥3，命中率最低 15）\n")
    L.append("| 球队 | 队次 | 均值 |")
    L.append("|---|---|---|")
    team_rows = _agg([r for r in main if r["source"] == "inferred"], "team")
    for k, n, v in [x for x in team_rows if x[1] >= 3][-15:]:
        L.append(f"| {k} | {n} | {v:.2%} |")
    L.append("")

    if confirmed:
        L.append(f"## 五、confirmed=1 子样本（n={len(confirmed)} 队次，仅描述）\n")
        for src in ("inferred", "sofascore"):
            sub = [r for r in confirmed if r["source"] == src]
            if sub:
                L.append(f"- {src}: 均值 {mean(float(r['hit_rate']) for r in sub):.2%}（n={len(sub)}）")
        L.append("")

    p3 = _plan3(conn, main)
    L.append("## 六、Plan 3 旁证（A 口径）\n")
    if p3["r"] is None:
        L.append(f"- A 口径总缺口 vs λ 总量缺口：样本不足（n={p3['n']}，需 ≥5）")
    else:
        L.append(f"- A 口径总缺口（Σ实际XI赛前xG/90 − Σ预测XI赛前xG/90）与 λ 总量缺口"
                 f"（expected_total − 实际总进球）的 Pearson r = **{p3['r']:.3f}**（n={p3['n']}）")
    L.append("> 仅作旁证：相关存在≠阵容推断误差是 λ 缺口主因；无相关亦不能排除小样本噪声。\n")

    L.append("## 七、覆盖缺口\n")
    if cov:
        total_missing = sum(int(r[1]) for r in cov)
        L.append(f"- 本月缺实际首发队次：{total_missing}（" +
                 "、".join(f"{r[0]} {r[1]}" for r in cov) + "）")
    else:
        L.append("- 本月无覆盖缺口记录")
    L.append("")

    L.append("## 八、结论（输入粗、伤害小）\n")
    L.append("- 推算 XI 是 pa 特征的真实输入，其命中率直接决定「阵容输入质量」；")
    L.append("- C-112 反事实已证模型对阵容误差的 WDL 敏感度低 → 当前组合结论为 **输入粗、伤害小**；")
    L.append("- 本报告按月跟踪趋势，均值 <50% 时预警并触发重新评估。\n")
    L.append("---\n*本报告由 xi_pred_vs_actual_audit.py 自动生成*\n")
    return "\n".join(L)


# ==================== 只读打印 ====================

def print_detail(rs: List[SideResult], limit: int) -> None:
    shown = set()
    for r in rs:
        if r.match_id not in shown:
            if len(shown) >= limit:
                continue
            shown.add(r.match_id)
        miss = match_sets({norm_name(x) for x in r.predicted},
                          {norm_name(x) for x in r.actual})
        left = {norm_name(x) for x in r.predicted} - miss
        print(f"\n### {r.match_id} | {r.league} | {r.match_date} | [{r.source}] side={r.side} {r.team}")
        print(f"- 命中 {r.hit}/{XI}（副 {r.hit_rate_act:.3f}）| Jaccard {r.jaccard:.3f} | "
              f"confirmed={r.confirmed} | 快照 {r.pred_snapshot} / {r.act_snapshot}")
        print(f"- A xG: 预测 {r.xi_xg_pred} / 实际XI赛前 {r.xi_xg_act_pre} → gap {r.gap} | B 本场 {r.xi_xg_act_match}")
        print(f"- 未命中: {sorted({norm_name(x) for x in r.predicted} - left) or '—'}")


def summarize(rs: List[SideResult]) -> None:
    print("\n## 汇总（按口径，confirmed=1 单独）")
    print("| 口径 | confirmed | 队次 | 均值 | 中位数 | Jaccard |")
    print("|---|---|---|---|---|---|")
    for src in ("inferred", "sofascore"):
        for cf in (0, 1):
            sub = [r for r in rs if r.source == src and r.confirmed == cf]
            if not sub:
                continue
            print(f"| {src} | {cf} | {len(sub)} | {mean(x.hit_rate for x in sub):.4f} | "
                  f"{median(x.hit_rate for x in sub):.4f} | {mean(x.jaccard for x in sub):.4f} |")


# ==================== main ====================

def main() -> int:
    ap = argparse.ArgumentParser(description="首发预测准确率复盘（只读/落库/月报）")
    ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--sample", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--match-id", default=None)
    ap.add_argument("--today", default=date.today().isoformat())
    ap.add_argument("--write", action="store_true", help="落库（默认只读）")
    ap.add_argument("--dry-run", action="store_true", help="配合 --write：只算不写")
    ap.add_argument("--report", action="store_true", help="生成月度报告")
    ap.add_argument("--month", default=None, help="YYYY-MM，默认当月")
    ap.add_argument("--auto", action="store_true", help="PostMatch 非阻断钩子：每日一次增量+月报")
    args = ap.parse_args()

    month = args.month or args.today[:7]

    if args.report:
        conn = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        md = build_report(conn, month)
        conn.close()
        REPORT_DIR.mkdir(exist_ok=True)
        out = REPORT_DIR / f"xi_accuracy_monthly_{month.replace('-', '')}.md"
        out.write_text(md, encoding="utf-8")
        print(f"报告: {out}")
        return 0

    auto = args.auto
    if auto:
        state = {}
        if STATE_FILE.exists():
            try:
                state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                state = {}
        if state.get("last_run") == args.today:
            print("xi_accuracy auto: 今日已跑，跳过")
            return 0

    conn_ro = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    conn_ro.row_factory = sqlite3.Row
    since = None
    if auto:
        row = conn_ro.execute("SELECT MAX(match_date) FROM player_xi_accuracy_review").fetchone()
        if row and row[0]:
            since = (datetime.strptime(row[0], "%Y-%m-%d") - timedelta(days=3)).strftime("%Y-%m-%d")
    if args.match_id:
        matches = conn_ro.execute(
            "SELECT p.match_id, MAX(m.match_date) match_date, MAX(m.league) league, "
            "MAX(m.fbref_match_id) fbref_match_id FROM match_predicted_lineups p "
            "LEFT JOIN fbref_match_mapping m ON m.odds_match_id=p.match_id "
            "WHERE p.match_id=? GROUP BY p.match_id", (args.match_id,)).fetchall()
    else:
        matches = candidate_matches(conn_ro, args.today, since)
        if args.limit:
            matches = matches[:args.limit]

    print(f"# 首发预测准确率{'（auto 增量）' if auto else ''}")
    print(f"- 候选场次 {len(matches)} | 自 {since or '最早'} | 数据库 {args.db}\n")

    rows, coverage, stats = collect_rows(conn_ro, matches, Path(args.db))
    conn_ro.close()
    print(f"- 覆盖：队次 {stats['sides']} | 缺实际 {stats['no_actual']} | 无预测 {stats['no_pred']} | 无球员样本 {stats['no_ps']}")
    print(f"- 生成记录 {len(rows)}（含 sofascore + inferred）| 覆盖缺口 {len(coverage)}\n")

    if not (args.write or auto):
        print_detail(rows, args.sample)
        summarize(rows)
        return 0

    if args.dry_run:
        keys = {(r.fbref_match_id, r.source, r.side) for r in rows}
        print(f"[DRY-RUN] 待写 {len(rows)} 行 / 唯一键 {len(keys)}（{len(rows)-len(keys)} 冲突将被覆盖）"
              f" | coverage {len(coverage)} 行 | 未写库")
        return 0

    conn = sqlite3.connect(args.db, timeout=20)
    conn.execute("PRAGMA busy_timeout=15000")
    ensure_schema(conn)
    write_all(conn, rows, coverage)
    n = conn.execute("SELECT COUNT(*) FROM player_xi_accuracy_review").fetchone()[0]
    c = conn.execute("SELECT COUNT(*) FROM xi_accuracy_coverage").fetchone()[0]
    dup = conn.execute(
        "SELECT COUNT(*) FROM (SELECT fbref_match_id, source, side, COUNT(*) n "
        "FROM player_xi_accuracy_review GROUP BY 1,2,3 HAVING n>1)").fetchone()[0]
    conn.close()
    print(f"[WRITE] player_xi_accuracy_review 总行 {n} | coverage 总行 {c} | 重复键 {dup}")

    if auto:
        STATE_FILE.write_text(json.dumps({"last_run": args.today,
                                          "at": datetime.now().isoformat(timespec="seconds")},
                                         ensure_ascii=False), encoding="utf-8")
        conn = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        md = build_report(conn, month)
        conn.close()
        REPORT_DIR.mkdir(exist_ok=True)
        out = REPORT_DIR / f"xi_accuracy_monthly_{month.replace('-', '')}.md"
        out.write_text(md, encoding="utf-8")
        print(f"[AUTO] 月报已刷新: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
