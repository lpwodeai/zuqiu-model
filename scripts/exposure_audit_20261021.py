# -*- coding: utf-8 -*-
"""
敞口审计（C-20261021-176）：未来 4 天五大联赛 CN 名解析敞口（只读）
  - 主源 odds500_match：EN 缺失/含 CN 的行 -> team_names 解析能否救回
  - 兜底竞彩 matches：同口径
  - 输出：B1 会 skip 的场次（真实损失敞口）+ 已可救回清单
"""
import os
import sys
import io
import sqlite3

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))
from team_names import normalize_team_name as _resolve  # noqa: E402

DB = os.path.join(BASE, "data", "odds.db")
D0, D1 = "2026-10-21", "2026-10-24"
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)

def has_cn(s):
    return bool(s) and any("\u4e00" <= c <= "\u9fff" for c in s)

print(f"敞口窗口: {D0} ~ {D1}（五大联赛）\n")

print("[主源 odds500_match]")
rows = conn.execute(
    "SELECT league, match_date, home_team_cn, away_team_cn, home_team_en, away_team_en "
    "FROM odds500_match WHERE season='26/27' AND status=1 "
    "AND match_date BETWEEN ? AND ? AND league IN ('英超','西甲','意甲','德甲','法甲') "
    "ORDER BY match_date, league", (D0, D1)).fetchall()
print(f"  在售场次总数: {len(rows)}")
risky = 0
for lg, md, hcn, acn, hen, aen in rows:
    bad = [(n, e) for n, e in ((hcn, hen), (acn, aen))
           if not (e or "").strip() or has_cn(e)]
    if bad:
        risky += 1
        res = [(n, _resolve(n)) for n, _ in bad]
        ok = all(r[1] for r in res)
        print(f"  [敞口] {md} {lg} {hcn} vs {acn} | 坏字段 {bad} | 解析 {res} "
              f"{'-> 可救回' if ok else '-> B1 将 SKIP'}")
if risky == 0:
    print("  EN 字段完整，无敞口")

print("\n[兜底竞彩 matches]（未赛场次）")
rows = conn.execute(
    "SELECT match_id, match_type, match_date, home_team, away_team "
    "FROM matches WHERE match_date BETWEEN ? AND ? "
    "AND substr(match_type,1,2) IN ('英超','西甲','意甲','德甲','法甲') "
    "AND (actual_score IS NULL OR actual_score='') "
    "ORDER BY match_date, match_type", (D0, D1)).fetchall()
print(f"  未赛场次总数: {len(rows)}")
skip_n = 0
for mid, mtype, md, h, a in rows:
    rh, ra = _resolve(h), _resolve(a)
    if not rh or not ra:
        skip_n += 1
        print(f"  [B1-SKIP] {md} {mtype[:2]} {h} vs {a} -> 解析 ({rh}, {ra})")
print(f"  将被 B1 skip 的场次: {skip_n}")
conn.close()
print("\nEXIT=0")
