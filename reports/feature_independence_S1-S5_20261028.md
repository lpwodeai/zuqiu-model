# C-146 首轮特征独立性诊断报告（S1~S5，全只读）

> 登记：C-20261028-238（执行记录）| 排期依据：C-20261028-237（用户 2026-10-28 裁决，S1~S5 只读诊断提前执行）
> 标准：《模型独立性与冗余特征评判标准 v1.0》（C-20261019-146）| 性质：只读诊断，**无任何处理动作**（处理决策树留待重训窗口）
> 执行日期：2026-10-28 | 矩阵重建：`load_match_data_odds(dedup=True)`（18,336 场，5 联赛）× `build_all_features(include_odds=True, ts_odds=True, consensus_odds=True)`

---

## 〇、执行口径与首要发现

**A 面（特征矩阵面）**：serving 冻结清单 = `assets/selected_features_20261020_023442.pkl`（`prediction_core.find_latest` 按 ctime 取最新，与 `scaler_20261020_023442.pkl` 配对，n_features_in_=162 一致）。

> ⚠️ **口径订正**：标准 v1.0 写「A 面 ~77 维」，实际 serving 清单为 **162 维**。10-19（标准登记日）至 10-20 间特征清单发生版本更替（20261019_122315 → 20261020_023442）。本报告按实际 serving 清单执行；标准文档口径由本条目订正。

**B 面（融合输入面）**：`stacking_meta_learner.json` 确认 16 维 = 5 子模型（dixonColes/elo/xgboost/lightgbm/bayesian）×3 概率 + dc_odds_fallback，n_train=12,620。旁证：coef 中 xgboost__win 系数 +1.4876，与 C-145 勒芒场记载的 +1.488 吻合。B 面按标准 2.2/2.3 条款不做特征剔除，本轮仅确认结构（XGB/LGB 同族双引擎定位已在案）。

**矩阵实况**：162/162 列全部构建成功，0 缺失列，18,336×162 矩阵 NaN 单元格 = 0。

---

## 一、S1 特征清单冻结与族标注

产出：[feature_family_map.csv](../reports/feature_family_map.csv)（162 行，后续只增量维护）

| 族 | 维度 | 构建开关 | 说明 |
|----|-----:|----------|------|
| match_stats（赛果统计） | 63 | base | home_base 19 / away_base 19 / h2h 11 / diff_derived 12 / opponent_strength 2 |
| odds_ts（时序赔率） | 28 | ts_odds / include_temporal | D-013 变动速率 6 + 波动/趋势/跳变 10 + odds_ts_* 12 |
| odds_snapshot（赔率快照） | 24 | include_odds | implied 8 + kelly 6 + meta 3 + coverage 4 + derived 3 |
| calendar_structure（日历结构） | 11 | base | 联赛哑变量 5 + 日历/赛季阶段 6 |
| elo | 10 | include_elo | D-012，时序累积族（S5-a 重点） |
| odds_consensus（共识赔率） | 10 | consensus_odds | P1-11，构建于 odds_consensus_features.py（非 feature_utils 内联） |
| score_odds（比分赔率） | 8 | include_score | T-003.1 比分网格派生 |
| draw_enhanced（平局增强） | 6 | include_nonlinear | D-010 衍生（strength_* 源于 elo_diff、draw_* 源于时序波动——跨族血缘已在 map 注明） |
| mixed_cross（跨族合成） | 2 | include_odds | D-010 value_bet = wdl_implied − win_rate（赔率×赛果） |
| **合计** | **162** | | |

---

## 二、S2 退化与缺失检查

**旗标 = 0**。162 列无一命中：方差 < 1e-8、缺失率 > 30%、单一取值占比 > 99%。无垃圾列，S3/S4 按全量 162 列执行。

---

## 三、S3 两两相关矩阵（全量，Pearson + Spearman 双矩阵）

产出：[feature_corr_pearson.csv](../reports/feature_corr_pearson.csv)、[feature_corr_spearman.csv](../reports/feature_corr_spearman.csv)

| 判定带 | 对数 | 其中跨族 |
|--------|-----:|--------:|
| \|r\| ≥ 0.7（高相关组） | **244** | **57** |
| 0.4 ~ 0.7（观察带） | 1,026 | — |

244 个高相关对按连通分量聚合为 **22 个高相关组**，覆盖 130 个特征。重点组：

| 组 | n | 族构成 | max\|r\| | 性质 |
|----|---:|--------|-------:|------|
| G1 | 29 | match_stats 14 + elo 7 + odds_consensus 8 | 1.000 | **跨族**：胜率/进球/Elo/市场共识沿「战力主轴」整体缠绕 |
| G2 | 20 | score_odds 8 + odds_ts 6 + odds_snapshot 5 + draw_enhanced 1 | 0.999 | **跨族**：总进球轴（比分网格↔TG 隐含↔时序） |
| G3 | 11 | match_stats（home_home_*/venue_diff） | 0.995 | 同族：场地子表现派生 |
| G4 | 8 | odds_ts | 0.925 | 同族：变动速率/漂移同源 |
| G5 | 7 | match_stats 6 + elo 1 | 0.815 | **跨族**：recent_form/weighted_* 与 elo_momentum 交缠 |
| G7 | 5 | odds_snapshot（has_*/coverage/entropy） | 1.000 | 同族：覆盖度指示组 |
| G10 | 4 | draw_enhanced 3 + elo 1 | 1.000 | **跨族**：strength_closeness ↔ elo_draw_prob **r=1.000**（D-010 直接由 elo_draw_prob 变换而来——同源冗余实锤） |
| G11 | 4 | odds_snapshot | 1.000 | 同族：wdl_implied_draw ↔ wdl_favorite_prob ↔ odds_confidence 等 |

其余为 2~6 维同族小分量（h2h、连胜、games_played、day_of_week↔is_weekend 等）。完整组清单与成员见诊断过程数据（组号/成员/族/|r| 已结构化留存）。

> 判读：57 个跨族高相关对中，G1/G2 是两个「结构主轴」（战力轴 + 总进球轴），本质是**同一市场/赛果信息的多种投影**，属同源冗余而非伪独立泄漏（S5 三测支持此判读）。G10 为最典型的数学冗余（r=1.000）。

---

## 四、S4 共线性结构诊断（VIF）

| 判定 | 数量 |
|------|-----:|
| VIF > 10（处理对象门槛） | **123** |
| 其中 VIF = inf（完全共线） | 25 |
| VIF 5~10（观察） | 18 |
| 条件数 cond(Z) | **4.18×10¹⁶**（≫30，全局共线性极显著，达 float64 精度上限） |

inf 组的结构性成因（全部为「和为 1」约束组或线性派生组）：
- **联赛哑变量 5 个**（league_* 全品类，和为 1）；
- **win/draw/loss 三元组**：home_win_rate 三率组、wdl_implied_*、hcp_implied_*、wdl_kelly_*、hcp_kelly_*、mkt_imp_*、mkt_dev_*（各自和为 1 或和为 0）；
- **互补对**：tg_over_25_prob ↔ tg_under_25_prob、has_* 与 odds_coverage、elo_diff ↔ elo_home_expected（线性派生）、value_bet_home ↔ value_bet_away。

> **判读（重要，防误读）**：VIF>10 命中 123/162（76%）是**树模型导向清单**的预期形态，不构成「清单质量差」的结论——GBDT 对共线不敏感（分裂竞争只影响归因可读性），LR meta 侧的共线性由 C=1.0 正则吸收（标准 2.3 条款）。本节数据的正确用途：(a) 重训窗口决策树的处理对象清单；(b) SHAP 因子组聚合的口径输入（同 inf 组特征 SHAP 值不可单独解读，须按组聚合）；(c) V2 鲁棒性测试（±5% 扰动 |Δp|）的敏感区标注。

---

## 五、S5 伪独立三测

### S5-a 时点审计（Elo 族 k* 泄漏指纹）——**通过**

对拍口径说明（诚实记录）：首轮采用 `analyze_elo_leak_audit.py` 的 matches 全表重放做基准，argmin 指纹全部落在搜索边界（k*=-3，|Δd| 中位 106 分）——原因是 audit 重放（matches 表全量、独立排序）与生产重放（df 18,336 场）**序列不同构**，该口径下指纹不可判读，**不据此下任何结论**。改用生产同构对拍：`precompute_elo_ratings(df)` 重建 lookup + `searchsorted` 独立重算，双口径对拍：

| 对拍口径 | \|Δ\| mean | \|Δ\| median | \|Δ\| max | 判定 |
|----------|-------:|--------:|------:|------|
| k=0：严格 date < 比赛日 | 0.0033 分 | 0.0029 | **0.0099** | **完全一致**（float64 求和顺序舍入级） |
| k=+1：含当日赛后更新 | 14.62 分 | 12.78 | 56.17 | **显著偏离**（非零实锤） |

**结论**：serving 特征矩阵的 home_elo/away_elo/elo_momentum 严格等于 as-of(date<比赛日) 重算值、且显著不含当日信息 → **k*≥+1 占比 = 0（有效判定）**，C-144 修复后基线守住，V4 复验通过。

### S5-b 同族伪装独立检查——**1 族触发**

| 族 | n | 族内对 | \|r\|≥0.7 占比 | 连通分量（有效维度下界） |
|----|--:|-----:|--------:|--------:|
| **score_odds** | 8 | 28 | **0.679 > 50%** | **1**（8 维 → 有效 ~1 维）**[伪装独立触发]** |
| odds_consensus | 10 | 45 | 0.467 | 3（10 → ~3） |
| elo | 10 | 45 | 0.289 | 4（10 → ~4，与标准预期「10→~3」吻合） |
| draw_enhanced | 6 | 15 | 0.133 | 4（6 → ~4） |
| odds_snapshot | 24 | 276 | 0.130 | 7（24 → ~7） |
| odds_ts | 28 | 378 | 0.082 | 15（28 → ~15） |
| match_stats | 63 | 1,953 | 0.033 | 18（63 → ~18） |
| calendar_structure | 11 | 55 | 0.018 | 10（11 → ~10） |
| mixed_cross | 2 | 1 | 0.000 | 2 |

**A 面有效维度数（族连通分量口径）：162 → ~64**。对外宣称维度时须用此口径，禁止再用原始 162 维。score_odds 族（T-003.1 比分网格）8 个派生量共享同一网格分布，实质 1 个信息源——重训窗口首选处理对象（同族保代表）。

### S5-c 时间反转测试——**通过**

同特征集（162 维）、同一验证窗（2024-07 ~ 2025-06，1,752 场），LGBMClassifier(300 树, lr=0.05)：

| 方向 | 训练窗 | RPS |
|------|--------|-----:|
| 正向 | 2021-07 ~ 2024-06（5,404 场） | 0.21366 |
| 反转 | 2025-07 ~ 2026-10（2,153 场）→ 回测过去窗 | 0.24136 |

**反转劣化 +13.0%**（+0.0277）→ 时间反转显著劣于正向 → **无时间无关泄漏通道**（赛后回填类泄漏不存在）。测试为临时内存内训练，零产物落盘。

---

## 六、处理对象清单（本轮只标注，重训窗口执行）

按标准 2.1 决策树，重训窗口需处理的候选（优先级降序）：

1. **score_odds 族整体**（S5-b 伪装独立，8→1）：同族保代表，候选代表 score_home_win_prob / score_expected_goals（业务语义最直接）；
2. **G10**：strength_closeness ↔ elo_draw_prob（r=1.000）：跨族数学冗余，比较与标签单变量信息量后二选一或书面豁免；
3. **G1 战力主轴**（29 特征）：win/draw/loss 三率组 + elo 派生 + mkt_dev 组——决策树逐子组裁决（三元组保留语义最直接的 implied 组的概率是候选方向）；
4. **G2 总进球轴**（20 特征）：score_* 派生与 tg_* 隐含与 odds_ts_ou25_* 合并裁决；
5. **G7 覆盖度组**（5 特征，max|r|=1.000）：has_* 三元 + coverage + entropy 保 1~2 个；
6. ** league_ 哑变量 5 列**：和为 1 完全约束——GBDT 场景候选书面豁免（或 drop-first），报告须注明。

**书面豁免候选**（不建议处理）：calendar 单特征小分量、mixed_cross（2 维且互不相关）。

## 七、下游指针（产出格式按消费者设计）

- **窗口 C 校准包设计**：A 面有效维度 ~64（§五 S5-b）为校准分组基础；VIF inf 组（§四）= 校准稳定性敏感区，校准参数不得按单特征解读；
- **SHAP 因子组聚合口径（~8 组）**：直接采用 S1 的 9 族映射 + G1/G2 内部子族细分（战力轴拆 elo/战绩/市场三子组、总进球轴拆 score/tg/ts 三子组）；r=1.000 对（G10/G11）的 SHAP 值必须组内合并后解读；
- **阵型对碰候选证伪基线（C-088 同族 falsify-first）**：新增 lineup/阵型特征须证明与 G1 战力主轴 57 个跨族高相关对之外的增量信息（与主轴 |r|<0.4 才有独立信息量资格），且 WDL 侧在 C-013 裁决前先验价值≈0，唯一落脚 TG 侧。

## 八、验收对照（G1~G6 适用性）

本轮为**只读诊断**，G4~G6（V1~V3 对照验收）须在重训窗口内去冗余后执行。只读部分判定：

| 门 | 状态 |
|----|------|
| G3-a（S5-a k*=0） | ✅ 通过（生产同构对拍实证） |
| G3-b（S5-b 族有效维度已登记） | ✅ 已登记（162→~64） |
| G3-c（S5-c 反转显著劣化） | ✅ 通过（+13.0%） |
| G1/G2（|r|≥0.7 组与 VIF>10 处理/豁免） | ⏸ 处理决策树留待重训窗口（本轮清单见 §六） |
| G4~G6 | ⏸ 重训窗口 |

## 九、过程数据索引（Temp，用后即弃）

c146_X_matrix.pkl / c146_y.pkl（矩阵）、c146_pairs.csv（1,270 对全清单）、c146_groups.json（22 组完整成员）、c146_vif.csv（162 列 VIF 全表）、c146_s5b_family.csv、c146_s5a_v2.json、c146_s5c.json。正式产物仅 feature_family_map.csv、双相关矩阵 CSV 与本报告。
