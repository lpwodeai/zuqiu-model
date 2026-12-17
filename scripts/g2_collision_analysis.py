   # -*- coding: utf-8 -*-
"""g2_collision_analysis.py — G2 碰撞只读分析（C-20261020-164）

只读，不写库。对 window_b_readiness_check.py G2 报告的 2561 条碰撞做行对级刻画：
  - 真重复（同物理场、数据一致）→ 可自动清零
  - 伪冲突（同 canonical 键但赛果/概率矛盾）→ 人工裁决清单
  - 归一化 bug（两队名归一到同 canonical 但非同一队）→ 修 team_names.py

产出 reports/g2_collision_report.md
"""
import sqlite3
import re
from collections import defaultdict
from pathlib import Path
from datetime import datetime

import sys
sys.path.insert(0, str(Path(__file__).parent))
from team_names import normalize_team_name
from p2_p4_dryrun import split_key, build_bridge, CN_RE, TABLES_WITH_MATCH_ID

ODDS_DB = Path(__file__).parent.parent / "data" / "odds.db"
OUT = Path(__file__).parent.parent / "reports" / "g2_collision_report.md"

# 仅有碰撞的表
COLLISION_TABLES = [
    "matches", "model_predictions", "post_match_review",
    "matches_archive", "ab_test_log", "prematch_data_quality",
]


def norm_wdl(w: str | None) -> str | None:
    """归一化赛果口径：胜→主胜, 负→客胜, 平/平局→平, None/空→None(缺失)。"""
    if w is None or w == "":
        return None
    m = {"胜": "主胜", "负": "客胜", "平": "平", "平局": "平",
         "主胜": "主胜", "客胜": "客胜"}
    return m.get(w, w)


def norm_score(s: str | None) -> str | None:
    """归一化比分格式：1:0 → 1-0。"""
    if s is None:
        return None
    return s.replace(":", "-").replace("：", "-")


def parse_tg(t) -> int | None:
    if t is None or t == "":
        return None
    try:
        return int(float(t))
    except (ValueError, TypeError):
        return None


def canonical_key(mid: str, bridge: dict, en_col: str | None = None) -> str | None:
    """复用 p2_p4_dryrun 的三优先级翻译链。"""
    if en_col:
        return en_col
    if mid in bridge:
        return bridge[mid]
    sp = split_key(mid)
    if not sp:
        return None
    date, h, a = sp
    eh, ea = normalize_team_name(h), normalize_team_name(a)
    if not eh or not ea:
        return None
    return f"{date}_{eh}_{ea}"


def fetch_all_mids(conn, table: str):
    """返回 (rows_with_match_id, existing_keys_set, has_match_id_en)。"""
    cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    has_en = "match_id_en" in cols
    sel = "match_id" + (", match_id_en" if has_en else "")
    rows = conn.execute(f'SELECT {sel} FROM "{table}"').fetchall()
    existing = set(r[0] for r in rows if r[0])
    return rows, existing, has_en, cols


def find_collision_pairs(conn, table: str, bridge: dict):
    """返回 [(cn_mid, canonical_mid, en_mid_list), ...] —— 碰撞行对。"""
    rows, existing, has_en, cols = fetch_all_mids(conn, table)
    cn_rows = [(r[0], r[1] if has_en else None) for r in rows if r[0] and CN_RE.search(r[0])]

    pairs = []
    for mid, en_col in cn_rows:
        cand = canonical_key(mid, bridge, en_col)
        if cand and cand != mid and cand in existing:
            # 找到所有以 cand 为 match_id 的 EN 行
            en_rows = conn.execute(
                f'SELECT match_id FROM "{table}" WHERE match_id = ?', (cand,)
            ).fetchall()
            pairs.append((mid, cand, [r[0] for r in en_rows]))
    return pairs, has_en, cols


def analyze_matches(conn, pairs):
    """matches: 赛果一致 = 真重复；赛果不同 = 伪冲突。"""
    result = {"table": "matches", "total_pairs": len(pairs),
              "true_dup": 0, "pseudo": 0, "norm_bug": 0,
              "samples": [], "auto_rule": "", "manual_count": 0}

    for cn_mid, canon, en_list in pairs:
        cn_sp = split_key(cn_mid)
        en_sp = split_key(en_list[0]) if en_list else None
        # 取两行完整数据
        cn_row = conn.execute(
            "SELECT home_team, away_team, match_date, actual_wdl, actual_score, "
            "actual_total_goals, home_goals, away_goals, league FROM matches WHERE match_id=?",
            (cn_mid,)).fetchone()
        en_row = conn.execute(
            "SELECT home_team, away_team, match_date, actual_wdl, actual_score, "
            "actual_total_goals, home_goals, away_goals, league FROM matches WHERE match_id=?",
            (en_list[0],)).fetchall()
        en_row = en_row[0] if en_row else None

        if not cn_row or not en_row:
            continue

        # 归一化 bug 检测：CN 队名和 EN 队名是否真的归一到同一 canonical
        cn_h_canon = normalize_team_name(cn_row[0])
        en_h_canon = normalize_team_name(en_row[0])
        same_team = (cn_h_canon == en_h_canon and
                     normalize_team_name(cn_row[1]) == normalize_team_name(en_row[1]))

        # 赛果一致性（语义归一化 + 缺失值不判矛盾）
        def vals_equal(cv, ev):
            return cv is None or ev is None or cv == ev

        wdl_same = vals_equal(norm_wdl(cn_row[3]), norm_wdl(en_row[3]))
        score_same = vals_equal(norm_score(cn_row[4]), norm_score(en_row[4]))
        tg_same = vals_equal(parse_tg(cn_row[5]), parse_tg(en_row[5]))

        if not same_team:
            result["norm_bug"] += 1
            if len(result["samples"]) < 5:
                result["samples"].append(
                    f"[NORM_BUG] CN={cn_mid} ({cn_row[0]} vs {en_row[0]}) "
                    f"→ canon 相同但 normalize_team_name 结果不同: "
                    f"{cn_h_canon} vs {en_h_canon}")
        elif wdl_same and score_same and tg_same:
            result["true_dup"] += 1
        else:
            result["pseudo"] += 1
            result["manual_count"] += 1
            if len(result["samples"]) < 5:
                result["samples"].append(
                    f"[PSEUDO] CN={cn_mid} wdl={cn_row[3]} score={cn_row[4]} tg={cn_row[5]} | "
                    f"EN={en_list[0]} wdl={en_row[3]} score={en_row[4]} tg={en_row[5]}")

    result["auto_rule"] = ("赛果(wdl/score/tg)全一致 → 保留字段更全的行(优先含 actual_* 非空多者)，"
                           "COALESCE 补入缺失字段；norm_bug 不修数据修 team_names.py")
    return result


def analyze_model_predictions(conn, pairs, bridge):
    """model_predictions: 套级碰撞（每场120行）。按 canonical 键聚合两套 prediction_type。"""
    result = {"table": "model_predictions", "total_pairs": len(pairs),
              "true_dup": 0, "pseudo": 0, "norm_bug": 0,
              "samples": [], "auto_rule": "", "manual_count": 0,
              "match_groups": 0, "pt_overlap_summary": ""}

    # 按 canonical 键分组（一场可能有多个 CN 行对应同一 canonical）
    by_canon = defaultdict(list)
    for cn_mid, canon, en_list in pairs:
        by_canon[canon].append(cn_mid)

    result["match_groups"] = len(by_canon)

    pt_overlap_stats = []
    for canon, cn_mids in by_canon.items():
        # CN 套的所有行
        cn_pt = set()
        cn_rows = []
        for cm in cn_mids:
            rows = conn.execute(
                "SELECT prediction_type, probability, is_replay, timestamp, "
                "generation, model_version FROM model_predictions WHERE match_id=?",
                (cm,)).fetchall()
            for r in rows:
                cn_pt.add(r[0])
                cn_rows.append(r)

        # EN 套的所有行
        en_rows = conn.execute(
            "SELECT prediction_type, probability, is_replay, timestamp, "
            "generation, model_version FROM model_predictions WHERE match_id=?",
            (canon,)).fetchall()
        en_pt = set(r[0] for r in en_rows)

        overlap = cn_pt & en_pt
        only_cn = cn_pt - en_pt
        only_en = en_pt - cn_pt

        if overlap:
            # 有重叠 prediction_type —— 检查概率值是否一致
            prob_match = 0
            prob_mismatch = 0
            for pt in list(overlap)[:20]:  # 抽样检查
                cn_probs = [r[1] for r in cn_rows if r[0] == pt]
                en_probs = [r[1] for r in en_rows if r[0] == pt]
                if cn_probs and en_probs:
                    if abs(float(cn_probs[0] or 0) - float(en_probs[0] or 0)) < 1e-6:
                        prob_match += 1
                    else:
                        prob_mismatch += 1

            pt_overlap_stats.append({
                "canon": canon, "cn_rows": len(cn_rows), "en_rows": len(en_rows),
                "overlap_pt": len(overlap), "only_cn": len(only_cn), "only_en": len(only_en),
                "prob_match": prob_match, "prob_mismatch": prob_mismatch,
            })

            if prob_mismatch == 0:
                result["true_dup"] += 1
            else:
                # 概率不一致 = 不同时点的预测快照（输入数据不同），非矛盾
                # 判别维度：timestamp（generation 全为 NULL，不可用）
                cn_ts = max((r[3] for r in cn_rows if r[3]), default=None)
                en_ts = max((r[3] for r in en_rows if r[3]), default=None)
                if cn_ts and en_ts and cn_ts != en_ts:
                    result["true_dup"] += 1  # timestamp 不同 → 保留较新整套，可自动
                else:
                    result["pseudo"] += 1
                    result["manual_count"] += 1
        else:
            # prediction_type 完全互补 → 两套不重复，合并即可（改 CN 键为 canonical）
            result["true_dup"] += 1  # 可自动：直接改 CN match_id 为 canonical，两套共存

    # 汇总 overlap 统计
    if pt_overlap_stats:
        total_overlap_groups = len(pt_overlap_stats)
        full_dup = sum(1 for s in pt_overlap_stats if s["prob_mismatch"] == 0)
        prob_conflict = sum(1 for s in pt_overlap_stats if s["prob_mismatch"] > 0)
        result["pt_overlap_summary"] = (
            f"{total_overlap_groups} 组有 prediction_type 重叠；"
            f"其中 {full_dup} 组概率全一致，{prob_conflict} 组概率微差（同场不同时点快照，"
            f"按 timestamp 保留较新整套 → 全部可自动清零）")
    else:
        result["pt_overlap_summary"] = "无 prediction_type 重叠（互补型）"

    result["auto_rule"] = ("套级处理：prediction_type 重叠 → 保留 timestamp 最新的整套"
                           "（同场比赛不同时点预测快照，概率微差正常），删另一套；"
                           "互补型 → 改 CN 键为 canonical 两套共存；同 timestamp 同概率冲突 → 人工")
    return result


def analyze_simple(conn, pairs, table, compare_fields, result_field_name, semantic_norm=True):
    """post_match_review / matches_archive 的通用分析（语义归一化）。"""
    result = {"table": table, "total_pairs": len(pairs),
              "true_dup": 0, "pseudo": 0, "norm_bug": 0,
              "samples": [], "auto_rule": "", "manual_count": 0}

    for cn_mid, canon, en_list in pairs:
        cn_row = conn.execute(
            f"SELECT {', '.join(compare_fields)} FROM {table} WHERE match_id=?", (cn_mid,)
        ).fetchone()
        en_row = conn.execute(
            f"SELECT {', '.join(compare_fields)} FROM {table} WHERE match_id=?", (en_list[0],)
        ).fetchall()
        en_row = en_row[0] if en_row else None

        if not cn_row or not en_row:
            continue

        # 语义归一化比较（缺失值不判矛盾）
        def vals_equal(cv, ev):
            return cv is None or ev is None or cv == ev

        same = True
        for f, c, e in zip(compare_fields, cn_row, en_row):
            cv, ev = c, e
            if semantic_norm:
                if "wdl" in f.lower():
                    cv, ev = norm_wdl(c), norm_wdl(e)
                elif "score" in f.lower():
                    cv, ev = norm_score(c), norm_score(e)
                elif "tg" in f.lower() or "total" in f.lower():
                    cv, ev = parse_tg(c), parse_tg(e)
            if not vals_equal(cv, ev):
                same = False
                break

        if same:
            result["true_dup"] += 1
        else:
            result["pseudo"] += 1
            result["manual_count"] += 1
            if len(result["samples"]) < 3:
                diffs = [f"{f}: CN={c} EN={e}" for f, c, e in zip(compare_fields, cn_row, en_row) if c != e]
                result["samples"].append(f"[PSEUDO] {cn_mid} vs {en_list[0]}: {'; '.join(diffs[:3])}")

    result["auto_rule"] = f"{result_field_name}语义一致 → 保留 created_at 较新行；不一致 → 人工"
    return result


def analyze_prematch_dq(conn, pairs):
    """prematch_data_quality: completeness 更高 = 更晚更全的快照，自动保留。"""
    result = {"table": "prematch_data_quality", "total_pairs": len(pairs),
              "true_dup": 0, "pseudo": 0, "norm_bug": 0,
              "samples": [], "auto_rule": "", "manual_count": 0}

    for cn_mid, canon, en_list in pairs:
        cn_row = conn.execute(
            "SELECT completeness, sporttery_status, ouzhi_status, sofascore_status, generated_at "
            "FROM prematch_data_quality WHERE match_id=?", (cn_mid,)
        ).fetchone()
        en_row = conn.execute(
            "SELECT completeness, sporttery_status, ouzhi_status, sofascore_status, generated_at "
            "FROM prematch_data_quality WHERE match_id=?", (en_list[0],)
        ).fetchall()
        en_row = en_row[0] if en_row else None

        if not cn_row or not en_row:
            continue

        cn_comp = cn_row[0] or 0
        en_comp = en_row[0] or 0

        # 状态字段：OK 比 WARN/FAIL 更完整，取较完整者
        def status_rank(s):
            return {"OK": 2, "WARN": 1, "FAIL": 0}.get(s or "", 0)

        cn_status_score = sum(status_rank(x) for x in cn_row[1:4])
        en_status_score = sum(status_rank(x) for x in en_row[1:4])

        # 如果 completeness 和 status 都表明某一行更全 → 自动保留更全行
        if cn_comp != en_comp or cn_status_score != en_status_score:
            result["true_dup"] += 1  # 数据完整度不同 → 保留更全的行，可自动
        else:
            # 完整度相同 → 比较数据字段（completeness + 3个status，排除 match_id/generated_at）
            data_same = all(c == e for c, e in zip(cn_row[0:4], en_row[0:4]))
            if data_same:
                result["true_dup"] += 1  # 数据全同 → 保留 generated_at 较新行，可自动
            else:
                result["pseudo"] += 1
                result["manual_count"] += 1

    result["auto_rule"] = ("completeness 或 status 完整度不同 → 保留更全行（COALESCE 补入缺失）；"
                           "完整度相同且字段全同 → 保留任一行；完整度相同但字段矛盾 → 人工")
    return result


def analyze_ab_test_log(conn, pairs):
    """ab_test_log 复合主键 experiment_id+unit_key+variant，match_id 仅关联列。"""
    result = {"table": "ab_test_log", "total_pairs": len(pairs),
              "true_dup": 0, "pseudo": 0, "norm_bug": 0,
              "samples": [], "auto_rule": "", "manual_count": 0}

    for cn_mid, canon, en_list in pairs:
        cn_rows = conn.execute(
            "SELECT experiment_id, unit_key, variant, served FROM ab_test_log WHERE match_id=?",
            (cn_mid,)).fetchall()
        en_rows = conn.execute(
            "SELECT experiment_id, unit_key, variant, served FROM ab_test_log WHERE match_id=?",
            (canon,)).fetchall()

        # PK 级碰撞检测：CN 行的 (experiment_id, unit_key, variant) 是否与 EN 行冲突
        en_pks = set((r[0], r[1], r[2]) for r in en_rows)
        pk_conflict = sum(1 for r in cn_rows if (r[0], r[1], r[2]) in en_pks)

        if pk_conflict == 0:
            result["true_dup"] += 1  # PK 不冲突，可安全改 match_id
        else:
            result["pseudo"] += 1
            result["manual_count"] += 1

    result["auto_rule"] = ("复合主键(experiment_id,unit_key,variant)不冲突 → 直接改 match_id；"
                           "PK 冲突 → 人工裁决保留哪个 variant")
    return result


def main():
    conn = sqlite3.connect(str(ODDS_DB))
    bridge = build_bridge(conn)

    print(f"[g2] bridge 映射数: {len(bridge)}")
    all_results = []

    for table in COLLISION_TABLES:
        print(f"[g2] 分析 {table} ...")
        pairs, has_en, cols = find_collision_pairs(conn, table, bridge)
        print(f"     碰撞行对: {len(pairs)}")

        if table == "matches":
            r = analyze_matches(conn, pairs)
        elif table == "model_predictions":
            r = analyze_model_predictions(conn, pairs, bridge)
        elif table == "ab_test_log":
            r = analyze_ab_test_log(conn, pairs)
        elif table == "post_match_review":
            r = analyze_simple(conn, pairs, table,
                               ["actual_wdl", "actual_score", "actual_tg", "pred_wdl", "wdl_correct"],
                               "赛果+预测")
        elif table == "matches_archive":
            r = analyze_simple(conn, pairs, table,
                               ["actual_wdl", "actual_score", "actual_total_goals", "archive_reason"],
                               "赛果+归档原因")
        elif table == "prematch_data_quality":
            r = analyze_prematch_dq(conn, pairs)
        else:
            continue

        all_results.append(r)
        print(f"     真重复={r['true_dup']} 伪冲突={r['pseudo']} 归一化bug={r['norm_bug']}")

    conn.close()
    write_report(all_results)
    print(f"\n[g2] 报告已写入: {OUT}")


def write_report(results):
    lines = []
    lines.append(f"# G2 碰撞只读分析报告（C-20261020-164）\n")
    lines.append(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}｜只读，未写库\n")
    lines.append("> 判定口径：真重复=同物理场且关键字段一致（可自动清零）；"
                 "伪冲突=同 canonical 键但字段矛盾（人工裁决）；"
                 "归一化 bug=两队名归一到同 canonical 但非同一队（修 team_names.py）\n")

    # 总览表
    lines.append("## 一、总览\n")
    lines.append("| 表 | 碰撞行对 | 真重复(自动) | 伪冲突(人工) | 归一化bug |")
    lines.append("|:---|---:|---:|---:|---:|")
    total_dup = total_pseudo = total_bug = total_pairs = 0
    for r in results:
        lines.append(f"| {r['table']} | {r['total_pairs']} | {r['true_dup']} | "
                     f"{r['pseudo']} | {r['norm_bug']} |")
        total_pairs += r["total_pairs"]
        total_dup += r["true_dup"]
        total_pseudo += r["pseudo"]
        total_bug += r["norm_bug"]
    lines.append(f"| **合计** | **{total_pairs}** | **{total_dup}** | **{total_pseudo}** | **{total_bug}** |\n")

    # 各表详情
    lines.append("## 二、各表详情\n")
    for r in results:
        lines.append(f"### {r['table']}\n")
        lines.append(f"- 碰撞行对：**{r['total_pairs']}**")
        lines.append(f"- 真重复（可自动清零）：{r['true_dup']}")
        lines.append(f"- 伪冲突（需人工裁决）：{r['pseudo']}")
        lines.append(f"- 归一化 bug：{r['norm_bug']}")
        if "pt_overlap_summary" in r and r["pt_overlap_summary"]:
            lines.append(f"- prediction_type 重叠分析：{r['pt_overlap_summary']}")
        if "match_groups" in r:
            lines.append(f"- 套级分组数：{r['match_groups']}")
        lines.append(f"- 建议清零规则：{r['auto_rule']}")
        if r["samples"]:
            lines.append(f"- 样例（最多5条）：")
            for s in r["samples"]:
                lines.append(f"  - {s}")
        lines.append("")

    # 结论
    lines.append("## 三、结论与下一步\n")
    lines.append(f"- 自动清零预期：**{total_dup}** 条（真重复，按各表规则合并/删除）")
    lines.append(f"- 人工裁决预期：**{total_pseudo}** 条（伪冲突，逐条判定）")
    lines.append(f"- 归一化 bug 修复：**{total_bug}** 条（修 team_names.py，不动数据）")
    lines.append(f"- 清零后 G2 预期：**{total_bug}** 条残留（待 team_names.py 修复后重跑）\n")
    lines.append("> 下一步：用户裁决清零规则 → 预注册到 runbook → 干跑(备份) → 人工过伪冲突清单 → 正式清零 → 验收 G2=0")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
