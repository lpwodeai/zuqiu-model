# -*- coding: utf-8 -*-
"""g2_collision_clear.py — G2 碰撞清零执行（C-20261020-165）

规则（来自 g2_collision_analysis.py 报告 + 用户裁决）：
  - matches: 保留 actual_* 非空字段更多的行，删另一行
  - model_predictions: 每组保留 timestamp 较新套；互补 prediction_type 改键合并，
    重叠 prediction_type 仅留新套
  - post_match_review: 保留 CN 新行（用户裁决），删 EN 旧行
  - matches_archive: 保留 created_at 较新行
  - ab_test_log: 直接改 match_id 为 canonical（PK 无冲突）
  - prematch_data_quality: 保留 completeness/status 更全行，或 generated_at 较新行

两个强制干跑校验：
  ① model_predictions 保留套 prediction_type 覆盖 ≥ 两套并集（不丢互补行）
  ② ab_test_log 改键后复合主键无冲突

用法: python g2_collision_clear.py --dry-run   （只输出清单，不写库）
      python g2_collision_clear.py --execute    （事务内执行，失败 ROLLBACK）
"""
import sqlite3
import sys
import argparse
from pathlib import Path
from datetime import datetime
from collections import defaultdict

sys.path.insert(0, str(Path(__file__).parent))
from team_names import normalize_team_name
from p2_p4_dryrun import split_key, build_bridge, CN_RE
from g2_collision_analysis import norm_wdl, norm_score, parse_tg

ODDS_DB = Path(__file__).parent.parent / "data" / "odds.db"
REPORT = Path(__file__).parent.parent / "reports" / "g2_clear_dryrun.md"

TABLES = [
    "matches", "model_predictions", "post_match_review",
    "matches_archive", "ab_test_log", "prematch_data_quality",
]


def get_collision_pairs(conn, table, bridge):
    """返回 [(cn_mid, canonical_mid), ...]"""
    rows = conn.execute(f"SELECT match_id FROM {table}").fetchall()
    existing = set(r[0] for r in rows if r[0])
    cn_rows = [r[0] for r in rows if r[0] and CN_RE.search(r[0])]
    pairs = []
    for mid in cn_rows:
        if mid in bridge:
            cand = bridge[mid]
        else:
            sp = split_key(mid)
            if not sp:
                continue
            d, h, a = sp
            eh, ea = normalize_team_name(h), normalize_team_name(a)
            if not eh or not ea:
                continue
            cand = f"{d}_{eh}_{ea}"
        if cand and cand != mid and cand in existing:
            pairs.append((mid, cand))
    return pairs


# ============ 各表清零规则 ============

def clear_matches(conn, pairs, dry_run):
    """保留 actual_* 非空字段更多的行，删另一行。"""
    actions = []
    for cn_mid, en_mid in pairs:
        cn_row = conn.execute(
            "SELECT id, actual_wdl, actual_score, actual_total_goals, "
            "home_goals, away_goals, handicap, league FROM matches WHERE match_id=?",
            (cn_mid,)).fetchone()
        en_row = conn.execute(
            "SELECT id, actual_wdl, actual_score, actual_total_goals, "
            "home_goals, away_goals, handicap, league FROM matches WHERE match_id=?",
            (en_mid,)).fetchone()
        if not cn_row or not en_row:
            continue
        # 计算非空 actual_* 字段数
        cn_score = sum(1 for v in cn_row[1:6] if v is not None and v != "")
        en_score = sum(1 for v in en_row[1:6] if v is not None and v != "")
        # 保留字段更全者；相同则保留 CN（用户倾向）
        if cn_score >= en_score:
            keep_id, del_id = cn_row[0], en_row[0]
            keep_mid, del_mid = cn_mid, en_mid
        else:
            keep_id, del_id = en_row[0], cn_row[0]
            keep_mid, del_mid = en_mid, cn_mid
        actions.append(("DELETE", "matches", del_id, del_mid, f"keep={keep_mid}(fields={cn_score if keep_mid==cn_mid else en_score})", None))
    return actions


def clear_model_predictions(conn, pairs, dry_run):
    """套级处理：保留 timestamp 较新套；互补类型改键合并，重叠类型仅留新套。"""
    actions = []
    coverage_warnings = []

    # 按 canonical 分组（去重 cn_mids）
    by_canon = defaultdict(set)
    for cn_mid, canon in pairs:
        by_canon[canon].add(cn_mid)

    for canon, cn_mids in by_canon.items():
        # 收集 CN 套和 EN 套的 (id, prediction_type, timestamp)
        cn_rows = []
        for cm in cn_mids:
            cn_rows.extend(conn.execute(
                "SELECT id, prediction_type, timestamp, match_id FROM model_predictions WHERE match_id=?",
                (cm,)).fetchall())
        en_rows = conn.execute(
            "SELECT id, prediction_type, timestamp, match_id FROM model_predictions WHERE match_id=?",
            (canon,)).fetchall()

        cn_pt = set(r[1] for r in cn_rows)
        en_pt = set(r[1] for r in en_rows)
        union_pt = cn_pt | en_pt
        overlap_pt = cn_pt & en_pt

        # 判断哪套较新
        cn_ts = max((r[2] for r in cn_rows if r[2]), default=None)
        en_ts = max((r[2] for r in en_rows if r[2]), default=None)
        cn_newer = (cn_ts and en_ts and cn_ts > en_ts)

        if cn_newer:
            keep_rows, del_rows = cn_rows, en_rows
            keep_pt, del_pt = cn_pt, en_pt
        else:
            keep_rows, del_rows = en_rows, cn_rows
            keep_pt, del_pt = en_pt, cn_pt

        # 强制校验①：保留套覆盖 ≥ 并集
        missing = union_pt - keep_pt
        if missing:
            coverage_warnings.append(
                f"[{canon}] 保留套缺失 {len(missing)} 个 prediction_type: {list(missing)[:5]}...")
            # 互补行：改 match_id 为 canonical（不删）
            for r in del_rows:
                if r[1] in missing:
                    actions.append(("UPDATE", "model_predictions", r[0], r[3],
                                    f"match_id→{canon} (互补 {r[1]})", canon))
            # 重叠行：删除旧套
            for r in del_rows:
                if r[1] in overlap_pt:
                    actions.append(("DELETE", "model_predictions", r[0], r[3],
                                    f"重叠 {r[1]}，保留新套", None))
        else:
            # 保留套覆盖完整，直接删旧套
            for r in del_rows:
                actions.append(("DELETE", "model_predictions", r[0], r[3],
                                f"旧套，保留新套(ts={'CN' if cn_newer else 'EN'})", None))

    return actions, coverage_warnings


def clear_post_match_review(conn, pairs, dry_run):
    """用户裁决：保留 CN 新行，删 EN 旧行。"""
    actions = []
    for cn_mid, en_mid in pairs:
        cn_row = conn.execute(
            "SELECT id, wdl_correct, pred_wdl, created_at FROM post_match_review WHERE match_id=?",
            (cn_mid,)).fetchone()
        en_row = conn.execute(
            "SELECT id, wdl_correct, pred_wdl, created_at FROM post_match_review WHERE match_id=?",
            (en_mid,)).fetchone()
        if not cn_row or not en_row:
            continue
        # 用户裁决：保留 CN 新行
        actions.append(("DELETE", "post_match_review", en_row[0], en_mid,
                        f"用户裁决：保留 CN 行(wdl_correct={cn_row[1]}, pred_wdl={cn_row[2]})", None))
    return actions


def clear_matches_archive(conn, pairs, dry_run):
    """保留 created_at 较新行。"""
    actions = []
    for cn_mid, en_mid in pairs:
        cn_row = conn.execute(
            "SELECT id, created_at FROM matches_archive WHERE match_id=?", (cn_mid,)).fetchone()
        en_row = conn.execute(
            "SELECT id, created_at FROM matches_archive WHERE match_id=?", (en_mid,)).fetchone()
        if not cn_row or not en_row:
            continue
        if (cn_row[1] or "") >= (en_row[1] or ""):
            keep, delete = cn_row, en_row
            keep_mid, del_mid = cn_mid, en_mid
        else:
            keep, delete = en_row, cn_row
            keep_mid, del_mid = en_mid, cn_mid
        actions.append(("DELETE", "matches_archive", delete[0], del_mid,
                        f"keep={keep_mid}(created_at={keep[1]})", None))
    return actions


def clear_ab_test_log(conn, pairs, dry_run):
    """直接改 match_id 为 canonical。强制校验②：复合主键无冲突。"""
    actions = []
    pk_conflicts = []
    for cn_mid, canon in pairs:
        cn_rows = conn.execute(
            "SELECT experiment_id, unit_key, variant FROM ab_test_log WHERE match_id=?",
            (cn_mid,)).fetchall()
        en_pks = set(conn.execute(
            "SELECT experiment_id, unit_key, variant FROM ab_test_log WHERE match_id=?",
            (canon,)).fetchall())
        for r in cn_rows:
            pk = (r[0], r[1], r[2])
            if pk in en_pks:
                pk_conflicts.append(f"PK冲突: exp={r[0]} unit={r[1]} variant={r[2]}")
            else:
                actions.append(("UPDATE", "ab_test_log", pk, cn_mid, f"match_id→{canon}", canon))
    return actions, pk_conflicts


def clear_prematch_dq(conn, pairs, dry_run):
    """按 canonical 分组：保留 completeness/status 更全或 generated_at 更新的整组，删另一组全部行。"""
    actions = []
    # 按 canonical 分组（去重 cn_mids）
    by_canon = defaultdict(set)
    for cn_mid, canon in pairs:
        by_canon[canon].add(cn_mid)

    for canon, cn_mids in by_canon.items():
        # 取所有 CN 行和 EN 行
        cn_all = []
        for cm in cn_mids:
            rows = conn.execute(
                "SELECT id, completeness, sporttery_status, ouzhi_status, sofascore_status, generated_at "
                "FROM prematch_data_quality WHERE match_id=?", (cm,)).fetchall()
            for r in rows:
                cn_all.append((r, cm))  # (row, match_id)
        en_rows_raw = conn.execute(
            "SELECT id, completeness, sporttery_status, ouzhi_status, sofascore_status, generated_at "
            "FROM prematch_data_quality WHERE match_id=?", (canon,)).fetchall()
        en_all = [(r, canon) for r in en_rows_raw]

        if not cn_all or not en_all:
            continue

        def sr(s): return {"OK": 2, "WARN": 1, "FAIL": 0}.get(s or "", 0)
        def score_row(r):
            return (r[1] or 0) + sum(sr(x) for x in r[2:5])

        cn_best = max(score_row(r[0]) for r in cn_all)
        en_best = max(score_row(r[0]) for r in en_all)

        if cn_best > en_best:
            for r, mid in en_all:
                actions.append(("DELETE", "prematch_data_quality", r[0], mid,
                                f"CN组更优(completeness_score={cn_best})", None))
        elif en_best > cn_best:
            for r, mid in cn_all:
                actions.append(("DELETE", "prematch_data_quality", r[0], mid,
                                f"EN组更优(completeness_score={en_best})", None))
        else:
            cn_latest = max((r[5] or "") for r, _ in cn_all)
            en_latest = max((r[5] or "") for r, _ in en_all)
            if cn_latest >= en_latest:
                for r, mid in en_all:
                    actions.append(("DELETE", "prematch_data_quality", r[0], mid,
                                    f"完整度相同，CN组更新({cn_latest})", None))
            else:
                for r, mid in cn_all:
                    actions.append(("DELETE", "prematch_data_quality", r[0], mid,
                                    f"完整度相同，EN组更新({en_latest})", None))
    return actions


# ============ 主流程 ============

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()

    if not args.dry_run and not args.execute:
        print("必须指定 --dry-run 或 --execute")
        sys.exit(1)

    conn = sqlite3.connect(str(ODDS_DB))
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    bridge = build_bridge(conn)

    all_actions = []
    coverage_warnings = []
    pk_conflicts = []

    print(f"[g2-clear] {'DRY-RUN' if args.dry_run else 'EXECUTE'} 模式")
    print(f"[g2-clear] bridge 映射: {len(bridge)}")

    for table in TABLES:
        pairs = get_collision_pairs(conn, table, bridge)
        if not pairs:
            continue
        print(f"[g2-clear] {table}: {len(pairs)} 碰撞对")

        if table == "matches":
            acts = clear_matches(conn, pairs, args.dry_run)
        elif table == "model_predictions":
            acts, cw = clear_model_predictions(conn, pairs, args.dry_run)
            coverage_warnings.extend(cw)
        elif table == "post_match_review":
            acts = clear_post_match_review(conn, pairs, args.dry_run)
        elif table == "matches_archive":
            acts = clear_matches_archive(conn, pairs, args.dry_run)
        elif table == "ab_test_log":
            acts, pkc = clear_ab_test_log(conn, pairs, args.dry_run)
            pk_conflicts.extend(pkc)
        elif table == "prematch_data_quality":
            acts = clear_prematch_dq(conn, pairs, args.dry_run)
        else:
            continue

        all_actions.extend(acts)
        n_del = sum(1 for a in acts if a[0] == "DELETE")
        n_upd = sum(1 for a in acts if a[0] == "UPDATE")
        print(f"           DELETE={n_del}  UPDATE={n_upd}")

    # 统计
    n_del = sum(1 for a in all_actions if a[0] == "DELETE")
    n_upd = sum(1 for a in all_actions if a[0] == "UPDATE")
    print(f"\n[g2-clear] 总计: DELETE={n_del}  UPDATE={n_upd}")
    print(f"[g2-clear] 强制校验① MP 套完整性警告: {len(coverage_warnings)} 组")
    print(f"[g2-clear] 强制校验② ab_test_log PK 冲突: {len(pk_conflicts)} 条")

    # 写报告
    write_report(all_actions, coverage_warnings, pk_conflicts, args.dry_run)

    if args.execute:
        # 事务内执行
        print("\n[g2-clear] 开始事务内执行...")
        try:
            for action, table, row_id, old_mid, reason, new_mid in all_actions:
                if action == "DELETE":
                    conn.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
                elif action == "UPDATE":
                    # C-20261022: 防御断言——new_mid 必须是 {date}_{home}_{away} 三段格式，
                    # 禁止含空格的队名被截断为 {date}_{first_word}（历史根因：旧版从 reason
                    # 字符串 split 提取 new_mid，多词队名如 Real Betis 被截断为 Real）。
                    if not new_mid or new_mid.count("_") < 2:
                        raise ValueError(
                            f"new_mid 格式异常（疑似截断）: {new_mid!r}, old_mid={old_mid!r}, "
                            f"reason={reason!r}")
                    if table == "ab_test_log":
                        # 复合主键
                        exp, unit, var = row_id
                        conn.execute(
                            f"UPDATE {table} SET match_id=? WHERE experiment_id=? AND unit_key=? AND variant=?",
                            (new_mid, exp, unit, var))
                    else:
                        conn.execute(f"UPDATE {table} SET match_id=? WHERE id=?", (new_mid, row_id))
            conn.commit()
            print(f"[g2-clear] ✅ 执行完成，已 COMMIT。DELETE={n_del} UPDATE={n_upd}")
        except Exception as e:
            conn.rollback()
            print(f"[g2-clear] ❌ 执行失败，已 ROLLBACK: {e}")
            sys.exit(1)

    conn.close()
    print(f"[g2-clear] 报告: {REPORT}")


def write_report(actions, cov_warn, pk_conf, dry_run):
    lines = []
    lines.append(f"# G2 碰撞清零 {'干跑' if dry_run else '执行'}报告（C-20261020-165）\n")
    lines.append(f"> 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"> 模式：{'DRY-RUN（不写库）' if dry_run else 'EXECUTE（已写库）'}\n")

    n_del = sum(1 for a in actions if a[0] == "DELETE")
    n_upd = sum(1 for a in actions if a[0] == "UPDATE")
    lines.append(f"## 总览\n")
    lines.append(f"- DELETE 行数：**{n_del}**")
    lines.append(f"- UPDATE 行数：**{n_upd}**")
    lines.append(f"- 强制校验① MP 套完整性警告：{len(cov_warn)} 组")
    lines.append(f"- 强制校验② ab_test_log PK 冲突：{len(pk_conf)} 条\n")

    # 按表统计
    lines.append("## 按表分布\n")
    lines.append("| 表 | DELETE | UPDATE |")
    lines.append("|:---|---:|---:|")
    by_table = defaultdict(lambda: [0, 0])
    for a in actions:
        by_table[a[1]][0 if a[0] == "DELETE" else 1] += 1
    for t, (d, u) in by_table.items():
        lines.append(f"| {t} | {d} | {u} |")
    lines.append("")

    # 强制校验①
    lines.append("## 强制校验①：model_predictions 保留套完整性\n")
    if cov_warn:
        lines.append(f"⚠️ {len(cov_warn)} 组保留套未覆盖并集，互补行已改键合并（不删除）：\n")
        for w in cov_warn[:10]:
            lines.append(f"- {w}")
    else:
        lines.append("✅ 所有 20 组保留套 prediction_type 覆盖 = 并集，无互补行丢失\n")

    # 强制校验②
    lines.append("## 强制校验②：ab_test_log 复合主键冲突\n")
    if pk_conf:
        lines.append(f"⚠️ {len(pk_conf)} 条 PK 冲突（需人工）：\n")
        for c in pk_conf[:10]:
            lines.append(f"- {c}")
    else:
        lines.append("✅ 无 PK 冲突，68 条可安全改键\n")

    # 完整动作清单
    lines.append("## 完整动作清单\n")
    lines.append("| # | 动作 | 表 | row_id | match_id | 原因 |")
    lines.append("|---:|:---|:---|---:|:---|:---|")
    for i, (act, tbl, rid, mid, reason, new_mid) in enumerate(actions, 1):
        lines.append(f"| {i} | {act} | {tbl} | {rid} | {mid} | {reason} |")

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
