# -*- coding: utf-8 -*-
"""B2 专项校验：孤儿→canonical 后是否在 matches 中存在 + G2 新孤儿检测"""
import json
import re
import sqlite3
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ODDS_DB = PROJECT_DIR / "data" / "odds.db"

sys.path.insert(0, str(PROJECT_DIR / "scripts"))
from team_names import normalize_team_name

CN_RE = re.compile(r"[\u4e00-\u9fff]")


def split_key(mid):
    if not mid or len(mid) < 12 or mid[10:11] != "_":
        return None
    rest = mid[11:]
    if "_" not in rest:
        return None
    return mid[:10], *rest.split("_", 1)


def translate(key):
    sp = split_key(key)
    if not sp:
        return None
    d, h, a = sp
    eh, ea = normalize_team_name(h), normalize_team_name(a)
    if not eh or not ea:
        return None
    return f"{d}_{eh}_{ea}"


def main():
    conn = sqlite3.connect(str(ODDS_DB))
    matches_keys = set(r[0] for r in conn.execute("SELECT match_id FROM matches") if r[0])
    bridge = {r[0]: r[1] for r in conn.execute(
        "SELECT sh_match_id, matches_match_id FROM match_id_mapping "
        "WHERE sh_match_id IS NOT NULL AND matches_match_id IS NOT NULL")}

    # 取 G2 被删的 match_id（从 dryrun 报告或备份对比）
    # 简化：直接检测"孤儿中映射后仍不在 matches"的真断链
    tables = ["score_history", "wdl_history", "handicap_history",
              "total_goals_history", "odds_grid_snapshot", "model_predictions",
              "ab_test_log", "matches_archive", "match_lineups", "match_player_stats"]

    print("=" * 80)
    print("B2 孤儿→canonical 映射后是否在 matches 中存在")
    print("=" * 80)
    total_broken = 0
    for t in tables:
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
        if "match_id" not in cols:
            continue
        has_en = "match_id_en" in cols
        rows = conn.execute(f'SELECT DISTINCT match_id{", match_id_en" if has_en else ""} FROM "{t}"').fetchall()

        orphan = 0
        broken = 0  # 映射后仍不在 matches
        broken_sample = []
        for r in rows:
            mid = r[0]
            if not mid or not CN_RE.search(mid):
                continue
            if mid in matches_keys:
                continue
            orphan += 1
            # 尝试映射
            cand = r[1] if has_en and r[1] else None
            if not cand and mid in bridge:
                cand = bridge[mid]
            if not cand:
                cand = translate(mid)
            if cand and cand in matches_keys:
                continue  # 可修复孤儿
            broken += 1
            if len(broken_sample) < 5:
                broken_sample.append((mid, cand))
        total_broken += broken
        print(f"{t:<28} 孤儿去重={orphan:>7}  真断链(映射后仍不在matches)={broken:>7}")
        if broken_sample:
            for mid, cand in broken_sample:
                print(f"    {mid} -> {cand}")

    print(f"\n[汇总] 真断链总数 = {total_broken}")

    # G2 新孤儿检测：从备份恢复对比被删 match_id
    print("\n" + "=" * 80)
    print("G2 新孤儿检测：对比备份中被删的 match_id 是否被子表引用")
    print("=" * 80)
    backup = PROJECT_DIR / "backups" / "odds.db.pre_g2clear_20261020_180829.bak"
    if backup.exists():
        bconn = sqlite3.connect(str(backup))
        backup_matches = set(r[0] for r in bconn.execute("SELECT match_id FROM matches") if r[0])
        current_matches = matches_keys
        deleted_mids = backup_matches - current_matches  # G2 被删的 match_id
        added_mids = current_matches - backup_matches
        print(f"备份 matches: {len(backup_matches)} 键")
        print(f"当前 matches: {len(current_matches)} 键")
        print(f"G2 删除: {len(deleted_mids)} 键")
        print(f"G2 新增: {len(added_mids)} 键")

        # 检查被删的 match_id 是否被子表引用
        g2_orphan_total = 0
        for t in tables:
            cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
            if "match_id" not in cols:
                continue
            cnt = conn.execute(
                f'SELECT COUNT(*) FROM "{t}" WHERE match_id IN ({",".join("?"*len(deleted_mids))})',
                list(deleted_mids)
            ).fetchone()[0] if deleted_mids else 0
            if cnt:
                g2_orphan_total += cnt
                print(f"  {t:<28} 引用 G2 被删 match_id: {cnt} 行")
        print(f"\n[G2 新孤儿汇总] {g2_orphan_total} 行引用了 G2 已删除的 match_id")
        bconn.close()
    else:
        print(f"备份文件不存在: {backup}")

    conn.close()


if __name__ == "__main__":
    main()
