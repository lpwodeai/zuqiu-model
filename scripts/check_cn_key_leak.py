# -*- coding: utf-8 -*-
"""
迁移后 CN 键回流向日检（观察清单第⑥项的机械核对工具）

判据：迁移完成后新写入的行，match_id 不得再含非 ASCII 字符（中文）。
排除键说明：9,114 个历史/降级队排除键按 C-167① 合法保留 CN 旧键，
因此所有检查均以"迁移完成时点"或"近期比赛日"过滤，只抓新增回流。

用法：
    python scripts/check_cn_key_leak.py
退出码：0 = 全绿（零回流）；1 = 发现疑似回流（明细随输出打印）
只读，不写库。
"""
import sqlite3
import sys
import os
import re
import glob
import json

DB = r"f:\zuqiu\五大联赛专属模型\五大联赛专属模型\data\odds.db"
REPORTS_DIR = os.path.join(os.path.dirname(DB), "..", "reports")

# 迁移三绿验收时点（C-169：2026-10-20 22:20）
CUTOFF = "2026-10-20 22:20:00"
# 无创建时间列的表改用比赛日过滤（排除键全为历史赛季，不会误报）
RECENT_DATE = "2026-10-20"

# CJK 检测：统一表意文字 U+4E00~U+9FFF（SQLite GLOB 按 UTF-8 码点比较）。
# 注意不能用 [^ -~] 非 ASCII 口径——EN canonical 键合法含拉丁扩展字符
#（如 Atlético Madrid / Deportivo Alavés 的 é í ú），会误报。
CN = "'*[一-鿿]*'"

CHECKS = [
    # (检查名, 扫描计数 SQL, 疑似回流 SQL)
    ("matches 新增赛实行",
     f"SELECT COUNT(*) FROM matches WHERE created_at > '{CUTOFF}'",
     f"SELECT match_id, match_date, created_at FROM matches "
     f"WHERE created_at > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("model_predictions 新预测行",
     f"SELECT COUNT(*) FROM model_predictions WHERE timestamp > '{CUTOFF}'",
     f"SELECT match_id, model_name, timestamp FROM model_predictions "
     f"WHERE timestamp > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("wdl_history 新快照",
     f"SELECT COUNT(*) FROM wdl_history WHERE timestamp > '{CUTOFF}'",
     f"SELECT match_id, timestamp FROM wdl_history "
     f"WHERE timestamp > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("handicap_history 新快照",
     f"SELECT COUNT(*) FROM handicap_history WHERE timestamp > '{CUTOFF}'",
     f"SELECT match_id, timestamp FROM handicap_history "
     f"WHERE timestamp > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("total_goals_history 新快照",
     f"SELECT COUNT(*) FROM total_goals_history WHERE timestamp > '{CUTOFF}'",
     f"SELECT match_id, timestamp FROM total_goals_history "
     f"WHERE timestamp > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("score_history 新快照",
     f"SELECT COUNT(*) FROM score_history WHERE timestamp > '{CUTOFF}'",
     f"SELECT match_id, timestamp FROM score_history "
     f"WHERE timestamp > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("odds_grid_snapshot 新快照",
     f"SELECT COUNT(*) FROM odds_grid_snapshot WHERE snapshot_time > '{CUTOFF}'",
     f"SELECT match_id, snapshot_time FROM odds_grid_snapshot "
     f"WHERE snapshot_time > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("post_match_review 新复盘行",
     f"SELECT COUNT(*) FROM post_match_review WHERE created_at > '{CUTOFF}'",
     f"SELECT match_id, created_at FROM post_match_review "
     f"WHERE created_at > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("prematch_data_quality 新行",
     f"SELECT COUNT(*) FROM prematch_data_quality WHERE created_at > '{CUTOFF}'",
     f"SELECT match_id, created_at FROM prematch_data_quality "
     f"WHERE created_at > '{CUTOFF}' AND match_id GLOB {CN} LIMIT 5"),
    ("sofascore_team_features 近期赛行（无 created_at，按比赛日过滤）",
     f"SELECT COUNT(*) FROM sofascore_team_features WHERE match_date >= '{RECENT_DATE}'",
     f"SELECT match_id_cn, match_date FROM sofascore_team_features "
     f"WHERE match_date >= '{RECENT_DATE}' AND match_id_cn GLOB {CN} LIMIT 5"),
    ("odds500_match 近期赛行（无 created_at，按比赛日过滤）",
     f"SELECT COUNT(*) FROM odds500_match WHERE match_date >= '{RECENT_DATE}'",
     f"SELECT match_id, match_date FROM odds500_match "
     f"WHERE match_date >= '{RECENT_DATE}' AND match_id GLOB {CN} LIMIT 5"),
]

INFO_BASELINE = (
    "SELECT COUNT(*) FROM matches WHERE match_id GLOB '*[一-鿿]*'"
)  # 存量 CN 排除键基线（合法保留，仅供对照）


def main():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    cur = conn.cursor()
    print(f"库: {DB}（只读）")
    print(f"迁移完成时点 CUTOFF = {CUTOFF}；近期比赛日过滤 = {RECENT_DATE}\n")

    baseline = cur.execute(INFO_BASELINE).fetchone()[0]
    print(f"[信息] matches 存量 CN 排除键基线: {baseline}（合法保留，不参与判定）\n")

    bad = 0
    for name, scan_sql, leak_sql in CHECKS:
        scanned = cur.execute(scan_sql).fetchone()[0]
        # 真实泄漏总数（C-176 修复：此前 LIMIT 5 截断计数，116 行只报 5）
        count_sql = "SELECT COUNT(*) FROM (" + leak_sql.rsplit("LIMIT", 1)[0].strip() + ")"
        total = cur.execute(count_sql).fetchone()[0]
        leaks = cur.execute(leak_sql).fetchall()
        if leaks:
            bad += 1
            print(f"[红] {name}: 疑似回流 {total} 行（扫描 {scanned} 行，样本≤5）")
            for row in leaks:
                print(f"      {row}")
        else:
            print(f"[绿] {name}: 0 回流（扫描 {scanned} 行）")

    # ---- 影子 jsonl 检查（append-only 铁律：文件不动，统计端桥接归一）----
    # [黄] = 已知存量桥接豁免，不参与 EXIT 判定；数量相对基线增长 = 新回流信号。
    print("\n[影子 jsonl]（match_id 字段含 CN 且 gen_time/timestamp > CUTOFF；append-only 桥接豁免）")
    MID_RE = re.compile(r'"match_id"\s*:\s*"([^"]*)"')
    TIME_KEYS = ("gen_time", "timestamp", "pub_time", "time")
    yellow_files = 0
    for f in sorted(glob.glob(os.path.join(REPORTS_DIR, "*.jsonl"))):
        n = 0
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = MID_RE.search(line)
                    if not m or not re.search(r"[一-鿿]", m.group(1)):
                        continue
                    ts = ""
                    try:
                        obj = json.loads(line)
                        for k in TIME_KEYS:
                            if obj.get(k):
                                ts = str(obj[k])
                                break
                    except Exception:
                        pass
                    if not ts or ts > CUTOFF:
                        n += 1
        except OSError:
            continue
        if n:
            yellow_files += 1
            print(f"  [黄] {os.path.basename(f)}: {n} 行（存量桥接，不增长即可）")
    if not yellow_files:
        print("  [绿] 全部 jsonl 0 行 CN 键新写入")

    print()
    if bad:
        print(f"判定: ❌ {bad} 张表存在疑似 CN 回流，需人工对拍（排除键均历史赛季，近期比赛日命中基本可定性）")
        sys.exit(1)
    print("判定: ✅ 全部 11 项零回流——迁移后生成链路无 CN 键回流")
    sys.exit(0)


if __name__ == "__main__":
    main()
