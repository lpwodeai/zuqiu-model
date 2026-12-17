# -*- coding: utf-8 -*-
"""B4 自动修正条目批量核对 v2（只读）

v1 的基准表选错了：自动扫描 `auto_scan_and_import_corrections()`
（knowledge_base_schema.py L364-399）读的是 **`post_match_review`**，不是 `matches`。
v1 拿 `matches` 当基准，导致 38 条被判 UNRESOLVED（其中 16 条仅因队名映射缺失）。
v2 改为 `post_match_review` 按 `match_id` 精确关联（两表键完全同构，无需队名映射），
并保留 `matches` 作为**第二源交叉校验**——两表赛果不一致即 SOURCE_CONFLICT。

判定：
  OK               断言与复盘表 actual_wdl 一致
  REVERSED         主胜↔客胜相反（最高危）
  MISMATCH         非反转的其它不一致（如断言平局但实为主胜）
  WDL_SCORE_CONFLICT  复盘表 internal 矛盾：actual_wdl 与 actual_score 推导不一致
  SOURCE_CONFLICT  复盘表与 matches 对同一场给出不同比分（双轨冲突）
  UNRESOLVED       复盘表中无该 match_id

只读：sqlite3 mode=ro；不改 human_corrections.json；不写库。

用法
    python scripts/audit_b4_auto_corrections.py
    python scripts/audit_b4_auto_corrections.py --no-write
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
KB_PATH = os.path.join(BASE_DIR, "data", "knowledge_base", "human_corrections.json")
OUT_MD = os.path.join(BASE_DIR, "reports", "b4_auto_audit_20261215.md")
OUT_JSON = os.path.join(BASE_DIR, "reports", "b4_auto_audit_20261215.json")

WDL_CN = ("主胜", "平局", "客胜")


def score_to_wdl(score):
    """兼容 ':' 与 '-'；非数值占位（「无效场次」「胜其它」）返回 None。"""
    try:
        h, a = [int(x) for x in re.split(r"[:：\-]", str(score))[:2]]
    except Exception:
        return None
    return "主胜" if h > a else ("平局" if h == a else "客胜")


def claimed_from_reason(reason):
    m = re.search(r"实际\s*[=＝:：]\s*([^\s）)，,、]+)", reason or "")
    if not m:
        return None
    v = m.group(1).strip()
    for w in WDL_CN:
        if w in v:
            return w
    return None


def walrus_norm(score):
    """归一比分文本，用于两源比较（'2-0' 与 '2:0' 视为相同）。"""
    if score is None:
        return None
    s = str(score).strip().replace("-", ":").replace("：", ":")
    return s if re.fullmatch(r"\d+:\d+", s) else s


def load_pmr(conn):
    """post_match_review → {match_id: row}"""
    out = {}
    for mid, d, h, a, sc, wdl, pred, ok in conn.execute(
            "SELECT match_id, match_date, home_team, away_team, actual_score, "
            "actual_wdl, pred_wdl, wdl_correct FROM post_match_review"):
        out[mid] = {"date": d, "home": h, "away": a, "score": sc,
                    "wdl": wdl, "pred": pred, "correct": ok}
    return out


def cross_matches(conn, d, home, away):
    """在 matches 中找同一场（±3 天，含主客互换）用于交叉校验。"""
    if not (d and home and away):
        return None
    try:
        d0 = datetime.strptime(str(d)[:10], "%Y-%m-%d").date()
    except Exception:
        return None
    for delta in range(-3, 4):
        ds = (d0 + timedelta(days=delta)).isoformat()
        for h, a, flip in ((home, away, False), (away, home, True)):
            row = conn.execute(
                "SELECT actual_score FROM matches WHERE match_date=? AND home_team=? AND away_team=?",
                (ds, h, a)).fetchone()
            if row and row[0]:
                return {"date": ds, "score": str(row[0]), "flipped": flip}
    return None


def main():
    ap = argparse.ArgumentParser(description="B4 自动修正条目批量核对 v2（只读）")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--kb", default=KB_PATH)
    ap.add_argument("--no-write", action="store_true")
    args = ap.parse_args()

    with open(args.kb, encoding="utf-8") as f:
        entries = json.load(f).get("entries", [])
    autos = [e for e in entries if e.get("status") == "auto"]

    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    pmr = load_pmr(conn)

    results = []
    for e in autos:
        mid = e.get("match_id") or e.get("id")
        claimed = claimed_from_reason(e.get("reason"))
        rec = {"match_id": mid, "league": e.get("league"), "claimed": claimed,
               "reason": e.get("reason"), "verdict": "UNRESOLVED", "notes": []}
        r = pmr.get(mid)
        if not r:
            rec["notes"].append("post_match_review 无该 match_id")
            results.append(rec)
            continue
        actual = r["wdl"] or score_to_wdl(r["score"])
        sw = score_to_wdl(r["score"])
        rec.update({"actual": actual, "score": r["score"], "date": r["date"],
                    "home": r["home"], "away": r["away"], "pred": r["pred"]})

        # 复盘表内部：actual_wdl 与 actual_score 是否自洽
        if r["wdl"] and sw and r["wdl"] != sw:
            rec["verdict"] = "WDL_SCORE_CONFLICT"
            rec["notes"].append(f"actual_wdl={r['wdl']} 但比分 {r['score']} 推得 {sw}")
        elif claimed is None:
            rec["notes"].append("reason 未含 WDL 断言")
        elif claimed == actual:
            rec["verdict"] = "OK"
        elif {claimed, actual} == {"主胜", "客胜"}:
            rec["verdict"] = "REVERSED"
        else:
            rec["verdict"] = "MISMATCH"

        # 双轨交叉校验
        m = cross_matches(conn, r["date"], r["home"], r["away"])
        if m:
            rec["matches_score"] = m["score"]
            if walrus_norm(m["score"]) != walrus_norm(r["score"]):
                rec["notes"].append(
                    f"双轨冲突：复盘表 {r['score']} vs matches {m['score']}")
                if rec["verdict"] == "OK":
                    rec["verdict"] = "SOURCE_CONFLICT"
        else:
            rec["notes"].append("matches 无同场（仅复盘表有）")
        results.append(rec)
    conn.close()

    cnt = {}
    for x in results:
        cnt[x["verdict"]] = cnt.get(x["verdict"], 0) + 1

    print("=" * 96)
    print(f"B4 auto 批量核对 v2（基准=post_match_review）  共 {len(autos)} 条")
    print("=" * 96)
    print("判定汇总：" + "  ".join(f"{k}={v}" for k, v in sorted(cnt.items())))
    order = {"REVERSED": 0, "MISMATCH": 1, "WDL_SCORE_CONFLICT": 2,
             "SOURCE_CONFLICT": 3, "UNRESOLVED": 4, "OK": 5}
    for x in sorted(results, key=lambda y: (order.get(y["verdict"], 9), y["match_id"])):
        if x["verdict"] == "OK" and not x["notes"]:
            continue
        print(f"[{x['verdict']}] {x['match_id']}  {x['league']}")
        print(f"    断言={x['claimed']}  复盘实际={x.get('actual')}  比分={x.get('score')}  "
              f"pred={x.get('pred')}")
        if x["notes"]:
            print(f"    备注：{'；'.join(x['notes'])}")

    if not args.no_write:
        os.makedirs(os.path.dirname(OUT_MD), exist_ok=True)
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump({"generated_at": datetime.now().isoformat(timespec="seconds"),
                       "version": "v2 (baseline=post_match_review)",
                       "summary": cnt, "results": results}, f, ensure_ascii=False, indent=2)
        lines = [f"# B4 auto 条目批量核对 v2（{datetime.now():%Y-%m-%d %H:%M}）", "",
                 "- 基准表：`post_match_review`（自动扫描的真实数据源）",
                 "- 交叉校验：`matches`（第二源，不一致 → SOURCE_CONFLICT）",
                 f"- 判定汇总：" + "、".join(f"{k} {v}" for k, v in sorted(cnt.items())), "",
                 "| 判定 | match_id | 联赛 | 断言 | 复盘实际 | 比分 | matches 比分 | 备注 |",
                 "|---|---|---|---|---|---|---|---|"]
        for x in sorted(results, key=lambda y: (order.get(y["verdict"], 9), y["match_id"])):
            lines.append(f"| {x['verdict']} | {x['match_id']} | {x['league']} | "
                         f"{x['claimed'] or '—'} | {x.get('actual') or '—'} | {x.get('score') or '—'} | "
                         f"{x.get('matches_score') or '—'} | {'；'.join(x['notes']) or '—'} |")
        with open(OUT_MD, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"\nMD   → {OUT_MD}\nJSON → {OUT_JSON}")


if __name__ == "__main__":
    main()
