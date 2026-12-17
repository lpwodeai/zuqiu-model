# -*- coding: utf-8 -*-
"""B2 验证：G2 被删的 234 个 match_id 是否全部可映射到现存 canonical"""
import sqlite3
import sys
import re
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ODDS_DB = PROJECT_DIR / "data" / "odds.db"
BACKUP = PROJECT_DIR / "backups" / "odds.db.pre_g2clear_20261020_180829.bak"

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
    bconn = sqlite3.connect(str(BACKUP))

    backup_matches = set(r[0] for r in bconn.execute("SELECT match_id FROM matches") if r[0])
    current_matches = set(r[0] for r in conn.execute("SELECT match_id FROM matches") if r[0])
    deleted = backup_matches - current_matches

    bridge = {r[0]: r[1] for r in conn.execute(
        "SELECT sh_match_id, matches_match_id FROM match_id_mapping "
        "WHERE sh_match_id IS NOT NULL AND matches_match_id IS NOT NULL")}

    print(f"G2 删除 match_id: {len(deleted)} 个")
    print(f"{'被删 match_id':<50} {'映射结果':<50} {'在matches?':<8}")
    print("-" * 110)

    ok = 0
    fail = []
    for mid in sorted(deleted):
        # 尝试映射
        cand = None
        if mid in bridge:
            cand = bridge[mid]
        if not cand and CN_RE.search(mid):
            cand = translate(mid)
        in_matches = cand in current_matches if cand else False
        if in_matches:
            ok += 1
        else:
            fail.append((mid, cand, in_matches))
        if len(fail) <= 20:  # 只打印前 20 个失败
            print(f"{mid:<50} {str(cand):<50} {'✅' if in_matches else '❌'}")

    print(f"\n[结果] 可映射到现存 canonical: {ok}/{len(deleted)}")
    if fail:
        print(f"[失败] {len(fail)} 个无法映射到现存 matches:")
        for mid, cand, _ in fail[:10]:
            print(f"  {mid} -> {cand}")
    else:
        print("[全部通过] G2 被删键全部可映射到现存 canonical，迁移时自动修复")

    conn.close()
    bconn.close()


if __name__ == "__main__":
    main()
