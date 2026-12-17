# -*- coding: utf-8 -*-
"""C-190 批 1（L1/L2/D 轴）+ C-225：匹配键与日期的单一权威（SSOT）。

纪律（与 docs/重复键口径统一_设计稿.md 一致）：
  - 队名 canonical 唯一权威 = scripts/team_names.normalize_team_name（中/英/别名 → fbref 英文名）
  - 日期 canonical = 列值优先（matches → fbref_match_mapping → odds500_match），缺失才回退 match_id 前缀
  - 同场判定 = canonical 主客同序 + 日期 ±1 天；主客反转只告警不合并；跨赛事不合并
  - 本模块只读：不写库、不改键、不改预测

用法（调用方）：
  from match_identity import canonical_date, find_review, sibling_keys
"""

from __future__ import annotations

import datetime
from typing import Iterable, List, Optional, Tuple

from team_names import normalize_team_name

SIBLING_DAYS = 1
_REVIEW_TABLE = "post_match_review"
_ALLOWED_TABLES = {
    "wdl_history", "handicap_history", "total_goals_history", "score_history",
    "post_match_review", "model_predictions", "matches", "odds500_match",
}


def split_mid(match_id: str) -> Optional[Tuple[str, str, str]]:
    """`YYYY-MM-DD_主_客` → (date, home, away)；形态非法返回 None。"""
    parts = str(match_id or "").split("_")
    if len(parts) != 3:
        return None
    d, h, a = parts
    try:
        datetime.date.fromisoformat(d)
    except ValueError:
        return None
    if not h or not a:
        return None
    return d, h, a


def canonical_team(name: str) -> str:
    """队名 → canonical（team_names 唯一权威）；无法解析时退回空白折叠+小写，绝不丢弃。"""
    if not name:
        return ""
    hit = normalize_team_name(str(name))
    if hit:
        return hit
    return " ".join(str(name).split()).casefold()


def canonical_date(conn, match_id: str) -> str:
    """权威比赛日期：列值优先，缺失才回退 match_id 前缀。"""
    split = split_mid(match_id)
    prefix = split[0] if split else str(match_id or "")[:10]
    for sql, args in (
        ("SELECT match_date FROM matches WHERE match_id=?", (match_id,)),
        ("SELECT match_date FROM fbref_match_mapping WHERE odds_match_id=?", (match_id,)),
        ("SELECT match_date FROM odds500_match WHERE match_id=?", (match_id,)),
    ):
        try:
            row = conn.execute(sql, args).fetchone()
        except Exception:  # noqa: BLE001 表缺失时静默回退
            row = None
        if row and str(row[0] or "").strip():
            return str(row[0])[:10]
    return prefix


def pair_of(match_id: str, home: Optional[str] = None,
            away: Optional[str] = None, conn=None) -> Tuple[str, str, str]:
    """(canonical 日期, canonical 主, canonical 客)；队名可由列值覆盖前缀解析。"""
    d = canonical_date(conn, match_id) if conn is not None else (split_mid(match_id) or ("", "", ""))[0]
    split = split_mid(match_id)
    h = home if home else (split[1] if split else "")
    a = away if away else (split[2] if split else "")
    return d, canonical_team(h), canonical_team(a)


def sibling_keys(conn, table: str, match_id: str, home: Optional[str] = None,
                 away: Optional[str] = None, days: int = SIBLING_DAYS) -> List[str]:
    """同 canonical 主客（同序）且日期 ±days 的键，按日期接近度再键序排序。"""
    if table not in _ALLOWED_TABLES:
        raise ValueError(f"table not allowed: {table}")
    split = split_mid(match_id)
    if not split:
        return [match_id]
    base = split[0]
    d0, h0, a0 = pair_of(match_id, home, away)
    rows = conn.execute(
        f"SELECT DISTINCT match_id FROM {table} "
        f"WHERE substr(match_id, 1, 10) BETWEEN date(?, '-{int(days)} day') "
        f"AND date(?, '+{int(days)} day')",
        (base, base),
    ).fetchall()
    out = []
    for (mid,) in rows:
        s = split_mid(mid)
        if not s:
            continue
        if canonical_team(s[1]) != h0 or canonical_team(s[2]) != a0:
            continue  # 主客反转不合并（设计稿硬约束），跨对阵自然排除
        try:
            diff = abs((datetime.date.fromisoformat(s[0]) - datetime.date.fromisoformat(d0)).days)
        except ValueError:
            continue
        out.append((diff, mid))
    out.sort()
    keys = [mid for _, mid in out]
    if match_id not in keys:
        keys.insert(0, match_id)
    return keys


def _reviewed_by_event(conn, match_id: str, event_id: Optional[str]) -> Optional[str]:
    if not event_id:
        return None
    row = conn.execute(
        "SELECT odds_match_id FROM fbref_match_mapping WHERE fbref_match_id=? LIMIT 1",
        (event_id,),
    ).fetchone()
    if row and row[0]:
        hit = conn.execute(
            "SELECT 1 FROM post_match_review WHERE match_id=? AND match_id<>? LIMIT 1",
            (row[0], match_id),
        ).fetchone()
        if hit:
            return str(row[0])
    return None


def _fid_of(conn, mid: str) -> Optional[str]:
    for sql in ("SELECT fid FROM odds500_match WHERE match_id=?",
                "SELECT fid FROM prematch_data_quality WHERE match_id=?",
                "SELECT fid FROM odds500_ouzhi_summary WHERE match_id=?"):
        try:
            row = conn.execute(sql, (mid,)).fetchone()
        except Exception:  # noqa: BLE001
            row = None
        if row and str(row[0] or "").strip() not in ("", "0", "None"):
            return str(row[0]).strip()
    return None


def _reviewed_by_fid(conn, match_id: str) -> Optional[str]:
    fid = _fid_of(conn, match_id)
    if not fid:
        return None
    for sql in ("SELECT match_id FROM odds500_match WHERE fid=?",
                "SELECT match_id FROM prematch_data_quality WHERE fid=?",
                "SELECT match_id FROM odds500_ouzhi_summary WHERE fid=?"):
        try:
            rows = conn.execute(sql, (fid,)).fetchall()
        except Exception:  # noqa: BLE001
            continue
        for (mid,) in rows:
            if mid and mid != match_id:
                hit = conn.execute(
                    "SELECT 1 FROM post_match_review WHERE match_id=? LIMIT 1", (mid,)).fetchone()
                if hit:
                    return str(mid)
    return None


def find_review(conn, match_id: str, event_id: Optional[str] = None,
                home: Optional[str] = None, away: Optional[str] = None,
                days: int = SIBLING_DAYS) -> Optional[str]:
    """该物理场次是否已有复盘；返回既有复盘键，无则 None。

    判定顺序：fid 精确 → SofaScore/fbref 事件 → canonical 主客同序 + 日期 ±days。
    """
    hit = _reviewed_by_fid(conn, match_id)
    if hit:
        return hit
    hit = _reviewed_by_event(conn, match_id, event_id)
    if hit:
        return hit
    d0, h0, a0 = pair_of(match_id, home, away, conn=conn)
    if not h0 or not a0:
        return None
    try:
        rows = conn.execute(
            f"SELECT match_id, match_date, home_team, away_team FROM {_REVIEW_TABLE} "
            f"WHERE substr(match_date, 1, 10) BETWEEN date(?, '-{int(days)} day') "
            f"AND date(?, '+{int(days)} day') AND match_id<>?",
            (d0, d0, match_id),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return None
    for mid, mdate, h, a in rows:
        if not mid:
            continue
        mdate_s = str(mdate or "")[:10] or (split_mid(mid) or ("", "", ""))[0]
        if canonical_team(h) == h0 and canonical_team(a) == a0:
            try:
                if abs((datetime.date.fromisoformat(mdate_s)
                        - datetime.date.fromisoformat(d0)).days) <= days:
                    return str(mid)
            except ValueError:
                continue
    return None


def reviewed_keys(conn) -> Iterable[str]:
    """全部已有复盘的键（供批处理一次性建集合，避免逐场查询）。"""
    return {str(r[0]) for r in conn.execute(
        f"SELECT DISTINCT match_id FROM {_REVIEW_TABLE} WHERE match_id IS NOT NULL")}
