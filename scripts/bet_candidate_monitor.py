#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读候选清单 + 虚拟注单监控（不写 odds.db，不改模型/预测链路）。

用途：
  1. 按固定阈值筛出当日候选场次（WDL 单关观察池）；
  2. 把候选写入 CSV 虚拟账本，赛后自动结算；
  3. 累计 >=100 注后用 bootstrap 95% 置信区间判断是否值得实盘。

阈值来源：docs 中 517 场 WDL 复盘分析（赔率 2.0-3.0、pmax 0.45-0.60、edge>=5%）。
这些条件只是"相对没那么差"，不构成稳赢或投注建议。

用法：
  python scripts/bet_candidate_monitor.py scan --from 2026-12-08 --to 2026-12-09
  python scripts/bet_candidate_monitor.py settle
  python scripts/bet_candidate_monitor.py report
  python scripts/bet_candidate_monitor.py all --from 2026-12-08 --to 2026-12-09

账本：docs/betting/virtual_bets.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sqlite3
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "odds.db"
LEDGER = ROOT / "docs" / "betting" / "virtual_bets.csv"

FIELDS = [
    "created_at", "match_id", "match_date", "league", "direction",
    "model_prob", "odds", "edge", "stake_pct", "status",
    "actual_wdl", "pnl_pct", "settled_at",
]

EXCLUDED_LEAGUES = {"英超", "西甲"}
DIRECTIONS = ["主胜", "平局", "客胜"]


def connect_ro() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _load_single(conn: sqlite3.Connection, ptype: str, latest: bool = False) -> dict:
    """每个 match_id 取最早（赛前锚点）或最新（收盘赔率）一条。"""
    order = "DESC" if latest else "ASC"
    out = {}
    for mid, pred, prob in conn.execute(
        f"SELECT match_id, prediction, probability FROM model_predictions "
        f"WHERE prediction_type=? ORDER BY id {order}", (ptype,)
    ):
        if mid not in out:
            out[mid] = (pred, prob)
    return out


def resolve_league(conn: sqlite3.Connection, match_id: str) -> str:
    row = conn.execute(
        "SELECT league FROM post_match_review WHERE match_id=?", (match_id,)
    ).fetchone()
    if row and row[0]:
        return row[0]

    # 回退：按日期 ±2 天 + 英文队名模糊匹配 odds500_match
    parts = match_id.split("_", 1)
    if len(parts) != 2:
        return "未知"
    date_s, teams = parts
    chunks = teams.rsplit("_", 1)
    if len(chunks) != 2:
        return "未知"
    home, away = chunks
    try:
        d = datetime.strptime(date_s, "%Y-%m-%d")
    except ValueError:
        return "未知"
    lo = (d - timedelta(days=2)).strftime("%Y-%m-%d")
    hi = (d + timedelta(days=2)).strftime("%Y-%m-%d")
    best, best_league = 0.0, "未知"
    for league, h, a in conn.execute(
        "SELECT league, home_team_en, away_team_en FROM odds500_match "
        "WHERE match_date BETWEEN ? AND ?", (lo, hi)
    ):
        score = SequenceMatcher(None, home, h or "").ratio() + \
                SequenceMatcher(None, away, a or "").ratio()
        if score > best:
            best, best_league = score, league or "未知"
    return best_league if best >= 1.2 else "未知"


def read_ledger() -> list[dict]:
    if not LEDGER.exists():
        return []
    with LEDGER.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_ledger(rows: list[dict]) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def cmd_scan(args: argparse.Namespace) -> None:
    conn = connect_ro()
    wh = _load_single(conn, "WDL_home")
    wd = _load_single(conn, "WDL_draw")
    wa = _load_single(conn, "WDL_away")
    odds_raw = _load_single(conn, "EV_odds_snapshot", latest=True)
    actual = _load_single(conn, "actual_wdl")
    dq_map = {
        r[0]: r[1]
        for r in conn.execute("SELECT match_id, data_quality_score FROM post_match_review")
    }

    rows = read_ledger()
    known = {r["match_id"] for r in rows}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    added = []

    for mid in sorted(set(wh) & set(wd) & set(wa) & set(odds_raw)):
        date_s = mid[:10]
        if not (args.date_from <= date_s <= args.date_to):
            continue
        try:
            close = json.loads(odds_raw[mid][0])["close"]
            ov = [float(close["win"]), float(close["draw"]), float(close["lose"])]
        except (KeyError, TypeError, ValueError):
            continue
        p = [wh[mid][1], wd[mid][1], wa[mid][1]]
        total = sum(p)
        if not total:
            continue
        p = [x / total for x in p]
        k = max(range(3), key=lambda i: p[i])
        if not (args.min_odds <= ov[k] <= args.max_odds):
            continue
        if not (args.min_prob <= p[k] <= args.max_prob):
            continue
        implied = [1 / x for x in ov]
        vig_sum = sum(implied)
        edge = p[k] - implied[k] / vig_sum
        if edge < args.min_edge:
            continue

        league = resolve_league(conn, mid)
        if league in EXCLUDED_LEAGUES:
            continue
        dq = dq_map.get(mid)
        if dq is not None and dq < args.min_dq:
            continue

        direction = DIRECTIONS[k]
        if mid in known:
            continue
        row = {
            "created_at": now,
            "match_id": mid,
            "match_date": date_s,
            "league": league,
            "direction": direction,
            "model_prob": round(p[k], 4),
            "odds": round(ov[k], 3),
            "edge": round(edge, 4),
            "stake_pct": args.unit,
            "status": "open",
            "actual_wdl": "",
            "pnl_pct": "",
            "settled_at": "",
        }
        if mid in actual:
            settle_row(row, actual[mid][0], args.unit)
        rows.append(row)
        known.add(mid)
        added.append(row)

    conn.close()
    write_ledger(rows)
    print(f"新增候选 {len(added)} 注 | 账本共 {len(rows)} 注 -> {LEDGER}")
    if added:
        print(f"{'日期':<12}{'联赛':<6}{'对阵':<40}{'方向':<5}{'概率':>6}{'赔率':>6}{'edge':>7}{'状态':>6}")
        for r in added:
            print(f"{r['match_date']:<12}{r['league']:<6}{r['match_id'][11:]:<40}"
                  f"{r['direction']:<5}{float(r['model_prob'])*100:>5.1f}%"
                  f"{float(r['odds']):>6.2f}{float(r['edge'])*100:>6.1f}%{r['status']:>6}")


def settle_row(row: dict, actual_wdl: str, unit: float) -> None:
    hit = row["direction"] == actual_wdl
    pnl = (float(row["odds"]) - 1) * unit if hit else -unit
    row["status"] = "settled"
    row["actual_wdl"] = actual_wdl
    row["pnl_pct"] = round(pnl, 4)
    row["settled_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _wdl(home: int, away: int) -> str:
    if home > away:
        return "主胜"
    if home < away:
        return "客胜"
    return "平局"


def settle_by_500(conn: sqlite3.Connection, match_id: str):
    """退路：用 500 赛果按英文队名模糊匹配结算（解决 EN/CN key 不一致）。"""
    try:
        d = datetime.strptime(match_id[:10], "%Y-%m-%d")
    except ValueError:
        return None
    chunks = match_id[11:].rsplit("_", 1)
    if len(chunks) != 2:
        return None
    home, away = chunks
    lo = (d - timedelta(days=2)).strftime("%Y-%m-%d")
    hi = (d + timedelta(days=2)).strftime("%Y-%m-%d")
    best, best_row = 0.0, None
    for h, a, hs, as_ in conn.execute(
        "SELECT home_team_en, away_team_en, home_score, away_score FROM odds500_match "
        "WHERE match_date BETWEEN ? AND ? AND status=5 "
        "AND home_score IS NOT NULL AND away_score IS NOT NULL", (lo, hi)
    ):
        score = SequenceMatcher(None, home, h or "").ratio() + \
                SequenceMatcher(None, away, a or "").ratio()
        if score > best:
            best, best_row = score, (hs, as_)
    if best >= 1.2 and best_row:
        return _wdl(int(best_row[0]), int(best_row[1]))
    return None


def cmd_settle(args: argparse.Namespace) -> None:
    conn = connect_ro()
    try:
        actual = _load_single(conn, "actual_wdl")
        for r in conn.execute("SELECT match_id, actual_wdl FROM post_match_review"):
            actual.setdefault(r[0], (r[1], 1.0))
    finally:
        conn.close()

    rows = read_ledger()
    n = 0
    with connect_ro() as conn:
        for row in rows:
            if row["status"] == "settled":
                continue
            got = actual.get(row["match_id"])
            wdl = got[0] if got and got[0] else settle_by_500(conn, row["match_id"])
            if wdl:
                settle_row(row, wdl, float(row["stake_pct"] or args.unit))
                n += 1
    write_ledger(rows)
    print(f"结算 {n} 注 | 未结算 {sum(1 for r in rows if r['status']=='open')} 注")


def _bootstrap_ci(pnls: list[float], iters: int = 5000, seed: int = 42):
    rng = random.Random(seed)
    n = len(pnls)
    out = []
    for _ in range(iters):
        out.append(sum(pnls[rng.randrange(n)] for _ in range(n)) / n)
    out.sort()
    return out[int(iters * 0.025)], out[int(iters * 0.975)]


def cmd_report(args: argparse.Namespace) -> None:
    rows = [r for r in read_ledger() if r["status"] == "settled"]
    open_n = sum(1 for r in read_ledger() if r["status"] == "open")
    if not rows:
        print(f"暂无已结算注单（未结算 {open_n} 注）")
        return
    pnls = [float(r["pnl_pct"]) for r in rows]
    n = len(pnls)
    hit = sum(1 for r in rows if r["direction"] == r["actual_wdl"]) / n
    roi = sum(pnls) / n
    lo, hi = _bootstrap_ci(pnls)
    print(f"已结算 {n} 注 | 未结算 {open_n} 注")
    print(f"命中率 {hit*100:.1f}% | ROI {roi*100:+.2f}% | 95%CI [{lo*100:+.2f}%, {hi*100:+.2f}%]")
    gate = "通过" if (n >= 100 and lo > 0) else "未通过（需 n>=100 且 CI 下界>0）"
    print(f"实盘门槛：{gate}")

    print("\n按联赛：")
    leagues = sorted({r["league"] for r in rows})
    for lg in leagues:
        xs = [float(r["pnl_pct"]) for r in rows if r["league"] == lg]
        h = sum(1 for r in rows if r["league"] == lg and r["direction"] == r["actual_wdl"]) / len(xs)
        print(f"  {lg:<4} n={len(xs):>3} 命中={h*100:>5.1f}% ROI={sum(xs)/len(xs)*100:+.1f}%")


def main() -> None:
    ap = argparse.ArgumentParser(description="只读候选清单 + 虚拟注单监控")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("scan", help="按日期区间扫描候选并写入账本")
    ps.add_argument("--from", dest="date_from", required=True)
    ps.add_argument("--to", dest="date_to", required=True)
    ps.add_argument("--unit", type=float, default=0.5, help="单注资金占比%%，默认0.5")
    ps.add_argument("--min-odds", type=float, default=2.0)
    ps.add_argument("--max-odds", type=float, default=3.0)
    ps.add_argument("--min-prob", type=float, default=0.45)
    ps.add_argument("--max-prob", type=float, default=0.60)
    ps.add_argument("--min-edge", type=float, default=0.05)
    ps.add_argument("--min-dq", type=float, default=0.8)
    ps.set_defaults(func=cmd_scan)

    pst = sub.add_parser("settle", help="用赛果结算未结算注单")
    pst.add_argument("--unit", type=float, default=0.5)
    pst.set_defaults(func=cmd_settle)

    pr = sub.add_parser("report", help="输出命中率/ROI/置信区间")
    pr.set_defaults(func=cmd_report)

    pa = sub.add_parser("all", help="scan + settle + report")
    pa.add_argument("--from", dest="date_from", required=True)
    pa.add_argument("--to", dest="date_to", required=True)
    pa.add_argument("--unit", type=float, default=0.5)
    pa.set_defaults(func=None)

    args = ap.parse_args()
    if args.cmd == "all":
        ns = argparse.Namespace(
            date_from=args.date_from, date_to=args.date_to, unit=args.unit,
            min_odds=2.0, max_odds=3.0, min_prob=0.45, max_prob=0.60,
            min_edge=0.05, min_dq=0.8,
        )
        cmd_scan(ns)
        cmd_settle(argparse.Namespace(unit=args.unit))
        cmd_report(argparse.Namespace())
    else:
        args.func(args)


if __name__ == "__main__":
    main()
