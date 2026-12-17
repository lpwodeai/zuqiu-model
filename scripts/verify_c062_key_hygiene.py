# -*- coding: utf-8 -*-
"""C-062 键卫生巡检（只读）：改期对账新逻辑实战验证 + 未来键回流检测。

背景：
  C-20261105-007 将 SofaScore 官方改期对账改为条件化重建键（未开赛→迁键+
  清空 void 数据；已赛/弃赛→保留历史身份）。本脚本在每日 20:00 全量采集后
  运行，验证两件事：
    ① 未来场次无键回流（键前缀 ≠ match_date 的行数 = 0，含 C-190 22 键）；
    ② 未来场次无伪历史（minutes_played>0 的阵容/统计 = 0，void 数据未随键迁移）；
    ③ 今日日志中若出现改期对账，必须为新格式（迁移引用/清空失效赛前数据），
       旧格式（保留旧值作历史标识）出现即视为回流信号。

用法：
  python scripts/verify_c062_key_hygiene.py

退出码：0 = 全部通过；1 = 发现异常（供定时任务告警）。
"""
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
DB = PROJECT / "data" / "odds.db"
LOG = PROJECT / "logs" / "sofascore_collector.log"

fail = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""))
    if not ok:
        fail.append(name)


print(f"=== C-062 键卫生巡检 {datetime.now():%Y-%m-%d %H:%M:%S} ===")
today = datetime.now().strftime("%Y-%m-%d")
conn = sqlite3.connect(str(DB))

# ① 未来键回流检测（C-190 22 键 + 一切改期场次）
n_future_dirty = conn.execute(
    "SELECT COUNT(*) FROM fbref_match_mapping "
    "WHERE match_date>? AND substr(odds_match_id,1,10)<>match_date", (today,)).fetchone()[0]
check("未来场次键前缀=列值（无回流）", n_future_dirty == 0, f"脏行={n_future_dirty}")
if n_future_dirty:
    for r in conn.execute(
            "SELECT odds_match_id, match_date FROM fbref_match_mapping "
            "WHERE match_date>? AND substr(odds_match_id,1,10)<>match_date LIMIT 10", (today,)):
        print("     ", r)

# ② 未来场次伪历史（void 数据不得随键迁移）
n_stats = conn.execute(
    "SELECT COUNT(*) FROM match_player_stats "
    "WHERE substr(match_id,1,10)>? AND COALESCE(minutes_played,0)>0", (today,)).fetchone()[0]
n_lineups = conn.execute(
    "SELECT COUNT(*) FROM match_lineups "
    "WHERE substr(match_id,1,10)>? AND COALESCE(minutes_played,0)>0", (today,)).fetchone()[0]
check("未来场次无出场统计（无伪历史）", n_stats == 0 and n_lineups == 0,
      f"stats minutes>0={n_stats}, lineups minutes>0={n_lineups}")
n_probable = conn.execute(
    "SELECT COUNT(*) FROM match_lineups WHERE substr(match_id,1,10)>?", (today,)).fetchone()[0]
print(f"INFO 未来场次 probable lineups 行={n_probable}（minutes=0 属正常赛前状态）")

# ③ 今日日志：改期对账触发格式检查
NEW_MARKS = ("迁移引用", "清空失效赛前数据", "键保持不变")
OLD_MARK = "保留旧值作历史标识"
triggered_new, triggered_old = 0, 0
if LOG.exists():
    try:
        text = LOG.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        text = LOG.read_text(encoding="gbk", errors="ignore")
    for line in text.splitlines():
        if not line.startswith(today):
            continue
        if "官方改期" not in line:
            continue
        if any(m in line for m in NEW_MARKS):
            triggered_new += 1
            print("NEW ", line[:180])
        elif OLD_MARK in line:
            triggered_old += 1
            print("OLD ", line[:180])  # 旧格式 = 回流实锤
check("今日改期对账无旧格式写入（无回流）", triggered_old == 0,
      f"旧格式={triggered_old} 新格式={triggered_new}")
if triggered_new:
    print(f"PASS C-062 新逻辑已实战触发 {triggered_new} 次")
else:
    print("INFO 今日无新格式改期记录（未发生官方改期则属正常）")

conn.close()

# ④ 西班牙人 CN/EN 键合并核查（C-20261105-018：双键分叉延迟条件②）
# 分叉：WDL/EV/HC/TG 在 CN 键（有 matches 行），Score_grid 在 EN 键（无 matches 行）
# 全量采集后若自然合并，两键应归一为单一 canonical 键
conn = sqlite3.connect(str(DB))
CN_KEY = "2026-11-07_西班牙人_拉科鲁尼亚"
EN_KEY = "2026-11-07_Espanyol_Deportivo de A Coruña"
cn_rows = conn.execute("SELECT COUNT(*) FROM model_predictions WHERE match_id=?", (CN_KEY,)).fetchone()[0]
en_rows = conn.execute("SELECT COUNT(*) FROM model_predictions WHERE match_id=?", (EN_KEY,)).fetchone()[0]
cn_match = conn.execute("SELECT COUNT(*) FROM matches WHERE match_id=?", (CN_KEY,)).fetchone()[0]
en_match = conn.execute("SELECT COUNT(*) FROM matches WHERE match_id=?", (EN_KEY,)).fetchone()[0]
both_exist = cn_rows > 0 and en_rows > 0
check("西班牙人 CN/EN 键已合并（C-20261105-018 条件②）", not both_exist,
      f"CN键={cn_rows}预测/{cn_match}matches EN键={en_rows}预测/{en_match}matches" +
      (" → 仍分叉，11-08 结算前必须键手术" if both_exist else " → 已合并"))
conn.close()

print("结论:", "全部通过" if not fail else f"异常 {fail}")
sys.exit(0 if not fail else 1)
