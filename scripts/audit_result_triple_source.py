# -*- coding: utf-8 -*-
"""赛果三源对拍（只读）

同一场比赛的实际赛果至少存在三处：
  A. matches.actual_score
  B. post_match_review.actual_score / actual_wdl
  C. model_predictions 的 actual_score / actual_wdl 行（prediction_type）

本脚本以 B 为主键集合（698 行，键为 EN match_id），
  B↔C 直接按 match_id 关联；
  B↔A 按 post_match_review 的日期 ±1 天 + 中文队名关联（含主客互换）。
逐对比较归一后的比分文本，输出冲突清单。

只读：sqlite3 mode=ro；不写库、不改任何知识库文件。
产物：reports/result_triple_source_20261215.md / .json

用法
    python scripts/audit_result_triple_source.py
    python scripts/audit_result_triple_source.py --no-write
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "odds.db")
OUT_MD = os.path.join(BASE_DIR, "reports", "result_triple_source_20261215.md")
OUT_JSON = os.path.join(BASE_DIR, "reports", "result_triple_source_20261215.json")


def norm(score):
    """归一比分：统一分隔符、去空格；非纯数字比分原样保留（用于暴露占位值）。"""
    if score is None:
        return None
    s = str(score).strip().replace("-", ":").replace("：", ":").replace(" ", "")
    return s if s else None


def score_wdl(score):
    try:
        h, a = [int(x) for x in str(score).replace("-", ":").split(":")[:2]]
    except Exception:
        return None
    return "主胜" if h > a else ("平局" if h == a else "客胜")


def load_b(conn):
    out = {}
    for mid, d, h, a, sc, wdl in conn.execute(
            "SELECT match_id, match_date, home_team, away_team, actual_score, actual_wdl "
            "FROM post_match_review"):
        out[mid] = {"date": d, "home": h, "away": a, "score": sc, "wdl": wdl}
    return out


def load_c(conn):
    """model_predictions 的 actual_* 行 → {mid: {field: value}}"""
    out = {}
    for mid, ptype, val in conn.execute(
            "SELECT match_id, prediction_type, prediction FROM model_predictions "
            "WHERE prediction_type IN ('actual_score','actual_wdl','actual_tg')"):
        out.setdefault(mid, {})[ptype] = val
    return out


def lookup_a(conn, d, home, away):
    if not (d and home and away):
        return None
    try:
        d0 = datetime.strptime(str(d)[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    for delta in (-1, 0, 1):
        ds = (d0 + timedelta(days=delta)).isoformat()
        for h, a, flip in ((home, away, False), (away, home, True)):
            row = conn.execute(
                "SELECT actual_score FROM matches WHERE match_date=? AND home_team=? AND away_team=?",
                (ds, h, a)).fetchone()
            if row and row[0]:
                return {"score": str(row[0]), "date": ds, "flipped": flip}
    return None


def main():
    ap = argparse.ArgumentParser(description="赛果三源对拍（只读）")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    B, C = load_b(conn), load_c(conn)

    rows = []
    stat = {"AB_ok": 0, "AB_conflict": 0, "AB_missing": 0,
            "BC_ok": 0, "BC_conflict": 0, "BC_missing": 0,
            "B_wdl_self_conflict": 0}
    for mid, b in B.items():
        c = C.get(mid)
        a = lookup_a(conn, b["date"], b["home"], b["away"])
        rec = {"match_id": mid, "b_score": b["score"], "b_wdl": b["wdl"],
               "a_score": (a or {}).get("score"), "c_score": (c or {}).get("actual_score"),
               "c_wdl": (c or {}).get("actual_wdl"), "notes": []}

        # B 内部：actual_wdl 与 actual_score 自洽性
        sw = score_wdl(b["score"])
        if b["wdl"] and sw and b["wdl"] != sw:
            stat["B_wdl_self_conflict"] += 1
            rec["notes"].append(f"B 自矛盾：wdl={b['wdl']} vs 比分推得 {sw}")

        # A↔B
        if a is None:
            stat["AB_missing"] += 1
            rec["notes"].append("A(matches) 无同场")
        elif norm(a["score"]) == norm(b["score"]):
            stat["AB_ok"] += 1
        else:
            stat["AB_conflict"] += 1
            rec["notes"].append(f"A↔B 冲突：matches {a['score']} vs 复盘 {b['score']}")

        # B↔C
        if c is None or c.get("actual_score") is None:
            stat["BC_missing"] += 1
            rec["notes"].append("C(model_predictions) 无 actual_score")
        elif norm(c["actual_score"]) == norm(b["score"]):
            stat["BC_ok"] += 1
        else:
            stat["BC_conflict"] += 1
            rec["notes"].append(
                f"B↔C 冲突：复盘 {b['score']} vs 预测表 {c['actual_score']}")

        rows.append(rec)
    conn.close()

    print("=" * 96)
    print(f"赛果三源对拍   B(post_match_review)={len(B)} 场  C(model_predictions)={len(C)} 场")
    print("=" * 96)
    print(f"A(matches)↔B : OK {stat['AB_ok']}  冲突 {stat['AB_conflict']}  无同场 {stat['AB_missing']}")
    print(f"B↔C(预测表)  : OK {stat['BC_ok']}  冲突 {stat['BC_conflict']}  无副本 {stat['BC_missing']}")
    print(f"B 内部自矛盾 (actual_wdl vs actual_score)：{stat['B_wdl_self_conflict']}")
    bad = [r for r in rows if any(('冲突' in n) or ('自矛盾' in n) for n in r["notes"])]
    print(f"\n冲突明细 {len(bad)} 条：")
    for r in bad[:40]:
        print(f"  {r['match_id']}  A={r['a_score']} B={r['b_score']}({r['b_wdl']}) C={r['c_score']}")
        for n in r["notes"]:
            if '冲突' in n or '自矛盾' in n:
                print(f"      · {n}")

    if not args.no_write:
        os.makedirs(os.path.dirname(OUT_MD), exist_ok=True)
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump({"generated_at": datetime.now().isoformat(timespec="seconds"),
                       "summary": stat, "conflicts": bad}, f, ensure_ascii=False, indent=2)
        lines = [f"# 赛果三源对拍（{datetime.now():%Y-%m-%d %H:%M}）", "",
                 "| 关系 | OK | 冲突 | 缺失 |", "|---|---|---|---|",
                 f"| A(matches) ↔ B(post_match_review) | {stat['AB_ok']} | {stat['AB_conflict']} | {stat['AB_missing']} |",
                 f"| B(post_match_review) ↔ C(model_predictions) | {stat['BC_ok']} | {stat['BC_conflict']} | {stat['BC_missing']} |",
                 "", f"B 内部自矛盾（actual_wdl vs actual_score）：{stat['B_wdl_self_conflict']}", "",
                 "## 冲突明细", "",
                 "| match_id | A | B | B.wdl | C | 备注 |", "|---|---|---|---|---|---|"]
        for r in bad:
            lines.append(f"| {r['match_id']} | {r['a_score'] or '—'} | {r['b_score'] or '—'} | "
                         f"{r['b_wdl'] or '—'} | {r['c_score'] or '—'} | {'；'.join(r['notes'])} |")
        with open(OUT_MD, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"\nMD   → {OUT_MD}\nJSON → {OUT_JSON}")


if __name__ == "__main__":
    main()
