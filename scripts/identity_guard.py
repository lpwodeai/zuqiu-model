# -*- coding: utf-8 -*-
"""P2a 身份写守卫观测层（C-20261217-003）—— warn-only，零交付影响。

## 为什么只做观测
G2b 新增碰撞 110 键全部来自「采集写 CN 桩 + 预测写 EN 行」的双写
（runbook §10.9 归因实测）。正式写守卫（P2）会**改键或拒写** → 改
`build_match_alignment` 对齐覆盖 → 改特征矩阵 → **必须重训**，撞 C-090/092
与 C-013 冻结，故冻结期内不能做。

本层只**观测**：
- 不修改任何 match_id
- 不拦截、不拒绝任何写入
- 不改变任何函数的返回值

## 用法
```python
from identity_guard import audit_match_id
audit_match_id(mid, writer="sporttery_live_collector")   # 返回值忽略即可
```
开关：`TRAE_IDENTITY_GUARD=0` 关闭；`TRAE_IDENTITY_GUARD_LIMIT` 控制告警条数。

计数落盘：`logs/identity_guard_counters.json`（供 20:30 链/人工复查直接读）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "odds.db")
LOG_DIR = os.path.join(ROOT, "logs")
COUNTER_PATH = os.path.join(LOG_DIR, "identity_guard_counters.json")

ENABLED = os.environ.get("TRAE_IDENTITY_GUARD", "1") != "0"
WARN_LIMIT = int(os.environ.get("TRAE_IDENTITY_GUARD_LIMIT", "30"))
FLUSH_INTERVAL = 5.0          # 秒；避免高频写入拖累采集器

_lock = threading.RLock()
_warned = [0]
_last_flush = [0.0]
_stats: dict = {}
_en_keys = {"loaded": False, "keys": set()}
_samples = {"max": 5}


def _is_cn(s) -> bool:
    return any("\u4e00" <= c <= "\u9fff" for c in str(s))


def _fold(mid: str):
    """按 canonical 规则折算 CN 键；两队均无法归一 -> None（排除键，不构成碰撞）。"""
    try:
        from team_names import normalize_team_name
    except Exception:
        return None
    p = str(mid).split("_", 2)
    if len(p) != 3:
        return None
    d, h, a = p
    h2, a2 = normalize_team_name(h), normalize_team_name(a)
    # normalize_team_name 对未知队名返回 None —— 必须视为不可归一，
    # 否则会折出 "None" 假键（2026-12-17 自测发现的缺陷）
    if not h2 or not a2:
        return None
    if h2 == h and a2 == a:
        return None
    return f"{d}_{h2}_{a2}"


def _load_en_keys():
    """惰性加载 matches 表中的英文键集合（只读，失败则视为空集）。"""
    if _en_keys["loaded"]:
        return _en_keys["keys"]
    keys = set()
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=3)
        try:
            for (mid,) in conn.execute("SELECT DISTINCT match_id FROM matches"):
                if mid and not _is_cn(mid):
                    keys.add(mid)
        finally:
            conn.close()
    except Exception:
        pass
    _en_keys["keys"] = keys
    _en_keys["loaded"] = True
    return keys


def _bump(writer: str, field: str, sample: str = ""):
    st = _stats.setdefault(writer, {"calls": 0, "foldable": 0, "collision": 0,
                                    "unresolvable": 0, "last_seen": ""})
    st[field] = st.get(field, 0) + 1
    st["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if sample:
        ss = st.setdefault("samples", [])
        if len(ss) < _samples["max"] and sample not in ss:
            ss.append(sample)


def flush(force: bool = False):
    now = time.time()
    if not force and now - _last_flush[0] < FLUSH_INTERVAL:
        return
    _last_flush[0] = now
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        payload = {"updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "note": "P2a 观测层：仅统计，不拦截、不改键",
                   "writers": _stats}
        tmp = COUNTER_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, COUNTER_PATH)
    except Exception:
        pass


def audit_match_id(match_id, writer: str = "unknown") -> dict:
    """观测一次 match_id 生成。**永不抛异常、永不修改入参、永不改变返回值。**

    返回 dict（调用方可忽略）：calls/foldable/collision/unresolvable 的本次判定。
    """
    if not ENABLED:
        return {"skipped": True}
    try:
        with _lock:
            _bump(writer, "calls")
            if not _is_cn(match_id):
                # 英文键：本身不是噪音源，但可记录以区分写入方
                return {"cn": False}
            folded = _fold(match_id)
            if folded is None:
                _bump(writer, "unresolvable")
                return {"cn": True, "foldable": False}
            _bump(writer, "foldable")
            hit = folded in _load_en_keys()
            if hit:
                _bump(writer, "collision", f"{match_id} -> {folded}")
                if _warned[0] < WARN_LIMIT:
                    _warned[0] += 1
                    print(f"[identity_guard][WARN] {writer} 生成 CN 键 {match_id} "
                          f"归一回已存在的英文键 {folded} → 将产生同场双键（P2 未落地）",
                          flush=True)
            flush()
            return {"cn": True, "foldable": True, "collision": hit, "folded": folded}
    except Exception as e:  # noqa: BLE001 —— 观测层绝不允许影响写入方
        try:
            print(f"[identity_guard][ERR] 观测失败(已忽略): {e!r}", flush=True)
        except Exception:
            pass
        return {"error": repr(e)}


def get_stats(reset: bool = False) -> dict:
    with _lock:
        out = json.loads(json.dumps(_stats, ensure_ascii=False))
        if reset:
            _stats.clear()
            _warned[0] = 0
        return out


if __name__ == "__main__":
    import sys
    if "--scan" in sys.argv:
        # 离线归因：按写入方不可能区分，但可按表给出"可归一且撞已有英文键"的键清单
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        rows = []
        for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            try:
                ids = [r[0] for r in conn.execute(f'SELECT DISTINCT match_id FROM "{t}"')]
            except sqlite3.Error:
                continue
            cn = [i for i in ids if _is_cn(i)]
            en = {i for i in ids if not _is_cn(i)}
            if not cn or not en:
                continue
            hit = [(i, _fold(i)) for i in cn if _fold(i) in en]
            if hit:
                rows.append((t, len(hit), hit[:3]))
        conn.close()
        for t, n, s in sorted(rows, key=lambda x: -x[1]):
            print(f"{t}: {n}")
            for a, b in s:
                print(f"    {a} -> {b}")
    else:
        print("identity_guard：观测层。直接调用 audit_match_id(mid, writer=...)；"
              "离线归因用 python identity_guard.py --scan")
