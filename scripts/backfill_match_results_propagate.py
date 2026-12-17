# -*- coding: utf-8 -*-
"""
matches 赛果传播回填（C-20261018-137 / C-20261102-009）
=====================================================
背景：matches 表存在同一场物理比赛的多个键行——canonical 中文行（如
2026-10-17_威尼斯_那不勒斯）与英文/别名/日期漂移行（如
2026-10-19_Venezia_SSC Napoli）。赛果接口回填只命中中文 canonical 行，
英文漂移行 actual_score 永空，报告链兜底枚举（actual_score 空=未赛）
据此把已完赛场次误判未赛、重复生成错目录件。

本脚本做**赛果向跨键传播**：对每个空赛果行，按「队名双重归一 + 日期
±3 天内」找同对阵已填赛果行，把 actual_score / actual_wdl /
actual_total_goals 复制过来，actual_handicap 用本行自己的 handicap 重算
（不照抄，防盘口口径差异）。

来源优先级（用户 2026-11-02 裁决，数值越大越可信）：
  3 = 竞彩中文 canonical 行（中文队名行，或 result_score_source=canonical_cn）
  2 = SofaScore 直补（result_score_source.source='sofascore'）
  1 = 500 直采（同 match_id 在 odds500_match 有比分，或 provenance=direct500）
  0 = 来源不可识别
规则：
  - 同优先级取日期最近（±3 天窗口内）。
  - 最高优先级候选比分不一致 → 不传播，写差异日志
    reports/result_propagation_diff_log.md，绝不静默挑一个覆盖。
  - 高优先级比分压制低优先级异值时，同样记差异日志（OVERRIDE）。
  - 中文行若 provenance 明示为 sofascore，按 2 处理，不冒充竞彩 canonical。
  - 只传播「比分非空且日期对齐（窗口内）」的值，绝不填空、绝不跨队名族。
  - 传播落库时把目标行 provenance 记为所采用源的来源标签，供后续判定。

安全性：
  - 默认 dry-run（只打印不写库）；--apply 才落库。
  - 只更新空赛果行，绝不覆盖已有赛果（坏数据永不覆盖好数据同族守卫）。
  - 只接受赛果行 match_date <= 今天 作为源（未来场无赛果可抄）。
  - 同对阵归一后 ±3 天窗口：五大联赛同主客对阵 3 天内双赛现实中不存在。

用法：
  python scripts/backfill_match_results_propagate.py            # dry-run
  python scripts/backfill_match_results_propagate.py --apply    # 落库
"""
import argparse
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "odds.db"
SOURCE_DIFF_LOG = PROJECT_ROOT / "reports" / "result_propagation_diff_log.md"

sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
try:
    from feature_utils import normalize_team_name as _norm
except Exception:
    _norm = lambda s: (s or "").strip()

WINDOW_DAYS = 3

# 来源优先级（越大越可信）
P_CANONICAL = 3
P_SOFA = 2
P_500 = 1
P_UNKNOWN = 0

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

PROVENANCE_DDL = (
    "CREATE TABLE IF NOT EXISTS result_score_source ("
    " match_id TEXT PRIMARY KEY, source TEXT NOT NULL,"
    " score TEXT, noted_at TEXT)"
)


def _days(d1: str, d2: str) -> int:
    return abs((datetime.strptime(d1, "%Y-%m-%d") - datetime.strptime(d2, "%Y-%m-%d")).days)


def _norm_score(s):
    return re.sub(r"\s+", "", s or "")


def _is_cn_row(home, away) -> bool:
    """中文键行：主客队名都含 CJK（竞彩 canonical 行）。"""
    return bool(_CJK_RE.search(home or "")) and bool(_CJK_RE.search(away or ""))


def _derive_from_score(full_score: str):
    """从比分推导 (actual_wdl, actual_total_goals)；无效场次/不可解析返回 (None, None)。"""
    if not full_score or ":" not in full_score:
        return None, None
    try:
        h, a = map(int, full_score.split(":"))
        wdl = "胜" if h > a else ("平" if h == a else "负")
        return wdl, h + a
    except Exception:
        return None, None


def _actual_handicap(handicap, full_score: str) -> str:
    """与 sporttery_collector.compute_actual_handicap 同逻辑。"""
    if not handicap or not full_score or ":" not in full_score:
        return ""
    try:
        h, a = map(int, full_score.split(":"))
        h_adj = h + handicap
        sign = "+" if handicap > 0 else ""
        hstr = f"({sign}{int(handicap)})"
        if h_adj > a:
            return f"{hstr}胜"
        if h_adj == a:
            return f"{hstr}平"
        return f"{hstr}负"
    except Exception:
        return ""


def _load_provenance(conn: sqlite3.Connection, create: bool) -> dict:
    """读取来源侧表；dry-run 不建表（保持只读），apply 时按需建表。"""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_score_source'"
    ).fetchone()
    if not exists:
        if not create:
            return {}
        conn.execute(PROVENANCE_DDL)
        conn.commit()
        return {}
    return {r["match_id"]: r["source"] for r in
            conn.execute("SELECT match_id, source FROM result_score_source")}


def _classify(row, prov: dict, score500: dict):
    """返回 (优先级, 来源标签)。provenance 优先于中文队名规则。"""
    mid = row["match_id"]
    src = prov.get(mid)
    if src == "sofascore":
        return P_SOFA, "sofascore"
    if src == "canonical_cn":
        return P_CANONICAL, "canonical_cn"
    if src == "direct500":
        return P_500, "direct500"
    if _is_cn_row(row["home_team"], row["away_team"]):
        return P_CANONICAL, "canonical_cn"
    if mid in score500:
        return P_500, "direct500"
    return P_UNKNOWN, "unknown"


def _write_diff_log(blocks, overrides, now: str) -> None:
    """差异日志（仅 --apply 且确有冲突时追加；一节一轮）。"""
    if not blocks and not overrides:
        return
    try:
        SOURCE_DIFF_LOG.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"\n## {now} · BLOCK {len(blocks)} / OVERRIDE {len(overrides)}"]
        for b in blocks:
            r = b["target"]
            lines.append(f"\n### BLOCK {r['match_id']}（最高优先级比分不一致，跳过不填）")
            lines.append(f"- 目标：{r['home_team']} vs {r['away_team']}（{r['match_date']}）")
            lines.append(f"- 最高优先级 P{b['prio']} 候选异值：")
            for c in b["top"]:
                s = c["source"]
                lines.append(f"  - {s['match_id']}  score={s['actual_score']}"
                             f"  date={s['match_date']}  dist={b['dists'][s['match_id']]}")
        for o in overrides:
            r = o["target"]
            s = o["chosen"]
            lines.append(f"\n### OVERRIDE {r['match_id']} → 采用 P{o['prio']} {s['match_id']}"
                         f" score={s['actual_score']}")
            lines.append(f"- 目标：{r['home_team']} vs {r['away_team']}（{r['match_date']}）")
            lines.append("- 被压制的低优先级异值：")
            for c in o["lower"]:
                ls = c["source"]
                lines.append(f"  - [P{c['prio']}] {ls['match_id']}  score={ls['actual_score']}"
                             f"  date={ls['match_date']}")
        with open(SOURCE_DIFF_LOG, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception as exc:
        print(f"[warn] 差异日志写入失败：{type(exc).__name__}: {exc}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际落库（默认 dry-run）")
    args = ap.parse_args()

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    today = date.today().strftime("%Y-%m-%d")

    prov = _load_provenance(conn, create=args.apply)
    score500 = {r["match_id"]: (r["home_score"], r["away_score"]) for r in conn.execute(
        "SELECT match_id, home_score, away_score FROM odds500_match"
        " WHERE home_score IS NOT NULL AND away_score IS NOT NULL"
    )}

    scored = conn.execute(
        "SELECT match_id, match_date, home_team, away_team, actual_score, actual_wdl,"
        " actual_total_goals FROM matches"
        " WHERE actual_score IS NOT NULL AND actual_score != '' AND match_date <= ?",
        (today,),
    ).fetchall()
    empty = conn.execute(
        "SELECT match_id, match_date, home_team, away_team, handicap FROM matches"
        " WHERE actual_score IS NULL OR actual_score = ''"
    ).fetchall()

    # 源索引：归一 (home, away) -> 赛果行列表（带来源优先级）
    src = {}
    for r in scored:
        key = (_norm(r["home_team"]), _norm(r["away_team"]))
        prio, label = _classify(r, prov, score500)
        src.setdefault(key, []).append({"source": r, "prio": prio, "label": label})

    plans, blocks, overrides = [], [], []
    for r in empty:
        key = (_norm(r["home_team"]), _norm(r["away_team"]))
        cands = [c for c in src.get(key, [])
                 if _days(c["source"]["match_date"], r["match_date"]) <= WINDOW_DAYS]
        if not cands:
            continue
        best_prio = max(c["prio"] for c in cands)
        top = [c for c in cands if c["prio"] == best_prio]
        top_scores = {_norm_score(c["source"]["actual_score"]) for c in top}
        dists = {c["source"]["match_id"]: _days(c["source"]["match_date"], r["match_date"])
                 for c in top}
        if len(top_scores) > 1:
            # 最高优先级同层异值：不猜、不静默，记差异日志
            blocks.append({"target": r, "prio": best_prio, "top": top, "dists": dists})
            continue
        chosen = min(top, key=lambda c: dists[c["source"]["match_id"]])
        lower_diff = [c for c in cands
                      if c["prio"] < best_prio
                      and _norm_score(c["source"]["actual_score"])
                      != _norm_score(chosen["source"]["actual_score"])]
        plans.append({"target": r, "chosen": chosen["source"], "prio": chosen["prio"],
                      "label": chosen["label"]})
        if lower_diff:
            overrides.append({"target": r, "chosen": chosen["source"],
                              "prio": best_prio, "lower": lower_diff})

    print(f"源赛果行 {len(scored)}，空赛果行 {len(empty)}，可传播 {len(plans)} 行，"
          f"冲突阻断 {len(blocks)} 行，优先级压制 {len(overrides)} 处")
    for p in plans:
        s = p["chosen"]
        print(f"  {p['target']['match_id']}  <=  [P{p['prio']}] {s['match_id']}"
              f"  score={s['actual_score']} wdl={s['actual_wdl']}")
    for b in blocks:
        print(f"  [BLOCK] {b['target']['match_id']}  P{b['prio']} 候选异值："
              + ", ".join(f"{c['source']['match_id']}={c['source']['actual_score']}"
                          for c in b["top"]))
    for o in overrides:
        print(f"  [OVERRIDE] {o['target']['match_id']} 采用 P{o['prio']}"
              f" {o['chosen']['actual_score']}，压制低优先级 "
              + ", ".join(f"P{c['prio']}={c['source']['actual_score']}" for c in o["lower"]))

    if not args.apply:
        print("dry-run，未落库（--apply 生效）")
        conn.close()
        return

    n = 0
    cur = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for p in plans:
        r, s = p["target"], p["chosen"]
        # wdl/总进球优先从比分现推（源行 wdl 可能为空，如 2026-09-19 拜仁 7:0 行）；
        # 比分不可解析（如「无效场次」）才回退源行原值
        d_wdl, d_total = _derive_from_score(s["actual_score"])
        wdl = d_wdl if d_wdl else s["actual_wdl"]
        total = d_total if d_total is not None else s["actual_total_goals"]
        ahcp = _actual_handicap(r["handicap"], s["actual_score"])
        cur.execute(
            "UPDATE matches SET actual_score=?, actual_wdl=?, actual_total_goals=?,"
            " actual_handicap=?, updated_at=? WHERE match_id=?"
            " AND (actual_score IS NULL OR actual_score = '')",  # 双保险：不覆盖已填行
            (s["actual_score"], wdl, total, ahcp, now, r["match_id"]),
        )
        filled = cur.rowcount
        n += filled
        if filled:
            # 记录目标行来源标签（继承所采用源），供后续优先级判定与追溯
            cur.execute(
                "INSERT OR REPLACE INTO result_score_source(match_id, source, score, noted_at)"
                " VALUES (?, ?, ?, ?)",
                (r["match_id"], p["label"], s["actual_score"], now),
            )
    conn.commit()
    _write_diff_log(blocks, overrides, now)
    conn.close()
    print(f"已回填 {n} 行")


if __name__ == "__main__":
    main()
