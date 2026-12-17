# 预注册：xG 源波动性族 条件增量重测

**登记日期**: 2026-10-29
**性质**: 冻结期内只读 falsify-first 实验（C-013 输入冻结 / C-061 禁 OOF 自比 / C-082 条件增量）
**纪律**: 先登记后执行——本文件经用户过目前，不动任何桥接诊断脚本；命中率门不过，不进实验
**同源家族尝试序数**: 第 **7** 次（HMM×2 口径 / Elo 波动性 / 其余见 `_vol_incremental_test_20261029.md` §6 六连败链）

---

## 1. 候选特征定义（xG 版波动性族，6 维）

序列：每队每场 `d = xG_for − xG_against`（understat 源），赛前近 **6** 场联赛，**等权无衰减**。

| 特征 | 定义 | 对应 Elo 版 |
|------|------|------------|
| `xg_vol_6` | std(d₁..d₆) | vol |
| `xg_swing_6` | max\|dᵢ\| | swing |
| `xg_alt_6` | #{i: sign(dᵢ)≠sign(dᵢ₋₁)} / 5 | alternation |

主队 3 维 + 客队 3 维 = 6 维处理。历史 <6 场的队该场剔除（不插补）。
**不加 eff 维**：尊重上一轮裁决的三维范围，防特征膨胀。

**等权声明**：Elo 版与 momentum 同口径（等权无衰减），本版保持等权以维持跨实验可比；vol/alt/swing 三类统计量上衰减语义不自然。若未来要引入衰减，须另立预注册写死 a priori 核函数，本实验零调参。

## 2. 基线 = 142 维胖基线，列冻结

- 与 `_vol_step2` **完全同源**（同数据路径 matches × odds500 × sofascore、同派生规则），**不增不减**。
- 防"胖基线名不副实"：桥接脚本启动时**机器 dump 全量 142 列名**入实验报告附录 A，逐条可见。
- 附录 A 中必须显式可见的赔率族 5 列：`imp_live_*` `imp_init_*` `avg_return_*` `disp_live_*` `company_count`。
- 同族代理（已在基线内，构成先验压制）：`h/a_goals_std`、`sofa_rat_std_5g_*`、`pa_formation_std_*`、`score_entropy` 族、`h/a_cons_*` + `streak_diff`。

## 3. 桥接修复规格（只读侧，冻结允许，有 post_match_review↔understat 同款先例）

- **队名双路归一**：understat 英文队名 → `team_mapping.original_name→standard_name`；matches 侧中英文混杂（德甲 55 队名含 `FC Bayern München`/`拜仁慕尼黑` 两种写法）→ 经 `teams.canonical_en/canonical_cn` 归一。只动分析层读取，不碰生产采集器/写入。
- **【修订登记 2026-10-29，第二次桥接授权】别名补充表**：第一次门判定 FAIL（总体 83.8%<85%，德甲 46.8%<70%），诊断确认根因 = 20 个 understat 队名变体在 `team_mapping` **完全无记录**（非映射错误）。处理：分析层硬编码别名表（零库写），将**两侧所有已观测变体归一到同一连接键**，别名**覆盖**（override）双路归一结果以保证队内一致性。每个别名的 matches 侧变体均取自 matches 表实测队名全集（诊断脚本 `%TEMP%\_xg_bridge_diag2.py` 输出），teams 表 canonical 对作证，无人工臆造：

| 俱乐部 | 归一键 | 覆盖变体（understat 侧 / matches 侧） |
|---|---|---|
| RB莱比锡 | `RB莱比锡` | `RasenBallsport Leipzig` / `RB Leipzig`、`莱比锡`、`莱比锡红牛` |
| 门兴 | `门兴格拉德巴赫` | `Borussia M.Gladbach` / `Borussia M'gladbach`、`门兴格拉德巴赫` |
| 科隆 | `科隆` | `FC Cologne` / `1. FC Köln`、`科隆` |
| 柏林赫塔 | `柏林赫塔` | `Hertha Berlin` / `柏林赫塔` |
| 沙尔克 | `沙尔克04` | `Schalke 04` / `FC Schalke 04`、`Schalke 04`、`沙尔克04` |
| 海登海姆 | `1. FC Heidenheim` | `FC Heidenheim` / `1. FC Heidenheim` |
| 巴黎圣日耳曼 | `巴黎圣日耳曼` | `Paris Saint Germain` / `Paris Saint-Germain`、`巴黎圣日耳曼`、`巴黎圣日尔曼` |
| 圣埃蒂安 | `圣埃蒂安` | `Saint-Etienne` / `Saint-Étienne`、`圣埃蒂安` |
| 亚眠 | `亚眠` | `Amiens` / `亚眠` |
| 尼姆 | `尼姆` | `Nimes` / `尼姆` |
| 莱斯特城 | `莱切斯特城` | `Leicester` / `Leicester City`、`莱切斯特城`、`莱斯特城` |
| 斯旺西 | `斯旺西` | `Swansea` / `斯旺西` |
| 斯托克城 | `斯托克城` | `Stoke` / `斯托克城` |
| 哈德斯菲尔德 | `哈德斯菲尔德` | `Huddersfield` / `哈德斯菲尔德` |
| 帕尔马 | `帕尔马` | `Parma Calcio 1913` / `Parma`、`帕尔马` |
| 克罗托内 | `克罗托内` | `Crotone` / `克罗托内` |
| 切沃 | `切沃` | `Chievo` / `切沃` |
| SPAL | `费拉拉SPAL` | `SPAL 2013` / `费拉拉SPAL` |
| 拉科鲁尼亚 | `拉科鲁尼亚` | `Deportivo La Coruna` / `Deportivo de A Coruña`、`La Coruna`、`拉科鲁尼亚` |
| 韦斯卡 | `韦斯卡` | `SD Huesca` / `韦斯卡` |

  本次为命中率门**两次机会中的第二次**；再不过 → 按 §3 原条款 xG 源宣布不可行，直接走 §6 收口。
- **时区规则**：understat `datetime` 为 UTC，matches.match_date 为北京时间（UTC+8）→ understat datetime **+8h 转北京日期**后精确匹配。实测指纹：桥接后 day_diff 分布 0 天 896 / +1 天 441 / −2 天 7（德甲）。
- **已知残差声明**：德甲 day_diff=−2 共 7 场（≈0.5%）判为噪声，不追修。
- **命中率门（桥接质量门，不是实验的一部分）**：2023+ 子集，总体命中率 ≥ **85%** 且单联赛 ≥ **70%**；各联赛精确/±1 天分列入报告。不达标 → 修桥重来；两次不过 → xG 源宣布不可行，直接走 §6 收口。德甲预期 2% → ~97%（按实测验证）。
- **选择偏差声明**：understat 2022 年前无数据，样本天然限于 2023+，结论外推受限于该子集。
- **【执行登记 2026-10-29】命中率门判定记录**：第一次 FAIL（总体 83.8%<85%、德甲 46.8%<70%，脚本 `%TEMP%\_xg_bridge_hitrate.py`）；登记别名表后第二次 **PASS**（脚本 `%TEMP%\_xg_bridge_hitrate2.py`）：2023+ 精确 —— 总体 95.0%、英超 95.6%、西甲 99.7%、意甲 99.2%、德甲 81.3%、法甲 98.3%，全量 6015 场修复后精确 93.4%。残余未映射（Norwich/St. Pauli/Fortuna Duesseldorf/Hull/Ipswich/Paderborn/SC Bastia/Cardiff/Ingolstadt/Nuernberg/Greuther Fuerth/Elversberg，合计 ~435 次）多为 2023 年前或低出勤球队，不再追修。门已过，授权进 §4 实验。

## 4. 实验配置

| 项 | 值 |
|---|---|
| 样本 | matches × understat（修复后桥接）2023+ 子集 |
| 训练 | match_date ≤ 2025-12-31 |
| 测试 | match_date > 2025-12-31（OOT，禁 OOF 自比） |
| 标签 | 3 类 WDL；指标 AUC(主胜) + RPS + LogLoss + ECE |
| 模型 | LogisticRegression(C=0.1) + median 插补 + 标准化（诊断性替身，非生产模型） |
| 检验 | bootstrap 300 次 95% CI；Bonferroni 第 7 次尝试，α = 0.05/7 ≈ 0.0071 |

**诊断替身声明**：本实验读数（含任何 AUC 绝对值）是诊断框架内读数，非生产 Stacking 实测；生产权威读数以 C-144 为准（53.2% 命中 / RPS 0.1972 vs 市场 0.1952）。**形式缺口声明**：LR 证伪 ≠ 严格 Stacking 证伪（Stacking 可利用 LR 抓不到的非线性交互）；缓解 = 现役 254 维同族代理多于 142 维，"信号被同族代理吃掉"的失败机制向生产端转移为安全方向。

## 5. 存活判据（双门槛，写死）

存活需**同时**满足：
1. ΔAUC 的 bootstrap 95% CI **不含 0**（正向）；
2. ΔAUC **点估计 ≥ +0.005**（第 7 次尝试，防"CI 窄但效应小"假存活）。

任一不满足 = 死亡。辅助参考：ΔRPS、ONLY-xG族 孤立 AUC（参照 Elo 版 0.5524）。

## 6. 死则收口（预承诺）

若死亡：**按第七次证伪入链；状态建模方向在现有数据源上关闭**——同族重参数化、窗口/衰减调整、同信号换供应商等尝试不再受理。"新数据源"仅指现役 254 维中无同族代理的新信号族（如球员级 tracking、阵容级特征），其到来时另立新假设、另立预注册，不受本条款约束。若存活（先验判断为小概率）：不直接进模型，移交解冻后批次 2 排队，并先复跑生产 Stacking 口径验证。

## 7. 诚实先验

第七次失败概率高：`sofa_rat_std_5g`（评分波动）已是 xG 波动的同族代理且在 142/254 维内；Elo 版的方差信息已被 `goals_std`/`sofa_rat_std`/`formation_std`/`score_entropy` 吃掉，xG 版大概率同死。本实验的价值在**收口证据**而非发现信号。
