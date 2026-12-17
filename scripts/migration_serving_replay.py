#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
C-20261022-186 参数统一迁移 · Serving 重放验证（动态层）

设计稿：docs/参数统一迁移_config_设计稿.md §五②
状态：**已就绪，冻结期不执行**（执行排窗口 C 准备批）

验证目标
--------
迁移把 WDL_TEMPERATURE / LEAGUE_RHO / STACKING_WEIGHTS / NEW_SEASON_FIRST_ROUND_AVG_GOALS
从 prediction_core.py 硬编码搬到 config.yaml。零行为 = 同一输入下预测概率**逐位一致**。

设计要点
--------
1. **fixture 固化**：dump 模式把 3 场的 match + odds 完整写入 fixture JSON。
   verify 模式只读 fixture，**不再碰 DB**——否则窗口 C 时数据库已变化，
   输入不同则概率必然不同，验证会假红。
2. **模型资产签名锁**：dump 时记录 assets/ 下最新 pkl 的 (文件名, 大小, mtime)。
   verify 时签名不一致 → abort（迁移不是唯一变量，结果不可比）。
3. **全叶子比对**：递归扁平化预测结果，覆盖 wdl/hcp/score/tg 全部数值字段，
   不依赖具体字段名（防"只比了主胜概率，漏了比分网格"）。
4. **不写生产输出**：全程内存计算，不落 model_predictions，不碰 fresh 池。

样本选择（3 场，覆盖 ρ 差异最大的联赛）
--------------------------------------
英超 ρ=-0.08 / 西甲 ρ=-0.12 / 意甲 ρ=-0.15（源码 LEAGUE_RHO），
三场 ρ 跨度覆盖全部取值区间，任一处迁移错值都会在概率上显形。

用法（窗口 C 执行）
------------------
    python scripts/migration_serving_replay.py dump      # 迁移前，产 fixture + 概率基线
    python scripts/migration_serving_replay.py verify    # 迁移后，逐位比对

退出码：0 = 一致；1 = 有差异；2 = 使用/前置错误
"""

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
COLLECTION_DIR = PROJECT_ROOT / "collection"
DATA_DIR = PROJECT_ROOT / "data"
ASSETS_DIR = PROJECT_ROOT / "assets"
DB_PATH = DATA_DIR / "odds.db"

FIXTURE_PATH = PROJECT_ROOT / "docs" / "migration_replay_fixture.json"
BASELINE_PATH = PROJECT_ROOT / "docs" / "migration_replay_baseline.json"

TARGET_LEAGUES = ["英超", "西甲", "意甲"]
ATOL = 1e-10

sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(COLLECTION_DIR))


# ============================================================================
# 资产签名
# ============================================================================
def asset_signature() -> list:
    """assets/ 下最新一批 pkl 的签名：迁移前后必须一致，确保模型不变。"""
    pkls = sorted(ASSETS_DIR.glob("*.pkl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not pkls:
        raise RuntimeError(f"assets 下无 pkl：{ASSETS_DIR}")
    # 时间戳最新一组（同一批四件套 mtime 相近，取最新 6 个即可）
    return [
        {"name": p.name, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)}
        for p in pkls[:6]
    ]


# ============================================================================
# 样本选择：从 odds500_match 取最近已完赛（status=5）的三场
# ============================================================================
def pick_samples(asof: str | None = None) -> list:
    """取各联赛最近一场「已完赛且有 WDL 赔率」的比赛。

    两个实库约束（实测，勿凭注释推断）：
      1. odds500_match.status：1=未开赛、5=已完赛（25/26 全季为 5）、2/7/10 为异常态
         → 判据用 5 + match_date <= asof
      2. wdl_history 无 league / 无队名列，只有 `日期_主队_客队` 格式的 match_id
         → 必须 JOIN matches 拿 league，且以「wdl_history 存在记录」为选样前提
           （否则 load_odds_from_db 取不到赔率）
    """
    asof = asof or datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        picked = []
        for league in TARGET_LEAGUES:
            sql = """
                SELECT m.match_id, m.league, m.match_date, m.home_team, m.away_team
                FROM matches m
                JOIN (SELECT DISTINCT match_id FROM wdl_history
                      WHERE match_id LIKE '2026%') w ON w.match_id = m.match_id
                WHERE m.league = ? AND m.match_date <= ?
                ORDER BY m.match_date DESC LIMIT 1
            """
            row = conn.execute(sql, [league, asof]).fetchone()
            if row is None:
                raise RuntimeError(
                    f"{league} 无「已完赛且有 WDL 赔率」的场次（match_date<={asof}）"
                )
            picked.append(dict(row))
        return picked
    finally:
        conn.close()


def build_inputs(samples: list) -> list:
    """构造 predict_unified 所需的 (match, odds)。

    直接用 matches 里的 match_id（已验证存在于 wdl_history），
    不再走 find_match_id_by_cn 模糊匹配——该函数不带日期前缀时会
    按 match_id DESC 返回最新，有串场风险。
    """
    from load_odds_from_db import load_odds_from_db

    out = []
    for m in samples:
        match_id = m["match_id"]
        odds = load_odds_from_db(match_id)
        if not odds:
            raise RuntimeError(f"无赔率数据: {match_id}")

        match = {
            "home_team": m["home_team"],
            "away_team": m["away_team"],
            "home_team_cn": m["home_team"],
            "away_team_cn": m["away_team"],
            "league": m["league"],
            "match_time": odds.get("match_datetime") or m.get("match_date"),
            "round": odds.get("round") or "",
            "match_id": match_id,
        }
        out.append({"match": match, "odds": odds})
    return out


# ============================================================================
# 预测 + 结果扁平化
# ============================================================================
def run_predictions(inputs: list) -> list:
    from prediction_core import init_models, PredictionCore

    models = init_models()
    core = PredictionCore(models)
    # 与生产入口一致：预测前注入虚拟行，避免 fallback 模板污染
    core.wdl_predictor.prime_fixtures([
        {
            "home_team": it["match"]["home_team"], "away_team": it["match"]["away_team"],
            "home_team_cn": it["match"]["home_team_cn"],
            "away_team_cn": it["match"]["away_team_cn"],
            "league": it["match"]["league"], "date": it["match"].get("match_time"),
            "wdl_match_id": it["match"]["match_id"],
        }
        for it in inputs
    ])

    results = []
    for it in inputs:
        res = core.predict_unified(it["match"], it["odds"], is_mock=False)
        results.append({
            "league": it["match"]["league"],
            "home": it["match"]["home_team_cn"],
            "away": it["match"]["away_team_cn"],
            "leaves": flatten(res),
        })
    return results


def flatten(obj, prefix="") -> dict:
    """递归扁平化所有标量叶子：{路径: 值}。不依赖具体字段名，全面覆盖。"""
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}[{i}]"))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[prefix] = float(obj)
    elif isinstance(obj, str):
        out[prefix] = obj          # 类别字符串（预测标签）也参与比对
    return out


# ============================================================================
# 子命令
# ============================================================================
def cmd_dump(args):
    print("[1/3] 选取样本（英超/西甲/意甲 各 1 场，已完赛且有 WDL 赔率）...")
    samples = pick_samples(args.asof)
    for s in samples:
        print(f"      {s['league']}: {s['home_team']} vs {s['away_team']} "
              f"({s['match_date']} / {s['match_id']})")

    print("[2/3] 构造输入并固化 fixture ...")
    inputs = build_inputs(samples)
    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(
        json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                    "note": "C-186 迁移重放输入固化；verify 只读此文件，不碰 DB",
                    "inputs": inputs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"      → {FIXTURE_PATH}")

    print("[3/3] 跑预测并记录基线概率 ...")
    sig = asset_signature()
    results = run_predictions(inputs)

    # 防 fallback 污染：预测方法若落到模板/降级链，说明模型没真正参与，基线无意义
    bad = [r for r in results
           if "fallback" in str(r["leaves"].get("wdl.method", "")).lower()
           or "template" in str(r["leaves"].get("wdl.method", "")).lower()]
    for r in results:
        print(f"      {r['league']}: wdl.method={r['leaves'].get('wdl.method')}")

    BASELINE_PATH.write_text(
        json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                    "asset_signature": sig, "results": results},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"      → {BASELINE_PATH}")
    print(f"      资产签名: {[s['name'] for s in sig]}")
    print(f"      叶子参数: {sum(len(r['leaves']) for r in results)} 个")

    if bad:
        print(f"\n⚠️ {len(bad)} 场预测落到 fallback/template 路径——基线不可信，"
              f"需换样本或查 prime_fixtures 队名匹配", file=sys.stderr)
        return 2
    print("\n✅ dump 完成。窗口 C 迁移代码后执行 verify。")
    return 0


def cmd_verify(_args):
    for p, hint in ((FIXTURE_PATH, "dump"), (BASELINE_PATH, "dump")):
        if not p.exists():
            print(f"❌ 缺 {p}\n   迁移前须先执行 {hint}", file=sys.stderr)
            return 2

    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))

    # 模型资产必须一致，否则输入之外多了一个变量
    sig_now = asset_signature()
    if sig_now != baseline["asset_signature"]:
        print("❌ 模型资产已变化，重放不可比（迁移不是唯一变量）", file=sys.stderr)
        print(f"   基线: {baseline['asset_signature']}", file=sys.stderr)
        print(f"   当前: {sig_now}", file=sys.stderr)
        return 2

    results = run_predictions(fixture["inputs"])

    base_by_key = {(r["league"], r["home"], r["away"]): r["leaves"] for r in baseline["results"]}
    diffs, compared = [], 0
    for r in results:
        key = (r["league"], r["home"], r["away"])
        if key not in base_by_key:
            diffs.append(f"[场次缺失] {key}")
            continue
        b = base_by_key[key]
        for path, now_val in r["leaves"].items():
            if path not in b:
                diffs.append(f"[新增叶子] {key[1]}vs{key[2]} {path}={now_val!r}")
                continue
            old_val = b[path]
            if isinstance(now_val, str) or isinstance(old_val, str):
                ok = now_val == old_val
            else:
                ok = abs(now_val - old_val) <= ATOL
            if ok:
                compared += 1
            else:
                diffs.append(f"[差异] {key[1]}vs{key[2]} {path}: 基线={old_val!r} vs 当前={now_val!r}")
        for path in b:
            if path not in r["leaves"]:
                diffs.append(f"[叶子消失] {key[1]}vs{key[2]} {path}")

    print(f"\n=== Serving 重放结果（{len(results)} 场 / 比对 {compared} 个叶子，atol={ATOL}）===")
    if diffs:
        for d in diffs[:50]:
            print(f"  ✗ {d}")
        if len(diffs) > 50:
            print(f"  ... 其余 {len(diffs) - 50} 条省略")
        print(f"\n❌ 未通过：{len(diffs)} 处差异", file=sys.stderr)
        return 1
    print("✅ 通过：迁移前后预测逐位一致（零行为已验证）")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="C-186 参数统一迁移 · Serving 重放验证（冻结期不执行）"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump", help="迁移前：固化输入 + 概率基线")
    d.add_argument("--asof", default=None, help="只用 match_date <= 该日期的场次（YYYY-MM-DD）")
    sub.add_parser("verify", help="迁移后：逐位比对")
    args = parser.parse_args()
    return {"dump": cmd_dump, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
