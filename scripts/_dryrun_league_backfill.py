# -*- coding: utf-8 -*-
"""league 回填 dry-run（只读）—— 口径核对三件套
① 13 行 NULL 的 match_id + odds500_match 查到什么 league
② post_match_review 现有 league 取值分布（口径基准）
③ 口径不一致的行 / 查不到来源的行 单列
"""
import sqlite3

DB = r'F:\zuqiu\五大联赛专属模型\五大联赛专属模型\data\odds.db'
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row

print('=' * 78)
print('② review 表现有 league 取值分布（口径基准）')
print('=' * 78)
for r in c.execute("SELECT league, COUNT(*) n FROM post_match_review GROUP BY league ORDER BY n DESC"):
    print('   %-12r %d' % (r[0], r[1]))

print()
print('=' * 78)
print('① 13 行 league IS NULL 明细 + 来源查找')
print('=' * 78)
nulls = c.execute(
    "SELECT match_id, match_date, home_team, away_team FROM post_match_review "
    "WHERE league IS NULL OR league='' ORDER BY match_date").fetchall()
print('NULL/空 league 行数:', len(nulls))
print()
hit, miss = [], []
for r in nulls:
    mid = r['match_id']
    # 路径1: match_id 直接命中 odds500_match
    src = None
    q = c.execute("SELECT league, home_team_cn, away_team_cn, match_date FROM odds500_match WHERE match_id=?",
                  (mid,)).fetchone()
    path = 'match_id'
    if not q:
        # 路径2: 中文队名 + 日期（±1天）
        q = c.execute(
            "SELECT league, home_team_cn, away_team_cn, match_date FROM odds500_match "
            "WHERE home_team_cn=? AND away_team_cn=? AND (match_date=? OR match_date=date(?, '+1 day') "
            "OR match_date=date(?, '-1 day')) LIMIT 1",
            (r['home_team'], r['away_team'], r['match_date'], r['match_date'], r['match_date'])).fetchone()
        path = 'team+date'
    if q:
        hit.append((mid, r['match_date'], r['home_team'], r['away_team'], q['league'], path))
    else:
        miss.append((mid, r['match_date'], r['home_team'], r['away_team']))

print('可查到来源: %d / %d' % (len(hit), len(nulls)))
for h in hit:
    print('   %-46s %s %-8s vs %-8s -> league=%r  [via %s]'
          % (h[0][:46], h[1], h[2], h[3], h[4], h[5]))
print()
print('查不到来源: %d' % len(miss))
for m in miss:
    print('   %-46s %s %s vs %s' % (m[0][:46], m[1], m[2], m[3]))

print()
print('=' * 78)
print('③ 口径一致性判定')
print('=' * 78)
existing = set(r[0] for r in c.execute(
    "SELECT DISTINCT league FROM post_match_review WHERE league IS NOT NULL AND league!=''"))
src_vals = set(h[4] for h in hit)
print('review 现有口径集合:', sorted(existing))
print('待回填来源值集合 :', sorted(src_vals))
bad = src_vals - existing
if not bad:
    print('  ✅ 完全一致，可直接幂等 UPDATE')
else:
    print('  ⚠️ 不一致值:', sorted(bad), '→ 需映射')
    for v in sorted(bad):
        q = c.execute("SELECT COUNT(*) FROM odds500_match WHERE league=?", (v,)).fetchone()[0]
        print('     %r 在 odds500_match 出现 %d 次' % (v, q))

print()
print('=' * 78)
print('附: odds500_match.league 全量取值（供对照）')
print('=' * 78)
for r in c.execute("SELECT league, COUNT(*) n FROM odds500_match GROUP BY league ORDER BY n DESC"):
    print('   %-12r %d' % (r[0], r[1]))
c.close()
