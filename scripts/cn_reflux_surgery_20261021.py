# -*- coding: utf-8 -*-
"""
A2+A3 幂等数据手术（C-20261021-176）：莱万特 CN 幻影键清除 + 真实观测迁移
====================================================================
默认 dry-run（只打印计划动作与行数）；--execute 才执行：
  1. sqlite3 backup API 备份 odds.db -> backups/odds_backup_preC176surgery_<ts>.db
  2. 单事务执行 DELETE / UPDATE（全部幂等：二跑零变更）
  3. 事务后重扫描验证：两支幻影键残留必须为 0

手术规则（A1 dry-run 2026-10-21 定案）：
  DELETE 幻影身份/降级运行产物：
    - matches             2026-10-22_莱万特_毕尔巴鄂                ×1
    - model_predictions   2026-10-22_莱万特_毕尔巴鄂                ×116（12:07 降级运行）
    - prematch_data_quality 2026-10-22_莱万特_毕尔巴鄂              ×1
    - wdl/hcp/tg/score 的 CN 键 @2026-10-20 09:50:47 行 —— 仅当 EN 键同戳同 payload
      （迁移源重复拷贝）；EN 侧缺失或 payload 不同则改为迁移
  MIGRATE 真实赔率观测（11:17 写者产物，销售日前缀 -> 比赛日 EN 键）：
    - wdl_history    id 82554 @2026-10-21 11:17:14 -> EN 键
    - handicap_history id 86108 @2026-10-21 11:17:19 -> EN 键
  附带（幂等条件更新）：
    - matches.league 回填 '西甲'（仅 EN 键且 league 为空时）
  jsonl 审计流不动（append-only 铁律，统计端桥接归一）。
"""
import os
import sys
import io
import sqlite3
import datetime

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace") \
    if hasattr(sys.stdout, "buffer") else None

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(PROJECT, "data", "odds.db")
BACKUP_DIR = os.path.join(PROJECT, "backups")

EN_KEY = "2026-10-22_Levante UD_Athletic Club"
PH_DATE = "2026-10-22_莱万特_毕尔巴鄂"   # 幻影比赛日键（午间批 12:07 降级运行）
PH_SALE = "2026-10-21_莱万特_毕尔巴鄂"   # 幻影销售日键（11:17 写者 + 迁移源拷贝）

PHANTOM_KEYS = (PH_DATE, PH_SALE)


def num(v):
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return v


def main(execute: bool):
    mode = "EXECUTE" if execute else "DRY-RUN"
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    print(f"库: {DB}\n模式: {mode}")

    stats = {}

    # ---------- 备份 ----------
    if execute:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        bpath = os.path.join(BACKUP_DIR, f"odds_backup_preC176surgery_{ts}.db")
        src = sqlite3.connect(DB)
        dst = sqlite3.connect(bpath)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        print(f"[备份] {bpath} ({os.path.getsize(bpath) / 1e6:.1f} MB)")

    # ---------- 事务 ----------
    if execute:
        cur.execute("BEGIN")

    print("\n-- DELETE 幻影身份/降级运行产物 --")
    for t in ("matches", "model_predictions", "prematch_data_quality"):
        if execute:
            cur.execute(f"DELETE FROM {t} WHERE match_id=?", (PH_DATE,))
            n = cur.rowcount
        else:
            n = cur.execute(
                f"SELECT COUNT(*) FROM {t} WHERE match_id=?", (PH_DATE,)).fetchone()[0]
        stats[f"del_{t}"] = n
        print(f"  [del_{t}] {n} 行")

    print("\n-- CN 键 @09:50:47 快照行：payload 对拍后删或迁 --")
    snap_ts = "2026-10-20 09:50:47"
    for t, cols in [
        ("wdl_history", ["win_a", "draw", "win_b"]),
        ("handicap_history", ["hcp_win", "hcp_draw", "hcp_lose"]),
        ("total_goals_history", ["goals_0", "goals_1", "goals_2", "goals_3",
                                 "goals_4", "goals_5", "goals_6", "goals_7_plus"]),
    ]:
        cn = cur.execute(
            f"SELECT * FROM {t} WHERE match_id=? AND timestamp=?", (PH_SALE, snap_ts)).fetchall()
        en = cur.execute(
            f"SELECT * FROM {t} WHERE match_id=? AND timestamp=?", (EN_KEY, snap_ts)).fetchall()
        if not cn:
            print(f"  [{t}] CN 无行（幂等跳过）")
            stats[f"{t}_snap"] = 0
            continue
        identical = bool(en) and all(
            all(num(a[c]) == num(en[0][c]) for c in cols) for a in cn)
        if identical:
            if execute:
                cur.execute(
                    f"DELETE FROM {t} WHERE match_id=? AND timestamp=?", (PH_SALE, snap_ts))
                n = cur.rowcount
            else:
                n = len(cn)
            stats[f"{t}_snap"] = n
            print(f"  [{t}] payload 与 EN 全同 -> DELETE {n} 行")
        else:
            if execute:
                cur.execute(
                    f"UPDATE {t} SET match_id=?, match_id_en=? WHERE match_id=? AND timestamp=?",
                    (EN_KEY, EN_KEY, PH_SALE, snap_ts))
                n = cur.rowcount
            else:
                n = len(cn)
            stats[f"{t}_snap"] = n
            print(f"  [{t}] EN 缺失或 payload 不同 -> MIGRATE {n} 行")

    # score_history：逐行对拍 (score, odds)
    cn_rows = cur.execute(
        "SELECT * FROM score_history WHERE match_id=? AND timestamp=?",
        (PH_SALE, snap_ts)).fetchall()
    en_set = {(r["score"], num(r["odds"])) for r in cur.execute(
        "SELECT * FROM score_history WHERE match_id=? AND timestamp=?",
        (EN_KEY, snap_ts)).fetchall()}
    n_del, n_mig = 0, 0
    for r in cn_rows:
        if (r["score"], num(r["odds"])) in en_set:
            if execute:
                cur.execute("DELETE FROM score_history WHERE id=?", (r["id"],))
            n_del += 1
        else:
            if execute:
                cur.execute(
                    "UPDATE score_history SET match_id=?, match_id_en=? WHERE id=?",
                    (EN_KEY, EN_KEY, r["id"]))
            n_mig += 1
    stats["score_snap_del"] = n_del
    stats["score_snap_mig"] = n_mig
    print(f"  [score_history] DELETE {n_del} 行（EN 同 payload）+ MIGRATE {n_mig} 行")

    print("\n-- MIGRATE 11:17 写者真实观测 -> EN 键 --")
    for t, ts in [("wdl_history", "2026-10-21 11:17:14"),
                  ("handicap_history", "2026-10-21 11:17:19")]:
        collide = cur.execute(
            f"SELECT COUNT(*) FROM {t} WHERE match_id=? AND timestamp=?", (EN_KEY, ts)).fetchone()[0]
        if collide:
            print(f"  [{t}] EN 同戳已存在 {collide} 行 -> 保守跳过（保 EN）")
            stats[f"mig_{t}"] = 0
            continue
        if execute:
            cur.execute(
                f"UPDATE {t} SET match_id=?, match_id_en=? WHERE match_id=? AND timestamp=?",
                (EN_KEY, EN_KEY, PH_SALE, ts))
            n = cur.rowcount
        else:
            n = cur.execute(
                f"SELECT COUNT(*) FROM {t} WHERE match_id=? AND timestamp=?",
                (PH_SALE, ts)).fetchone()[0]
        stats[f"mig_{t}"] = n
        print(f"  [mig_{t}] {n} 行 -> {EN_KEY}")

    print("\n-- 附带：matches.league 幂等回填 --")
    if execute:
        cur.execute(
            "UPDATE matches SET league='西甲' WHERE match_id=? AND (league IS NULL OR league='')",
            (EN_KEY,))
        n = cur.rowcount
    else:
        n = cur.execute(
            "SELECT COUNT(*) FROM matches WHERE match_id=? AND (league IS NULL OR league='')",
            (EN_KEY,)).fetchone()[0]
    stats["league_fill"] = n
    print(f"  [league_fill] {n} 行")

    if execute:
        conn.commit()
        print("\n[事务] 已提交（单事务原子执行）")
    else:
        print("\n[事务] dry-run 未提交")

    # ---------- 验证：幻影键残留必须为 0 ----------
    print("\n-- 验证：幻影键残留扫描 --")
    residue = 0
    for t in ("matches", "model_predictions", "prematch_data_quality", "wdl_history",
              "handicap_history", "total_goals_history", "score_history"):
        try:
            n = cur.execute(
                f"SELECT COUNT(*) FROM {t} WHERE match_id IN (?, ?)",
                PHANTOM_KEYS).fetchone()[0]
        except sqlite3.OperationalError:
            continue
        flag = "OK" if n == 0 else "RESIDUE"
        residue += n
        print(f"  {t}: {n} 行 [{flag}]")
    ok = residue == 0
    print(f"\n判定: {'PASS 幻影键已清零' if ok else 'FAIL 存在残留'}")
    print(f"变更统计: {stats}")
    conn.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(execute="--execute" in sys.argv)
