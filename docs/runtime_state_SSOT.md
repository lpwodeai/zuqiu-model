# Runtime State SSOT（单一事实源）

> 变更单：C-20261021-181
> 目的：根治误诊（C-180）。任何涉及系统状态的诊断 claim 必须先查此 SSOT。
> 证据来源标注：**A**=静态读代码/文档（只读现存）；**B**=执行 runtime 验证（需 shell/SQL）
> 更新纪律：每条 claim 必须标 `last_verified`，超过 30 天必须重验。
> 自动化核实：C-182 后新增 `scripts/ssot_verify.py`，22 条 claim 全量断言集。2026-10-21 17:35 首次跑：**22/22 PASS，0 FAIL**。

---

## §一 Stacking 融合链

| # | Claim | 验证值 | 证据 | last_verified |
|---|---|---|---|---|
| S-1 | Stacking meta-learner 资产状态 | `assets/stacking_meta_learner.json` **存在**（2325B，n_train=12620，2026-09 产物） | B (os.path.exists + JSON 解析) | 2026-10-21 |
| S-2 | 当前实际走哪档融合 | **L1 LR meta-learner**（`prediction_core.py L1489 meta_probs is not None → _apply_stacking_meta_learner`） | B (代码路径追踪) | 2026-10-21 |
| S-3 | L2 固定权重降级链是否触发 | **永不触发**（防御代码 L1027 `if not os.path.exists(path)` → 文件存在） | B (os.path.exists) | 2026-10-21 |
| S-4 | L2 固定权重值（万一触发时） | DC=0.30 / XGB=0.30 / LGB=0.25 / Elo=0.15 / Bayesian=0.20 | A (prediction_core.py L281-287) | 2026-10-21 |
| S-5 | XGB/LGB Platt 校准资产 | `assets/xgboost_calibration.json` ✅ (1728B) / `assets/lightgbm_calibration.json` ✅ (1723B) | B (os.path.exists) | 2026-10-21 |
| S-6 | Platt 校准当前是否生效 | **线上已生效**（`_load_platt_calibration()` 加载成功 → `WDLPredictor` 应用） | B (代码路径追踪) | 2026-10-21 |

---

## §二 λ 计算链

| # | Claim | 验证值 | 证据 | last_verified |
|---|---|---|---|---|
| L-1 | 生产 λ 计算入口 | `prediction_core.py CalcEngine` L418-424 | A | 2026-10-21 |
| L-2 | 生产 λ 总量基值 | **NEW_SEASON_FIRST_ROUND_AVG_GOALS = 3.6**（不是 t006 v5 硬编码的 2.6） | A (L325 硬编码) + B (grep 匹配) | 2026-10-21 |
| L-3 | 生产 λ 公式 | `lambda_home = 3.6 × hp` / `lambda_away = 3.6 × ap`，clamp [0.3, 3.5] | A (L420-424) | 2026-10-21 |
| L-4 | t006 v5 shadow λ 总量 | **2.6 硬编码**（t006 L255，仅 shadow 路径） | A | 2026-10-21 |
| L-5 | DB unified λ 落库活跃 | `model_predictions` table, `model_name='generate_unified_report_v2.0'`, prediction_type=Lambda_home/away, **active to 2026-10-18** | B (SQLite MIN/MAX timestamp) | 2026-10-21 |
| L-6 | DB v5 shadow λ 落库状态 | `model_name='t006_score_predictor_v5'`, **stopped 2026-10-06**（但 shadow 双算仍每场执行，写 result[_shadow_v5]） | B (SQLite MIN/MAX timestamp) | 2026-10-21 |

---

## §三 比分预测链 + IPF

| # | Claim | 验证值 | 证据 | last_verified |
|---|---|---|---|---|
| P-1 | 当前生产比分路径 | `prediction_core.ScorePredictor` (v4) → `unified_prediction_engine.generate()` | A (prediction_core L2211-2231) | 2026-10-21 |
| P-2 | 生产比分路径有没有 IPF | **没有**。IPF 只在 t006 v5 shadow 里（`unified_prediction_engine.py` 无 IPF 代码） | B (grep "ipf" 全仓) | 2026-10-21 |
| P-3 | v5 shadow IPF 状态 | **有 8 处 ipf_reweight 调用**（t006 L109/213/260/401/413/584） | A | 2026-10-21 |
| P-4 | v5 shadow 是否落库 | **不落库、不展示**。L2737: `if T006_SHADOW_V5 → predict_score_v5 → result[_shadow_v5]` | A | 2026-10-21 |
| P-5 | T006_SHADOW_V5 当前开关值 | **默认 True**（L134: `os.environ.get('TRAE_T006_SHADOW', '1') != '0'` → env 未设 = '1' ≠ '0' = True） | B (运行时 env + source grep) | 2026-10-21 |
| P-6 | USE_UNIFIED_ENGINE 当前值 | **True**（config.yaml L506: `unified_engine.enabled: true`） | A (config.yaml) + B (运行时 _unified_engine_enabled()) | 2026-10-21 |
| P-7 | 生产比分 ρ 值 | **T006_RHO = -0.30**（prediction_core L2230 CalcEngine.poisson_score_predict 用 T006_RHO），或 unified_engine `rho_default: -0.30`（config.yaml L509） | A (L2230 + config.yaml) | 2026-10-21 |
| P-8 | v5 shadow ρ 值 | **-0.15**（t006 v5 LEAGUE_RHO fallback，仅 shadow 路径） | A | 2026-10-21 |

---

## §四 Dixon-Coles ρ 三链分裂（已验证问题）

| # | Claim | 验证值 | 证据 | last_verified |
|---|---|---|---|---|
| R-1 | C1 WDL 子模型 ρ 策略 | `LEAGUE_RHO.get(league, -0.10)` —— 键匹配用全名（"英超"） | A (prediction_core L1275) | 2026-10-21 |
| R-2 | C2 t006 v5 shadow ρ 策略 | `LEAGUE_RHO.get(league[:2], -0.15)` —— 键匹配用 `[:2]` 截取（"英超"→"英"） | A (t006 L132 + L201) | 2026-10-21 |
| R-3 | C3 unified_engine ρ 策略 | strong_handicap → -0.10，否则 -0.30（config.yaml L509） | A (prediction_core L364 + config.yaml) | 2026-10-21 |
| R-4 | 同一比赛三链是否落不同 ρ | **可能**（如 C2 用 "英" 命中 → fallback -0.15，C1 命中 "英超" → -0.08） | A (对比 R-1/R-2 键匹配) | 2026-10-21 |
| R-5 | 统一 ρ 修复状态 | **C-175 已登记为前置任务**，未实施 | A (bisect 文档 §一) | 2026-10-21 |

---

## 四关卡验证协议（C-180）

任何新 claim 写入 docs 前，必须过：

| 关卡 | 操作 | 防什么 |
|---|---|---|
| ① 资产存在性 | `os.path.exists()` 对 claim 依赖的 JSON/pkl | Guard as Trigger（防御代码≠触发） |
| ② DB 状态 | `SELECT COUNT, MIN/MAX(timestamp)` 对落库声明 | Stale Snapshot（docs 过期） |
| ③ 服务路径追踪 | 追调用链到 prediction_core 生产入口 | Shadow as Production |
| ④ Shadow/生产标签 | 所有 docs "生产" 声明必须标注 | Multi-path Confusion |

---

## 关联

- C-180（误诊根因模式 + 四点验证协议建立）
- C-181（本 SSOT + CONVERSATION_WORKFLOW_GUIDE L80 修正）
- C-161（λ 可靠性曲线，依赖 L-2 生产 λ 值）
- C-175（ρ 统一，依赖 R-1~R-4 三链分裂事实）
- 所有涉及 "v5" "IPF" "λ" "Stacking 降级" 的未来分析
