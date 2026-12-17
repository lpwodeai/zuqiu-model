# C-190 批 2 · match_id split-site 审计 v1

> 生成日期：2026-11-05
> 范围：全库 `*.py`（排除 `pylibs` / `archive` / `node_modules` / `venv`）
> 性质：只读审计，零代码改动、零 DB 写入
> 关联：C-20261105-001（C-190 本批次 3 场脏行已闭环）

---

## 0. 前序核实：B1 删除的 224 行内容对拍

备份库 `odds.db.bak_c190_20261105_172054` vs 当前库，按 `(model_name, prediction_type)` 聚合比较概率均值。

| 场次 | 被删（旧键） | 保留（新键） | 结论 |
|---|---|---|---|
| `2026-11-02_FC Barcelona_Deportivo Alavés` | 105 行，时间戳 **2026-11-01 12:10** | 67 行，时间戳 **2026-10-31 19:01** | 值不同 |
| `2026-11-02_Getafe_Sevilla` | 119 行，时间戳 **2026-11-01 12:10** | 67 行，时间戳 **2026-10-31 19:01** | 值不同 |

### 细节

| 组 | 被删（旧键） | 保留（新键） | 判定 |
|---|---|---|---|
| `t006_score_predictor_v5`（比分网格） | 67 行 / 场，**11-01 12:10** | 67 行 / 场，**10-31 19:01** | ⚠️ 概率值不同（Δ 有实差异） |
| `generate_unified_report_v2.0`（报表派生态，含 `actual_wdl` / `actual_score` / `actual_hcp` / `actual_tg` 赛后实际） | 38 / 52 行，**仅旧键存在** | 0 | ⚠️ 无对应新键行 |
| `is_replay` | 全 0 | 全 0 | 两次都是正式写入，非回测重放 |

### 核实结论（与"纯键重复"假设不符）

1. **不是纯键重复**：被删行的时间戳（11-01 12:10）比保留行（10-31 19:01）**更晚**；被删的是**赛后重算版本**（含 `actual_*` 赛后实际），保留的是**赛前快照**。
2. **赛后实际结果未丢失**：`post_match_review` 两场各 1 行完整保留（`match_date` 已归位 2026-11-01）。
3. **键手术方向仍正确**：删除的是脏前缀下的赛后重算副本，保留的是赛前预测快照 —— 前者正是 C-140 关注的"赛后数据回流"型记录，不应留在赛前预测档案里。
4. **登记为"版本差异"而非"纯键重复"**，避免未来成为无声悬案。

---

## 1. split-site 四栏表

> 精确扫描命中 **66 处**（含误报）。按"喂给谁"分级，**不按文件名猜**。

### ① 预测输入级（特征桥接 → 喂模型输入；改代码需冻结分类）

| file:line | 切什么 | 喂给谁 | 本批 3 场脏行可达性 |
|---|---|---|---|
| `scripts/score_match_enhancer.py:474` | `matches_by_date[parts[0]]` 按日期前缀分桶 | 构建 `match_id_mapping` 桥表 → `modules/common/data_loader.py` 消费 → 预测特征对齐 | ❌ 不可达（3 场脏行在时序表零引用，桥表无对应项） |
| `scripts/score_match_enhancer.py:480` | `parts[1]/parts[2]` 队名 | 桥表队名索引 | ❌ 不可达（非日期） |
| `scripts/feature_utils.py:2469` | `sh.split("_", 2)` 取 `d` 作映射键 | 中文 match_id ↔ 英文 match_id 特征对齐映射 | ❌ 不可达（时序表零引用） |

**说明**：`score_match_enhancer.py:474` 是唯一真正进入"预测输入链路"的日期切分点 —— 它建的 `match_id_mapping` 被 [data_loader.py](file:///F:/zuqiu/五大联赛专属模型/五大联赛专属模型/modules/common/data_loader.py#L79-L93) 读取用于特征对齐。**改它 = 输入层变更，须单独冻结分类**。

### ② 展示 / 发现 / 工具级（分析层修复，冻结安全）

| file:line | 切什么 | 喂给谁 | 3 场脏行可达性 |
|---|---|---|---|
| `scripts/generate_unified_report.py:906` | `mid.split("_", 1)[0]` → 日期 | `find_sporttery_match_id` 反查候选（`diff > 3` 才丢弃） | ✅ 历史可达，**已内置 ±3 天容错**（L943 注释明确"避免跨零点分裂的稀疏错键遮蔽真实序列"） |
| `scripts/generate_unified_report.py:947` | 同上 | 同上 | 同上 |
| `scripts/odds_grid.py:48` | `match_id.split("_")[0]` + 硬编码 `22:00` 作 kickoff | **独立 CLI 工具**，全库无任何模块 import | ❌ 不可达 —— **用户假设"喂 T-006 输入"不成立** |
| `scripts/build_feature_bridge.py:307` | `mid.split("_")` 取 `d` 过滤 `d >= date_from` | 导出桥表 CSV（展示用） | ✅ 历史可达（展示层） |
| `scripts/timing_collector/timing_server.py:51` | split 校验 `YYYY-MM-DD_` 形态 | 合法性门禁（**不提取日期做逻辑判断**） | ❌ 不可达（脏键同样通过形态校验） |
| `scripts/scan_duplicate_keys.py:46` | `parts[0]` | 重复键检测（展示） | ✅ 历史可达（脏键会被判为"另一场"） |
| `scripts/scan_orphans.py:76` | `parts[0]` | 孤儿键扫描（展示） | ✅ 历史可达 |
| `scripts/map_chinese_match_ids.py:24,129,192` | `parts[0]` | 中英文 id 映射（工具） | ✅ 历史可达 |
| `scripts/create_odds_match_mapping.py:78,184` | `parts[0]` | 桥表重建 —— **脚本头已标注废弃，内含 `DELETE FROM match_id_mapping`，禁跑** | ❌ 不跑即无风险 |
| `scripts/clean_degenerate_score_grids.py:59` | `body.split("_")` | 比分网格清理（维护） | ❌ 不可达 |
| `scripts/b2_*.py` / `b_precheck.py` / `p2_p4_*.py` / `_fix_*.py` | `mid[:10]` / `split("_", 2)` | 一次性迁移/校验脚本 | ❌ 不跑即无风险 |

### ③ 结算 / 回测 / 赛后分析级（中高危，影响结算率与回测窗口）

| file:line | 切什么 | 喂给谁 | 3 场脏行可达性 |
|---|---|---|---|
| `scripts/run_post_match_pipeline.py:369,411,613,891` | `data.get("match_date") or match_id[:10]` 兜底 | 赛后复盘 `match_date` / 报告目录名 | ✅ 历史可达；**有 match_date 时优先用列值，兜底才切前缀** |
| `scripts/generate_post_match_report.py:1196` | `rows[0]["match_date"] or match_id[:10]` | 赛后报告目录 | ✅ 历史可达（同样有列值优先） |
| `scripts/unified_backtest_framework.py:380` | `parts[0]` → `match_date` | 回测过滤 / 分组 | ✅ 历史可达 |
| `scripts/audit_backtest_odds_quality.py:149-151` | `str.split('_').str[0]` | 回测赔率质量审计桥接键 | ✅ 历史可达（桥接 `wdl_history`） |
| `scripts/attribution_engine.py:566,850,1693` | `match_id[:10]` | 归因日期窗口 | ✅ 历史可达 |
| `scripts/attribution_engine.py:726,866,1670` | `parts[0]` | 归因解析 | ✅ 历史可达 |
| `scripts/market_benchmark_hc.py:146` | `mid.split('_')[0]` | 让球市场基准 | ✅ 历史可达 |
| `scripts/market_benchmark_score.py:80,101,223` | `parts[0]` / `mid.split('_')[0]` | 比分市场基准 | ✅ 历史可达 |
| `scripts/market_benchmark_tg.py:150` | `mid.split('_')[0]` | 总进球市场基准 | ✅ 历史可达 |
| `scripts/replay_d3_benchmark.py:66` | `date = mid.split('_')[0]` | D3 回放基准 | ✅ 历史可达 |
| `scripts/shadow_jsonl_eval.py:79` | `parts = mid.split("_", 2)` | 影子评估日期 | ✅ 历史可达 |
| `scripts/tfs_shadow_report.py:75` | `parts = match_id.split('_')` | TFS 影子报告 | ✅ 历史可达 |
| `scripts/backtest_lineup_counterfactual.py:90` | `date, home_en, away_en = mid.split("_", 2)` | 阵容反事实回测 | ✅ 历史可达 |
| `scripts/t006_v5_acceptance.py:85,94` | `mid[:10]` 窗口过滤 + `mid.split('_', 2)[1]` 队名 | T-006 验收窗口 | ✅ 历史可达 |
| `scripts/t006_tg_edge_diag.py:94` | `mid[:10]` 窗口过滤 | T-006 总进球诊断 | ✅ 历史可达 |
| `scripts/backfill_tg_from_prematch_md.py:84` | `mid[:10], mid[11:].split("_")` | 总进球回填 | ✅ 历史可达 |

### ④ 误报（非 match_id 日期切分，按文件名误判的典型）

| file:line | 实际切什么 | 结论 |
|---|---|---|
| `scripts/feature_utils.py:246` | `parts[1]/parts[2]` = **队名兜底**，非日期 | ❌ 用户上轮标注"输入层冻结分类"**对象错误**，已认领纠正 |
| `scripts/anomaly_sample_manager.py:407` | 队名 | ❌ |
| `scripts/score_match_enhancer.py:425` | 格式检测（中/英） | ❌ |
| `collection/dry_run_sporttery.py:14` / `collection/supplement_sporttery_odds.py:78` | 文件名 | ❌ |
| `scripts/backup_db.py:124,182` | 备份文件名 | ❌ |
| `scripts/online_learning_manager.py:145` | pkl 文件名 | ❌ |
| `scripts/unified_backtest_framework.py:292` | pkl 文件名 | ❌ |
| `validation/check_2324_quality.py:53` | json 文件名 | ❌ |

### 分级小结

| 危险级 | 处数 | 本批 3 场可达 | 处置 |
|---|---|---|---|
| ① 预测输入级 | **3**（其中真正日期切分 2） | ❌ 0 | 改代码需**单独冻结分类** |
| ② 展示/发现/工具 | ~20 | ✅ 历史可达（多数已内建容错） | 分析层可改（含回归测试） |
| ③ 结算/回测/赛后 | ~16 | ✅ 历史可达 | 分析层可改，优先做 |
| ④ 误报 | 9 | — | 不改 |

---

## 2. 35 行历史前缀-vs-match_date 不一致：逐行定性

> **拒绝一刀切**。用第四独立源 `fbref_match_mapping.match_date`（SofaScore 北京时间口径）作为裁决锚，
> 辅以 `matches.match_date` / `post_match_review.match_date` / `odds500_match`。

| 类别 | 行数 | 判据 | 处置 |
|---|---|---|---|
| **A. 合法口径变体** | **2** | 前缀与 SofaScore、500 三方一致，仅 `matches_archive.match_date` 不同（档案表用另一口径） | **不修，标注保留** |
| **B. 已证真脏（排期型键漂移）** | **11** | 500 `getmatch` 新拉 `stime`（北京）与 `fbref_match_mapping.match_date`、`matches.match_date` 三方一致，前缀均不一致 | **已复核=真脏 11；暂不修键**，根因在写入侧改期对账，挂 C-190 批 2 |
| **C. 待定（无 SofaScore 锚）** | **13** | `fbref_match_mapping` 无记录，无独立源可比 | **不动**，保持现状 |
| **D. 其他已证真脏** | **0** | —— | —— |

### A 类（2 行，合法变体）

| match_id | 前缀 | 档案表日期 | 500 stime | 定性 |
|---|---|---|---|---|
| `2023-12-12_Granada_Athletic Club` | 2023-12-12 | 2023-12-10 | 2023-12-12 04:00 | 前缀=SofaScore=500，档案表另有口径 |
| `2025-10-25_Newcastle United_Fulham` | 2025-10-25 | 2025-10-26 | 2025-10-25 22:00 | 同上 |

### B 类（11 行，**已证真脏 · 排期型**）

**复核方法（2026-11-05）**：直接调 500 `getmatch` 接口重拉 26/27 赛季对应轮次，逐场取 `stime`（北京时间），与 `fbref_match_mapping.match_date`、`matches.match_date` 三方对拍。sporttery 实时 API 当日返回非 JSON（被拦截），改用 sporttery 采集器写入的 `matches.match_date` 作该源证据（含 `created_at`/`updated_at` 时间戳）。

| match_id | 前缀 | 500 stime（北京） | Sofa 列 | matches 列 | 偏差 |
|---|---|---|---|---|---|
| `2026-10-12_Elche_Celta Vigo` | 10-12 | **10-11 20:00** | 10-11 | 10-11 | +1 |
| `2026-10-26_Paris Saint-Germain_Olympique Lyonnais` | 10-26 | **10-27 03:30** | 10-27 | 10-27 | -1 |
| `2026-11-01_Lorient_Stade Brestois` | 11-01 | **11-03 03:45** | 11-03 | 11-03 | -2 |
| `2026-11-01_Nice_Stade Rennais` | 11-01 | **10-31 02:00** | 10-31 | 10-31 | +1 |
| `2026-11-01_Olympique Lyonnais_Angers` | 11-01 | **11-02 00:15** | 11-02 | 11-02 | -1 |
| `2026-11-02_Deportivo de A Coruña_Osasuna` | 11-02 | **11-03 04:00** | 11-03 | 11-03 | -1 |
| `2026-11-02_Levante UD_Atlético Madrid` | 11-02 | **10-31 21:00** | 10-31 | 10-31 | +2 |
| `2026-11-02_Rayo Vallecano_Celta Vigo` | 11-02 | **10-31 23:15** | 10-31 | 10-31 | +2 |
| `2026-11-02_Real Betis_Málaga CF` | 11-02 | **11-01 01:30** | 11-01 | 11-01 | +1 |
| `2026-11-02_Real Racing Club_Real Madrid` | 11-02 | **11-01 23:15** | 11-01 | 11-01 | +1 |
| `2026-11-02_Villarreal_Espanyol` | 11-02 | **10-31 04:00** | 10-31 | 10-31 | +2 |

**定性：11/11 真脏（排期型键漂移），合法变体 0 行。** 三方权威源（500 stime / Sofa 列 / 竞彩列）全部一致，仅 `match_id` 前缀停在旧排期日。

**根因不在读侧 split，而在写入侧**：`collection/final_sofascore_collector.py` L1730-1757（C-20261013-062「官方改期对账」）检测到改期时只更新 `fbref_match_mapping.match_date` 与 `matches.match_date` 列，并**刻意保留旧 `odds_match_id`/`match_id` 作历史标识**（注释原文："只改 match_date；odds_match_id/match_id 保留旧值作历史标识，避免跨表 join 断裂"）。偏差 +1/-1/+2 混杂，正是改期方向不同所致，与 UTC 偏移无关。

**影响面**：11 场全部已赛；跨表引用 1726 行（含 `model_predictions` 933 行）。时序表（`wdl_history`/`handicap_history`/`total_goals_history`/`score_history`）只存权威日期键，无双轨并存（已实测 Elche：前缀键 0 行，权威键 5/4/2/56 行）→ **无回测重复计数风险**；真实损失是 `matches.match_id`（旧排期前缀）与时序表（权威日）之间的**桥接召回损失**，而非预测污染。

### 全表扫描补充（2026-11-05）

对 `fbref_match_mapping` 全表 **19,682 行**做前缀 vs `match_date` 列扫描：**37 行不一致**（0.19%），偏差 -2~+3 天，全部落在 2026-10（7 行）/ 2026-11（30 行）。

其中 **22 行是未来场次**（`match_date > 2026-11-05`），已逐场用 500 `getmatch` 核实：**22/22 列值 = 500 `stime` 日期，前缀全部为旧排期日**。分布：
- 本周末（11-07/08/09）：西甲 6 场 + 英超 7 场
- 11-21/22/23：3 场
- 11-28/29/30：6 场

**影响面（只读盘点）**：旧键跨表引用 **460 行**（`odds500_ouzhi_company` 240、`model_predictions` 123、`match_missing_players` 25、`odds500_match`/`odds500_betting`/`odds500_ouzhi_summary` 各 21、`prematch_data_quality` 6、`matches` 3）。同时新键侧已存在 `match_lineups`/`match_player_stats` 各 22 行（SofaScore 按权威日写入）→ **同一场次双轨并存**，键手术须走"新键已存在→删旧 / 仅旧键→改键"分流（同 B1 策略）。

**定性升级**：这不是纯历史问题——**未来预测路径已实际消费脏键**（Nottingham/Sunderland/Man Utd 3 场已有 123 行 `model_predictions`），属"真脏行 → 被预测路径消费 = 止血修"。

### C 类（13 行，无锚待定）

`2026-10-16_Eintracht Frankfurt_1. FC Köln` / `2026-10-18_Espanyol_Atlético Madrid` / `2026-10-18_La Coruna_Levante UD` / `2026-10-18_Villarreal_Elche` / `2026-10-19_Fiorentina_Como` / `2026-10-23_VfB Stuttgart_Borussia M'gladbach` / `2026-10-26_Atalanta_Frosinone` / `2026-10-26_Athletic Club_Getafe` / `2026-10-26_Atlético Madrid_La Coruna` / `2026-10-26_Celta Vigo_Real Betis` / `2026-10-26_Genoa_Venezia` / `2026-10-26_Sevilla_Osasuna`（matches 与 pmr 内部矛盾）/ `2026-10-26_Valencia_Villarreal`

---

## 3. 决策结论

### 3.1 修复优先级

| 项 | 裁决 | 理由 |
|---|---|---|
| ① 预测输入级代码（`score_match_enhancer.py:474`、`feature_utils.py:2469`） | **不改，单独冻结分类候审** | 喂预测特征；本批脏行不可达；改需回归测试覆盖桥表 |
| ② 展示/发现/工具级 | **可改**（低优先） | 冻结安全；`generate_unified_report` 已内建 ±3 天容错 |
| ③ 结算/回测/赛后级 | **可改**（中优先） | 冻结安全；`run_post_match_pipeline` 已有 `match_date` 列值优先，兜底才切前缀 |
| 35 行 A 类（2 行） | **不修** | 合法口径变体 |
| 35 行 B 类（11 行） | **复核=真脏 11，暂不修键** | 全部已赛；根因是写入侧改期对账刻意留旧键；键手术与 C-20261013-062 设计冲突，挂 C-190 批 2 随 P2/P4 统一迁移处理 |
| 35 行 C 类（13 行） | **不动** | 无独立锚 |
| 全库其他未知前缀脏行 | **待全表扫描** | 本审计仅覆盖"前缀 ≠ match_date 列"的可比行 |

### 3.2 与 B1 的衔接

- B1 已闭环的 3 场：**全库旧键残留 0 行**（已验）。
- 本批 35 行与 B1 的 3 场**不是同一批次**：B1 是 SofaScore 同批次写入（2026-09-25 16:56）的 3 行；本批 35 行分布在 2026-10-11 ~ 2026-11-03，来源不一。
- **不合并处置**，避免把"已证脏"和"未证疑脏"混同一批。

### 3.3 B 类复核后的代码清理裁决（2026-11-05）

| 项 | 裁决 | 理由 |
|---|---|---|
| 11 行已赛键 | **不做键手术** | 全部已赛、无未来场次风险；改键只改善回测/归因 join，却与 C-20261013-062"保留旧键作历史标识"的设计直接冲突；1726 行跨表级联风险不划算 → 随 P2/P4 身份统一迁移一次性处理 |
| **22 行未来键（含 3 场已有 model_predictions）** | **必须止血（今晚 20:30 链前）** | 预测路径已实际消费脏键；460 行跨表引用；新键侧已有 `match_lineups`/`match_player_stats` 22 行双轨并存 → 走 B1 同款"删旧/改键"分流 + 备份 + 事务 + 幂等验证 |
| 写入侧 `final_sofascore_collector.py` L1730-1757 | **真正的止血点，但需先定规则** | 现行=改期只改列、不改键；两个候选：A 增加 `canonical_date` 唯一权威出口（读侧统一读列，零键改动，低风险）；B 改期即改键+级联（与 P2/P4 同向但规模大、风险高） |
| ②③ 读侧 split 清理（~36 处） | **降为配套，不再是主修** | 只让错键"读起来更顺"，挡不住新脏键再生；统一改为"优先读 `match_date` 列，缺失才回退 split" |
| ① 预测输入桥接（`score_match_enhancer.py:474`、`feature_utils.py:2469`） | **冻结分类另议** | 改它影响预测特征对齐；且本批 11 场已赛，修复不改变既有预测结果 |

**一句话**：B 类复核把问题从"读侧口径"拉回到"写侧规则"；全表扫描再把它升级为**今晚就得止血**——22 场未来比赛前缀全是旧排期日，其中 3 场已生成 123 行预测。先做键手术 + 写入侧生根（`build_match_id` 用权威日重建键），再谈 36 处读侧清理。

---

## 4. 待办（C-190 批 2）

1. [x] B 类 11 行逐场 500 API / sporttery.cn 复核 → **11/11 真脏（排期型）**，2026-11-05 完成
2. [x] **【紧急】22 场未来键止血**：备份 `odds.db.bak_c190_20261105_195830` → dry-run → 分流（4 行 missing 先合并不存在的记录再删旧 / 其余新键存在删旧 / 仅旧键 UPDATE）→ 一次事务 → 旧键 0 残留 → 登记 C-20261105-005，2026-11-05 完成（含 123 行预测迁移 + `matches`/`odds500_match`/`prematch_data_quality` 日期同步）
3. [x] 写入侧生根：`build_match_id` 改为 `f"{date_auth}_{home}_{away}"` 重建键（不再返回 dirty `mid` 原串），断言 3/3 PASS，2026-11-05 完成
4. [ ] 已赛 37 行中剩余部分 + C 类 13 行：随 P2/P4 统一迁移处理（不单独改键）
5. [ ] ②③ 级 split-site 清理（统一"列值优先"）+ 回归测试
6. [ ] ① 级（`score_match_enhancer.py:474`、`feature_utils.py:2469`）冻结分类评估
7. [x] **【批 2 新增】改期型脏键再生**：手术期间 SofaScore 改期对账新产生 `2026-10-10_Rayo Vallecano_Athletic Club`。2026-11-05 已处置：
   - **Rayo 身份归位**（C-20261105-006）：判定为「10-10 弃赛 → 12-10 重赛」，fbref 键改 `2026-12-10`、`matches` 弃赛行恢复 10-10；弃赛期 97 预测 / 6+56+4+5 时序 / 50+50 阵容统计 / 48 predicted_lineups / 8 missing / 3 pq 保留旧键归档，不迁移、不重生成（备份 `odds.db.bak_c190b_20261105_213325`）。
   - **新键污染清理**（C-20261105-009）：复核发现 12-10 新键上有旧 C-062 路径带入的弃赛临场快照（46 lineups + 46 stats，22 行 minutes=25），已按铁律备份 `odds.db.bak_c190c_20261105_224506` 后单事务删除；新键归 0（重赛由新采集重建），旧键归档 50/50 不动，全库未来场次 `minutes>0` = 0。
   - **C-062 根治**（C-20261105-007）：`final_sofascore_collector.py` 改期对账改条件化——未开赛→键=新权威日并迁移 29 表引用（`_VOID_REFS` 三表清空待重写）；已赛/弃赛→保留身份、不再改写映射日期。事务回滚测试 10/10 PASS。
   - **合成注入验证**（2026-11-06）：`scripts/test_c062_reschedule_synthetic.py` 12/12 PASS——克隆 schema 库 + 注入改期样例直接走生产 `write_match_to_db`，TC1 断言键重建为「权威日_主_客」、旧键 29 引用表+3 void 表 0 残留、void 按新键重写；TC2 断言已赛改期键保持、映射日期不改写、不出孤儿键；生产库 size/mtime 前后不变。**逻辑验证 = 合成已过；实战触发 = 待 26/27 全量采集轮后由 `scripts/verify_c062_key_hygiene.py` 复查**。
   - **已赛分支孤儿键修复**（C-20261105-010）：合成测试 TC2 暴露——已赛/弃赛分支只保留映射键，但后续写入仍用新日期键 → 产生映射外的孤儿键（Rayo 12-10 伪历史同源）。已改 `odds_match_id = old_odds_mid`，落库回落历史键。
9. [x] MatchCondition 伤病因子 `team_name` 缺陷 → 已按 C-213 同族止血修复（C-20261105-008），因子恢复真实计算（0.88~0.96）；无需再挂账
10. [x] **B3 自动扫描挂账（C-20261105-011）**：`knowledge_iteration.scan()` 自 `2026-10-21 23:44` 起连续 262 轮 `unhashable type: 'dict'` 失败、0 成功，`docs/knowledge_iteration/` 报告断档至 `20261021`。**2026-11-30 修复结案（C-20261130-001）**：根因 = `attribution_engine`「⑱-修正案」将 `primary_cause` 改为按通道 dict，而 `knowledge_base_schema.primary_cause()` 无类型校验直接返回 dict；已改为取 WDL 通道。实跑 `n_total=581/triggers=15`、写 6 条 pending 验证通过。断档区间 `20261022~20261129`（引用 L3 权重前须核对）
11. [x] 巡检脚本挂自动执行（C-20261105-012）：`verify_c062_key_hygiene.py` 已注册进 `chain_watchdog.SCAN_SCRIPTS`（每日 23:55/01:10 两跑、非阻断、失败入 STATUS.md 观察行）
12. [x] 手术备份清理（C-20261105-013）：保留 `_195830`（主基线）+ `_224506`（当时最近回滚点），删除 3 份冗余，释放 5.2GB（后 `_224506` 被 C-20261105-019 的 `_222936` 覆盖而删）
13. [x] MatchCondition 五大联赛回归抽样（2026-11-06）：意甲/法甲/英超/西甲/德甲各 1 场，**5/5 因子均非 1.0**（0.85~0.97），修复生效
14. [x] **team_mapping 缺口 18 队（C-20261105-014）**：因 `original_name` UNIQUE 冲突（10/22 英文名已被规范中文名占用），改为**读取侧别名解析**（零写库）：18/18 全部命中球员数据，五大联赛抽样 5/5 非 1.0
15. [x] **v2 窗口 18 队健康重写（C-20261105-015）**：6 场重生成，值变 9/10/10/0/5/3/2 行，**timestamp 0 变更**（FRESH 池成员不变）；injury-regime 边界 = `2026-11-06 22:39`
16. [x] **看门狗条件致命（C-20261105-016）**：未来场次键回流 > 0 → fatal 告警；历史已赛残留仍只观察，stub 单测 3/3 PASS
17. [x] **子模型 FK 失败（C-20261105-017 → 已修 021）**：**无独立表**——落点同为 `model_predictions` 的 `Submodel_*`（FK→`matches`）；根因 = `save_submodel_probs` 缺主路径的 canonical 自愈，裸拼 EN 键撞无锚场次 → FK 失败 → 整批中止。修复 = 复用 `_find_duplicate_match_row` 自愈 + 逐场容错（`LAST_SUB_SKIPS` + ERROR）；数据补齐 = 3 场各 15 行 `Submodel_*`（既有 timestamp 未抬高）；临时库自测 PASS（自愈/隔离/幂等）
18. [x] **西班牙人 CN/EN 双键分叉延迟（C-20261105-018，带两条件）**：WDL/EV/HC/TG 在 CN 键（33 预测/1 matches）、Score_grid 在 EN 键（67 预测/0 matches）；**条件①期限 = 11-08 上午全量采集完前未合并则必须键手术；条件②verify 脚本已加「键合并核查」项**（2026-11-07 首跑：仍分叉 FAIL）
    - **11-08 执行（C-20261105-028）**：巡检首跑 FAIL（仍分叉 48 / 67）→ 走 FAIL 分支 `fix_espanyol_split_key.py --apply`（dry-run 冲突 0）→ EN 67 行并入 CN 键，CN 键 **115 行 / 113 个 model_class**、EN 键 0 行、`matches` 锚在 CN；复跑巡检该项 PASS → **两态纪律第二种状态（已合并）结案，挂账关闭**
    - **备弹已就绪（C-20261105-020）**：`scripts/fix_espanyol_split_key.py`——dry-run 双方向影响表（当前：迁移 67 / 冲突 0 / 锚 CN=1），方向按 matches 锚自动判定（锚迁 EN 则反转），冲突留新者、`SAVEPOINT` 逐行、幂等、七族验收；临时库自测 PASS；**11-08 apply 成功后按「用后即弃」已删除**
    - **11-08 两态纪律（C-20261105-020b）**：巡检 PASS → 挂账关闭 + 删脚本；FAIL（含部分合并）→ `--apply` → 复跑巡检 PASS → 结案；不设第三种状态。边界：仅本场两键，其余 6 场 FK 归 C-017
19. [x] **备份清理（C-20261105-019）**：删 `_224506`（状态被 `_222936` 包含），留 `_195830`（主基线）+ `_222936`（最近回滚点），共 3.5GB

## 5. 批 2 复扫结果（2026-11-05）

> 口径：`substr(键,1,10) <> match_date` 全库扫描（`match_id`/`odds_match_id` 及其变体列）。

| 表 / 列 | 残留 | 定性 | 处置 |
|---|---|---|---|
| `fbref_match_mapping.odds_match_id` | **0 未来行**（历史已赛 15 行保留） | 未来脏键再生源已归零；15 行为已赛场次（B 类 + B1 遗留），按 §3.3 裁决随 P2/P4 统一迁移 | 不修 |
| `matches.match_id` | 11（全部已赛） | 同上（B 类 11 行） | 不修 |
| `post_match_review.match_id` | 22（其中 18 与 `matches` 同键） | 已赛赛后复盘行，旧排期前缀 | 不修 |
| `matches_archive.match_id` | 2 | A 类合法口径变体（档案表另用口径） | 不修 |
| `match_mapping(_old).odds_match_id` | 各 10（非零填充旧格式 `2025-8-16`） | 历史遗留格式（同日期、仅 `08`→`8`），非真脏 | 不修 |

**结论**：`fbref_match_mapping` 未来场次脏行 = **0**（写入侧再生源已根治）；剩余 50 行全部为已赛历史记录，属于审计 §2/§3.3 已裁决的「随 P2/P4 统一迁移」遗留，不构成再生源。
