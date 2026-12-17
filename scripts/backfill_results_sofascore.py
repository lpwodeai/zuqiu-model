# -*- coding: utf-8 -*-
"""
SofaScore 赛果直补（建议 1 / C-20261102-008）
=============================================
背景：`odds500_match.status` 在完赛后不翻（仍为 1）、500 的 `home_score/away_score`
不回填，导致 `matches.actual_score` 空 → 结算缺口。竞彩赛果只覆盖竞彩在售场次，
500-only 场次无中文 canonical 源可传播（见 C-20261102-007 阶段 3 根因链）。
本脚本用 SofaScore 作为独立赛果源，**直接补分**（不是跨键传播；跨键传播归
`backfill_match_results_propagate.py`）。

五条设计条件（用户 2026-11-02 裁决）：
  ① **event_id 桥接**：只认 `fbref_match_mapping.odds_match_id → fbref_match_id`
     精确映射；**禁止**队名+日期模糊匹配（防补错场次）。无映射的场次只挂账不补。
  ② **dry-run 先行**：默认只打印「将补分场次 + 拟写比分」清单，`--apply` 才落库。
  ③ **有分才翻 status**：仅当 SofaScore 明确「已完赛 + 比分非空」才写
     `matches.actual_score` 与 `odds500_match.status=5`；拿不到核实比分一律保持
     原状并记入缺分挂账。
  ④ **幂等**：写库带 `actual_score IS NULL` 守卫，已有比分行跳过；重跑零变更。
  ⑤ 链上例行化（01:00 赛果链）：任何单场异常隔离、恒 exit 0、失败记账。

用法：
  python scripts/backfill_results_sofascore.py                 # dry-run
  python scripts/backfill_results_sofascore.py --apply         # 落库
  python scripts/backfill_results_sofascore.py --apply --limit 12
"""
import argparse
import logging
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "odds.db"
LEDGER_PATH = PROJECT_ROOT / "reports" / "result_backfill_sofascore_log.md"
FRESH_START = "2026-10-14"

# 来源侧表（C-20261102-009）：记录「哪一个源写了这个 match_id 的比分」，
# 供 backfill_match_results_propagate.py 做来源优先级（竞彩中文 > SofaScore > 500）
PROVENANCE_DDL = (
    "CREATE TABLE IF NOT EXISTS result_score_source ("
    " match_id TEXT PRIMARY KEY, source TEXT NOT NULL,"
    " score TEXT, noted_at TEXT)"
)

sys.path.insert(0, str(PROJECT_ROOT / "collection"))
from final_sofascore_collector import (  # noqa: E402
    CN_TZ,
    FINISHED_STATUS_TYPES,
    SofaScoreClient,
    fetch_event_detail,
)


# ---------- 基础工具 ----------

def build_logger(verbose: bool) -> logging.Logger:
    logger = logging.getLogger("result_backfill")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    logger.addHandler(h)
    logger.propagate = False
    return logger


def _derive_from_score(score: str) -> Tuple[Optional[str], Optional[int]]:
    """比分 → (actual_wdl, actual_total_goals)。与 propagate 脚本同口径。"""
    if not score or ":" not in score:
        return None, None
    try:
        h, a = map(int, score.split(":"))
        return ("胜" if h > a else ("平" if h == a else "负")), h + a
    except Exception:
        return None, None


def _actual_handicap(handicap: Any, score: str) -> str:
    """与 sporttery_collector.compute_actual_handicap 同逻辑。"""
    if handicap is None or not score or ":" not in score:
        return ""
    try:
        h, a = map(int, score.split(":"))
        h_adj = h + float(handicap)
        sign = "+" if float(handicap) > 0 else ""
        hstr = f"({sign}{int(handicap)})"
        if h_adj > a:
            return f"{hstr}胜"
        if h_adj == a:
            return f"{hstr}平"
        return f"{hstr}负"
    except Exception:
        return ""


def _days(d1: str, d2: str) -> int:
    return abs((datetime.strptime(d1, "%Y-%m-%d") - datetime.strptime(d2, "%Y-%m-%d")).days)


# ---------- 来源标记（供跨键传播判定优先级） ----------

def _ensure_provenance_table(conn: sqlite3.Connection) -> None:
    conn.execute(PROVENANCE_DDL)
    conn.commit()


def _record_provenance(cur: sqlite3.Cursor, match_id: str, score: str, now: str) -> None:
    """标记该 match_id 的比分由 SofaScore 核实写入。"""
    cur.execute(
        "INSERT OR REPLACE INTO result_score_source(match_id, source, score, noted_at)"
        " VALUES (?, 'sofascore', ?, ?)",
        (match_id, score, now),
    )


# ---------- ① event_id 桥接（精确映射，禁模糊） ----------

def resolve_mapping(conn: sqlite3.Connection, match_id: str) -> Optional[sqlite3.Row]:
    """仅精确映射：odds_match_id → (fbref_match_id, match_date[北京日])。

    无精确命中返回 None（**不做**队名/日期模糊回退），由调用方挂账。
    """
    return conn.execute(
        "SELECT fbref_match_id, match_date"
        " FROM fbref_match_mapping WHERE odds_match_id=? AND fbref_match_id IS NOT NULL"
        " AND fbref_match_id != ''",
        (match_id,),
    ).fetchone()


# ---------- ③ 核实比分（已完赛 + 比分非空） ----------

def fetch_verified_score(
    client: SofaScoreClient, event_id: str, logger: logging.Logger
) -> Tuple[Optional[str], Optional[str], str]:
    """返回 (score, event_date_cn, reason)。score 为 None 时 reason 说明原因。"""
    detail = fetch_event_detail(client, event_id, logger)
    if not detail:
        return None, None, "event detail 接口无数据"

    status_obj = detail.get("status") or {}
    status_type = str(status_obj.get("type", "")).lower()
    status_code = status_obj.get("code")
    if status_type not in FINISHED_STATUS_TYPES and status_code != 100:
        return None, None, f"未完赛(status={status_type}/{status_code})"

    hs = (detail.get("homeScore") or {}).get("current")
    as_ = (detail.get("awayScore") or {}).get("current")
    if hs is None or as_ is None:
        return None, None, "已完赛但无比分"

    event_date = None
    ts = detail.get("startTimestamp")
    if ts:
        event_date = datetime.fromtimestamp(ts, tz=CN_TZ).strftime("%Y-%m-%d")
    return f"{hs}:{as_}", event_date, "ok"


# ---------- 主流程 ----------

def collect_gaps(conn: sqlite3.Connection, start: str, end: str) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT match_id, match_date, home_team, away_team, handicap, league"
        " FROM matches"
        " WHERE (actual_score IS NULL OR actual_score = '')"
        "   AND match_date >= ? AND match_date <= ?"
        " ORDER BY match_date, match_id",
        (start, end),
    ).fetchall()


def main() -> int:
    ap = argparse.ArgumentParser(description="SofaScore 赛果直补（event_id 桥接 + dry-run + 幂等）")
    ap.add_argument("--apply", action="store_true", help="实际落库（默认 dry-run）")
    ap.add_argument("--start-date", default=FRESH_START, help=f"起（含），默认 {FRESH_START}")
    ap.add_argument("--end-date", default=None, help="止（含），默认昨天")
    ap.add_argument("--limit", type=int, default=0, help="本次最多处理场次（0=不限）")
    ap.add_argument("--max-date-drift", type=int, default=1, help="event 北京日与 mapping 日期最大偏差（天）")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    logger = build_logger(args.verbose)
    today = date.today()
    end = args.end_date or (today - timedelta(days=1)).strftime("%Y-%m-%d")
    if end >= today.strftime("%Y-%m-%d"):
        end = (today - timedelta(days=1)).strftime("%Y-%m-%d")

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    if args.apply:
        _ensure_provenance_table(conn)

    gaps = collect_gaps(conn, args.start_date, end)
    logger.info(f"缺口行 {len(gaps)}（窗口 {args.start_date} ~ {end}）")

    no_map: List[sqlite3.Row] = []
    plans: List[Dict[str, Any]] = []
    skipped: List[Tuple[sqlite3.Row, str]] = []

    client = SofaScoreClient(logger)
    processed = 0
    consec_fail = 0
    try:
        for row in gaps:
            if args.limit and processed >= args.limit:
                break
            # 通道失效整批中止：连续 3 场 403 challenge 且尚无成功 → 后续不再空打
            if consec_fail >= 3 and getattr(client, "challenge_detected", False):
                skipped.append((row, "SofaScore 通道失效（403），本批中止"))
                continue
            processed += 1
            mp = resolve_mapping(conn, row["match_id"])
            if not mp:
                no_map.append(row)          # ① 无精确桥接 → 挂账，绝不模糊补
                continue

            event_id = str(mp["fbref_match_id"])
            try:
                score, event_date, reason = fetch_verified_score(client, event_id, logger)
            except Exception as exc:        # ⑤ 单场异常隔离
                skipped.append((row, f"采集异常 {type(exc).__name__}: {exc}"))
                consec_fail += 1
                continue

            if not score:
                if reason == "event detail 接口无数据" and getattr(client, "challenge_detected", False):
                    reason = "SofaScore 403 challenge（cookie/CDP 通道失效，需人工续期）"
                skipped.append((row, reason))
                consec_fail += 1
                continue
            consec_fail = 0

            # 日期护栏（mapping 北京日 vs event 北京日），超出则拒写
            if event_date and _days(event_date, mp["match_date"]) > args.max_date_drift:
                skipped.append((row, f"日期不一致 mapping={mp['match_date']} event={event_date}"))
                continue

            plans.append({"row": row, "event_id": event_id, "score": score,
                          "event_date": event_date, "mapping_date": mp["match_date"]})
    finally:
        try:
            client.close()
        except Exception:
            pass

    # ---------- ② dry-run 清单 ----------
    print("\n" + "=" * 78)
    print(f"{'将补分' if args.apply else '[dry-run] 拟补分'} {len(plans)} 场")
    print("=" * 78)
    for p in plans:
        r = p["row"]
        print(f"  {r['match_id']}  event={p['event_id']}  拟写 {p['score']}"
              f"  (mapping={p['mapping_date']} event={p['event_date']})")

    if no_map:
        print(f"\n无 event_id 桥接（挂账，不补）{len(no_map)} 场：")
        for r in no_map:
            print(f"  {r['match_id']}")
    if skipped:
        print(f"\n跳过 {len(skipped)} 场：")
        for r, reason in skipped:
            print(f"  {r['match_id']}  {reason}")

    applied = 0
    applied_500 = 0
    if args.apply and plans:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = conn.cursor()
        for p in plans:
            r = p["row"]
            score = p["score"]
            wdl, total = _derive_from_score(score)
            ahcp = _actual_handicap(r["handicap"], score)
            # ④ 幂等守卫：只写空赛果行
            cur.execute(
                "UPDATE matches SET actual_score=?, actual_wdl=?, actual_total_goals=?,"
                " actual_handicap=?, updated_at=? WHERE match_id=?"
                " AND (actual_score IS NULL OR actual_score = '')",
                (score, wdl, total, ahcp, now, r["match_id"]),
            )
            applied += cur.rowcount
            if cur.rowcount:
                # 来源标记：SofaScore 核实比分写入了该 match_id
                _record_provenance(cur, r["match_id"], score, now)
            # ③ 有核实比分才翻 500 status=5（同键 match_id，不覆盖已有比分）
            cur.execute(
                "UPDATE odds500_match SET home_score=?, away_score=?, status=5"
                " WHERE match_id=? AND home_score IS NULL AND away_score IS NULL",
                tuple(map(int, score.split(":"))) + (r["match_id"],),
            )
            applied_500 += cur.rowcount
        conn.commit()
        print(f"\n[apply] matches 更新 {applied} 行，odds500_match 翻 status=5 {applied_500} 行")

        # 幂等验证：重跑应零变更
        remain = [r["match_id"] for r in collect_gaps(conn, args.start_date, end)]
        print(f"[idempotent] 窗口剩余缺口 {len(remain)} 行（重跑不会二次变更）")

    write_ledger(args, plans, no_map, skipped, applied, applied_500)
    conn.close()
    return 0     # ⑤ 非致命：恒 exit 0


def write_ledger(args, plans, no_map, skipped, applied, applied_500) -> None:
    """失败/缺分记账（幂等追加，每轮一节）。"""
    try:
        LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
        mode = "dry-run" if not args.apply else "apply"
        lines = [f"\n## {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} · {mode}"
                 f" · 窗口 {args.start_date}~{args.end_date or 'yesterday'}\n",
                 f"- 拟补/已补：{len(plans)} 场（matches {applied} 行 / 500 status {applied_500} 行）",
                 f"- 缺 event_id 桥接（挂账）：{len(no_map)} 场",
                 f"- 跳过：{len(skipped)} 场"]
        if plans:
            lines.append("\n| match_id | event_id | 比分 |")
            lines.append("|---|---|---|")
            lines += [f"| {p['row']['match_id']} | {p['event_id']} | {p['score']} |" for p in plans]
        if no_map:
            lines.append("\n挂账（无精确映射，不补）：")
            lines += [f"- {r['match_id']}" for r in no_map]
        if skipped:
            lines.append("\n跳过原因：")
            lines += [f"- {r['match_id']}：{reason}" for r, reason in skipped]
        with open(LEDGER_PATH, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass    # 记账失败不影响主流程


if __name__ == "__main__":
    sys.exit(main())
