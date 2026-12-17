# -*- coding: utf-8 -*-
"""B2 最终验证：G2 被删 EN 键 = 当前 CN 键翻译后的 canonical？"""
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

    # 当前 matches 中所有 CN 键翻译后的 EN canonical 集合
    current_cn_translated = set()
    for mid in current_matches:
        if CN_RE.search(mid):
            t = translate(mid)
            if t:
                current_cn_translated.add(t)

    print(f"G2 删除: {len(deleted)} 个 match_id")
    print(f"当前 matches CN 键翻译后 EN canonical: {len(current_cn_translated)} 个")
    print()

    # 对每个被删键分类
    cn_deleted = [m for m in deleted if CN_RE.search(m)]
    en_deleted = [m for m in deleted if not CN_RE.search(m)]
    print(f"被删 CN 键: {len(cn_deleted)}  被删 EN 键: {len(en_deleted)}")

    # 被删 CN 键 → 翻译后是否在 current_cn_translated 或 current_matches
    cn_ok = 0
    for mid in cn_deleted:
        t = translate(mid)
        if t and (t in current_cn_translated or t in current_matches):
            cn_ok += 1
    print(f"被删 CN 键可对齐: {cn_ok}/{len(cn_deleted)}")

    # 被删 EN 键 → 是否等于某个当前 CN 键的翻译结果
    en_ok = 0
    en_fail = []
    for mid in en_deleted:
        if mid in current_cn_translated or mid in current_matches:
            en_ok += 1
        else:
            en_fail.append(mid)
    print(f"被删 EN 键可对齐（=当前CN翻译结果）: {en_ok}/{len(en_deleted)}")

    if en_fail:
        print(f"\n[未对齐 EN 键] {len(en_fail)} 个:")
        for m in en_fail[:20]:
            print(f"  {m}")
    else:
        print("\n[✅ 全部对齐] G2 被删键在 P2/P4 迁移后将自动匹配，无断链")

    conn.close()
    bconn.close()


if __name__ == "__main__":
    main()
