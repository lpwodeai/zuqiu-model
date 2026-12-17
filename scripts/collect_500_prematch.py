# -*- coding: utf-8 -*-
"""500.com 赛前补采（投注分析 touzhu + 百家欧指 ouzhi）——生产链 0a-pre 步骤

C-20261101-006 冻结豁免裁决（用户裁决）：本步骤属 C-224 批 2 冻结项
「500 五联赛挂 2030 链 = 输入变化类」的显式豁免落地。豁免定性：
  - P1-11 共识 10 维特征（odds_consensus_features ⋈ odds500_ouzhi_summary）经
    prediction_core build_all_features(consensus_odds=True) 直进实时 WDL 特征向量，
    25h 陈旧 avg_live 是特征语义缺陷，forward-only 日采是修复语义的最小动作；
  - 与 C-224 冻结的「全量补跑（重写历史特征矩阵）」伤害等级不同：本步零历史改动。

范围护栏（写死，不得扩）：
  1) forward-only：仅采 match_date >= 今天的未开赛场次，禁止任何历史回填；
  2) 窗口上限 --days 2、联赛默认五大联赛；
  3) 不改写 odds500_match 赛程行（赛程表日常维护缺口挂账批 2）；
  4) 非致命：单场异常隔离，脚本恒 exit 0，不进 $fatalSteps；
  5) 记账：本步每日首跑起新预测行属 500-regime「日常期」epoch
     （三代际分段定义见 change_log C-20261101-006，C-013 批 2 / Plan 3 评估必须按段切分）。

背景 C-20261101-005：2026-11-01 实测 12 场 odds500_* fetched_at 全部停在 10-31 18:3x
（落后约 25 小时），报告 §八 百家欧指 / §九 投注热度 用的是隔夜数据。

用法：
  python scripts/collect_500_prematch.py --start-date 2026-11-01 --days 2
  python scripts/collect_500_prematch.py --start-date 2026-11-01 --days 2 --dry-run
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "collection"))

import final_500_collector as fc

DEFAULT_LEAGUES = "英超,西甲,意甲,德甲,法甲"


def _kickoff(match_date, match_time):
    """odds500_match 的 match_date(YYYY-MM-DD) + match_time(HH:MM) → naive 本地时间。"""
    try:
        d = str(match_date)[:10]
        m = re.search(r"(\d{1,2}):(\d{2})", str(match_time) or "")
        if not m:
            return None
        return datetime.strptime(d, "%Y-%m-%d").replace(
            hour=int(m.group(1)), minute=int(m.group(2)))
    except Exception:
        return None


def _fresh_minutes(fetched_at):
    if not fetched_at:
        return None
    try:
        return (datetime.now() - datetime.fromisoformat(str(fetched_at))).total_seconds() / 60.0
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="500.com 赛前补采（投注分析+百家欧指）")
    ap.add_argument("--start-date", default=datetime.now().strftime("%Y-%m-%d"),
                    help="窗口起始日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--days", type=int, default=2, help="窗口天数（默认 2，与报告 --days 一致）")
    ap.add_argument("--leagues", default=DEFAULT_LEAGUES, help="联赛过滤，逗号分隔")
    ap.add_argument("--skip-fresh-minutes", type=int, default=0,
                    help="欧指 fetched_at 距今小于 N 分钟则跳过（默认 0=不跳过）")
    ap.add_argument("--limit", type=int, default=0, help="最多采多少场（0=不限）")
    ap.add_argument("--delay", type=float, default=0.5, help="请求间隔秒")
    ap.add_argument("--dry-run", action="store_true", help="只打印待采清单，不发请求")
    args = ap.parse_args()

    # C-20261101-006 范围护栏①：odds500_betting/ouzhi_summary 以 fid 为主键单行覆盖写，
    # 回填历史日期会抹掉历史 as-of 快照（500-regime 记账被静默重写）——硬拒绝，无逃生口。
    _today = datetime.now().strftime("%Y-%m-%d")
    if args.start_date < _today:
        print("[拒绝] --start-date %s 早于今天 %s：本脚本 forward-only，禁止历史回填"
              "（历史回填属 C-224 批 2 全量补跑范畴，等 C-013 裁决）" % (args.start_date, _today))
        return 2

    start = args.start_date
    end = (datetime.strptime(start, "%Y-%m-%d") + timedelta(days=args.days - 1)).strftime("%Y-%m-%d")
    leagues = [x.strip() for x in args.leagues.split(",") if x.strip()]

    conn = sqlite3.connect(str(fc.DB_PATH))
    conn.execute("PRAGMA busy_timeout=30000")
    fc.create_tables(conn)

    ph = ",".join("?" * len(leagues))
    rows = conn.execute(
        "SELECT fid, match_id, home_team_cn, away_team_cn, match_date, match_time, league "
        "FROM odds500_match "
        "WHERE status=1 AND SUBSTR(match_date,1,10)>=? AND SUBSTR(match_date,1,10)<=? "
        f"AND league IN ({ph}) "
        "ORDER BY match_date, match_time",
        [start, end] + leagues,
    ).fetchall()

    now = datetime.now()
    targets = []
    for fid, match_id, home, away, md, mt, lg in rows:
        ko = _kickoff(md, mt)
        if ko is not None and ko <= now:
            print("[跳过] %s vs %s 已到开球时间（%s %s）" % (home, away, md, mt))
            continue
        if args.skip_fresh_minutes > 0:
            fr = conn.execute("SELECT fetched_at FROM odds500_ouzhi_summary WHERE fid=?", (fid,)).fetchone()
            age = _fresh_minutes(fr[0]) if fr else None
            if age is not None and age < args.skip_fresh_minutes:
                print("[跳过] %s vs %s 欧指 %.1f 分钟前已采" % (home, away, age))
                continue
        targets.append((fid, match_id, home, away, lg, md, mt))

    if args.limit > 0:
        targets = targets[:args.limit]

    print("窗口 %s ~ %s | 未开赛场次 %s 场 | 待采 %d 场 | dry_run=%s" % (
        start, end, len(rows), len(targets), args.dry_run))
    if args.dry_run:
        for fid, match_id, home, away, lg, md, mt in targets:
            print("  %s %s %s  %s vs %s  (%s)" % (md, mt, lg, home, away, match_id))
        conn.close()
        return 0

    client = fc.Client(delay=args.delay)
    ok_bet = ok_oz = failed = 0
    for fid, match_id, home, away, lg, md, mt in targets:
        print("\n[%s] %s %s %s vs %s (%s)" % (fid, md, mt, home, away, lg))
        try:
            r1 = client.get(fc.FENXI_URL.format(page="touzhu", fid=fid),
                            referer="https://odds.500.com/fenxi/")
            bet = fc.parse_touzhu(BeautifulSoup(r1.text, "html.parser")) if r1.status_code == 200 else None
            r2 = client.get(fc.FENXI_URL.format(page="ouzhi", fid=fid),
                            referer="https://odds.500.com/fenxi/")
            oz = fc.parse_ouzhi(BeautifulSoup(r2.text, "html.parser")) if r2.status_code == 200 else None
        except Exception as e:
            failed += 1
            print("  异常隔离: %s: %s" % (type(e).__name__, e))
            continue
        if bet:
            fc.write_betting(conn, fid, match_id, bet)
            ok_bet += 1
        if oz:
            fc.write_ouzhi(conn, fid, match_id, oz)
            ok_oz += 1
        if not bet or not oz:
            failed += 1
        conn.commit()
        print("  投注=%s 欧指=%s (http %s/%s)" % (
            "已写" if bet else "无数据", "已写" if oz else "无数据", r1.status_code, r2.status_code))

    conn.close()
    print("\n完成: 投注 %d | 欧指 %d | 异常 %d | 目标 %d" % (ok_bet, ok_oz, failed, len(targets)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
