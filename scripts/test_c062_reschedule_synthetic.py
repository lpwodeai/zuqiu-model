# -*- coding: utf-8 -*-
"""C-062 改期对账「合成注入测试」（生产库零写入）。

背景：
  C-20261105-007 把 SofaScore 官方改期对账改为条件化重建键，但生产触发需要
  「26/27 全量采集 + SofaScore 恰好改期」双条件，被动等待 = 代码挂着等天意。
  本测试用注入样例直接走生产函数 `write_match_to_db` 的改期分支，当场断言：

    TC1 未开赛改期：旧键 2026-11-07 → 权威日 2026-11-10
        · 键重建 = 权威日 + 队名（不是旧前缀）
        · 旧键在 29 张引用表 + 3 张 void 表 0 残留
        · 引用数据（预测等）迁到新键
        · 阵容/统计/伤停为「清空后按新键重写」，不携带旧场次球员

    TC2 已赛/弃赛改期：同一事件带比分
        · 键保持不变（历史身份）
        · 映射 match_date 不被改写
        · 新写入落在旧键

做法：
  不复制 1.8GB 生产库，而是从生产库导出 schema 建**空克隆库**，只插入样例所需
  行；断言全部在克隆库上执行。生产库只读（前后 size/mtime 不变）。

用法：
  python scripts/test_c062_reschedule_synthetic.py
退出码：0 = 全部通过；1 = 有断言失败。
"""
import logging
import sqlite3
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "collection"))

import final_sofascore_collector as C  # noqa: E402

DB = PROJECT / "data" / "odds.db"
log = logging.getLogger("c062_synthetic")
log.addHandler(logging.NullHandler())
log.setLevel(logging.CRITICAL)

fail = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (" | " + detail if detail else ""))
    if not ok:
        fail.append(name)


def clone_schema(src_path: Path, dst_path: Path):
    """从生产库导出表/索引 DDL 建空克隆库（不拷贝数据，秒级完成）。"""
    if dst_path.exists():
        dst_path.unlink()
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(dst_path))
    rows = src.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
        "ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END"
    ).fetchall()
    for _type, _name, sql in rows:
        try:
            dst.execute(sql)
        except sqlite3.OperationalError:
            pass  # 视图/依赖缺失的索引可跳过，本测试只需表与 UNIQUE 索引
    dst.commit()
    src.close()
    return dst


def lineup_side(team_prefix: str, players):
    return {
        "formation": "4-4-2",
        "players": [
            {
                "player_name": p,
                "player_id": f"{team_prefix}{i}",
                "shirt_number": i,
                "position": "M",
                "is_starter": True,
                "captain": i == 1,
                "nationality": "ES",
                "statistics": {"minutesPlayed": 0},
            }
            for i, p in enumerate(players, 1)
        ],
        "missing_players": [],
    }


def make_payload(event_id, match_date, home, away, score=None):
    return {
        "event_id": event_id,
        "match_date": match_date,
        "home_team": home,
        "away_team": away,
        "league": "西甲",
        "season": "26/27",
        "round": 10,
        "home_score": score,
        "away_score": score,
    }, {
        "home": lineup_side("h", ["NewHomeA", "NewHomeB"]),
        "away": lineup_side("a", ["NewAwayA", "NewAwayB"]),
    }


def seed_old_state(conn, event_id, old_mid, old_date, with_score=False):
    """预置改期前的存量：映射行 + 引用行 + void 数据（旧场次球员）。"""
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO fbref_match_mapping
           (odds_match_id, fbref_match_id, fbref_match_url, fbref_match_slug,
            league, season, match_date, home_team_fbref, away_team_fbref,
            home_team_cn, away_team_cn, fbref_week, fbref_score)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (old_mid, event_id, "u", "s", "西甲", "26/27", old_date,
         "TestHome", "TestAway", "测试主", "测试客", 10, "1:0" if with_score else ""),
    )
    cols = {r[1] for r in conn.execute('PRAGMA table_info("matches")')}
    if {"match_id", "match_date"} <= cols:
        vals = {"match_id": old_mid, "match_date": old_date,
                "home_team": "TestHome", "away_team": "TestAway",
                "match_type": "league", "actual_score": "无效场次" if with_score else ""}
        vals = {k: v for k, v in vals.items() if k in cols}
        ph = ",".join("?" for _ in vals)
        cur.execute('INSERT OR REPLACE INTO matches (%s) VALUES (%s)'
                    % (",".join(vals), ph), tuple(vals.values()))
    pcols = {r[1] for r in conn.execute('PRAGMA table_info("model_predictions")')}
    if {"match_id", "model_name", "prediction_type"} <= pcols:
        for mn in ("dc", "xgb"):
            cur.execute(
                "INSERT INTO model_predictions (match_id, model_name, prediction_type) "
                "VALUES (?,?,?)", (old_mid, mn, "wdl"))
    lcols = {r[1] for r in conn.execute('PRAGMA table_info("match_lineups")')}
    if {"match_id", "fbref_match_id", "team", "team_fbref", "formation",
            "player_name", "fbref_player_id", "jersey_number", "position",
            "is_starter", "sub_in_time", "sub_out_time", "sub_in_for",
            "sub_out_for", "sub_reason", "minutes_played", "captain"} <= lcols:
        cur.execute(
            """INSERT INTO match_lineups
               (match_id, fbref_match_id, team, team_fbref, formation, player_name,
                fbref_player_id, jersey_number, position, is_starter, sub_in_time,
                sub_out_time, sub_in_for, sub_out_for, sub_reason, minutes_played, captain)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (old_mid, event_id, "TestHome", "TestHome", "4-3-3", "LegacyPlayer",
             "L1", 9, "F", 1, None, None, None, None, None, 0, 0),
        )
    conn.commit()


def residual(conn, old_mid):
    """旧键在全部引用表 + void 表的残留计数。"""
    bad = {}
    for table, key_col in [(t, c) for t, c, _ in C._KEY_REFS] + list(C._VOID_REFS):
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info("%s")' % table)}
        except sqlite3.OperationalError:
            continue
        if key_col in cols:
            n = conn.execute('SELECT COUNT(*) FROM "%s" WHERE "%s"=?'
                             % (table, key_col), (old_mid,)).fetchone()[0]
            if n:
                bad[table] = n
    return bad


print("=== C-062 合成注入测试（克隆库，生产库零写入）===")
prod_stat_before = (DB.stat().st_size, DB.stat().st_mtime_ns)
TMP = PROJECT / "data" / "_c062_synthetic.db"
conn = clone_schema(DB, TMP)

OLD_MID = "2026-11-07_TestHome_TestAway"
NEW_DATE = "2026-11-10"
NEW_MID = f"{NEW_DATE}_TestHome_TestAway"
EVENT = "990000001"

# ---------------- TC1 未开赛改期 ----------------
seed_old_state(conn, EVENT, OLD_MID, "2026-11-07", with_score=False)
ev, lu = make_payload(EVENT, NEW_DATE, "TestHome", "TestAway", score=None)
C.write_match_to_db(conn, ev, {}, lu, {}, log)

row = conn.execute(
    "SELECT odds_match_id, match_date FROM fbref_match_mapping WHERE fbref_match_id=?",
    (EVENT,)).fetchone()
check("TC1 键重建为「权威日_主_客」", row and row[0] == NEW_MID, str(row))
check("TC1 映射 date 同步为权威日", row and row[1] == NEW_DATE, str(row))
bad = residual(conn, OLD_MID)
check("TC1 旧键 0 残留（29 引用表 + 3 void 表）", not bad, str(bad))
check("TC1 引用数据迁到新键（预测 2 行）",
      conn.execute("SELECT COUNT(*) FROM model_predictions WHERE match_id=?", (NEW_MID,)).fetchone()[0] == 2)
lh = conn.execute('SELECT player_name FROM match_lineups WHERE match_id=? ORDER BY player_name',
                  (NEW_MID,)).fetchall()
names = [r[0] for r in lh]
check("TC1 阵容为新 payload 重写（旧场次球员不随键迁移）",
      len(names) == 4 and "LegacyPlayer" not in names, str(names))
check("TC1 统计落在新键（4 行）",
      conn.execute("SELECT COUNT(*) FROM match_player_stats WHERE match_id=?", (NEW_MID,)).fetchone()[0] == 4)

# ---------------- TC2 已赛/弃赛改期 ----------------
EVENT2 = "990000002"
OLD2 = "2026-11-07_TestHome2_TestAway2"
seed_old_state(conn, EVENT2, OLD2, "2026-11-07", with_score=True)
ev2, lu2 = make_payload(EVENT2, NEW_DATE, "TestHome2", "TestAway2", score=1)
C.write_match_to_db(conn, ev2, {}, lu2, {}, log)

row2 = conn.execute(
    "SELECT odds_match_id, match_date FROM fbref_match_mapping WHERE fbref_match_id=?",
    (EVENT2,)).fetchone()
check("TC2 已赛/弃赛：键保持历史身份", row2 and row2[0] == OLD2, str(row2))
check("TC2 已赛/弃赛：映射 date 不被改写", row2 and row2[1] == "2026-11-07", str(row2))
old_names = {r[0] for r in conn.execute(
    "SELECT player_name FROM match_lineups WHERE match_id=?", (OLD2,)).fetchall()}
check("TC2 已赛/弃赛：新写入落旧键（4 名新球员可见）",
      {"NewHomeA", "NewHomeB", "NewAwayA", "NewAwayB"} <= old_names, str(sorted(old_names)))
NEW2 = f"{NEW_DATE}_TestHome2_TestAway2"
check("TC2 不产生 fbref 映射外的孤儿键",
      conn.execute("SELECT COUNT(*) FROM match_lineups WHERE match_id=?", (NEW2,)).fetchone()[0] == 0
      and conn.execute("SELECT COUNT(*) FROM match_player_stats WHERE match_id=?", (NEW2,)).fetchone()[0] == 0)
check("TC2 新键未生成",
      conn.execute("SELECT COUNT(*) FROM fbref_match_mapping WHERE fbref_match_id=?", (EVENT2,)).fetchone()[0] == 1)

conn.close()
TMP.unlink(missing_ok=True)
prod_stat_after = (DB.stat().st_size, DB.stat().st_mtime_ns)
check("生产库零写入（size/mtime 不变）", prod_stat_before == prod_stat_after,
      f"{prod_stat_before} -> {prod_stat_after}")
print("结论:", "全部通过" if not fail else f"失败 {fail}")
sys.exit(0 if not fail else 1)
