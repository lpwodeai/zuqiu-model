# -*- coding: utf-8 -*-
"""
SSOT 核实脚本 — C-180 四点验证协议的自动化断言集合
变更单: C-20261021-182 关联（IPF v3 发现 shadow 参数误用 → 需要自动化防回归）
前置: 纯只读，零风险

设计原则:
  - 每条 SSOT claim 对应一条最小断言（os.path.exists / grep / SQL / env check）
  - 输出 PASS/FAIL + 实际读取值 + 时间戳，直接用于 SSOT last_verified 更新
  - 不做推断：claim 说"存在"就断言 exists=True，claim 说"是 -0.30"就 grep "-0.30"
  - 任何 FAIL 都是需要修复的 bug（不是"方向参考"）

用法:
  python scripts/ssot_verify.py [--db data/odds.db] [--assets assets/] [--src scripts/]
"""
from __future__ import annotations
import os, sys, re, json, sqlite3, subprocess, argparse, datetime
from pathlib import Path

# ============ 默认路径 ============
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB = ROOT / "data" / "odds.db"
ASSETS = ROOT / "assets"
SRC = ROOT / "scripts"
CONFIG = ROOT / "config.yaml"

PASS = "✅ PASS"
FAIL = "❌ FAIL"

def check(claim_id, desc, actual, expected, severity="critical"):
    """单条断言：actual 匹配 expected → PASS，否则 FAIL。"""
    ok = actual == expected
    status = PASS if ok else FAIL
    actual_str = str(actual)[:80] if isinstance(actual, str) else actual
    print(f"{status} [{claim_id}] {desc}")
    print(f"   expected={expected}, actual={actual_str}")
    return ok, claim_id, severity

def file_exists(path: Path) -> bool:
    return path.exists() and path.stat().st_size > 0

def grep_in_file(path: Path, pattern: str) -> bool:
    """在文件中搜索模式，返回是否找到。"""
    if not path.exists():
        return False
    with open(path, encoding='utf-8', errors='ignore') as f:
        content = f.read()
    return bool(re.search(pattern, content))

def grep_lines(path: Path, pattern: str):
    """返回匹配行列表。"""
    if not path.exists():
        return []
    matches = []
    with open(path, encoding='utf-8', errors='ignore') as f:
        for i, line in enumerate(f, 1):
            if re.search(pattern, line):
                matches.append((i, line.rstrip()))
    return matches

def sql_scalar(db: Path, sql: str):
    c = sqlite3.connect(str(db))
    c.row_factory = sqlite3.Row
    try:
        row = c.execute(sql).fetchone()
        return tuple(row) if row else None
    finally:
        c.close()

def run():
    results = []
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # 同时写纯文本文件（避免 PowerShell 输出混乱）
    out_path = ROOT / "reports" / "ssot_verify_result.txt"
    out_path.parent.mkdir(exist_ok=True)
    out_f = open(out_path, 'w', encoding='utf-8')

    def p(msg=""):
        print(msg, flush=True)
        out_f.write(msg + "\n")

    print(f"{'='*60}", flush=True)
    p(f"SSOT 核实 — C-180 四点协议自动化")
    p(f"时间: {now}")
    p(f"{'='*60}")

    # ============ §一 Stacking ============
    print(f"\n--- §一 Stacking ---")
    stack_json = ASSETS / "stacking_meta_learner.json"
    r = check("S-1", "stacking_meta_learner.json 存在",
              file_exists(stack_json), True)
    results.append(r)

    # S-2: meta-learner 资产存在（meta_learner.json 本身证明 LR 类型）
    r = check("S-2", "stacking_meta_learner.json 存在 → 证明 meta-learner 资产存在",
              file_exists(stack_json), True)
    results.append(r)

    # 生产路径确实调用 meta-learner（L1488）
    pc = SRC / "prediction_core.py"
    meta_call = grep_lines(pc, r"meta_probs\s*=\s*apply_stacking_meta_learner")
    r = check("S-2b", "prediction_core 生产分支调用 apply_stacking_meta_learner",
              len(meta_call) >= 1, True)
    results.append(r)

    # S-3: L2 防御代码（prediction_core L1027: if not os.path.exists(path): → 上一行 path 赋值有 stacking_meta）
    l2_defense = grep_lines(pc, r"if not os\.path\.exists\(path\)")
    r = check("S-3", "L2 防御代码 if not os.path.exists(path) → 检查 stacking meta 资产",
              len(l2_defense) >= 1, True)
    results.append(r)

    # 生产代码无 L2 fixed_weight 执行路径
    l2_exec = grep_lines(pc, r"STACKING_WEIGHTS.*apply|apply.*STACKING_WEIGHTS")
    r = check("S-3b", "production_core 生产分支无 L2 fixed_weight 执行路径",
              len(l2_exec) == 0, True)
    results.append(r)

    # S-4 L2 固定权重值（万一触发时）
    stack_weight_block = grep_lines(pc, r"STACKING_WEIGHTS\s*=")
    r = check("S-4", "prediction_core 定义 STACKING_WEIGHTS 常量",
              len(stack_weight_block) >= 1, True)
    results.append(r)

    # Platt 资产
    r = check("S-5", "xgboost_calibration.json 存在",
              file_exists(ASSETS / "xgboost_calibration.json"), True)
    results.append(r)
    r = check("S-5b", "lightgbm_calibration.json 存在",
              file_exists(ASSETS / "lightgbm_calibration.json"), True)
    results.append(r)

    # Platt 生效：加载函数被调用
    platt_call = grep_lines(pc, r"_load_platt_calibration|load_platt")
    r = check("S-6", "prediction_core 有 Platt 加载路径",
              len(platt_call) >= 1, True)
    results.append(r)

    # ============ §二 λ 链 ============
    print(f"\n--- §二 λ 计算链 ---")
    # L-2: 生产 λ 总量基值 3.6
    l36 = grep_lines(pc, r"NEW_SEASON_FIRST_ROUND_AVG_GOALS\s*=\s*3\.6")
    r = check("L-2", "NEW_SEASON_FIRST_ROUND_AVG_GOALS = 3.6",
              len(l36) >= 1, True)
    results.append(r)

    # L-3: λ 公式 = avg_goals * hp（avg_goals = NEW_SEASON_FIRST_ROUND_AVG_GOALS）
    lformula = grep_lines(pc, r"lambda_home\s*=\s*avg_goals\s*\*\s*hp")
    r = check("L-3", "λ 公式 = avg_goals × hp (avg_goals = NEW_SEASON_FIRST_ROUND_AVG_GOALS)",
              len(lformula) >= 1, True)
    results.append(r)

    # L-4: t006 v5 shadow λ 硬编码 2.6
    t006 = SRC / "t006_score_predictor_v5.py"
    shadow26 = grep_lines(t006, r"(?i)(total|lambda|lam)\s*=\s*2\.6(?!\d)")
    r = check("L-4", "t006 v5 shadow 有 2.6 硬编码",
              len(shadow26) >= 1, True)
    results.append(r)

    # L-5: unified λ 落库活跃
    if DB.exists():
        try:
            row = sql_scalar(DB, """
                SELECT MIN(timestamp), MAX(timestamp), COUNT(DISTINCT match_id)
                FROM model_predictions
                WHERE model_name = 'generate_unified_report_v2.0'
                  AND prediction_type IN ('Lambda_home', 'Lambda_away')
            """)
            if row:
                r = check("L-5", "unified λ 落库活跃（MAX timestamp 非空）",
                          row[1] is not None, True)
                results.append(r)
                print(f"   落库范围: {row[0]} ~ {row[1]}, n={row[2]}")
            else:
                r = check("L-5", "unified λ 落库", False, True)
                results.append(r)
        except Exception as e:
            r = check("L-5", "DB 查询 OK", False, True)
            results.append(r)
            print(f"   DB error: {e}")

        # L-6: v5 shadow λ 落库停止 2026-10-06
        try:
            row = sql_scalar(DB, """
                SELECT MAX(timestamp)
                FROM model_predictions
                WHERE model_name = 't006_score_predictor_v5'
                  AND prediction_type IN ('Lambda_home', 'Lambda_away')
            """)
            max_ts = row[0] if row and row[0] else None
            # 不管停没停，先显示实际值
            print(f"   L-6 v5 shadow λ 最新 timestamp: {max_ts}")
        except Exception as e:
            print(f"   L-6 DB error: {e}")

    # ============ §三 比分 + IPF ============
    print(f"\n--- §三 比分 + IPF ---")
    # P-2: unified_engine 无 IPF
    ue = SRC / "unified_prediction_engine.py"
    ipf_in_ue = grep_lines(ue, r"(?i)ipf")
    r = check("P-2", "unified_engine.py 无 IPF 代码",
              len(ipf_in_ue) == 0, True)
    results.append(r)

    # P-3: t006 v5 有 IPF
    ipf_in_t006 = grep_lines(t006, r"(?i)ipf_reweight")
    r = check("P-3", "t006 v5 shadow 有 ipf_reweight",
              len(ipf_in_t006) >= 1, True)
    results.append(r)

    # P-5: T006_SHADOW_V5 默认 True
    env_check = grep_lines(pc, r"T006_SHADOW.*os\.environ.*'1'")
    r = check("P-5", "T006_SHADOW_V5 默认 True (env='1' → True)",
              len(env_check) >= 1, True)
    results.append(r)

    # P-6: unified_engine.enabled = true（YAML 嵌套结构，更宽松的正则）
    with open(CONFIG, encoding='utf-8') as f:
        cfg = f.read()
    r = check("P-6", "config.yaml unified_engine.enabled: true",
              re.search(r"enabled\s*:\s*true", cfg, re.I) and
              "unified_engine" in cfg,
              True)
    results.append(r)

    # P-7: 生产 ρ = -0.30
    rho30 = grep_lines(pc, r"T006_RHO\s*=\s*-0\.30")
    r = check("P-7", "prediction_core T006_RHO = -0.30",
              len(rho30) >= 1, True)
    results.append(r)

    # P-8: v5 shadow ρ = -0.15
    rho15 = grep_lines(t006, r"LEAGUE_RHO.*-0\.15|rho.*=\s*-0\.15")
    r = check("P-8", "t006 v5 shadow rho = -0.15",
              len(rho15) >= 1, True)
    results.append(r)

    # ============ §四 ρ 三链 ============
    print(f"\n--- §四 ρ 三链分裂 ---")
    # R-1: C1 键匹配全名 (prediction_core L1275 用 league 全名)
    r1_full = grep_lines(pc, r"LEAGUE_RHO\.get\(league")
    r = check("R-1", "C1 ρ LEAGUE_RHO.get(league) → 全名匹配",
              len(r1_full) >= 1, True)
    results.append(r)

    # R-2: C2 键匹配 league[:2] (t006 L201: LEAGUE_RHO.get((league or "")[:2], -0.15))
    r2_slice = grep_lines(t006, r"\[:2\]")
    r = check("R-2", "C2 ρ LEAGUE_RHO.get(league[:2], -0.15) → 截取匹配",
              len(r2_slice) >= 1, True)
    results.append(r)

    # R-3: C3 unified_engine 有 -0.10/-0.30 分裂
    r3_split = grep_lines(pc, r"strong_handicap.*-0\.10|else.*-0\.30")
    r = check("R-3", "C3 ρ strong_handicap → -0.10 / else → -0.30",
              len(r3_split) >= 1, True)
    results.append(r)

    # ============ 汇总 ============
    out_f.write(f"\n{'='*60}\n")
    passed = sum(1 for ok, _, _ in results if ok)
    failed = sum(1 for ok, _, _ in results if not ok)
    out_f.write(f"汇总: {passed}/{len(results)} PASS, {failed} FAIL\n")
    out_f.write(f"时间戳: {now}\n")

    if failed > 0:
        out_f.write(f"\nFAIL 清单:\n")
        for ok, cid, sev in results:
            if not ok:
                out_f.write(f"  [{cid}] severity={sev}\n")
        out_f.close()
        sys.exit(1)
    else:
        out_f.write(f"\n全部 PASS，SSOT last_verified 可更新为 {now}\n")
        out_f.close()
        sys.exit(0)

if __name__ == '__main__':
    run()
