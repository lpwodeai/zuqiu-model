# 参数统一迁移 Config 方案（设计稿 · C-185 关联）

> **状态**：设计稿（冻结期允许，C-175 统一 ρ 口径先例）
> **执行排期**：窗口 C 准备批（冻结解除后）
> **关联**：C-20261022-185（硬编码全盘审计 + 今日零行为三件）、C-20261022-184（特征选择审计）、C-175（ρ 统一口径先例）
> **核心原则**：迁移后重训 = 同规格模型（零行为迁移）；日志口径与训练消费结构上不可能再分叉
> **数值来源**：全部 26+ 参数从 `scripts/train_models.py` / `prediction_core.py` / `attribution_engine.py` 顶层常量**程序化提取**（AST 解析，零人工转录误差）

---

## 一、范围清单（逐参数枚举，休眠脚本排除待 §15.5 ⑳ 决策）

### ① 训练链硬编码 → 迁 config

| 来源文件 | 常量名 | 当前值（源码精确提取） | 目标 config 键 |
|---|---|---|---|
| train_models.py | `DRAW_CALIBRATOR_FACTOR` | `0.885` | `training.draw_calibrator_factor` |
| train_models.py | `USE_FOCAL_LOSS` | `False`（隐式，设计稿保持该值） | `training.focal.enabled` |
| train_models.py | `FOCAL_GAMMA` | `2.0` | `training.focal.gamma` |
| train_models.py | `FOCAL_ALPHA` | `[1.0, 1.4, 1.0]` | `training.focal.alpha` |
| train_models.py L1286-1291 | `LAMBDA_LR` / `LAMBDA_MAX_DEPTH` / `LAMBDA_NUM_LEAVES` / `LAMBDA_NUM_BOOST_ROUND` / `LAMBDA_ES_ROUNDS` / `LAMBDA_MIN_GOALS_EPS` | `0.05 / 3 / 31 / 200 / 20 / 1e-6`（源码实测） | `training.lambda_head.*` |
| train_models.py | `USE_OPTUNA_BEST_PARAMS` | `True` | **删掉此开关**（迁移后统一走 config，不需要开关） |
| train_models.py | `XGB_OPTUNA_BEST` (15 参) | 见附录 A（AST 精确提取） | `model.xgboost.*`（覆盖 config.yaml 现有漂移值） |
| train_models.py | `XGB_OPTUNA_NUM_ROUNDS` | `130` | `model.xgboost.num_boost_round` |
| train_models.py | `LGB_OPTUNA_BEST` (17 参) | 见附录 A（AST 精确提取） | `model.lightgbm.*`（覆盖 config.yaml 现有漂移值） |
| train_models.py | `LGB_OPTUNA_NUM_ROUNDS` | `80` | `model.lightgbm.num_boost_round` |

### ② Serving 链硬编码 → 迁 config（**不留 fallback，直接删硬编码**）

| 来源文件 | 常量名 | 当前值（源码精确提取） | 目标 config 键 |
|---|---|---|---|
| prediction_core.py | `WDL_TEMPERATURE` | `0.8` | `serving.wdl_temperature` |
| prediction_core.py | `LEAGUE_RHO` | `{"英超": -0.08, "西甲": -0.12, "意甲": -0.15, "德甲": -0.05, "法甲": -0.1}` | `serving.league_rho` |
| prediction_core.py | `STACKING_WEIGHTS` | `{"dixonColes": 0.3, "xgboost": 0.3, "lightgbm": 0.25, "elo": 0.15, "bayesian": 0.2}` | `serving.stacking_weights`（**注意键名是源码 camelCase，不是设计稿臆测的缩写**） |
| prediction_core.py | `NEW_SEASON_FIRST_ROUND_AVG_GOALS` | `3.6` | `serving.new_season_first_round_avg_goals` |

### ③ 评估链硬编码 → 迁 config（attribution_engine.py L57-66，实测 10 个全为模块级顶层常量）

| 来源文件:行 | 常量名 | 当前值（源码实测） | 目标 config 键 |
|---|---|---|---|
| attribution_engine.py:57 | `MISSING_FEATURE_THRESHOLD` | `0.20` | `attribution.thresholds.missing_feature` |
| attribution_engine.py:58 | `ODDS_DRIFT_THRESHOLD` | `0.05` | `attribution.thresholds.odds_drift` |
| attribution_engine.py:59 | `LINEUP_DIFF_THRESHOLD` | `3` | `attribution.thresholds.lineup_diff` |
| attribution_engine.py:60 | `XG_HIGH_LOW_GOALS` | `1` | `attribution.thresholds.xg_high_low_goals` |
| attribution_engine.py:61 | `XG_HIGH_THRESHOLD` | `1.5` | `attribution.thresholds.xg_high_threshold` |
| attribution_engine.py:62 | `XG_LOW_GOALS` | `2` | `attribution.thresholds.xg_low_goals` |
| attribution_engine.py:63 | `XG_LOW_THRESHOLD` | `0.5` | `attribution.thresholds.xg_low_threshold` |
| attribution_engine.py:64 | `DISTANCE_GAP_KM` | `3.0` | `attribution.thresholds.distance_gap_km` |
| attribution_engine.py:65 | `LEAGUE_HIT_RATE_THRESHOLD` | `0.50` | `attribution.thresholds.league_hit_rate` |
| attribution_engine.py:66 | `CALIB_GAP_THRESHOLD` | `0.15` | `attribution.thresholds.calib_gap` |

> **订正记录**：首版设计稿称"10 个维度阈值中多数非顶层常量""`SUSPICIOUS_MOVEMENT_THRESHOLD` / `VOLATILITY_Z_SCORE` / `LAMBDA_XG_GAP_THRESHOLD` / `POST_MATCH_DELTA_THRESHOLD` / `ROBUSTNESS_MIN_SAMPLES` / `SHARP_ODDS_CHANGE_THRESHOLD` / `CONSENSUS_DEVIATION_THRESHOLD` / `FEATURE_IMPORTANCE_SPIKE_THRESHOLD` 未提取"——**全部为臆造常量名，源码中不存在**。实测 L57-66 完整 10 个为上表，无遗漏、无非顶层。

### 显式排除清单（不迁 config，逐条登记理由）

审计在 `prediction_core.py` / `attribution_engine.py` 中还发现若干模块级常量，**本批不迁**，理由如下（防"迁移不彻底被误认为遗漏"）：

| 常量 | 位置 | 排除理由 |
|---|---|---|
| `T006_POISSON_WEIGHT` / `T006_MC_WEIGHT` / `T006_SCORE_ODDS_ALPHA` / `T006_MC_SIMULATIONS` / `T006_*` 等 | prediction_core.py T-006 区 | 属 Score 通道（T-006）自身标定，与 WDL serving 参数不同层；且 `t006_score_predictor_v5.py` 是否已有同源配置**未审计**，贸然迁移可能造出"新的双轨"。挂下一批，前置动作 = 先做 T006 双轨审计 |
| `BASE_WEIGHTS` | attribution_engine.py:69 | 归因维度权重 dict，语义是算法配置非阈值；与 thresholds 不同类，单独批次处理 |
| `PROJECT_DIR` / `ODDS_DB` / `FALLBACK_LOG` | 路径常量 | 非可调参数 |
| `BUCKETS` / `BUCKET_LABELS` / `BUCKET_MAP` | 枚举/映射 | 非可调参数 |
| `CAVEAT_ATTRIBUTION` / `SCHEMA_VERSION` / `PLATT_LIVE_DATE` / `DRIFT_INDICATIVE_*` | 字符串/日期/标签 | 非可调参数 |
| `SCORE_MODEL_CANDIDATES` / `HC_MODEL_CANDIDATES` | 模型候选元组 | 属模型选择元数据，随"模型代际登记"治理，不走参数配置 |
| `feature_selection_d011.py` `corr_threshold=0.9` / `d017_feature_selection.py` 精简阈值 | 休眠脚本 | 等 §15.5 ⑳ fail-fast / 退役决策后处置；若保留再迁、若退役直接删 |

---

## 二、Config 结构（逐字对齐源码硬编码值）

> 所有数值由 `_verify_design.py` AST + 正则程序化提取，零人工转录误差。
> `_verify_design.py` 可独立重跑，与迁移后断言脚本 `migration_param_check.py` 共用同一 expected 值集。

```yaml
model:
  # C-20261022-185 迁移后：以下两段 = 2026-08-21 Optuna 30 trials 生产值（canonical）
  # 变更需 change_log 登记
  xgboost:
    objective: multi:softprob
    num_class: 3
    eval_metric: mlogloss
    max_depth: 4                    # XGB_OPTUNA_BEST（源码精确值）
    learning_rate: 0.07
    subsample: 0.785
    colsample_bytree: 0.827
    gamma: 5.0
    min_child_weight: 13
    max_delta_step: 0
    reg_alpha: 0.1
    reg_lambda: 8.0
    scale_pos_weight: 2.108
    num_boost_round: 130            # XGB_OPTUNA_NUM_ROUNDS（源码精确值，不是 config 旧值 6620）
    seed: 42
    nthread: -1
  lightgbm:
    objective: multiclass
    num_class: 3
    metric: multi_logloss
    max_depth: 4                    # LGB_OPTUNA_BEST（源码精确值）
    learning_rate: 0.12
    num_leaves: 128
    subsample: 0.68
    colsample_bytree: 0.54
    reg_alpha: 3.353
    reg_lambda: 13.904
    min_child_weight: 8
    min_data_in_leaf: 60
    feature_fraction: 0.566
    bagging_fraction: 0.783
    bagging_freq: 5
    num_boost_round: 80             # LGB_OPTUNA_NUM_ROUNDS（源码精确值，不是 config 旧值 1648）
    seed: 42
    verbose: 0

training:
  draw_calibrator_factor: 0.885   # C-185 迁自 train_models.py
  focal:
    enabled: False                 # C-185 迁自 USE_FOCAL_LOSS
    gamma: 2.0
    alpha: [1.0, 1.4, 1.0]
  lambda_head:
    learning_rate: 0.05            # C-185 迁自 LAMBDA_LR（train_models.py:1286）
    max_depth: 3                   # LAMBDA_MAX_DEPTH:1287
    num_leaves: 31                 # LAMBDA_NUM_LEAVES:1288
    num_boost_round: 200           # LAMBDA_NUM_BOOST_ROUND:1289
    early_stopping_rounds: 20      # LAMBDA_ES_ROUNDS:1290
    min_goals_eps: 1.0e-6          # LAMBDA_MIN_GOALS_EPS:1291

serving:
  wdl_temperature: 0.8             # C-185 迁自 prediction_core.py WDL_TEMPERATURE
  league_rho:                      # C-185 迁自 LEAGUE_RHO（源码精确值，键名原样保留）
    英超: -0.08
    西甲: -0.12
    意甲: -0.15
    德甲: -0.05
    法甲: -0.1
  stacking_weights:                # C-185 迁自 STACKING_WEIGHTS（源码精确键名！）
    dixonColes: 0.3
    xgboost: 0.3
    lightgbm: 0.25
    elo: 0.15
    bayesian: 0.2
  new_season_first_round_avg_goals: 3.6

attribution:
  thresholds:                      # C-185 迁自 attribution_engine.py:57-66 全部 10 个顶层常量
    missing_feature: 0.20          # MISSING_FEATURE_THRESHOLD:57
    odds_drift: 0.05               # ODDS_DRIFT_THRESHOLD:58
    lineup_diff: 3                 # LINEUP_DIFF_THRESHOLD:59
    xg_high_low_goals: 1           # XG_HIGH_LOW_GOALS:60
    xg_high_threshold: 1.5         # XG_HIGH_THRESHOLD:61
    xg_low_goals: 2                # XG_LOW_GOALS:62
    xg_low_threshold: 0.5          # XG_LOW_THRESHOLD:63
    distance_gap_km: 3.0           # DISTANCE_GAP_KM:64
    league_hit_rate: 0.50          # LEAGUE_HIT_RATE_THRESHOLD:65
    calib_gap: 0.15                # CALIB_GAP_THRESHOLD:66
```

---

## 三、读取机制（统一解析路径 · 堵结构性病复发）

### 核心机制：训练消费与日志打印**共用同一解析函数**

```python
# 迁移后：_resolve_model_params 只从 config.yaml 读（删硬编码分支 + 删 USE_OPTUNA_BEST_PARAMS 开关）
def _resolve_model_params(model_type):
    cfg = load_config()
    params = dict(cfg['model'][model_type])
    rounds = params.pop('num_boost_round')
    return params, rounds, 'config.yaml'

# 调用点：train_xgboost 内部 & logger.log_model_training 都调它
# → 结构上不可能再分叉
```

### prediction_core serving 侧

```python
# 迁移后：启动时一次性读 config，全量加载；config 缺失 → ConfigurationError
# 硬编码常量（WDL_TEMPERATURE / LEAGUE_RHO / STACKING_WEIGHTS 等）删干净，不留 fallback
def _load_serving_params():
    cfg = load_config()
    return cfg['serving']  # 整个 serving 段，零 fallback
```

### attribution_engine 评估侧

```python
# 迁移后：模块加载时一次性读 config
_THRESHOLDS = load_config()['attribution']['thresholds']
# 删 L57-66 顶层常量（如有）
```

---

## 四、零行为保证（参数级相等断言）

独立脚本 `scripts/migration_param_check.py`（迁移前跑一次、迁移后跑一次、两次 diff = 零差异）。**expected 值从 `_verify_design.py` AST 提取结果直接继承**，手工改动即 assert 失败。

核心断言（节选）：

```python
def check_zero_diff():
    cfg = load_config()
    src = extract_all_hardcoded_values()  # 从源码 AST 提取

    # XGB 参数级 diff
    for key in ['max_depth', 'learning_rate', 'subsample', 'colsample_bytree',
                'gamma', 'min_child_weight', 'reg_alpha', 'reg_lambda']:
        assert cfg['model']['xgboost'][key] == src['XGB_OPTUNA_BEST'][key]
    assert cfg['model']['xgboost']['num_boost_round'] == src['XGB_OPTUNA_NUM_ROUNDS']

    # LGB 参数级 diff
    for key in ['max_depth', 'learning_rate', 'num_leaves', 'subsample',
                'colsample_bytree', 'reg_alpha', 'reg_lambda', 'min_data_in_leaf']:
        assert cfg['model']['lightgbm'][key] == src['LGB_OPTUNA_BEST'][key]
    assert cfg['model']['lightgbm']['num_boost_round'] == src['LGB_OPTUNA_NUM_ROUNDS']

    # Serving
    assert cfg['serving']['wdl_temperature'] == src['WDL_TEMPERATURE']
    assert cfg['serving']['league_rho'] == src['LEAGUE_RHO']
    assert cfg['serving']['stacking_weights'] == src['STACKING_WEIGHTS']

    print("✅ 全部零差异")
```

---

## 五、验证协议三件套（**执行脚本已就绪**，冻结期不运行）

> 两个脚本已落盘并通过 py_compile，窗口 C 到点直接执行，无需现场编写：
> - `scripts/migration_param_check.py` —— 静态层（① + ③）
> - `scripts/migration_serving_replay.py` —— 动态层（②）

### ① 参数 diff 零差异（静态）
```bash
python scripts/migration_param_check.py snapshot     # 迁移前：AST 提取硬编码 → 基线 JSON（冻结证据）
python scripts/migration_param_check.py verify       # 迁移后：基线 vs config 双向 diff + 残留检查
```

- **数值不手抄**：基线由脚本内 AST 运行时提取，杜绝本项目已发生两轮的手抄转录错误（首版设计稿 11 处、二版 λ 头 3 处）。
- **双向 diff**：既查"基线有 config 无"，也查"config 有基线无"——单向 diff 会让臆造参数静默通过。
- **残留检查**：迁移后源码中若仍能命中常量定义正则 → FAIL，堵"config 加了、硬编码没删"的双轨复发。
- **基线文件**：`docs/migration_baseline_params.json`（须在迁移**前**生成，属迁移前置条件）。

### ② Serving 重放（动态）
```bash
python scripts/migration_serving_replay.py dump      # 迁移前：固化 fixture + 概率基线
python scripts/migration_serving_replay.py verify    # 迁移后：逐位比对
```

- **fixture 固化**：dump 把 3 场的 match + odds 完整写入 `docs/migration_replay_fixture.json`，
  verify **只读 fixture 不碰 DB**——否则窗口 C 时数据库已变化，输入不同会让验证假红。
- **资产签名锁**：dump 记录 assets/ 最新 pkl 的（名/大小/mtime），verify 时不一致 → abort
  （证明"迁移是唯一变量"）。
  ⚠️ **硬约束**：dump 与 verify 必须落在**同一资产批次内**。每周一自动重训会换掉四件套，
  跨周执行必然签名不符而 abort——此时正确动作是**重新 dump**（而非放宽签名检查）。
- **dump 实测（2026-10-22 冻结期）**：3 场 WDL 全部走 `LR meta-learner (5/5)`（真实模型路径，
  无 fallback/模板降级），866 个叶子参数；资产批次 `20261020_023442`。
- **全叶子比对**：递归扁平化预测结果，覆盖 wdl/hcp/score/tg 全部数值与标签叶子，
  `atol=1e-10`，不依赖具体字段名（防"只比主胜概率、漏了比分网格"）。
- 样本覆盖：英超 ρ=-0.08 / 西甲 ρ=-0.12 / 意甲 ρ=-0.15（ρ 三个不同取值，任一处错值必显形）。
- **不写生产输出**：全程内存计算，不落 model_predictions，不碰 fresh 池。

### ③ 迁移后第一次自然重训（规格指纹）
```bash
python scripts/migration_param_check.py fingerprint --source baseline   # 迁移前
python scripts/migration_param_check.py fingerprint --source config     # 迁移后，必须一致
```

**迁移前指纹（2026-10-22 冻结期生成，登记为准）**：

| 模型 | fingerprint | 来源 |
|---|---|---|
| xgboost | `4c45a4aa2ad8ba95` | 基线 JSON（AST 提取 XGB_OPTUNA_BEST + NUM_ROUNDS） |
| lightgbm | `ebdb6bd8add3da41` | 基线 JSON（AST 提取 LGB_OPTUNA_BEST + NUM_ROUNDS） |

迁移后 `--source config` 的输出必须与上表**逐字符相等**，否则 = 规格漂移，迁移中止。

```python
# 规格指纹 = 超参子集的稳定 hash（排除随机 seed / scale_pos_weight / verbose）
IMMUTABLE_PARAM_KEYS = {
    'xgboost': ['max_depth', 'learning_rate', 'subsample', 'colsample_bytree',
                'gamma', 'min_child_weight', 'reg_alpha', 'reg_lambda'],
    'lightgbm': ['max_depth', 'learning_rate', 'num_leaves', 'subsample',
                 'colsample_bytree', 'reg_alpha', 'reg_lambda',
                 'min_data_in_leaf', 'num_boost_round'],
}

def compute_spec_fingerprint(params, model_type):
    subset = {k: params[k] for k in IMMUTABLE_PARAM_KEYS[model_type] if k in params}
    return hashlib.sha256(json.dumps(subset, sort_keys=True).encode()).hexdigest()[:16]
```

- 迁移前：用 122315 资产的模型超参 → 计算 `fingerprint_before` → 登记到 change_log
- 迁移后第一次自然重训：`fingerprint_after` 必须与 `fingerprint_before` **完全相等**
- 指标比对：brier/acc 与迁移前同规格、同量级（TimeSeriesSplit 确定性 + 同 seed → 指标可比对）

---

## 六、回滚（零成本）

```bash
git revert <commit_hash>
git checkout HEAD~1 config.yaml
# serving 链立即恢复（硬编码常量在 import 时加载）
```

**为什么零成本**：迁移是"硬编码值 → config.yaml 值"的物理移动，值一字不动。回滚 = 恢复硬编码常量 + config 还原，无中间状态清理。

---

## 七、执行排期

| 阶段 | 内容 | 窗口 | 状态 |
|---|---|---|---|
| **设计稿**（本文件） | 六要素 + 结构机制 + 程序化校验 | 现在（冻结期允许） | ✅ 已落盘 |
| **验证脚本** | `migration_param_check.py` + `migration_serving_replay.py` | 现在（只写不执行迁移） | ✅ 已落盘 + 自测通过（含正向/负向） |
| **迁移前基线** | `snapshot` 产 `docs/migration_baseline_params.json`（28 条目 / 66 叶子参数）+ `fingerprint` 指纹 | 现在（迁移前置条件） | ✅ 已生成 |
| **重放基线** | `migration_serving_replay.py dump` → fixture 10KB + 概率基线 866 叶子（3 场，`LR meta-learner (5/5)`） | 现在（迁移前置条件） | ✅ 已生成（批次 `20261020_023442`） |
| **执行** | config.yaml 写入 + 硬编码删除 + `_resolve_model_params` 升级 + 跑 `verify` + 跑 replay `dump`/`verify` | **窗口 C 准备批**（冻结解除后） | ⏳ 待窗口 |
| **同批伙伴** | C-156 阶段3（meta 接线）、Elo 时间线 | 窗口 C | ⏳ |
| **休眠脚本处置** | §15.5 ⑳ fail-fast vs 退役 | 窗口 C/D（解耦） | ⏳ |

> **窗口 C 执行顺序（照此顺序，不可乱）**：
> 1. `migration_serving_replay.py dump`（迁移**前**跑，固化输入 + 概率基线）
>    ⚠️ 与前一步必须同资产批次；若距上次 dump 已隔一次周一重训，**先重跑 dump 再往下**
> 2. `migration_param_check.py verify` 预期 FAIL（此刻硬编码还在，作为对照确认脚本有效）
> 3. 改 config.yaml + 删硬编码 + `_resolve_model_params` 升级
> 4. `migration_param_check.py verify` 必须 PASS（零差异 + 零残留）
> 5. `migration_serving_replay.py verify` 必须 PASS（逐位一致）
> 6. `fingerprint --source config` 必须等于迁移前指纹
> 7. 首次自然重训后比对 brier/acc + 登记代际边界

---

## 附录 A：XGB/LGB Optuna 参数全量（源码精确值）

```python
# ============= 源码精确提取（train_models.py 顶层常量）=============
# XGB_OPTUNA_BEST (15 参)
{
    'objective': 'multi:softprob',
    'num_class': 3,
    'eval_metric': 'mlogloss',
    'max_depth': 4,
    'learning_rate': 0.07,
    'subsample': 0.785,
    'colsample_bytree': 0.827,
    'gamma': 5.0,
    'min_child_weight': 13,
    'max_delta_step': 0,
    'reg_alpha': 0.1,
    'reg_lambda': 8.0,
    'scale_pos_weight': 2.108,
    'seed': 42,
    'nthread': -1,
}
XGB_OPTUNA_NUM_ROUNDS = 130

# LGB_OPTUNA_BEST (17 参)
{
    'objective': 'multiclass',
    'num_class': 3,
    'metric': 'multi_logloss',
    'max_depth': 4,
    'learning_rate': 0.12,
    'num_leaves': 128,
    'subsample': 0.68,
    'colsample_bytree': 0.54,
    'reg_alpha': 3.353,
    'reg_lambda': 13.904,
    'min_child_weight': 8,
    'min_data_in_leaf': 60,
    'feature_fraction': 0.566,
    'bagging_fraction': 0.783,
    'bagging_freq': 5,
    'seed': 42,
    'verbose': 0,
}
LGB_OPTUNA_NUM_ROUNDS = 80

# ============= serving 链精确值（prediction_core.py）=============
WDL_TEMPERATURE = 0.8
LEAGUE_RHO = {'英超': -0.08, '西甲': -0.12, '意甲': -0.15, '德甲': -0.05, '法甲': -0.1}
STACKING_WEIGHTS = {'dixonColes': 0.3, 'xgboost': 0.3, 'lightgbm': 0.25, 'elo': 0.15, 'bayesian': 0.2}
NEW_SEASON_FIRST_ROUND_AVG_GOALS = 3.6
```

> 以上数值 = `_verify_design.py` AST 提取结果，可程序化复现，零人工转录。
