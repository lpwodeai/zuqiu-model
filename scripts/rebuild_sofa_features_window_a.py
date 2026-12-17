# -*- coding: utf-8 -*-
"""
rebuild_sofa_features_window_a.py — 窗口 A 步骤②：全量重建 sofascore_team_features（新尺度）

C-20261015-108c 落地：aggregate_team_history 分母 ÷len(team_matches) → ÷Σw_avail 后，
历史行全部换新尺度。护栏 1（原子切换）：本脚本只写临时表 sofascore_team_features_new，
绝不触碰正式表——线上 12:04 午间批/20:30 链全程读旧表无感。
rename 原子切换在步骤⑤（确认午间批结束后）执行。

用法：python scripts/rebuild_sofa_features_window_a.py
"""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from features.sofascore_pre_match_features import (  # noqa: E402
    DB_PATH,
    build_sofascore_pre_match_features,
)

NEW_TABLE = "sofascore_team_features_new"


def main() -> int:
    t0 = time.time()
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA busy_timeout = 60000")

    print(f"[重建] 开始全量生成（新尺度 ÷Σw_avail）...")
    df = build_sofascore_pre_match_features(
        conn, n_recent=5, half_life_days=21, progress_every=500,
    )
    if df.empty:
        print("[重建] ❌ 生成结果为空，中止（正式表未动）")
        conn.close()
        return 1
    print(f"[重建] 生成完成: {len(df)} 行 × {len(df.columns)} 列 | 耗时 {time.time()-t0:.0f}s")

    print(f"[重建] 写入临时表 {NEW_TABLE}（不碰正式表）...")
    df.to_sql(NEW_TABLE, conn, if_exists="replace", index=False)
    conn.commit()

    # 自检：行数 + xg_5g 新尺度量级
    n_new = conn.execute(f"SELECT COUNT(*) FROM {NEW_TABLE}").fetchone()[0]
    n_old = conn.execute("SELECT COUNT(*) FROM sofascore_team_features").fetchone()[0]
    avg_new = conn.execute(
        f"SELECT AVG(sofa_xg_5g_home) FROM {NEW_TABLE} WHERE sofa_xg_5g_home > 0"
    ).fetchone()[0]
    avg_old = conn.execute(
        "SELECT AVG(sofa_xg_5g_home) FROM sofascore_team_features WHERE sofa_xg_5g_home > 0"
    ).fetchone()[0]
    zero_new = conn.execute(
        f"SELECT COUNT(*) FROM {NEW_TABLE} WHERE sofa_xg_5g_home = 0.0 OR sofa_xg_5g_home IS NULL"
    ).fetchone()[0]
    print(f"[重建] ✅ 完成 | 新表 {n_new} 行 vs 旧表 {n_old} 行")
    print(f"[重建] xg_5g_home 非零均值: 旧={avg_old:.4f} → 新={avg_new:.4f}（预期 ×4~×5）")
    print(f"[重建] 新表 xg_5g_home 零值: {zero_new}/{n_new}（{zero_new/n_new*100:.1f}%）")
    print(f"[重建] 总耗时 {(time.time()-t0)/60:.1f} 分钟")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
