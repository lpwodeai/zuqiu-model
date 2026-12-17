# EPL 主场先验诊断报告（C-20261013-073）

- 生成时间: 2026-10-13 17:59:23
- 登记背景: docs/class_weight_draw_discrim_experiment.md §7 —— 模型英超 argmax 主胜占比登记值 57.1%（prematch 报告样本口径）vs 实际主胜率 36.5%（n=63），疑似模型主场通胀
- 性质: **只读量化诊断**，不改任何模型/配置/生产参数

## 1. 三方对比（A 实际 26/27 / B 历史 3 季 / C 模型落库 WDL）

| 组 | 口径 | n | 主胜 | 平局 | 客胜 | 主胜率 |
|---|---|---|---|---|---|---|
| A | 26/27 实际（matches ∪ post_match_review 并集归一化，至 2026-10-13） | 60 | 22 | 20 | 18 | **36.7%** |
| B | 历史 3 季基线（odds500_match 23/24+24/25+25/26 完整赛季） | 1140 | 492 | — | — | **43.2%** |
| C | 模型落库 WDL 行（is_replay=0）argmax | 27 | 14 | 0 | 13 | **51.9%** |
| C' | 模型 p_home 概率均值（同上批次） | 27 | — | — | — | **39.8%** |

交叉核对（组 A 另两源）:

| 源 | n | 主胜率 | 平局率 |
|---|---|---|---|
| post_match_review 英超 | 60 | 38.3% | 31.7% |
| odds500_match 26/27 | 56 | 37.5% | 32.1% |

组 B 分季（odds500 主源 / matches 交叉核对）:

| 赛季 | odds500 n | 主胜率 | matches n | 主胜率 |
|---|---|---|---|---|
| 23/24 | 380 | 46.1% | 380 | 46.1% |
| 24/25 | 380 | 40.8% | 381 | 40.9% |
| 25/26 | 380 | 42.6% | 380 | 42.6% |

> 口径注记: 登记值 57.1% 为 prematch 报告样本（n=63）argmax 占比；本报告组 C 采用落库 WDL 概率行口径，当前 EPL 覆盖 n=27（五联赛合计 162 场），两口径样本不同，数值不苛求一致；p_home 均值是概率校准口径，与 argmax 占比（方向口径）分别输出。

五联赛 26/27 赛果分布（odds500_match，实算）:

| 联赛 | n | 主胜率 | 平局率 | 客胜率 |
|---|---|---|---|---|
| 英超 | 56 | 37.5% | 32.1% | 30.4% ← 平局率五联赛最高 |
| 法甲 | 54 | 46.3% | 25.9% | 27.8% |
| 西甲 | 73 | 45.2% | 24.7% | 30.1% |
| 德甲 | 43 | 48.8% | 20.9% | 30.2% |
| 意甲 | 53 | 47.2% | 17.0% | 35.8% |

## 2. 三个检验

### T1  B vs A：英超今年主胜率是否显著偏低（独立两比例 z，pooled SE）

- B: 492/1140 = 43.16%；A: 22/60 = 36.67%（SE=6.2pp）
- z = **0.990**，双侧 p = **0.3220**
- 判据: |z| < 1.96 → 不显著。判定: **不显著（|z|<1.96）——「英超今年主胜率偏低」定性为小样本观察，标记后等样本，不动任何先验**

### T2  C vs A：模型主场通胀是否成立（同批次配对 McNemar 精确检验）

- 配对场次 n=27（模型 argmax 与实际赛果同批次）
- 不一致格: b（模型判主胜 & 实际非主胜）= **9**；c（模型未判主胜 & 实际主胜）= **5**
- 连续性校正 χ² = 0.643（p=0.4227）；精确二项双侧 p = **0.4240**
- 判据: p < 0.05 → 主场通胀立案。判定: **p≥0.05 —— 当前配对样本下主场通胀不显著，不立案（方向性偏多 b>c，留观察）**

### T3  校准角度：p_home 均值 vs 实际主胜率（同批次）

- 模型 p_home 均值 = **39.8%**；同批次实际主胜率 = **37.0%**；差 = +2.8pp
- 同批次模型 argmax 主胜占比 = 51.9%，argmax 平局占比 = 0.0%，同批次实际平局率 = 29.6%
- 判定: **p_home 均值与实际主胜率基本贴合（|差|≤4pp），而 argmax 主胜占比显著高于实际——病在 argmax 方向层（与平局召回盲区同病：argmax 从不选平），不在概率校准**

## 3. 通胀来源拆解（四 knob 只读核对，英超取值 vs 五联赛均值）

| knob | 来源 | 英超取值 | 五联赛均值 | 可疑度 | 说明 |
|---|---|---|---|---|---|
| Elo home_advantage | scripts/elo_rating.py HOME_ADVANTAGE（全局常量，无逐联赛覆盖） | 65 | 65 | 低 | 全局同一常量 65 分（等强对期望胜率 0.595），英超无特殊化；对英超历史 43-46% 主胜率量级合理 |
| Dixon-Coles ρ（低比分平局修正） | config.yaml unified_engine.dixon_coles.leagues | -0.08 | -0.1 | 低-中（ρ 偏弱方向性注意） | 英超 ρ=-0.08，修正强度弱于均值 -0.100（ρ 越负压平越弱）；λ league_boost 英超=1.0 未调整（仅 LaLiga=1.1）；方向上与平局盲区同病，但量级小 |
| 贝叶斯主场先验（MAP 拟合 home_adv） | scripts/bayesian_hierarchical_model.py home_prior=0.28（全局先验均值）；assets/bayesian_model_*.json（逐联赛 MAP 拟合） | 0.1905 | 0.208 | 低（最低） | 拟合值 {'德甲': 0.21725988787459008, '意甲': 0.1546314231051648, '法甲': 0.20589902439196087, '英超': 0.19052840176091007, '西甲': 0.2717560395162503}；英超 0.19052840176091007 低于五联赛均值 0.2080，且拟合窗止于 2024-12（偏旧），非通胀源 |
| 逐联赛补偿权重（训练 sample_weight） | config.yaml training.league_compensation.weights | 1 | 1.08 | 低（已排除） | 英超=1.0（=default 1.0，未补偿）；仅 德甲/法甲=1.20 （306 场结构补偿）；英超不存在被补偿抬高 |
| league_specific 主场因子（特征层常量） | config.yaml league_specific.*.home_advantage_factor / home_goal_advantage | 1.42 | 1.464 | 低 | home_advantage_factor={'EPL': 1.42, 'BUNDESLIGA': 1.38, 'LALIGA': 1.84, 'SERIEA': 1.11, 'LIGUE1': 1.57}（英超 1.42 < 均值 1.464）；home_goal_advantage={'EPL': 0.3, 'BUNDESLIGA': 0.32, 'LALIGA': 0.45, 'SERIEA': 0.13, 'LIGUE1': 0.34} （英超 0.30 ≈ 均值 0.308） |

## 4. 结论分档

- **档位二（不立案，本报告落此档）**：T1、T2 均不显著 → EPL 低命中率主要归因平局盲区（EPL 26/27 实际平局率 33.3%，odds500 口径下为五联赛最高 × 全局 argmax 平局召回≈0（292 场归因登记值 1.3%；本批次 EPL 0/27）），归入 C-072 主实验 AUC 目标，不单独立案。
- 方向性备注：配对 n=27 下 b=9 > c=5，模型判主胜方向偏多但未达显著；落库 WDL 行 EPL 覆盖仍在累积，样本扩大后若 McNemar 转显著，再重启立案评估。
- knob 层结论：四个主场相关 knob 的英超取值均不高于五联赛均值（Elo 全局 65.0、贝叶斯拟合 0.1905<均值、补偿权重 1.0、league_specific 1.42<均值；仅 DC ρ=-0.08 修正强度偏弱方向性注意）——**先验/knob 层未见英超特异通胀源**，与统计检验一致：病在 argmax 方向层/平局盲区，不在主场先验。

## 5. 诚实预期

- 即使主场通胀修正落地，EPL 命中率预计仅 **+2~3pp**：被移走的通胀场次里实际仍有 ~36% 是真主胜，方向移走会同时损失这部分命中；修正价值在方向结构（让出平局/客胜召回空间），不在总命中率跳升。
- 防止验收误判「修复无效」：若修复后 EPL 命中率 +2~3pp 且平局/客胜召回抬升，即为达标；不以总命中率大幅跃迁为验收标准。

## 6. 附：配对场次的明细（组 C × A）

| match_id | 模型 argmax | 实际 | p_home | p_draw | p_away |
|---|---|---|---|---|---|
| 2026-08-22_Arsenal_Coventry City | home | home | 0.531 | 0.233 | 0.235 |
| 2026-08-30_Chelsea_Brighton & Hove Albion | away | home | 0.364 | 0.244 | 0.392 |
| 2026-08-30_Leeds United_Brentford | home | draw | 0.443 | 0.291 | 0.266 |
| 2026-08-30_Manchester United_Ipswich Town | home | home | 0.548 | 0.223 | 0.230 |
| 2026-08-30_Sunderland_Fulham | home | home | 0.385 | 0.314 | 0.301 |
| 2026-08-30_Tottenham Hotspur_Newcastle United | home | away | 0.466 | 0.242 | 0.292 |
| 2026-09-01_Aston Villa_Arsenal | away | away | 0.158 | 0.252 | 0.590 |
| 2026-09-12_Aston Villa_Nottingham Forest | home | away | 0.490 | 0.262 | 0.247 |
| 2026-09-12_Bournemouth_Brentford | home | draw | 0.401 | 0.303 | 0.297 |
| 2026-09-12_Chelsea_Hull City | home | draw | 0.608 | 0.163 | 0.229 |
| 2026-09-12_Crystal Palace_Ipswich Town | home | away | 0.504 | 0.253 | 0.243 |
| 2026-09-12_Liverpool FC_Fulham | home | draw | 0.588 | 0.188 | 0.224 |
| 2026-09-13_Coventry City_Brighton & Hove Albion | away | away | 0.249 | 0.320 | 0.431 |
| 2026-09-13_Manchester United_Manchester City | away | away | 0.234 | 0.307 | 0.460 |
| 2026-09-13_Sunderland_Arsenal | away | away | 0.258 | 0.280 | 0.462 |
| 2026-09-13_Tottenham Hotspur_Everton | home | draw | 0.517 | 0.242 | 0.241 |
| 2026-09-15_Leeds United_Newcastle United | away | home | 0.302 | 0.284 | 0.414 |
| 2026-10-10_Arsenal_Leeds United | home | home | 0.659 | 0.184 | 0.157 |
| 2026-10-10_Aston Villa_Brentford | away | draw | 0.332 | 0.301 | 0.367 |
| 2026-10-10_Chelsea_Bournemouth | home | home | 0.536 | 0.228 | 0.236 |
| 2026-10-10_Ipswich Town_Fulham | away | home | 0.293 | 0.315 | 0.391 |
| 2026-10-10_Sunderland_Brighton & Hove Albion | away | away | 0.260 | 0.321 | 0.420 |
| 2026-10-11_Crystal Palace_Nottingham Forest | away | home | 0.333 | 0.325 | 0.343 |
| 2026-10-11_Hull City_Everton | away | draw | 0.256 | 0.293 | 0.451 |
| 2026-10-11_Liverpool FC_Manchester City | away | away | 0.283 | 0.270 | 0.447 |
| 2026-10-11_Manchester United_Tottenham Hotspur | home | draw | 0.487 | 0.281 | 0.232 |
| 2026-10-13_Coventry City_Newcastle United | away | home | 0.263 | 0.285 | 0.452 |
