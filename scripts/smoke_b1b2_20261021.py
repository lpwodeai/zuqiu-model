# -*- coding: utf-8 -*-
"""
B 冒烟（C-20261021-176）：B1/B2 修复行为验证（只读，不写库）
  1. discover_matches 2026-10-20~10-23 西甲：莱万特场 EN 解析应为 canonical
  2. 全量行扫尾：EN 字段零 CN 残留 + skip 台账
  3. B2 查重：幻影键 make_match_id 应命中既有 EN 身份（自愈路径）
"""
import os
import sys
import io
import sqlite3

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))

DB = os.path.join(BASE, "data", "odds.db")

import generate_unified_report as gur  # noqa: E402
from prediction_db_writer import make_match_id, _find_duplicate_match_row  # noqa: E402

fails = []

# ---- 1+2. discover 链行为 ----
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
ms = gur.discover_matches(conn, "2026-10-20", "2026-10-23", leagues=["西甲"])
lev = [m for m in ms if "Levante" in m["home_team_en"] or "莱万特" in m["home_team_en"]]
print(f"[1] discover 窗口 10-20~10-23 西甲: {len(ms)} 场，莱万特相关 {len(lev)} 场")
for m in lev:
    print(f"    match_date={m['match_date']} en=({m['home_team_en']} vs {m['away_team_en']}) "
          f"cn=({m['home_team_cn']} vs {m['away_team_cn']}) fallback={m.get('_sporttery_fallback')}")
if not lev:
    fails.append("莱万特场未被 discover 发现（B1 skip 过度？需查敞口）")
else:
    for m in lev:
        for k in ("home_team_en", "away_team_en"):
            if any("\u4e00" <= c <= "\u9fff" for c in m[k]):
                fails.append(f"EN 字段仍有 CN: {m[k]}")

cn_left = [(m["match_date"], m["home_team_en"], m["away_team_en"]) for m in ms
           if any("\u4e00" <= c <= "\u9fff" for c in (m["home_team_en"] or "")
                  + (m["away_team_en"] or ""))]
print(f"[2] 窗口内 EN 字段 CN 残留: {len(cn_left)} 行 {cn_left[:3]}")
if cn_left:
    fails.append(f"EN 字段 CN 残留 {len(cn_left)} 行")
print(f"[2] skip 台账: {gur._DISCOVER_SKIPS}")

# ---- 3. B2 查重自愈 ----
pred = {"matchDate": "2026-10-22", "homeTeam": "莱万特", "awayTeam": "毕尔巴鄂",
        "league": "西甲"}
ph_key = make_match_id(pred["matchDate"], pred["homeTeam"], pred["awayTeam"])
hit = _find_duplicate_match_row(conn, pred, ph_key)
print(f"[3] B2 查重: 幻影键 {ph_key!r} -> 命中 {hit!r}")
if hit != "2026-10-22_Levante UD_Athletic Club":
    fails.append(f"B2 查重未命中 EN 身份（got {hit}）")

# 同键已存在场景（幂等，不判重）
hit2 = _find_duplicate_match_row(conn, pred, "2026-10-22_Levante UD_Athletic Club")
print(f"[3] B2 幂等: EN 键自身 -> {hit2!r}（应为 None）")
if hit2 is not None:
    fails.append("B2 同键误判为重复")

conn.close()
print()
if fails:
    print("冒烟判定: FAIL")
    for f in fails:
        print(f"  - {f}")
    sys.exit(1)
print("冒烟判定: PASS —— B1 discover 解析 canonical EN + B2 查重自愈均按规格工作")
