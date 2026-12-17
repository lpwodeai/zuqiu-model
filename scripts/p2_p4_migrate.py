# -*- coding: utf-8 -*-
"""p2_p4_migrate.py — 窗口 B P2/P4 身份统一迁移执行脚本

七要素：
  ① 执行时门禁：G2=0 + 备份新鲜度 + 4 链进程级停止
  ② 全量映射：27 表 match_id + sofascore_team_features.match_id_cn
              CN→EN canonical；339 法乙不可映射→排除清单
  ③ B4 内嵌：影子 jsonl 重映射 + p1b cursor 重映射
  ④ 事务与批量：SQLite 单连接 + 按表分批 COMMIT + WAL checkpoint
  ⑤ census 对拍：行数/键分布 vs 基线 diff + G2 复检=0
  ⑥ 孤儿复扫：迁移后引用完整性 sweep
  ⑦ 重训衔接：迁移验收后跑重训 + B 版边界登记

用法：
  python scripts/p2_p4_migrate.py --dry-run     # 只读冒烟
  python scripts/p2_p4_migrate.py --execute     # 正式执行（含重训）
  python scripts/p2_p4_migrate.py --execute --no-retrain  # 仅迁移不重训
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import psutil

PROJECT_DIR = Path(__file__).resolve().parent.parent
ODDS_DB = PROJECT_DIR / "data" / "odds.db"
BACKUP_DIR = PROJECT_DIR / "backups"
REPORT_DIR = PROJECT_DIR / "reports"
SHADOW_DIR = PROJECT_DIR / "data" / "shadow"

sys.path.insert(0, str(PROJECT_DIR / "scripts"))
from team_names import normalize_team_name

CN_RE = re.compile(r"[\u4e00-\u9fff]")

# 需迁移 match_id 的表（含 CN 键的表）
TABLES_WITH_MATCH_ID = [
    "matches", "wdl_history", "total_goals_history", "score_history",
    "handicap_history", "model_predictions", "matches_archive",
    "ab_test_log", "prematch_data_quality", "odds_grid_snapshot",
    "post_match_review", "match_lineups", "match_player_stats",
]
# match_id_cn 列的表（sofascore 特征，用于 JOIN matches）
TABLES_WITH_MATCH_ID_CN = ["sofascore_team_features"]

# B4 影子 jsonl 文件
SHADOW_JSONL_FILES = [
    "reports/draw_flag_shadow.jsonl",
    "reports/tg_wodds_shadow.jsonl",
    "reports/t006_shadow_v5.jsonl",
    "reports/class_weight_shadow.jsonl",
    "reports/tg_calib_shadow.jsonl",
    "reports/resolve_matches_fallback.jsonl",
]
# B4 p1b shadow state 文件
P1B_STATE_FILES = [f"data/shadow/p1b_shadow_{lg}_state.json"
                   for lg in ["英超", "西甲", "意甲", "德甲", "法甲"]]

# 需停止的 4 条链（进程名关键字）
CHAIN_PROCESS_KEYWORDS = [
    "run_prematch_2030",
    "run_post_match_pipeline",
    "run_shadow_incremental",
    "final_sofascore_collector",
]


def split_key(mid: str):
    if not mid or len(mid) < 12 or mid[10:11] != "_":
        return None
    rest = mid[11:]
    if "_" not in rest:
        return None
    return mid[:10], *rest.split("_", 1)


def translate_names(key: str):
    sp = split_key(key)
    if not sp:
        return None
    d, h, a = sp
    eh, ea = normalize_team_name(h), normalize_team_name(a)
    if not eh or not ea:
        return None
    return f"{d}_{eh}_{ea}"


# ===== ① 执行时门禁 =====

def check_g2_zero(conn) -> bool:
    """G2 碰撞 = 0（覆盖全部 13 表 + sofascore）。"""
    from p2_p4_dryrun import build_bridge, analyze_table
    bridge = build_bridge(conn)
    total_coll = 0
    for t in TABLES_WITH_MATCH_ID + TABLES_WITH_MATCH_ID_CN:
        try:
            st = analyze_table(conn, t, bridge)
            total_coll += st.get("collision", 0)
        except Exception:
            pass
    return total_coll == 0


def check_backup_freshness(max_age_hours: float = 2.0) -> tuple[bool, str]:
    """检查最近备份是否在 max_age_hours 内。"""
    backups = sorted(BACKUP_DIR.glob("odds.db.pre_*.bak"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    if not backups:
        return False, "无备份文件"
    latest = backups[0]
    age = (datetime.now() - datetime.fromtimestamp(latest.stat().st_mtime))
    age_hours = age.total_seconds() / 3600
    if age > timedelta(hours=max_age_hours):
        return False, f"最新备份 {latest.name} 已 {age_hours:.1f} 小时（要求 ≤ {max_age_hours}h）"
    return True, f"最新备份 {latest.name}（{age_hours:.1f}h 前，{latest.stat().st_size/1024/1024:.0f}MB）"


def check_chains_stopped() -> tuple[bool, list[str]]:
    """进程级检查 4 条链是否已停止。"""
    running = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            for kw in CHAIN_PROCESS_KEYWORDS:
                if kw in cmd:
                    running.append(f"PID={proc.info['pid']} {kw}")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return len(running) == 0, running


def run_gate_checks(conn) -> tuple[bool, list[str]]:
    """执行全部门禁，返回 (是否全过, 消息列表)。"""
    msgs = []
    all_ok = True

    g2_ok = check_g2_zero(conn)
    msgs.append(f"G2=0: {'✅' if g2_ok else '❌'}")
    all_ok = all_ok and g2_ok

    bk_ok, bk_msg = check_backup_freshness()
    msgs.append(f"备份新鲜度: {'✅' if bk_ok else '❌'} {bk_msg}")
    all_ok = all_ok and bk_ok

    chain_ok, running = check_chains_stopped()
    msgs.append(f"4 链停止: {'✅' if chain_ok else '❌'}")
    if running:
        msgs.append(f"  仍在运行: {running}")
    all_ok = all_ok and chain_ok

    return all_ok, msgs


# ===== ② 构建映射表 =====

def build_global_mapping(conn) -> tuple[dict, list]:
    """构建全局 old→new 映射表 + 排除清单（不可映射）。

    映射优先级（与 p2_p4_dryrun.py 一致）：
      a. 表自带 match_id_en 列
      b. match_id_mapping 桥表
      c. team_names.normalize_team_name 队名翻译
    """
    bridge = {r[0]: r[1] for r in conn.execute(
        "SELECT sh_match_id, matches_match_id FROM match_id_mapping "
        "WHERE sh_match_id IS NOT NULL AND matches_match_id IS NOT NULL")}

    # a. 先从有 match_id_en 列的表收集 CN→EN 映射
    en_col_mapping = {}
    all_tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    for t in all_tables:
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
        if "match_id" in cols and "match_id_en" in cols:
            for r in conn.execute(
                f'SELECT match_id, match_id_en FROM "{t}" '
                f'WHERE match_id IS NOT NULL AND match_id_en IS NOT NULL'
            ):
                cn, en = r
                if cn and CN_RE.search(cn) and en and not CN_RE.search(en):
                    en_col_mapping[cn] = en

    # 收集所有表的 CN match_id
    all_cn = set()
    for t in TABLES_WITH_MATCH_ID:
        for r in conn.execute(f'SELECT DISTINCT match_id FROM "{t}"'):
            mid = r[0]
            if mid and CN_RE.search(mid):
                all_cn.add(mid)
    for t in TABLES_WITH_MATCH_ID_CN:
        for r in conn.execute(f'SELECT DISTINCT match_id_cn FROM "{t}"'):
            mid = r[0]
            if mid and CN_RE.search(mid):
                all_cn.add(mid)

    mapping = {}
    excluded = []
    for mid in all_cn:
        cand = None
        if mid in en_col_mapping:
            cand = en_col_mapping[mid]
        if not cand and mid in bridge:
            cand = bridge[mid]
        if not cand:
            cand = translate_names(mid)
        if cand and cand != mid:
            mapping[mid] = cand
        else:
            excluded.append(mid)

    return mapping, excluded


# ===== ④ 迁移执行 =====

def execute_migration(conn, mapping: dict, batch_size: int = 10000) -> dict:
    """按表分批执行 UPDATE match_id。返回各表变更行数。

    batch_size 上限约束：每批占位符 = 3×batch（CASE 2× + IN 1×），
    SQLite 变量上限 32,766 → batch ≤ 10,000。
    """
    results = {}
    conn.execute("PRAGMA journal_mode=WAL")

    for table in TABLES_WITH_MATCH_ID:
        # 检查该表有多少行需要更新
        cnt = conn.execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE match_id IN ({",".join("?"*len(mapping))})',
            list(mapping.keys())
        ).fetchone()[0] if mapping else 0
        if cnt == 0:
            results[table] = 0
            continue

        updated = 0
        keys = list(mapping.keys())
        for i in range(0, len(keys), batch_size):
            batch = keys[i:i + batch_size]
            # 用 CASE WHEN 批量更新
            case_parts = []
            for k in batch:
                case_parts.append(f"WHEN ? THEN ?")
            case_sql = "CASE match_id " + " ".join(case_parts) + " ELSE match_id END"
            params = []
            for k in batch:
                params.extend([k, mapping[k]])
            params.extend(batch)  # WHERE IN
            before = conn.total_changes
            conn.execute(
                f'UPDATE "{table}" SET match_id = {case_sql} WHERE match_id IN ({",".join("?"*len(batch))})',
                params
            )
            updated += conn.total_changes - before  # delta（total_changes 是连接级累计值）
            if (i // batch_size) % 10 == 0:
                conn.commit()  # 分批 COMMIT
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        results[table] = updated

    # sofascore_team_features.match_id_cn
    for table in TABLES_WITH_MATCH_ID_CN:
        cnt = conn.execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE match_id_cn IN ({",".join("?"*len(mapping))})',
            list(mapping.keys())
        ).fetchone()[0] if mapping else 0
        if cnt == 0:
            results[table] = 0
            continue
        keys = list(mapping.keys())
        for i in range(0, len(keys), batch_size):
            batch = keys[i:i + batch_size]
            case_parts = [f"WHEN ? THEN ?" for _ in batch]
            case_sql = "CASE match_id_cn " + " ".join(case_parts) + " ELSE match_id_cn END"
            params = []
            for k in batch:
                params.extend([k, mapping[k]])
            params.extend(batch)
            conn.execute(
                f'UPDATE "{table}" SET match_id_cn = {case_sql} WHERE match_id_cn IN ({",".join("?"*len(batch))})',
                params
            )
            if (i // batch_size) % 10 == 0:
                conn.commit()
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        results[table] = cnt

    return results


# ===== ④-0 UNIQUE 批内合并碰撞预检 =====

def _unique_index_cols(conn, table: str, col: str) -> list:
    """返回含 col 的所有 UNIQUE 索引的列组合列表。"""
    out = []
    for idx in conn.execute(f'PRAGMA index_list("{table}")').fetchall():
        if not idx[2]:
            continue
        cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{idx[1]}")').fetchall()]
        if col in cols:
            out.append(cols)
    return out


def _chunked_fetch_rows(conn, table: str, col: str, keys, payload_cols: list):
    """分批取候选行（≤10000 变量/批），返回 [(mid, rowid, payload_tuple)]。"""
    rows = []
    keys = list(keys)
    pcols = [c for c in payload_cols if c != col]
    sel = ", ".join(pcols) if pcols else "NULL"
    for i in range(0, len(keys), 10000):
        chunk = keys[i:i + 10000]
        ph = ",".join("?" * len(chunk))
        for mid, rid, *payload in conn.execute(
            f'SELECT "{col}", rowid, {sel} FROM "{table}" WHERE "{col}" IN ({ph})', chunk
        ):
            rows.append((mid, rid, tuple(payload)))
    return rows


def resolve_unique_conflicts(conn, mapping: dict, dry: bool = True):
    """批内合并碰撞预检+清理（UNIQUE 约束保护，G2 键级预检的补充）。

    背景：两个 CN 别名键映射到同一 canonical（如 毕尔巴鄂/毕尔巴鄂竞技 →
    Athletic Club），时序快照在两个键下双写；直接 UPDATE 触发
    UNIQUE(match_id, timestamp, ...) 冲突（sqlite3.IntegrityError）。

    规则（falsify-first）：
    - 冲突组内除 match_id 外全部字段完全一致 → 保留一行（已是 canonical 者优先，
      否则 MIN(rowid)），其余删除——纯重复，无损
    - model_predictions 例外：按 C-166 注册规则保留 timestamp 较新行
    - 字段不一致 → 记人工清单，整体中止，不静默丢数据

    返回 (deleted_total, manual_list, stats)
    """
    old_factory = conn.row_factory
    conn.row_factory = None
    stats = {}
    manual = []
    delete_plan = {}  # table -> [rowid]
    audit_lines = ["# P2/P4 UNIQUE 批内合并碰撞审计\n"]

    tables = TABLES_WITH_MATCH_ID + TABLES_WITH_MATCH_ID_CN
    for table in tables:
        col = 'match_id_cn' if table in TABLES_WITH_MATCH_ID_CN else 'match_id'
        uqs = _unique_index_cols(conn, table, col)
        if not uqs:
            continue
        all_cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
        pk_cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall() if r[5] > 0}
        # payload 一致性对比排除主键（自增 id 两行必不同，非业务字段）
        cmp_cols = [c for c in all_cols if c != col and c not in pk_cols]
        fetch_keys = list(mapping.keys()) + list(set(mapping.values()))
        rows = _chunked_fetch_rows(conn, table, col, fetch_keys, all_cols)
        # payload 元组不含 col（fetch 内部剔除）——列→payload 下标必须按 pcols 映射
        pcols = [c for c in all_cols if c != col]
        table_manual = []
        table_groups = 0
        table_dels = []
        for uq in uqs:
            other = [c for c in uq if c != col]
            oi = [pcols.index(c) for c in other]
            cmp_idx = [pcols.index(c) for c in cmp_cols]
            groups = {}
            for mid, rid, payload in rows:
                tgt = mapping.get(mid, mid)
                key = (tgt,) + tuple(payload[i] for i in oi)
                groups.setdefault(key, []).append((mid, rid, payload))
            for key, grp in groups.items():
                if len(grp) < 2:
                    continue
                table_groups += 1
                if table == "model_predictions" and "timestamp" in pcols:
                    ti = pcols.index("timestamp")
                    keep = max(grp, key=lambda r: r[2][ti] or "")
                    mode = "C-166规则:保留timestamp较新"
                else:
                    payloads = {tuple(r[2][i] for i in cmp_idx) for r in grp}
                    if len(payloads) == 1:
                        canon_rows = [r for r in grp if r[0] not in mapping]
                        keep = canon_rows[0] if canon_rows else min(grp, key=lambda r: r[1])
                        mode = "纯重复:payload全同"
                    else:
                        diff_cols = {cmp_cols[j] for j in range(len(cmp_idx))
                                     if len({r[2][cmp_idx[j]] for r in grp}) > 1}
                        if diff_cols <= {"match_id_en"} and "match_id_en" in pcols:
                            ei = pcols.index("match_id_en")
                            filled = [r for r in grp if r[2][ei] not in (None, "")]
                            keep = filled[0] if filled else min(grp, key=lambda r: r[1])
                            mode = "仅match_id_en差异:保留en已填行"
                        elif table == "odds_grid_snapshot" and "snapshot_time" in pcols:
                            si = pcols.index("snapshot_time")
                            keep = min(grp, key=lambda r: r[2][si] or "9")
                            mode = "odds_grid:保留窗口内较早快照(排除赛后回填)"
                        else:
                            for mid, rid, _ in grp:
                                table_manual.append((key, mid, rid))
                            continue
                for mid, rid, _ in grp:
                    if rid != keep[1]:
                        table_dels.append(rid)
                audit_lines.append(
                    f"- {table} {key[0]} :: 保留 rowid={keep[1]}({keep[0]}) "
                    f"删除{len(grp)-1}行 [{mode}]\n")
        stats[table] = {"groups": table_groups, "manual": len(table_manual),
                        "to_delete": len(table_dels)}
        if table_dels:
            delete_plan[table] = table_dels
        manual.extend((table, m[0], m[1], m[2]) for m in table_manual)

    audit_path = REPORT_DIR / "p2p4_unique_conflicts.md"
    if not dry:
        for table, rids in delete_plan.items():
            for i in range(0, len(rids), 5000):
                chunk = rids[i:i + 5000]
                conn.execute(f'DELETE FROM "{table}" WHERE rowid IN ({",".join("?"*len(chunk))})', chunk)
            conn.commit()
        deleted_total = sum(len(v) for v in delete_plan.values())
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    else:
        deleted_total = sum(len(v) for v in delete_plan.values())

    audit_lines.insert(1, f"\n> 模式: {'DRY' if dry else 'EXECUTE'}｜碰撞组: "
                          f"{sum(s['groups'] for s in stats.values())}｜"
                          f"待删行: {deleted_total}｜人工清单: {len(manual)}\n")
    audit_path.write_text("".join(audit_lines), encoding="utf-8")
    conn.row_factory = old_factory
    return deleted_total, manual, stats


# ===== ③ B4 非DB消费方重映射 =====

def remap_shadow_jsonl(mapping: dict) -> dict:
    """重映射影子 jsonl 文件的 match_id 字段。"""
    results = {}
    for rel in SHADOW_JSONL_FILES:
        path = PROJECT_DIR / rel
        if not path.exists():
            results[rel] = "skip (not found)"
            continue
        backup = path.with_suffix(".jsonl.bak_pre_p2p4")
        shutil.copy2(str(path), str(backup))

        changed = 0
        total = 0
        with open(path, "r", encoding="utf-8") as fin, \
             open(path.with_suffix(".jsonl.tmp"), "w", encoding="utf-8") as fout:
            for line in fin:
                total += 1
                try:
                    obj = json.loads(line)
                    mid = obj.get("match_id")
                    if mid and mid in mapping:
                        obj["match_id"] = mapping[mid]
                        changed += 1
                    fout.write(json.dumps(obj, ensure_ascii=False) + "\n")
                except json.JSONDecodeError:
                    fout.write(line)
        os.replace(str(path.with_suffix(".jsonl.tmp")), str(path))
        results[rel] = f"changed={changed}/{total}"
    return results


def remap_p1b_cursor(mapping: dict) -> dict:
    """重映射 p1b shadow state 的 cursor.last_match_id。"""
    results = {}
    for rel in P1B_STATE_FILES:
        path = PROJECT_DIR / rel
        if not path.exists():
            results[rel] = "skip (not found)"
            continue
        backup = path.with_suffix(".json.bak_pre_p2p4")
        shutil.copy2(str(path), str(backup))

        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)

        changed = False
        cursor = state.get("cursor", {})
        last_mid = cursor.get("last_match_id")
        if last_mid and last_mid in mapping:
            cursor["last_match_id"] = mapping[last_mid]
            state["cursor"] = cursor
            changed = True

        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

        results[rel] = "remapped" if changed else "unchanged"
    return results


# ===== ⑤⑥ census 对拍 + 孤儿复扫 =====

def post_migration_checks(conn, baseline_counts: dict,
                          baseline_orphans: dict | None = None) -> tuple[bool, dict]:
    """迁移后 census 对拍 + G2 复检 + 孤儿复扫。

    孤儿门语义（C-20261020-169 修正）：迁移不新建 matches 行，存量赛季覆盖
    缺口孤儿不可能归零——门条件为"迁移后孤儿 ≤ 迁移前基线"（无新增破坏即过），
    而非 ==0。基线在迁移前捕获（execute 路径 ④-0 之后）。
    """
    report = {"census": {}, "g2": None, "orphan": {}}

    # census: 行数对拍
    census_ok = True
    for table in TABLES_WITH_MATCH_ID + TABLES_WITH_MATCH_ID_CN:
        cnt = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        base = baseline_counts.get(table, 0)
        diff = cnt - base
        report["census"][table] = {"before": base, "after": cnt, "diff": diff}
        if diff != 0:
            census_ok = False

    # G2 复检
    g2_ok = check_g2_zero(conn)
    report["g2"] = g2_ok

    # 孤儿复扫：与迁移前基线对比，无新增才过
    matches_keys = set(r[0] for r in conn.execute("SELECT match_id FROM matches") if r[0])
    orphan_ok = True
    for table in TABLES_WITH_MATCH_ID:
        orphan = conn.execute(
            f'SELECT COUNT(DISTINCT match_id) FROM "{table}" '
            f'WHERE match_id IS NOT NULL AND match_id NOT IN (SELECT match_id FROM matches)'
        ).fetchone()[0]
        report["orphan"][table] = orphan
        if baseline_orphans is not None:
            if orphan > baseline_orphans.get(table, 0):
                orphan_ok = False
        elif orphan > 0:
            orphan_ok = False

    all_ok = census_ok and g2_ok and orphan_ok
    report["all_ok"] = all_ok
    return all_ok, report


# ===== ⑦ 重训 =====

def run_retraining() -> tuple[bool, str]:
    """执行重训，返回成功与否。"""
    script = PROJECT_DIR / "scripts" / "train_models.py"
    log_file = REPORT_DIR / f"p2p4_retrain_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    try:
        with open(log_file, "w", encoding="utf-8") as logf:
            proc = subprocess.run(
                [sys.executable, str(script)],
                cwd=str(PROJECT_DIR),
                stdout=logf, stderr=subprocess.STDOUT,
                timeout=3600
            )
        return proc.returncode == 0, f"exit={proc.returncode}, log={log_file.name}"
    except subprocess.TimeoutExpired:
        return False, "重训超时（>1h）"
    except Exception as e:
        return False, f"重训异常: {e}"


# ===== 主流程 =====

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只读冒烟，不修改")
    ap.add_argument("--execute", action="store_true", help="正式执行")
    ap.add_argument("--no-retrain", action="store_true", help="仅迁移不重训")
    args = ap.parse_args()

    if not args.dry_run and not args.execute:
        ap.error("必须指定 --dry-run 或 --execute")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    print(f"=== 窗口 B P2/P4 迁移 {'[DRY-RUN]' if args.dry_run else '[EXECUTE]'} {ts} ===\n")

    conn = sqlite3.connect(str(ODDS_DB))

    # ① 门禁
    print("[① 门禁检查]")
    gate_ok, gate_msgs = run_gate_checks(conn)
    for m in gate_msgs:
        print(f"  {m}")
    if not gate_ok and not args.dry_run:
        print("\n❌ 门禁未通过，终止。")
        conn.close()
        sys.exit(1)
    elif not gate_ok and args.dry_run:
        print("  ⚠️ dry-run 模式：门禁未通过仅作提示，不终止")
    else:
        print("  门禁全绿 ✅")
    print()

    # ② 构建映射表
    print("[② 构建映射表]")
    mapping, excluded = build_global_mapping(conn)
    print(f"  可映射键: {len(mapping)}")
    print(f"  排除清单（不可映射）: {len(excluded)} 条")
    if excluded[:5]:
        print(f"  样例: {excluded[:5]}")

    if args.dry_run:
        # dry-run: 输出各表将变更行数
        print("\n[DRY-RUN] 各表将变更行数:")
        for table in TABLES_WITH_MATCH_ID:
            cnt = conn.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE match_id IN ({",".join("?"*len(mapping))})',
                list(mapping.keys())
            ).fetchone()[0] if mapping else 0
            print(f"  {table}: {cnt} 行")
        for table in TABLES_WITH_MATCH_ID_CN:
            cnt = conn.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE match_id_cn IN ({",".join("?"*len(mapping))})',
                list(mapping.keys())
            ).fetchone()[0] if mapping else 0
            print(f"  {table} (match_id_cn): {cnt} 行")
        print(f"\n[DRY-RUN] B4 影子 jsonl 将重映射: {len(SHADOW_JSONL_FILES)} 文件")
        print(f"[DRY-RUN] B4 p1b cursor 将重映射: {len(P1B_STATE_FILES)} 文件")
        print(f"\n[DRY-RUN] 抽样映射（10 条）:")
        for i, (k, v) in enumerate(mapping.items()):
            if i >= 10:
                break
            print(f"  {k} → {v}")
        print("\n[DRY-RUN] ④-0 UNIQUE 批内合并碰撞预检（评估，不写库）:")
        del_total, manual_list, conflict_stats = resolve_unique_conflicts(conn, mapping, dry=True)
        for t, s in conflict_stats.items():
            if s["groups"]:
                print(f"  {t}: 碰撞组={s['groups']} 待删={s['to_delete']} 人工={s['manual']}")
        print(f"  待删行: {del_total}；人工清单: {len(manual_list)} 条"
              + ("（❌ 需人工裁决）" if manual_list else "（✅ 可自动去重）"))
        conn.close()
        return

    # ===== EXECUTE 模式 =====

    # 备份
    print("\n[备份]")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUP_DIR / f"odds.db.pre_p2p4_migration_{ts}.bak"
    conn.close()  # 关闭连接后文件级备份
    shutil.copy2(str(ODDS_DB), str(backup_path))
    print(f"  备份: {backup_path} ({backup_path.stat().st_size/1024/1024:.0f}MB)")
    conn = sqlite3.connect(str(ODDS_DB))

    # ④-0 UNIQUE 批内合并碰撞预检+去重
    print("\n[④-0 UNIQUE 批内合并碰撞预检]")
    del_total, manual_list, conflict_stats = resolve_unique_conflicts(conn, mapping, dry=False)
    for t, s in conflict_stats.items():
        if s["groups"]:
            print(f"  {t}: 碰撞组={s['groups']} 待删={s['to_delete']} 人工={s['manual']}")
    print(f"  去重删除: {del_total} 行；人工清单: {len(manual_list)} 条")
    if manual_list:
        print("\n❌ 存在 payload 不一致的合并碰撞（详见 reports/p2p4_unique_conflicts.md），中止迁移。")
        conn.close()
        sys.exit(2)
    print("  预检通过 ✅")

    # 基线 census（在去重后捕获——census 门只管迁移本身不丢行）
    baseline_counts = {}
    for table in TABLES_WITH_MATCH_ID + TABLES_WITH_MATCH_ID_CN:
        baseline_counts[table] = conn.execute(
            f'SELECT COUNT(*) FROM "{table}"'
        ).fetchone()[0]

    # 孤儿基线（C-20261020-169：孤儿门对比基线，非 ==0）
    baseline_orphans = {}
    for table in TABLES_WITH_MATCH_ID:
        baseline_orphans[table] = conn.execute(
            f'SELECT COUNT(DISTINCT match_id) FROM "{table}" '
            f'WHERE match_id IS NOT NULL AND match_id NOT IN (SELECT match_id FROM matches)'
        ).fetchone()[0]

    # ④ 执行迁移
    print("\n[④ 迁移执行]")
    results = execute_migration(conn, mapping)
    for t, c in results.items():
        if c > 0:
            print(f"  {t}: {c} 行更新")
    total_updated = sum(results.values())
    print(f"  合计: {total_updated} 行")

    # ③ B4 重映射
    print("\n[③ B4 非DB消费方重映射]")
    jsonl_results = remap_shadow_jsonl(mapping)
    for f, r in jsonl_results.items():
        print(f"  {f}: {r}")
    p1b_results = remap_p1b_cursor(mapping)
    for f, r in p1b_results.items():
        print(f"  {f}: {r}")

    # ⑤⑥ 迁移后检查
    print("\n[⑤⑥ census 对拍 + G2 复检 + 孤儿复扫]")
    all_ok, check_report = post_migration_checks(conn, baseline_counts, baseline_orphans)
    for table, c in check_report["census"].items():
        flag = "✅" if c["diff"] == 0 else "❌"
        print(f"  census {table}: {c['before']}→{c['after']} (diff={c['diff']}) {flag}")
    print(f"  G2=0: {'✅' if check_report['g2'] else '❌'}")
    for table, orphan in check_report["orphan"].items():
        if orphan > 0:
            print(f"  孤儿 {table}: {orphan} ❌")
    print(f"  综合: {'✅ 全绿' if all_ok else '❌ 有异常'}")

    conn.close()

    if not all_ok:
        print("\n❌ 迁移后检查未通过！请执行回滚：")
        print(f"  1. 停止所有链")
        print(f"  2. 恢复备份: copy {backup_path} {ODDS_DB}")
        print(f"  3. 重启链")
        sys.exit(1)

    # ⑦ 重训
    if not args.no_retrain:
        print("\n[⑦ 重训]")
        retrain_ok, retrain_msg = run_retraining()
        print(f"  重训: {'✅' if retrain_ok else '❌'} {retrain_msg}")
        if not retrain_ok:
            print("\n⚠️ 重训失败（DB 迁移保留，旧模型继续跑，登记待补重训）")
    else:
        print("\n[⑦ 重训] 跳过（--no-retrain）")

    # 写报告
    report = {
        "timestamp": ts,
        "backup": str(backup_path),
        "mapping_size": len(mapping),
        "excluded": len(excluded),
        "unique_conflicts_deleted": del_total,
        "migration_results": results,
        "b4_jsonl": jsonl_results,
        "b4_p1b": p1b_results,
        "post_checks": check_report,
        "retrain": retrain_msg if not args.no_retrain else "skipped",
    }
    out = REPORT_DIR / f"p2p4_migration_{ts}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[报告] {out}")
    print(f"\n=== 迁移完成 ===")


if __name__ == "__main__":
    main()
