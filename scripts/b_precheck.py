# -*- coding: utf-8 -*-
"""b_precheck.py — 窗口 B 预检 B1+B2（只读，不修改 DB）

B1 全量映射干跑：扫描所有含 match_id 的表，输出 CN→canonical 映射覆盖率
B2 孤儿引用 sweep：检测 G2 清零后是否有表指向已不存在于 matches 的 match_id

映射优先级（复用 p2_p4_dryrun.py 口径）：
  a. 表自带 match_id_en 列
  b. match_id_mapping 桥表 sh_match_id→matches_match_id
  c. team_names.normalize_team_name 队名翻译
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ODDS_DB = PROJECT_DIR / "data" / "odds.db"
REPORT_DIR = PROJECT_DIR / "reports"

sys.path.insert(0, str(PROJECT_DIR / "scripts"))
try:
    from team_names import normalize_team_name
except Exception:
    def normalize_team_name(_raw):
        return None

CN_RE = re.compile(r"[\u4e00-\u9fff]")

# 明确排除的外部 ID 列（非 matches.match_id 同域，不扫孤儿、不映射）
EXTERNAL_ID_COLS = {
    "fbref_match_id", "sh_match_id", "five_leagues_match_id",
    "match_id_en", "odds_match_id", "matches_match_id", "match_id_cn",
}


def split_key(mid: str):
    if not mid or len(mid) < 12 or mid[10:11] != "_":
        return None
    date = mid[:10]
    rest = mid[11:]
    if "_" not in rest:
        return None
    h, a = rest.split("_", 1)
    return date, h, a


def build_bridge(conn) -> dict:
    try:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT sh_match_id, matches_match_id FROM match_id_mapping "
            "WHERE sh_match_id IS NOT NULL AND matches_match_id IS NOT NULL")}
    except sqlite3.Error:
        return {}


def translate_names(key: str):
    sp = split_key(key)
    if not sp:
        return None
    date, h, a = sp
    en_h, en_a = normalize_team_name(h), normalize_team_name(a)
    if not en_h or not en_a:
        return None
    return f"{date}_{en_h}_{en_a}"


def get_all_match_id_tables(conn):
    """返回所有含 match_id 列的表（排除外部 ID 列）。"""
    tables = []
    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        tname = row[0]
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{tname}")')]
        if "match_id" in cols:
            tables.append((tname, cols))
    return tables


def analyze_table(conn, table: str, cols, bridge: dict, matches_keys: set):
    has_en = "match_id_en" in cols
    sql = "SELECT match_id" + (", match_id_en" if has_en else "") + f' FROM "{table}"'
    try:
        rows = conn.execute(sql).fetchall()
    except sqlite3.Error as e:
        return {"table": table, "error": str(e)}

    total = len(rows)
    cn_count = 0
    via_en = via_bridge = via_name = unmapped = 0
    orphan_count = 0  # match_id 不在 matches 表中
    unmapped_sample = []
    orphan_sample = []

    for r in rows:
        mid = r[0]
        if not mid:
            continue
        if not CN_RE.search(mid):
            continue  # 只处理中文键
        cn_count += 1
        en_col = r[1] if has_en else None

        # 孤儿检测
        if mid not in matches_keys:
            orphan_count += 1
            if len(orphan_sample) < 5:
                orphan_sample.append(mid)

        cand = None
        if en_col:
            cand = en_col
            via_en += 1
        if not cand and mid in bridge:
            cand = bridge[mid]
            via_bridge += 1
        if not cand:
            cand = translate_names(mid)
            if cand:
                via_name += 1
        if not cand:
            unmapped += 1
            if len(unmapped_sample) < 5:
                unmapped_sample.append(mid)

    return {
        "table": table, "total": total, "cn_keys": cn_count,
        "via_en": via_en, "via_bridge": via_bridge, "via_name": via_name,
        "unmapped": unmapped, "orphan": orphan_count,
        "unmapped_sample": unmapped_sample, "orphan_sample": orphan_sample,
    }


def main():
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    conn = sqlite3.connect(str(ODDS_DB))
    bridge = build_bridge(conn)

    # matches 表全量 match_id 集合（孤儿检测用）
    matches_keys = set(r[0] for r in conn.execute("SELECT match_id FROM matches") if r[0])

    tables = get_all_match_id_tables(conn)
    print(f"[i] 含 match_id 列的表共 {len(tables)} 张；桥表 {len(bridge)} 条；matches 键 {len(matches_keys)}")

    results = []
    print(f"\n{'表':<32}{'总行':>10}{'CN键':>10}{'可映射':>10}{'不可映射':>10}{'孤儿':>10}")
    print("-" * 82)
    for tname, cols in tables:
        st = analyze_table(conn, tname, cols, bridge, matches_keys)
        if "error" in st:
            print(f"{tname:<32} ERROR: {st['error']}")
            continue
        results.append(st)
        mapped = st["via_en"] + st["via_bridge"] + st["via_name"]
        print(f"{tname:<32}{st['total']:>10}{st['cn_keys']:>10}"
              f"{mapped:>10}{st['unmapped']:>10}{st['orphan']:>10}")

    conn.close()

    # 汇总
    tot_cn = sum(r["cn_keys"] for r in results)
    tot_mapped = sum(r["via_en"] + r["via_bridge"] + r["via_name"] for r in results)
    tot_unmap = sum(r["unmapped"] for r in results)
    tot_orphan = sum(r["orphan"] for r in results)

    print(f"\n[汇总] CN键={tot_cn} 可映射={tot_mapped}({tot_mapped/max(tot_cn,1):.2%}) "
          f"不可映射={tot_unmap} 孤儿引用={tot_orphan}")

    # 写报告
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "bridge_size": len(bridge),
        "matches_keys": len(matches_keys),
        "summary": {
            "cn_keys": tot_cn, "mapped": tot_mapped,
            "mapped_rate": round(tot_mapped / max(tot_cn, 1), 6),
            "unmapped": tot_unmap, "orphan": tot_orphan,
        },
        "tables": results,
    }
    out_json = REPORT_DIR / f"b_precheck_{ts}.json"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md = [f"# 窗口 B 预检 B1+B2 报告（{ts}）\n",
          "> 只读预检，未修改 odds.db\n",
          f"- 桥表 match_id_mapping：{len(bridge)} 条\n",
          f"- matches 表键数：{len(matches_keys)}\n",
          f"- 含 match_id 列的表：{len(tables)} 张\n\n",
          "## 汇总\n",
          f"- CN 键合计 **{tot_cn}**\n",
          f"- 可映射 **{tot_mapped}**（{tot_mapped/max(tot_cn,1):.2%}）\n",
          f"- 不可映射 **{tot_unmap}**\n",
          f"- 孤儿引用（match_id 不在 matches）**{tot_orphan}**\n\n",
          "## 分表明细\n",
          "| 表 | 总行 | CN键 | 可映射 | 不可映射 | 孤儿 |\n",
          "|------|--:|--:|--:|--:|--:|\n"]
    for r in results:
        mapped = r["via_en"] + r["via_bridge"] + r["via_name"]
        md.append(f"| {r['table']} | {r['total']} | {r['cn_keys']} "
                  f"| {mapped} | {r['unmapped']} | {r['orphan']} |\n")

    md.append("\n## 不可映射样例\n")
    for r in results:
        if r["unmapped_sample"]:
            md.append(f"- **{r['table']}**（{r['unmapped']} 条）：{r['unmapped_sample']}\n")

    md.append("\n## 孤儿引用样例（match_id 不在 matches 表）\n")
    for r in results:
        if r["orphan_sample"]:
            md.append(f"- **{r['table']}**（{r['orphan']} 条）：{r['orphan_sample']}\n")

    out_md = REPORT_DIR / f"b_precheck_{ts}.md"
    out_md.write_text("".join(md), encoding="utf-8")
    print(f"\n[报告] {out_md}\n[JSON] {out_json}")


if __name__ == "__main__":
    main()
