#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
C-20261022-186 参数统一迁移 · 零行为验证脚本（静态层）

设计稿：docs/参数统一迁移_config_设计稿.md
状态：**已就绪，冻结期不执行**（执行排窗口 C 准备批）

本脚本解决的核心问题
--------------------
迁移的本质是「硬编码值 → config.yaml」的物理移动，必须证明**值一字未变**。
但迁移完成后源码里的硬编码常量会被删除，届时无法再从源码读 expected 值。
因此采用「基线快照持久化」三段式：

  ① snapshot  迁移前跑一次 → AST 从源码提取全部硬编码 → 写入基线 JSON（冻结证据）
  ② verify    迁移后跑     → 基线 JSON vs config.yaml 逐字段 diff（必须零差异）
  ③ fingerprint 规格指纹   → 迁移前后对比，证明"重训 = 同规格模型"

铁律
----
- **数值一律运行时 AST 提取，绝不手抄**。手抄是本项目 11 处转录错误的根因
  （C-20261022-186 首版设计稿：XGB num_boost_round 6620 vs 源码 130 等）。
- **双向 diff**：不仅查"基线有、config 无"，也查"config 有新值但基线没有"。
  单向 diff 会让"设计稿凭空多出的参数"静默通过（λ 头 MIN_CHILD/SUB/COL 就是这么漏的）。
- **硬编码残留检查**：迁移后源码里若仍能找到常量定义 → FAIL。
  防"config 加了、硬编码没删"= 双轨复发。

用法（窗口 C 执行）
------------------
    python scripts/migration_param_check.py snapshot     # 迁移前，一次性
    python scripts/migration_param_check.py verify       # 迁移后，必须通过
    python scripts/migration_param_check.py fingerprint  # 迁移前/后各一次，比对

退出码：0 = 通过；1 = 有差异（含残留）；2 = 使用错误
"""

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
CONFIG_PATH = PROJECT_ROOT / "config.yaml"
BASELINE_PATH = PROJECT_ROOT / "docs" / "migration_baseline_params.json"

TRAIN_PY = "train_models.py"
PRED_PY = "prediction_core.py"
ATTR_PY = "attribution_engine.py"

# ============================================================================
# 结构化映射表：只写「常量名 → config 路径」，**不含任何数值**
# ============================================================================

# 训练链标量常量（模块级）
TRAINING_SCALARS = [
    ("DRAW_CALIBRATOR_FACTOR", "training.draw_calibrator_factor"),
    ("USE_FOCAL_LOSS", "training.focal.enabled"),
    ("FOCAL_GAMMA", "training.focal.gamma"),
    ("FOCAL_ALPHA", "training.focal.alpha"),
]

# λ 回归头（源码实测 L1286-1291，含 num_boost_round / early_stopping /
#  数值下限 eps；原设计稿误列 MIN_CHILD/SUB/COL——源码中不存在，已订正）
LAMBDA_HEAD_SCALARS = [
    ("LAMBDA_LR", "training.lambda_head.learning_rate"),
    ("LAMBDA_MAX_DEPTH", "training.lambda_head.max_depth"),
    ("LAMBDA_NUM_LEAVES", "training.lambda_head.num_leaves"),
    ("LAMBDA_NUM_BOOST_ROUND", "training.lambda_head.num_boost_round"),
    ("LAMBDA_ES_ROUNDS", "training.lambda_head.early_stopping_rounds"),
    ("LAMBDA_MIN_GOALS_EPS", "training.lambda_head.min_goals_eps"),
]

# XGB/LGB Optuna 超参 dict：整 dict 键名原样平移到 config，不做改名
DICT_CONSTS = [
    ("XGB_OPTUNA_BEST", "model.xgboost"),
    ("LGB_OPTUNA_BEST", "model.lightgbm"),
]

# 迭代轮数常量单独成 scalar（源码与 dict 分开定义）
ROUND_CONSTS = [
    ("XGB_OPTUNA_NUM_ROUNDS", "model.xgboost.num_boost_round"),
    ("LGB_OPTUNA_NUM_ROUNDS", "model.lightgbm.num_boost_round"),
]

# Serving 链（prediction_core.py）
SERVING_SCALARS = [
    ("WDL_TEMPERATURE", "serving.wdl_temperature"),
    ("NEW_SEASON_FIRST_ROUND_AVG_GOALS", "serving.new_season_first_round_avg_goals"),
]
SERVING_DICTS = [
    ("LEAGUE_RHO", "serving.league_rho"),
    ("STACKING_WEIGHTS", "serving.stacking_weights"),
]

# 评估链（attribution_engine.py L57-66，实测 10 个全部为模块级顶层常量；
#  原设计稿称"其余非顶层常量"系误判，已订正）
ATTRIBUTION_SCALARS = [
    ("MISSING_FEATURE_THRESHOLD", "attribution.thresholds.missing_feature"),
    ("ODDS_DRIFT_THRESHOLD", "attribution.thresholds.odds_drift"),
    ("LINEUP_DIFF_THRESHOLD", "attribution.thresholds.lineup_diff"),
    ("XG_HIGH_LOW_GOALS", "attribution.thresholds.xg_high_low_goals"),
    ("XG_HIGH_THRESHOLD", "attribution.thresholds.xg_high_threshold"),
    ("XG_LOW_GOALS", "attribution.thresholds.xg_low_goals"),
    ("XG_LOW_THRESHOLD", "attribution.thresholds.xg_low_threshold"),
    ("DISTANCE_GAP_KM", "attribution.thresholds.distance_gap_km"),
    ("LEAGUE_HIT_RATE_THRESHOLD", "attribution.thresholds.league_hit_rate"),
    ("CALIB_GAP_THRESHOLD", "attribution.thresholds.calib_gap"),
]

# ---------------------------------------------------------------------------
# 显式排除清单（本批不迁，登记理由；防"迁移不彻底被误认为遗漏"）
# ---------------------------------------------------------------------------
EXPLICIT_EXCLUSIONS = {
    # prediction_core.py 同区域 T-006 比分通道参数：属 Score 通道自身标定，
    #   与 WDL serving 参数不同层；且 t006_score_predictor_v5.py 是否已有同源
    #   配置未审计，贸然迁移可能造成"新的双轨" → 挂下一批（需先做 T006 双轨审计）
    "T006_POISSON_WEIGHT": "T-006 通道参数，需先审计 v5 同源配置，挂下一批",
    "T006_MC_WEIGHT": "同上",
    "T006_SCORE_ODDS_ALPHA": "同上",
    "T006_MC_SIMULATIONS": "同上",
    # attribution_engine.py 维度权重：非阈值、属算法配置，语义不同于 thresholds
    "BASE_WEIGHTS": "归因维度权重 dict，非阈值，单独批次",
    # 非参数型常量（路径/版本/标签），不属"可调参数"，永不迁移
    "PROJECT_DIR": "路径常量",
    "ODDS_DB": "路径常量",
    "BUCKETS": "枚举标签",
    "BUCKET_LABELS": "枚举标签",
    "BUCKET_MAP": "枚举映射",
    "CAVEAT_ATTRIBUTION": "字符串常量",
    "SCHEMA_VERSION": "版本号",
    "PLATT_LIVE_DATE": "日期常量",
    "SCORE_MODEL_CANDIDATES": "模型候选元组",
    "HC_MODEL_CANDIDATES": "模型候选元组",
    "DRIFT_INDICATIVE_HIT": "标签",
    "DRIFT_INDICATIVE_REV": "标签",
    "DRIFT_INDICATIVE_NEUTRAL": "标签",
    "FALLBACK_LOG": "路径常量",
}

# 规格指纹：只取「决定模型规格」的超参，排除运行时注入/随机性字段
IMMUTABLE_PARAM_KEYS = {
    "xgboost": [
        "max_depth", "learning_rate", "subsample", "colsample_bytree", "gamma",
        "min_child_weight", "reg_alpha", "reg_lambda", "num_boost_round",
    ],
    "lightgbm": [
        "max_depth", "learning_rate", "num_leaves", "min_data_in_leaf",
        "subsample", "colsample_bytree", "reg_alpha", "reg_lambda",
        "num_boost_round",
    ],
}
# 说明：scale_pos_weight / seed / nthread / verbose / objective / num_class 属
#   运行时或框架固定字段，不参与规格指纹（否则指纹永远对不上）。

# 迁移后必须消失的硬编码定义（残留即 FAIL）
RESIDUAL_PATTERNS = {
    TRAIN_PY: [
        r"^XGB_OPTUNA_BEST\s*=", r"^LGB_OPTUNA_BEST\s*=",
        r"^XGB_OPTUNA_NUM_ROUNDS\s*=", r"^LGB_OPTUNA_NUM_ROUNDS\s*=",
        r"^DRAW_CALIBRATOR_FACTOR\s*=", r"^FOCAL_GAMMA\s*=", r"^FOCAL_ALPHA\s*=",
        r"^USE_FOCAL_LOSS\s*=", r"^USE_OPTUNA_BEST_PARAMS\s*=",
        r"^LAMBDA_LR\s*=", r"^LAMBDA_MAX_DEPTH\s*=", r"^LAMBDA_NUM_LEAVES\s*=",
        r"^LAMBDA_NUM_BOOST_ROUND\s*=", r"^LAMBDA_ES_ROUNDS\s*=",
        r"^LAMBDA_MIN_GOALS_EPS\s*=",
    ],
    PRED_PY: [
        r"^WDL_TEMPERATURE\s*=", r"^LEAGUE_RHO\s*=",
        r"^STACKING_WEIGHTS\s*=", r"^NEW_SEASON_FIRST_ROUND_AVG_GOALS\s*=",
    ],
    ATTR_PY: [
        r"^MISSING_FEATURE_THRESHOLD\s*=", r"^ODDS_DRIFT_THRESHOLD\s*=",
        r"^LINEUP_DIFF_THRESHOLD\s*=", r"^XG_HIGH_LOW_GOALS\s*=",
        r"^XG_HIGH_THRESHOLD\s*=", r"^XG_LOW_GOALS\s*=",
        r"^XG_LOW_THRESHOLD\s*=", r"^DISTANCE_GAP_KM\s*=",
        r"^LEAGUE_HIT_RATE_THRESHOLD\s*=", r"^CALIB_GAP_THRESHOLD\s*=",
    ],
}


# ============================================================================
# AST 提取
# ============================================================================
def extract_constants(py_path: Path) -> dict:
    """AST 提取模块内所有大写常量赋值 + λ 头函数内常量。

    返回值：{常量名: 值}；同名多处定义且值不同 → 抛错（防歧义）。
    """
    source = py_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    result, conflicts = {}, {}

    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            name = target.id
            if not (name.isupper() and len(name) >= 3):
                continue
            try:
                value = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                continue  # 非字面量（函数调用/表达式）跳过
            if name in result and result[name] != value:
                conflicts.setdefault(name, [result[name]]).append(value)
            else:
                result[name] = value

    if conflicts:
        detail = "; ".join(f"{k}={v}" for k, v in conflicts.items())
        raise RuntimeError(f"{py_path.name} 存在同名常量不同值，无法确定基线: {detail}")
    return result


def build_baseline() -> dict:
    """从三个源码文件提取全部待迁常量 → 基线结构。"""
    train = extract_constants(SCRIPTS_DIR / TRAIN_PY)
    pred = extract_constants(SCRIPTS_DIR / PRED_PY)
    attr = extract_constants(SCRIPTS_DIR / ATTR_PY)

    entries = []
    missing = []

    def add(src_name, src_dict, const, cfg_path):
        if const not in src_dict:
            missing.append(f"{src_name}::{const}（映射表有、源码无）")
            return
        entries.append({
            "source_file": src_name,
            "constant": const,
            "config_path": cfg_path,
            "value": src_dict[const],
            "kind": type(src_dict[const]).__name__,
        })

    for const, cfg in TRAINING_SCALARS + LAMBDA_HEAD_SCALARS:
        add(TRAIN_PY, train, const, cfg)
    for const, cfg in ROUND_CONSTS:
        add(TRAIN_PY, train, const, cfg)
    for const, cfg in DICT_CONSTS:
        add(TRAIN_PY, train, const, cfg)
    for const, cfg in SERVING_SCALARS:
        add(PRED_PY, pred, const, cfg)
    for const, cfg in SERVING_DICTS:
        add(PRED_PY, pred, const, cfg)
    for const, cfg in ATTRIBUTION_SCALARS:
        add(ATTR_PY, attr, const, cfg)

    if missing:
        raise RuntimeError(
            "映射表与源码不一致（映射表列了但源码找不到）:\n  " + "\n  ".join(missing)
        )

    total = sum(
        len(e["value"]) if isinstance(e["value"], dict) else 1 for e in entries
    )
    return {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "note": "C-20261022-186 迁移基线；由 AST 提取，禁止手改",
        "entries": entries,
        "leaf_param_count": total,
        "explicit_exclusions": EXPLICIT_EXCLUSIONS,
    }


# ============================================================================
# config 读取与路径取值
# ============================================================================
def load_config():
    import yaml
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def cfg_get(cfg, dotted):
    cur = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(f"config.yaml 缺键: {dotted}（断在 '{part}'）")
        cur = cur[part]
    return cur


def eq(a, b) -> bool:
    """严格值比较：float 用 1e-9 容差，dict/list 递归。"""
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) <= 1e-9
        except (TypeError, ValueError):
            return False
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(eq(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(eq(x, y) for x, y in zip(a, b))
    return a == b


# ============================================================================
# 子命令
# ============================================================================
def cmd_snapshot(_args):
    baseline = build_baseline()
    BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
    BASELINE_PATH.write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"✅ 基线已写入 {BASELINE_PATH}")
    print(f"   条目 {len(baseline['entries'])} 项 / 叶子参数 {baseline['leaf_param_count']} 个")
    for e in baseline["entries"]:
        if isinstance(e["value"], dict):
            print(f"     - {e['constant']} ({len(e['value'])} 键) → {e['config_path']}")
        else:
            print(f"     - {e['constant']} = {e['value']!r} → {e['config_path']}")
    return 0


def cmd_verify(_args):
    if not BASELINE_PATH.exists():
        print(f"❌ 基线不存在：{BASELINE_PATH}\n   先在迁移前执行 snapshot", file=sys.stderr)
        return 2

    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    cfg = load_config()
    diffs, checked = [], 0

    for e in baseline["entries"]:
        const, cfg_path = e["constant"], e["config_path"]
        expected = e["value"]

        try:
            actual = cfg_get(cfg, cfg_path)
        except KeyError as exc:
            diffs.append(f"[缺键] {const} → {cfg_path}: {exc}")
            continue

        if isinstance(expected, dict):
            for k, v in expected.items():
                actual_v = actual.get(k) if isinstance(actual, dict) else None
                if actual_v is None:
                    diffs.append(f"[缺键] {cfg_path}.{k}（基线={v!r}）")
                elif not eq(v, actual_v):
                    diffs.append(f"[值异] {cfg_path}.{k}: 基线={v!r} vs config={actual_v!r}")
                else:
                    checked += 1
            # 反向：config 多余键（除 num_boost_round 由 ROUND_CONSTS 单独管）
            if isinstance(actual, dict):
                extra = set(actual) - set(expected) - {"num_boost_round"}
                for k in sorted(extra):
                    diffs.append(
                        f"[多余] {cfg_path}.{k}={actual[k]!r}（基线无此键，"
                        f"可能是臆造参数——必须确认是否真被代码消费）"
                    )
        else:
            if not eq(expected, actual):
                diffs.append(f"[值异] {cfg_path}: 基线={expected!r} vs config={actual!r}")
            else:
                checked += 1

    # 硬编码残留检查
    residual = []
    for fname, patterns in RESIDUAL_PATTERNS.items():
        path = SCRIPTS_DIR / fname
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for pat in patterns:
            for m in re.finditer(pat, text, re.MULTILINE):
                residual.append(f"{fname}: {m.group(0).strip()}")

    print(f"\n=== 参数 diff（已核对 {checked} 个叶子参数）===")
    if diffs:
        for d in diffs:
            print(f"  ✗ {d}")
    else:
        print("  ✓ 零差异")

    print(f"\n=== 硬编码残留检查 ===")
    if residual:
        for r in residual:
            print(f"  ✗ 残留: {r}")
        print("    → config 已加但硬编码未删 = 双轨复发风险，必须删干净")
    else:
        print("  ✓ 源码中待迁常量已全部移除")

    if diffs or residual:
        print(f"\n❌ 未通过：{len(diffs)} 处值差异 / {len(residual)} 处残留", file=sys.stderr)
        return 1
    print("\n✅ 通过：零差异 + 零残留（迁移后重训 = 同规格模型）")
    return 0


def _fingerprint(params: dict, model_type: str) -> str:
    subset = {k: params.get(k) for k in IMMUTABLE_PARAM_KEYS[model_type] if k in params}
    payload = json.dumps(subset, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def cmd_fingerprint(args):
    """--source baseline|config 二选一；输出 XGB/LGB 规格指纹。"""
    if args.source == "baseline":
        if not BASELINE_PATH.exists():
            print(f"❌ 基线不存在：{BASELINE_PATH}", file=sys.stderr)
            return 2
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        by_const = {e["constant"]: e["value"] for e in baseline["entries"]}
        xgb = dict(by_const["XGB_OPTUNA_BEST"])
        xgb["num_boost_round"] = by_const["XGB_OPTUNA_NUM_ROUNDS"]
        lgb = dict(by_const["LGB_OPTUNA_BEST"])
        lgb["num_boost_round"] = by_const["LGB_OPTUNA_NUM_ROUNDS"]
    else:
        cfg = load_config()
        xgb = dict(cfg["model"]["xgboost"])
        lgb = dict(cfg["model"]["lightgbm"])

    fp_xgb, fp_lgb = _fingerprint(xgb, "xgboost"), _fingerprint(lgb, "lightgbm")
    print(f"source={args.source}")
    print(f"  xgboost   fingerprint = {fp_xgb}")
    print(f"  lightgbm  fingerprint = {fp_lgb}")
    print("\n登记本输出到 change_log；迁移后首训的指纹必须与迁移前完全一致。")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="C-186 参数统一迁移 · 零行为静态验证（冻结期不执行）"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("snapshot", help="迁移前：AST 提取硬编码 → 基线 JSON")
    sub.add_parser("verify", help="迁移后：基线 vs config 双向 diff + 残留检查")

    fp = sub.add_parser("fingerprint", help="输出模型规格指纹")
    fp.add_argument("--source", choices=["baseline", "config"], required=True)

    args = parser.parse_args()
    return {"snapshot": cmd_snapshot, "verify": cmd_verify,
            "fingerprint": cmd_fingerprint}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
