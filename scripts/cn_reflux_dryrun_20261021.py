# -*- coding: utf-8 -*-
"""
A1 dry-run（只读）：莱万特 CN 回流事故全表扫描
================================================
事故背景（C-20261021-176）：
  2026-10-21 午间批（12:07）+ 神秘写者（11:17）以 CN 键写入同一 fixture 的两支键：
    - 2026-10-22_莱万特_毕尔巴鄂      （午间批 discover_matches 升班马 EN 名缺失回退）
    - 2026-10-21_莱万特_毕尔巴鄂      （11:17 写者，竞彩销售日前缀约定）
  合法身份 = EN 键 2026-10-22_Levante UD_Athletic Club（created 10-20 13:19:40）

本脚本只读，产出：将删/将迁清单 + UNIQUE 碰撞预检 + jsonl 盘点 + 敞口计数。
"""
import sqlite3
import glob
import os
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(PROJECT, "data", "odds.db")
CUTOFF = "2026-10-20 22:20:00"

TABLES = [
    "matches", "wdl_history", "total_goals_history", "score_history",
    "handicap_history", "model_predictions", "matches_archive",
    "ab_test_log", "prematch_data_quality", "odds_grid_snapshot",
    "post_match_review", "match_lineups", "match_player_stats",
]
# 两支幻影键（精确匹配；历史赛季 CN 键为合法存量，不在本次手术范围）
PATTERNS = ["2026-10-22_莱万特_毕尔巴鄂", "2026-10-21_莱万特_毕尔巴鄂"]
EN_KEY = "2026-10-22_Levante UD_Athletic Club"

CELL_W = 70


def trunc(v):
    s = str(v)
    return s if len(s) <= CELL_W else s[:CELL_W - 3] + "..."


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    print(f"库: {DB}（只读 dry-run）")
    print(f"CUTOFF = {CUTOFF}；合法 EN 键 = {EN_KEY}")

    plan = {"DELETE": [], "MIGRATE": [], "KEEP_JSONL": []}

    for t in TABLES:
        print(f"\n{'=' * 78}\n[{t}]")
        try:
            cols = [d[1] for d in cur.execute(f"PRAGMA table_info({t})").fetchall()]
            rows = cur.execute(
                f"SELECT * FROM {t} WHERE match_id IN (?, ?)",
                PATTERNS).fetchall()
        except Exception as e:
            print(f"  [skip] {e}")
            continue
        if not rows:
            # EN 补集也查一下，确认合法身份在各表的存在性
            try:
                en_n = cur.execute(
                    f"SELECT COUNT(*) FROM {t} WHERE match_id=?", (EN_KEY,)).fetchone()[0]
                print(f"  CN 键 0 行 | EN 键 {en_n} 行")
            except Exception:
                print("  CN 键 0 行")
            continue

        print(f"  CN 键 {len(rows)} 行 | 列: {','.join(cols)}")
        for r in rows:
            d = {k: trunc(r[k]) for k in r.keys()}
            print(f"    - {d}")
            mid = r["match_id"]
            ts = d.get("timestamp") or d.get("created_at") or "?"
            if mid.startswith("2026-10-22_莱万特") or mid.startswith("2026-10-21_莱万特"):
                plan["DELETE" if t in ("matches", "model_predictions", "prematch_data_quality") else "MIGRATE"].append((t, mid, ts))

        # 敞口：本表近期（>= 2026-10-20 前缀）任意 CN 键行数
        try:
            n = cur.execute(
                f"SELECT COUNT(*) FROM {t} WHERE match_id GLOB '*[一-鿿]*' "
                f"AND substr(match_id,1,10) >= '2026-10-20'").fetchone()[0]
            print(f"  [敞口] 近期(>=2026-10-20) CN 键总行数: {n}")
        except Exception as e:
            print(f"  [敞口-skip] {e}")

        try:
            en_n = cur.execute(
                f"SELECT COUNT(*) FROM {t} WHERE match_id=?", (EN_KEY,)).fetchone()[0]
            print(f"  EN 键行数: {en_n}")
        except Exception:
            pass

    # ---- sofascore_team_features（match_id_cn 列）----
    print(f"\n{'=' * 78}\n[sofascore_team_features] (match_id_cn)")
    try:
        rows = cur.execute(
            "SELECT * FROM sofascore_team_features WHERE match_id_cn IN (?, ?)",
            PATTERNS).fetchall()
        print(f"  CN 匹配 {len(rows)} 行")
        for r in rows[:5]:
            print(f"    - {dict(r)}")
    except Exception as e:
        print(f"  [skip] {e}")

    # ---- UNIQUE 碰撞预检：wdl_history / handicap_history ----
    print(f"\n{'=' * 78}\n[UNIQUE 碰撞预检]")
    for t, keycol in [("wdl_history", "match_id"), ("handicap_history", "match_id")]:
        idxs = cur.execute(f"PRAGMA index_list({t})").fetchall()
        for ix in idxs:
            name, uniq = ix[1], ix[2]
            icols = [r[2] for r in cur.execute(f"PRAGMA index_info({name})")]
            print(f"  {t}.{name} unique={uniq} cols={icols}")
        print(f"  --- {t} EN 键现存行（迁移落点）---")
        for r in cur.execute(
                f"SELECT * FROM {t} WHERE match_id=? ORDER BY timestamp", (EN_KEY,)):
            print(f"    EN: {dict(r)}")

    # ---- model_predictions 全口径分组 ----
    print(f"\n{'=' * 78}\n[model_predictions 全口径]")
    try:
        for r in cur.execute(
                "SELECT prediction_type, COUNT(*) AS n, MIN(timestamp) AS t0, MAX(timestamp) AS t1 "
                "FROM model_predictions WHERE match_id IN (?, ?) "
                "GROUP BY prediction_type", PATTERNS):
            print(f"    {r['prediction_type']}: {r['n']} 行 @ {r['t0']} ~ {r['t1']}")
    except Exception as e:
        print(f"  [skip] {e}")

    # ---- matches 双行对比（B2 查重四元组依据）----
    print(f"\n{'=' * 78}\n[matches 双行对比]")
    for r in cur.execute(
            "SELECT * FROM matches WHERE match_id IN (?, ?)",
            (EN_KEY, "2026-10-22_莱万特_毕尔巴鄂")):
        print(f"    {dict(r)}")

    # ---- 影子 jsonl 盘点（append-only，不动，仅计数）----
    print(f"\n{'=' * 78}\n[影子 jsonl 盘点]")
    for f in sorted(glob.glob(os.path.join(PROJECT, "reports", "*.jsonl"))):
        cnt, samples = 0, []
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh, 1):
                    if "莱万特" in line or "毕尔巴鄂" in line:
                        cnt += 1
                        if len(samples) < 2:
                            samples.append((i, trunc(line.strip(), ) if callable(trunc) else line.strip()[:CELL_W]))
        except Exception as e:
            print(f"  [read-err] {os.path.basename(f)}: {e}")
            continue
        if cnt:
            print(f"  {os.path.basename(f)}: {cnt} 行含莱万特/毕尔巴鄂")
            for i, s in samples:
                print(f"    L{i}: {s}")
            plan["KEEP_JSONL"].append((os.path.basename(f), cnt))
    if not plan["KEEP_JSONL"]:
        print("  （无命中）")

    # ---- 汇总 ----
    print(f"\n{'=' * 78}\n[手术清单汇总]")
    print("DELETE（幻影身份/降级运行产物）:")
    for x in plan["DELETE"]:
        print(f"  - {x}")
    print("MIGRATE（真实赔率观测，键迁移 2026-10-21_莱万特_毕尔巴鄂 -> EN_KEY）:")
    for x in plan["MIGRATE"]:
        print(f"  - {x}")
    print("KEEP_JSONL（append-only 不动，统计端桥接归一）:")
    for x in plan["KEEP_JSONL"]:
        print(f"  - {x}")

    conn.close()
    print("\nEXIT=0（dry-run 完成，未做任何写入）")


if __name__ == "__main__":
    main()
