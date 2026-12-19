"""
竞彩网当日比赛「赛前赔率时序」采集器（定时任务用，轻量 requests 版）
=====================================================================
功能：采集当日五大联赛未开赛（Selling）比赛的赛前赔率时序，写入 odds.db 时序表。
用途：每 2 小时运行一次，幂等累积赛前赔率随时间的变化（赔率未变动不重复写入）。

数据接口（已验证 2026-08-22）：
  - 赛程列表  GET .../getMatchListV1.qry?clientCode=3001
              返回 value.matchInfoList -> subMatchList，队名为中文全称
  - 单场赔率  GET .../getFixedBonusV1.qry?clientCode=3001&matchId={id}
              返回 value.oddsHistory（hadList/hhadList/ttgList/crsList，含 updateDate/updateTime）

写入目标：data/odds.db 的 wdl_history / handicap_history / total_goals_history / score_history
  （复用现有表结构与 match_id+timestamp 唯一约束，INSERT OR IGNORE 幂等）

match_id 格式：{YYYY-MM-DD}_{主队}_{客队}（中文名，经 TEAM_NAME_MAP 归一化）

使用：
  python scripts/sporttery_live_collector.py                # 采集今日五大联赛
  python scripts/sporttery_live_collector.py --date 2026-08-22
  python scripts/sporttery_live_collector.py --leagues 英超,西甲
  python scripts/sporttery_live_collector.py --dry-run      # 试跑不写库
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import requests

# 复用既有队名映射（同目录模块，仅标准库依赖）
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sporttery_sync_to_odds import TEAM_NAME_MAP
from team_name_mapping import normalize_team_name as _normalize_full
# 项目级权威中文名（feature_utils/team_names 别名表），保证队名与 matches/score_history 同口径
from feature_utils import normalize_team_name as _canonical_cn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "odds.db"

# 2026-10-31：定时任务没有 stdout 重定向，20:05 那次失败（exit=1）无任何日志可查。
# 改为自带文件日志（logs/sporttery_live_YYYYMMDD.log）+ 控制台双写，异常带 traceback。
LOG_DIR = PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = LOG_DIR / f"sporttery_live_{datetime.now():%Y%m%d}.log"

logger = logging.getLogger("sporttery_live")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    _fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    _fh.setFormatter(_fmt)
    _sh = logging.StreamHandler(sys.stdout)
    _sh.setFormatter(_fmt)
    logger.addHandler(_fh)
    logger.addHandler(_sh)

BASE_URL = "https://webapi.sporttery.cn/gateway/uniform/football"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.sporttery.cn/jc/zqszsc/",
}

LEAGUE_IDS = {"英超": "25", "意甲": "40", "西甲": "62", "德甲": "37", "法甲": "32"}
LEAGUE_ID_TO_NAME = {v: k for k, v in LEAGUE_IDS.items()}

CRS_FIELDS = {
    "s01s00": "1:0", "s02s00": "2:0", "s02s01": "2:1",
    "s03s00": "3:0", "s03s01": "3:1", "s03s02": "3:2",
    "s04s00": "4:0", "s04s01": "4:1", "s04s02": "4:2",
    "s05s00": "5:0", "s05s01": "5:1", "s05s02": "5:2",
    "-1sa": "胜其它",
    "s00s00": "0:0", "s01s01": "1:1", "s02s02": "2:2", "s03s03": "3:3",
    "-1sd": "平其它",
    "s00s01": "0:1", "s00s02": "0:2", "s01s02": "1:2",
    "s00s03": "0:3", "s01s03": "1:3", "s02s03": "2:3",
    "s00s04": "0:4", "s01s04": "1:4", "s02s04": "2:4",
    "s00s05": "0:5", "s01s05": "1:5", "s02s05": "2:5",
    "-1sh": "负其它",
}


def normalize_team(name: str) -> str:
    """竞彩网队名 -> 项目标准中文名。

    4 级归一化（C-20260918-023）：
      1. team_name_mapping.normalize_team_name()：精确别名→子串→模糊→序列相似度
      2. fallback 到 TEAM_NAME_MAP 简单映射
      3. fallback 到原名（确保不丢数据）
    之前仅 TEAM_NAME_MAP.get(name, name)，竞彩 API 返回的 homeTeamAllName
    不在映射表时直接用原始短名（如「皇马」而非「皇家马德里」），导致
    wdl_history.match_id 与 500.com 归一化后的中文标准名不一致，
    find_match_id_by_cn 跨表匹配失败。
    """
    name = (name or "").strip()
    if not name:
        return name
    normalized = _normalize_full(name) or TEAM_NAME_MAP.get(name, name)
    # 4 级过完再收敛到项目级权威名：team_name_mapping 的标准名与 matches 表口径
    # 不一致时（如「云达不莱梅」vs「云达不来梅」、「埃尔沃斯堡」vs「埃沃斯堡」），
    # 统一成 matches/score_history 实际使用的中文名，避免历史表 match_id 分叉
    return _canonical_cn(normalized) or normalized


def http_get_json(url: str, retries: int = 3) -> dict | None:
    """GET JSON，指数退避重试（1s/2s）；超时、连接错误、5xx、JSON 解析失败均重试。

    2026-10-31 故障：20:05 定时任务在 47s 后 exit=1 —— 单次请求 30s 超时抛出未捕获异常，
    整批 20 场全部中断，且无日志。改为有限重试，最终失败返回 None 由调用方跳过该场。
    """
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            if r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            return r.json()
        except (requests.RequestException, ValueError) as e:
            logger.warning("请求失败(%d/%d) %s: %s", attempt, retries, type(e).__name__, str(e)[:120])
            if attempt == retries:
                return None
            time.sleep(2 ** (attempt - 1))
    return None


def fetch_match_list(target_date: str) -> list:
    """获取当日五大联赛「销售中（未开赛）」赛程"""
    d = http_get_json(f"{BASE_URL}/getMatchListV1.qry?clientCode=3001")
    if not d or d.get("errorCode") != "0":
        logger.warning("赛程接口失败: %s", (d or {}).get("errorMessage"))
        return []

    matches = []
    for mi in d.get("value", {}).get("matchInfoList", []):
        if mi.get("businessDate") != target_date:
            continue
        for s in mi.get("subMatchList", []):
            lid = str(s.get("leagueId", ""))
            if lid not in LEAGUE_ID_TO_NAME:
                continue
            if s.get("matchStatus") != "Selling":
                continue
            # C-20261219-004：赛程接口的 HHAD 已带 goalLine（竞彩整数让球线），
            # 之前只取队名/时间、丢掉让球线 → matches.handicap 长期缺线（见 save_handicap_line）
            goal_line = None
            for o in (s.get("oddsList") or []):
                if o.get("poolCode") != "HHAD":
                    continue
                try:
                    goal_line = float(str(o.get("goalLine", "")).replace("+", ""))
                except (TypeError, ValueError):
                    goal_line = None
                break
            matches.append({
                "league": LEAGUE_ID_TO_NAME[lid],
                "sporttery_match_id": str(s.get("matchId", "")),
                "home_team": s.get("homeTeamAllName", ""),
                "away_team": s.get("awayTeamAllName", ""),
                "match_date": s.get("matchDate", mi.get("businessDate", "")),
                "match_time": s.get("matchTime", ""),
                "match_num": s.get("matchNumStr", ""),
                "goal_line": goal_line,
            })
    return matches


def fetch_match_bonus(sid: str) -> dict:
    return http_get_json(f"{BASE_URL}/getFixedBonusV1.qry?clientCode=3001&matchId={sid}") or {}


def parse_bonus_response(data: dict) -> dict:
    """解析 getFixedBonusV1 响应，提取四玩法时序（与 sporttery_collector.parse_fixed_bonus_response 等价）

    C-20261219-004：hhadList 每条都带 goalLine（如 "-1"），原来只取赔率丢掉线；
    现额外返回 result["goal_line"]（取最新一条非空值），供写 matches.handicap（C-067 线源 SSOT）。
    """
    result = {"wdl_timing": [], "handicap_timing": [], "total_goals_timing": [], "score_timing": [],
              "goal_line": None}
    oh = (data.get("value") or {}).get("oddsHistory") or {}

    for item in oh.get("hadList", []):
        result["wdl_timing"].append({
            "timestamp": f"{item.get('updateDate', '')} {item.get('updateTime', '')}",
            "win_a": float(item.get("h") or 0),
            "draw": float(item.get("d") or 0),
            "win_b": float(item.get("a") or 0),
        })
    for item in oh.get("hhadList", []):
        # goalLine 示例 "-1"/"+1"；逐条覆盖取最新（hhadList 按更新时间升序）
        try:
            result["goal_line"] = float(str(item.get("goalLine", "")).replace("+", ""))
        except (TypeError, ValueError):
            pass
        result["handicap_timing"].append({
            "timestamp": f"{item.get('updateDate', '')} {item.get('updateTime', '')}",
            "win": float(item.get("h") or 0),
            "draw": float(item.get("d") or 0),
            "lose": float(item.get("a") or 0),
        })
    for item in oh.get("ttgList", []):
        result["total_goals_timing"].append({
            "timestamp": f"{item.get('updateDate', '')} {item.get('updateTime', '')}",
            "goals_0": float(item.get("s0") or 0),
            "goals_1": float(item.get("s1") or 0),
            "goals_2": float(item.get("s2") or 0),
            "goals_3": float(item.get("s3") or 0),
            "goals_4": float(item.get("s4") or 0),
            "goals_5": float(item.get("s5") or 0),
            "goals_6": float(item.get("s6") or 0),
            "goals_7_plus": float(item.get("s7") or 0),
        })
    for item in oh.get("crsList", []):
        ts = f"{item.get('updateDate', '')} {item.get('updateTime', '')}"
        for field, score_name in CRS_FIELDS.items():
            val = item.get(field, "0")
            if val and val != "0":
                try:
                    result["score_timing"].append({"timestamp": ts, "score": score_name, "odds": float(val)})
                except ValueError:
                    pass
    return result


def build_match_id(m: dict, target_date: str) -> str:
    """match_id 统一按「比赛日」拼接，与 matches 表口径一致（销售日仅兜底）。

    历史问题（2026-10-31 修复）：此前用销售日 target_date 拼 mid，晚场跨日时
    同一场比赛会在销售日、比赛日两个 key 下各自累积时序，形成分叉
    （里尔vs朗斯、尼斯vs雷恩、热刺vs水晶宫、AC米兰vs国际米兰等 11 例）。
    """
    kickoff = str(m.get("match_date") or "").strip()[:10] or target_date
    mid = f"{kickoff}_{normalize_team(m['home_team'])}_{normalize_team(m['away_team'])}"
    # C-20261217-003 (P2a): 观测层——只统计、不拦截、不改键、不改返回值
    try:
        from identity_guard import audit_match_id
        audit_match_id(mid, writer="sporttery_live_collector")
    except Exception:
        pass
    return mid


def save_timing(m: dict, target_date: str) -> dict:
    """将解析出的四玩法时序写入四个时序表，返回各玩法新增行数"""
    mid = build_match_id(m, target_date)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)  # 整链特征重算等长写事务并存时，避免 5s 默认超时
    cur = conn.cursor()
    t = m["timing"]
    stats = {"wdl": 0, "hcp": 0, "ttg": 0, "score": 0}

    for w in t["wdl_timing"]:
        cur.execute(
            "INSERT OR IGNORE INTO wdl_history (match_id, timestamp, win_a, draw, win_b) VALUES (?,?,?,?,?)",
            (mid, w["timestamp"], w["win_a"], w["draw"], w["win_b"]))
        stats["wdl"] += cur.rowcount

    for h in t["handicap_timing"]:
        cur.execute(
            "INSERT OR IGNORE INTO handicap_history (match_id, timestamp, hcp_win, hcp_draw, hcp_lose) VALUES (?,?,?,?,?)",
            (mid, h["timestamp"], h["win"], h["draw"], h["lose"]))
        stats["hcp"] += cur.rowcount

    for g in t["total_goals_timing"]:
        cur.execute(
            "INSERT OR IGNORE INTO total_goals_history "
            "(match_id, timestamp, goals_0, goals_1, goals_2, goals_3, goals_4, goals_5, goals_6, goals_7_plus) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (mid, g["timestamp"], g["goals_0"], g["goals_1"], g["goals_2"], g["goals_3"],
             g["goals_4"], g["goals_5"], g["goals_6"], g["goals_7_plus"]))
        stats["ttg"] += cur.rowcount

    for sc in t["score_timing"]:
        cur.execute(
            "INSERT OR IGNORE INTO score_history (match_id, timestamp, score, odds) VALUES (?,?,?,?)",
            (mid, sc["timestamp"], sc["score"], sc["odds"]))
        stats["score"] += cur.rowcount

    conn.commit()
    conn.close()
    return stats


def _season_of(match_date: str) -> str:
    """比赛日 → 赛季串（8 月起新赛季，与 prediction_db_writer.derive_season 同口径）。"""
    y, mo = int(match_date[:4]), int(match_date[5:7])
    return f"{y}-{y + 1}" if mo >= 8 else f"{y - 1}-{y}"


def _to_en(name: str):
    """中文队名 → canonical EN（team_names）；不可解析时返回 None。"""
    try:
        from team_names import normalize_team_name as _en
        return _en(name) or None
    except Exception:
        return None


def save_handicap_line(m: dict, goal_line) -> int:
    """把竞彩 HHAD goalLine 落到 matches.handicap（C-067 线源 SSOT）。

    C-20261219-004 根因：本采集器（定时任务 SportteryLiveCollector + P0E 12:00 链）
    此前只写 wdl/handicap/total_goals/score 四张时序表，**从不写 matches.handicap**；
    而报告生成器只认 matches.handicap（C-20261013-067），故 12:00 链路产出的
    报告让球节整段退化为「竞彩未开让球盘」（12-19 实测 26/28 行为 NULL）。

    写入身份（不新建第二键空间）：
      1. 已存在行：按「同日期±1 天 + team_name_mapping 归一队名（中/英互认）」原地 UPDATE，
         中英任一套 match_id 都能命中；
      2. 全无行：按 prediction_db_writer 同口径（EN canonical 队名 + 联赛+赛季）建行，
         使随后预测写入经 dedupe 自愈到同一身份。
    goal_line 为 None（该场未开让球盘）时不做任何写入，保持 NULL——禁止用 0.0 冒充平手。
    返回受影响行数。
    """
    if goal_line is None:
        return 0
    date = str(m.get("match_date") or "")[:10]
    home_raw, away_raw = m.get("home_team", ""), m.get("away_team", "")
    if not date or not home_raw or not away_raw:
        return 0

    h_norm = _normalize_full(home_raw)
    a_norm = _normalize_full(away_raw)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    cur = conn.cursor()
    updated = 0
    try:
        rows = cur.execute(
            "SELECT match_id, home_team, away_team FROM matches "
            "WHERE match_date BETWEEN date(?,'-1 day') AND date(?,'+1 day')",
            (date, date)).fetchall()
        for mid, ht, at in rows:
            hit = (ht == home_raw and at == away_raw)
            if not hit and h_norm and a_norm:
                hit = (_normalize_full(ht) == h_norm and _normalize_full(at) == a_norm)
            if not hit:
                continue
            cur.execute(
                "UPDATE matches SET handicap=?, handicap_source='sporttery', "
                "updated_at=datetime('now','localtime') WHERE match_id=?",
                (goal_line, mid))
            updated += cur.rowcount

        if not updated:
            h_en, a_en = _to_en(home_raw), _to_en(away_raw)
            if h_en and a_en:
                cur.execute(
                    "INSERT OR IGNORE INTO matches "
                    "(match_id, home_team, away_team, match_date, match_type, league, "
                    " handicap, handicap_source, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,'sporttery',datetime('now','localtime'),datetime('now','localtime'))",
                    (f"{date}_{h_en}_{a_en}", h_en, a_en, date,
                     f"{m.get('league', '')}{_season_of(date)}赛季", m.get("league", ""), goal_line))
                updated += cur.rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        logger.error("matches.handicap 写入失败 mid_date=%s %s vs %s: %s",
                     date, home_raw, away_raw, traceback.format_exc().splitlines()[-1])
        return 0
    finally:
        conn.close()
    return updated


def run(date: str, leagues: set, dry_run: bool) -> None:
    logger.info("%s", "=" * 68)
    logger.info("竞彩网当日赛前赔率时序采集 | 日期=%s | 联赛=%s", date, sorted(leagues) or ["全部"])
    logger.info("%s", "=" * 68)

    matches = fetch_match_list(date)
    if leagues:
        matches = [m for m in matches if m["league"] in leagues]

    logger.info("📋 当日五大联赛未开赛赛事: %d 场", len(matches))
    if not matches:
        logger.info("  无待采集赛事")
        return

    total = {"wdl": 0, "hcp": 0, "ttg": 0, "score": 0}
    skipped = []
    for i, m in enumerate(matches, 1):
        tag = (f"[{i}/{len(matches)}] {m['match_num']} {m['home_team']} vs {m['away_team']} "
               f"({m['league']} {m['match_time']})")
        # 2026-10-31 故障修复：单场失败只跳过该场，不再让整批中断
        try:
            bonus = fetch_match_bonus(m["sporttery_match_id"])
            if not bonus or bonus.get("errorCode") != "0":
                logger.warning("%s ❌ 接口失败，跳过", tag)
                skipped.append(m["match_num"])
                continue

            m["timing"] = parse_bonus_response(bonus)
            # 让球线：赔率详情优先，赛程接口兜底（两者都来自竞彩 HHAD goalLine）
            gl = m["timing"].get("goal_line")
            if gl is None:
                gl = m.get("goal_line")

            if dry_run:
                t = m["timing"]
                logger.info("%s ✅ [dry] WDL:%d HCP:%d TTG:%d CRS:%d | goalLine=%s | mid=%s", tag,
                            len(t["wdl_timing"]), len(t["handicap_timing"]),
                            len(t["total_goals_timing"]), len(t["score_timing"]),
                            gl, build_match_id(m, date))
                continue

            stats = save_timing(m, date)
            hcp_line_rows = save_handicap_line(m, gl)
            for k in total:
                total[k] += stats[k]
            logger.info("%s ✅ 新增 WDL:%d HCP:%d TTG:%d CRS:%d | matches.handicap=%s (%d 行)",
                        tag, stats["wdl"], stats["hcp"], stats["ttg"], stats["score"],
                        gl, hcp_line_rows)
            time.sleep(0.5)
        except Exception:
            logger.error("%s ❌ 异常跳过: %s", tag, traceback.format_exc().splitlines()[-1])
            skipped.append(m["match_num"])

    logger.info("%s", "=" * 68)
    if dry_run:
        logger.info("🔍 试跑完成（未写库）")
    else:
        logger.info("🎉 完成: 新增 WDL %d / HCP %d / TTG %d / CRS %d 行",
                    total["wdl"], total["hcp"], total["ttg"], total["score"])
        logger.info("💾 写入: %s", DB_PATH)
    if skipped:
        logger.warning("⚠️ 跳过 %d 场: %s", len(skipped), ",".join(skipped))
    if matches and len(skipped) == len(matches):
        logger.error("❌ 全部 %d 场均失败，退出码 1（详见 %s）", len(matches), LOG_PATH)
        sys.exit(1)
    logger.info("%s", "=" * 68)


def main() -> None:
    parser = argparse.ArgumentParser(description="竞彩网当日赛前赔率时序采集器")
    parser.add_argument("--date", type=str, default=datetime.now().strftime("%Y-%m-%d"),
                        help="采集日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--leagues", type=str, default=None,
                        help="联赛，逗号分隔，如 英超,西甲（默认全部五大联赛）")
    parser.add_argument("--dry-run", action="store_true", help="试跑不写库")
    args = parser.parse_args()

    leagues = set()
    if args.leagues:
        leagues = {x.strip() for x in args.leagues.split(",") if x.strip()}
        bad = leagues - set(LEAGUE_IDS)
        if bad:
            print(f"⚠️ 未知联赛: {bad}（可选: {list(LEAGUE_IDS)}）")
            sys.exit(1)

    try:
        run(args.date, leagues, args.dry_run)
    except SystemExit:
        raise
    except Exception:
        logger.error("异常退出: %s", traceback.format_exc())
        sys.exit(1)


if __name__ == "__main__":
    main()