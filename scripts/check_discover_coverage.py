#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/check_discover_coverage.py — discover 覆盖率对账守卫（C-20261027-229 立项）

【判据】竞彩在售五联赛场次 vs discover 实际产出 odds500_match 场次
【缺口 > 0 → ALERT + 缺失清单】

昨天（2026-10-27）的教训：Sporttery 今日开售 3 场意甲，discover 产出 0 场。
原因：500.com 采集器从未挂链，odds500_match 意甲 10-27/28 全空。
这个缺口在中午就应该被自动检出，而不是用户 17:00 自己发现。

【设计】
1. 竞彩在售清单 = matches 表（竞彩 0a-5 采集）+ wdl_history（WDL 快照）
   简化：取 match_date 当日 + 后 3 天 status='未赛' 的五联赛
2. discover 产出清单 = odds500_match match_date 当日 + 后 3 天 status=1 的五联赛
3. 对账 = 竞彩在售 ∪ discover 产出（联集）→ 标红只在一边的

【纪律边界】本脚本只读 DB，不改 prediction_core，冻结期允许。
            竞彩 matches 表目前没有 sale_date 字段 → 暂时用 match_date 代开售日
            待 matches 表补 sale_date 后切换口径（C-229 挂账）

【用法】python scripts/check_discover_coverage.py [--offset 0] [--days 3]
  --offset 偏移天数（0=今日，1=明日开售日）
  --days   向后查几天（默认 3）
"""

import sqlite3, argparse, sys
from datetime import datetime, timedelta
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "odds.db"
FIVE_LEAGUES = {"英超", "西甲", "意甲", "德甲", "法甲"}

def get_range(offset=0, days=3):
    base = (datetime.now() + timedelta(days=offset)).date()
    return [str(base + timedelta(days=i)) for i in range(days)]

def fetch_jingcai_sales(conn, dates):
    """竞彩在售清单（用 matches 表 match_date 代开售日）"""
    date_ph = ','.join(['?'] * len(dates))
    lg_ph = ','.join(['?'] * len(FIVE_LEAGUES))
    rows = conn.execute(f"""
        SELECT match_id, home_team, away_team, league, match_date
        FROM matches
        WHERE match_date IN ({date_ph}) AND league IN ({lg_ph})
        ORDER BY match_date, league
    """, dates + list(FIVE_LEAGUES)).fetchall()
    return rows

def fetch_discover_output(conn, dates):
    """discover 实际产出清单（odds500_match status=1 未赛）"""
    date_ph = ','.join(['?'] * len(dates))
    lg_ph = ','.join(['?'] * len(FIVE_LEAGUES))
    rows = conn.execute(f"""
        SELECT fid, league, home_team_cn, away_team_cn, match_date, status
        FROM odds500_match
        WHERE match_date IN ({date_ph}) AND status = 1
          AND league IN ({lg_ph})
        ORDER BY match_date, league
    """, dates + list(FIVE_LEAGUES)).fetchall()
    return rows

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--offset', type=int, default=0)
    ap.add_argument('--days', type=int, default=3)
    args = ap.parse_args()

    dates = get_range(args.offset, args.days)
    print(f"=== discover 覆盖率对账 ===")
    print(f"时间窗口: {dates[0]} ~ {dates[-1]}")
    print(f"五联赛: {', '.join(sorted(FIVE_LEAGUES))}")

    if not DB.exists():
        print(f"❌ DB 不存在: {DB}")
        sys.exit(1)

    conn = sqlite3.connect(str(DB))

    jingcai = fetch_jingcai_sales(conn, dates)
    discover = fetch_discover_output(conn, dates)

    print(f"\n竞彩 matches 在售场次: {len(jingcai)}")
    print(f"discover odds500_match 产出: {len(discover)}")

    # 对账：按日期+联赛聚合，场次数用**归一化队名对集合**去重
    # C-20261028-231: matches 表存在中英双写（同一场比赛英文行 + 中文行并存），
    # 直接 COUNT(*) 会把一场算成两场 → 假缺口。用 normalize_team_name 把英文名
    # 归一到中文规范名后按 (home, away) 去重，才能得到真实场次数。
    from collections import defaultdict
    from feature_utils import normalize_team_name

    jc_pairs = defaultdict(set)
    for (mid, h, a, lg, md) in jingcai:
        jc_pairs[(md, lg)].add((normalize_team_name(h), normalize_team_name(a)))

    ds_pairs = defaultdict(set)
    for (fid, lg, hcn, acn, md, st) in discover:
        ds_pairs[(md, lg)].add((normalize_team_name(hcn), normalize_team_name(acn)))

    jc_by_date_league = {k: len(v) for k, v in jc_pairs.items()}
    ds_by_date_league = {k: len(v) for k, v in ds_pairs.items()}

    gaps = []
    all_keys = set(jc_by_date_league.keys()) | set(ds_by_date_league.keys())
    print(f"\n{'日期':<12} {'联赛':<6} {'竞彩':>5} {'discover':>8} {'缺口':>5} {'状态':>8}")
    print("-" * 55)
    for key in sorted(all_keys):
        md, lg = key
        jc = jc_by_date_league.get(key, 0)
        ds = ds_by_date_league.get(key, 0)
        gap = jc - ds  # 竞彩有但 discover 没有
        if gap > 0:
            status = "⚠️ ALERT"
            gaps.append((md, lg, gap))
        elif jc == 0 and ds > 0:
            status = "ℹ️ discover多"
        else:
            status = "✅ OK"
        print(f"  {md:<10} {lg:<6} {jc:>5} {ds:>8} {gap:>5} {status:>8}")

    print(f"\n=== 对账结果 ===")
    if gaps:
        print(f"⚠️  发现 {len(gaps)} 个缺口（竞彩在售但 discover 未产出）:")
        for md, lg, gap in gaps:
            print(f"    {md} {lg}: 竞彩 {jc_by_date_league.get((md,lg),0)} 场 vs discover {ds_by_date_league.get((md,lg),0)} 场 → 缺 {gap} 场")
        print(f"\n👉 缺失清单（精确到队，已按归一化队名去重）:")
        # C-20261028-231: 只列真正缺失的场次（归一化后在 discover 里找不到的），
        # 并对中英双写的同一场比赛去重
        seen_missing = set()
        for (mid, h, a, lg, md) in jingcai:
            pair = (normalize_team_name(h), normalize_team_name(a))
            if pair in ds_pairs.get((md, lg), set()):
                continue
            dedup_key = (md, lg, pair)
            if dedup_key in seen_missing:
                continue
            seen_missing.add(dedup_key)
            print(f"    竞彩: {md} {lg} {h} vs {a}")
        sys.exit(2)  # exit 2 = 有缺口
    else:
        print(f"✅ 对账通过：竞彩在售 vs discover 产出完全覆盖")
        sys.exit(0)

if __name__ == '__main__':
    main()
