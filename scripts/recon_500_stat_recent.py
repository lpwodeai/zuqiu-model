# -*- coding: utf-8 -*-
"""C-20261213-004: 500 赛后技术统计自动回补（滚动近 N 天，挂 20:00 主链 0a-8）。

背景
----
`odds500_match.status` 是赛前写入的；比赛赛后没有步骤重新枚举 getmatch 刷新它，
而 `final_500_collector` 仅在 `status == 5` 时才采 stat（L986）。结果：已完赛场次
的 `odds500_stat` 长期缺失，复盘报告技术统计表显示「未回补」。

本脚本执行 C-105 runbook 的自动化版：
  1) 找滚动窗口 [today-N, yesterday] 内「未标完赛 或 缺 stat」的场次；
  2) 按 (联赛, 轮次) 重新枚举 getmatch（刷新 status/比分）；
  3) 仅对 fresh status==5 且缺 stat 的场次复用 `collect_match(pages=['stat'])` 补采；
  4) 对受影响日期重生成复盘（`generate_post_match_report.py --date D --no-collect`），
     因为复盘是「已存在即跳过」的，不会因 stat 后到自动更新。

设计：幂等、非阻断、只写 `odds500_stat` 与刷新 `odds500_match` 赛程字段；
零模型/预测/特征/λ/阈值改动，不改任何 match_id。
"""
from __future__ import annotations

import argparse
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
SCRIPT_DIR = PROJECT_DIR / "scripts"
COLLECTION_DIR = PROJECT_DIR / "collection"
for _p in (str(SCRIPT_DIR), str(COLLECTION_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import final_500_collector as fc  # noqa: E402

LEAGUES = ("英超", "西甲", "意甲", "德甲", "法甲")


def _season(season_arg: str | None) -> str:
    if season_arg:
        return season_arg
    try:
        out = subprocess.check_output(
            [sys.executable, str(SCRIPT_DIR / "season_scope.py"), "--print"],
            text=True, cwd=str(PROJECT_DIR)).strip()
        if out:
            return out
    except Exception:  # noqa: BLE001
        pass
    return "26/27"


def _candidates(conn: sqlite3.Connection, since: str, until: str):
    ph = ",".join("?" * len(LEAGUES))
    # 只处理「已有复盘基线」的日期（复盘是 stat 的消费方）：
    # 无复盘日期的孤儿完赛场次交给 0a-6/0a-7 传播赛果→生成复盘→下一轮再补 stat，
    # 避免本步变成全量赛程状态刷新器、并避免把已完赛但无复盘的日期计入空窗噪音。
    sql = (
        "SELECT m.fid, m.league, m.round, m.match_date FROM odds500_match m "
        f"WHERE m.league IN ({ph}) AND m.match_date BETWEEN ? AND ? "
        "AND m.match_date IN ("
        "  SELECT DISTINCT match_date FROM post_match_review "
        "  WHERE match_date BETWEEN ? AND ?) "
        "AND (m.status != 5 OR NOT EXISTS "
        "     (SELECT 1 FROM odds500_stat s WHERE s.fid = m.fid))"
    )
    return conn.execute(sql, (*LEAGUES, since, until, since, until)).fetchall()


def main() -> int:
    ap = argparse.ArgumentParser(description="500 赛后技术统计滚动回补（C-105 runbook 自动化）")
    ap.add_argument("--days", type=int, default=3, help="回看窗口 [today-days, yesterday]，默认 3")
    ap.add_argument("--delay", type=float, default=0.8, help="请求间隔秒，默认 0.8")
    ap.add_argument("--season", type=str, default=None, help="赛季短格式，如 26/27（缺省自动推导）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不写库不重生成")
    ap.add_argument("--no-regen", action="store_true", help="只补 stat，不重生成复盘")
    args = ap.parse_args()

    conn = sqlite3.connect(str(fc.DB_PATH))
    conn.execute("PRAGMA busy_timeout=30000")

    today = date.today()
    since = (today - timedelta(days=args.days)).isoformat()
    until = (today - timedelta(days=1)).isoformat()

    cand = _candidates(conn, since, until)
    groups: dict[tuple[str, int], list[tuple[int, str]]] = {}
    for fid, league, rnd, mdate in cand:
        if rnd is None:
            continue
        groups.setdefault((league, int(rnd)), []).append((int(fid), str(mdate)))

    total_cand = sum(len(v) for v in groups.values())
    print(f"[0a-8] 窗口 {since}..{until}  候选 {total_cand} 场 / {len(groups)} 组(联赛,轮次)")

    if args.dry_run:
        season = _season(args.season)
        for (league, rnd), items in sorted(groups.items()):
            stid = fc.SEASONS.get(season, {}).get(league, (None, None))[0]
            print(f"  - {league} R{rnd}: {len(items)} 场  (stid={stid})")
        conn.close()
        return 0

    season = _season(args.season)
    client = fc.Client(delay=args.delay, cookies=str(fc.COOKIE_FILE))

    written = empty = notfin = skipped = err = 0
    affected: set[str] = set()
    for (league, rnd), items in sorted(groups.items()):
        stid = fc.SEASONS.get(season, {}).get(league, (None, None))[0]
        if not stid:
            print(f"  ! {league} R{rnd}: SEASONS 无 stid，跳过")
            continue
        fresh = fc.fetch_round_matches(client, stid, rnd)
        if not fresh:
            print(f"  ! {league} R{rnd}: getmatch 空/失败，跳过")
            continue
        by_fid = {}
        for it in fresh:
            try:
                by_fid[int(it.get("fid"))] = it
            except (TypeError, ValueError):
                continue
        for fid, mdate in items:
            it = by_fid.get(fid)
            if it is None:
                continue
            try:
                it["status"] = int(it["status"]) if it.get("status") is not None else None
            except (TypeError, ValueError):
                pass
            if it.get("status") != 5:
                notfin += 1
                continue
            try:
                mid = fc.build_match_id(conn, it)[0]
                if fc.is_already_collected(conn, fid, mid, True, ["stat"], stime=it.get("stime")):
                    skipped += 1
                    continue
                it["_round"] = rnd
                it["_stid"] = stid
                res = fc.collect_match(client, conn, it, season, league, ["stat"])
                if res.get("stat"):
                    written += 1
                    affected.add(mdate)
                else:
                    empty += 1
            except Exception as exc:  # noqa: BLE001
                err += 1
                print(f"  ! {league} R{rnd} fid={fid} 采集异常: {exc}")
        conn.commit()

    print(f"[0a-8] 新写入 stat={written}  空页={empty}  未完赛={notfin}  已采跳过={skipped}  异常={err}")

    regen = 0
    if written and not args.no_regen:
        for d in sorted(affected):
            try:
                subprocess.run(
                    [sys.executable, str(SCRIPT_DIR / "generate_post_match_report.py"),
                     "--date", d, "--no-collect"],
                    cwd=str(PROJECT_DIR), check=False,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                regen += 1
                print(f"  ↻ 已重生成复盘: {d}")
            except Exception as exc:  # noqa: BLE001
                print(f"  ! 重生成 {d} 失败: {exc}")
    print(f"[0a-8] 重生成复盘日期={regen}")

    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
