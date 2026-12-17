# P2/P4 身份层统一迁移 — Runbook（C-20261014-095 P0~P4 收官）

> **状态（2026-12-17 复核，取代原「设计稿」表述）**：**P4 ✅ 已执行并三绿验收**（2026-10-20，C-20261020-169）；**P2 ❌ 未启动**（写守卫 0 命中、`build_team_identity.py` 仍 `INSERT OR REPLACE`、`teams_snapshot_pre_p2` 不存在）；**配套重训 ❌ 未落地**（`B_VERSION_TS = None`）。本文件性质已从"设计稿"变为**半完工工程的施工记录 + P2 待办清单**，**不得删除**（回滚资产仍处保留期，且 §10 是迁移夜唯一行为记录）。
> **本轮修正**：D 锚点由"fbref 当地日"改回 **`matches.match_id` 日期口径（竞彩北京日）**（见 §3）。
> **配套仪表**：`scripts/fallback_counter_summary.py`（C-20261016-111）已挂 20:30 链 2d 步；`scripts/window_b_readiness_check.py`（C-20261016-113）已挂 20:30 链 2e 步——**G1(C-108c 结案)+G2a(存量碰撞=0) 同时满足即自动亮灯提醒，但永不自动执行迁移（开窗仍人工决策）**。**C-20261217-002 语义修正**：原「G2 碰撞=0」拆为 G2a 存量（开窗门）与 G2b 新增（P2 验收门），详见 **§13.1**。

---

## 0. 前置与窗口纪律

| 项 | 内容 |
|---|---|
| 触发条件 | `fallback_counter_log.md` L1/L2 持续非零（英文键 review 仍在产生）→ P2/P4 紧迫 |
| 窗口 | **专属重训窗口**，且**排在 C-108c 之后**（C-108c 修特征值语义，P2/P4 修对齐口径，两个变量不得同窗） |
| 铁律 | 窗口前零改动；本 runbook 全部动作标"窗口内执行" |
| 影响面 | 改键 = 改 `build_match_alignment` 对齐覆盖 = 特征矩阵取值变化 → **必须配套重训** |
| 规模 | 实测级联 **~164 万行**（详见 §4）|

---

## 1. 目标（两层，同窗同批）

- **P2（止新噪音）**：读写边界改走 `team_id`（或 canonical EN match_id），名字降级为"可有 N 套的属性"；配**写守卫**——任何写入方的 match_id 生成必须过 canonical 归一，新键不在 canonical 集合 → 拒写/告警。
- **P4（清旧噪音）**：存量混存键统一到 canonical，级联全部带键表（§4）；复用 C-099 迁移机制。

---

## 2. canonical 身份定义（含 A 修正）

**身份 = 名字 + 日期，缺一不可。**

```
canonical_match_id := (team_id_home, team_id_away, canonical_date)
```

### 2.1 team_id（A 修正，最严重）

- **现状缺陷（代码级已确认）**：`build_team_identity.py` 用 `team_id = sorted(canonical_en) 的行号`（`rows = [(i+1, ce, ...) for i, ce in enumerate(canon_list)]`）+ `INSERT OR REPLACE` 全表重建 —— **一队改名，其后的 team_id 集体漂移**。canonical 锚现为 `fbref_match_mapping` 的**当前英文名**，正是 C-099 莱斯特城雷的成因。
- **要求**：
  1. team_id **一次落库、永不重算**（`teams` 表改为 `INSERT OR IGNORE` + 稳定分配，禁止全表重排）；
  2. 派生源必须**改名不变量**（首次出现的稳定 ID，或 SofaScore event/team id）；
  3. 名字只是 team_id 的**可变属性**：`team_id=42 → {canonical_name, fbref_name, sofa_name, 竞彩名}` 各字段独立，改名只改属性。

### 2.2 canonical_date（D 修正）

- **实测锚点**：`build_match_alignment` **通道0 = `history.match_id == matches.match_id` 直等**（占 ~71%），其对齐目标是 **`matches.match_id`**，不是 fbref 映射。matches 由竞彩采集器写入 → 其日期 = **竞彩北京日**（也正是 C-109 定的 `report_date` 口径）。
- **因此 canonical_date 锚定：`matches.match_id` 的日期口径（竞彩北京日）**。若误锚 fbref 当地日，将引入第三种日期口径，反而劈裂已统一的口径。
- ⚠️ 注意通道0 只覆盖 ~71%，其余 29% 走桥表 / `match_id_en` / 名称翻译 —— **canonical 须按四通道并集的目标定义**，不得只盯通道0。
- **单点日期映射模块**：竞彩北京日 / 500 欧洲日 / SofaScore UTC 日 → canonical_date 的偏移规则，集中一处（与 `team_names` 同级），**禁止各脚本各写 ±1 容差**（现存 `resolve_matches_row` / `get_odds_timeline` 的 ±1 为过渡垫片，见 §9）。

---

## 3. 写守卫（P2）

- 位置：所有写入方（预测侧 500 键生成、竞彩采集器、review 写入、SofaScore 特征写）在写 `match_id` 前统一过 canonical 归一。
- 断言（污染门同款）：`归一后键 ∈ canonical 集合`，否则 **拒写 + 告警**（不得静默降级）。
- **边界（已裁定，见 §10 B1/B2）**：canonical 集合来源 = `team_names.py`（不复用 `fbref_match_mapping`，覆盖率仅 30% 且为比赛级非球队级）；matches 实测仅含五大联赛（无低级别联赛），守卫按"队名可否归一"判定——可归一→允许写入（event_id 可空），不可归一→拒写+告警。

---

## 4. 表清单（穷举，实测行数与键格式）

> 迁移**必须穷举**，漏一张 = 覆盖率门假过。以下为 `PRAGMA table_info` 全库扫描结果。

### 4.1 严格门（特征对齐消费表 + 预测-of-record）

| 表 | 行数 | 键格式 |
|---|---:|---|
| matches | 18,321 | cn 12,812 / en 5,509（**混存**） |
| wdl_history | 61,668 | cn 全（另带 `match_id_en` 列） |
| handicap_history | 63,387 | cn 全（另带 `match_id_en` 列） |
| total_goals_history | 36,890 | cn 全（另带 `match_id_en` 列） |
| score_history | 850,270 | cn 全（**无 `match_id_en`**） |
| **model_predictions** | 625,446 | cn 376,880 / en 248,566（**预测-of-record，迁错污染全部回测 → 提级为严格门**） |

### 4.2 宽松门（一致性表）

| 表 | 行数 | 备注 |
|---|---:|---|
| post_match_review | 282 | en 全 |
| sofascore_post_match_cache | 282 | en 全 |
| matches_archive | 3,769 | cn 3,287 / en 482 |
| ab_test_log | 29,116 | cn 18,326 / en 10,790 |
| prematch_data_quality | 1,033 | cn 23 / en 1,010 |

### 4.3 桥表 / 映射表（**迁移源资产，非迁移对象**）

| 表 | 行数 | 键 |
|---|---:|---|
| match_id_mapping | 12,968 | `sh_match_id` → `matches_match_id`（**已建好的中→英桥**） |
| match_mapping | 993 | `odds_match_id` → `five_leagues_match_id` |
| match_mapping_old | 119 | 同上（历史） |
| fbref_match_mapping | 19,663 | `odds_match_id` ↔ `fbref_match_id`（event_id 源） |

### 4.4 英文键侧（SofaScore / understat / 500 赔率）

odds500_match 19,790｜odds500_betting 19,790｜odds500_stat 18,233｜odds500_ouzhi_company 547,556｜odds500_ouzhi_summary 19,761｜understat_match_team_stats 18,234｜understat_player_xg 538,405｜understat_shots 459,703｜xgscore_match_stats 43｜match_lineups 739,719（cn 40/en 739,679）｜match_player_stats 739,695｜match_predicted_lineups 2,526｜match_missing_players 86,493｜odds_grid_snapshot 88,633（cn 全）｜**sofascore_team_features 19,662（`event_id` + `match_id_cn`，无 match_id 列 → 迁移须走 event_id）**｜features 0

---

## 5. 迁移步骤（P4，复用 C-099 机制）

复用 `fix_leicester_pollution_c099.py` 的五段式，**按表分阶段**（不搞单一大事务）：

1. **整库文件级备份**：`backups/` 下 DB 全量 + 受影响行 JSON（C-099 `do_backup` 模式）。
2. **dry-run 清单**：每表影响行数、old→new 映射样例、`matches` 侧拼写抽样。
3. **碰撞预检**：新 canonical 键在任一目标表已存在 → 修复前必须清零（C-099 `collision_precheck`）。
4. **六重断言**（沿用 C-099 `load_fix_inputs` 断言骨架）：目标名来自 P0 单一源（`team_names`）｜可归一回 canonical｜实锤集合规模区间｜格式可解析且恰一侧待改｜映射无自反、无合并冲突｜（+本轮新增）**team_id 派生不变性**。
5. **事务内级联 UPDATE**（按表，严格门表优先）；**每表独立覆盖率硬门**：`build_match_alignment(conn, t)` 对齐数 **迁移后 ≥ 迁移前** 且分母不变 —— 任一下降即 **ROLLBACK**（C-099 `alignment_coverage` 模式）。
6. 迁移后复跑 `fallback_counter_summary.py`：L1/L2 应归零（P2/P4 生效验收）。

---

## 6. 复用资产（勿重新推导）

- **`match_id_mapping`（12,968 行）**：已建好的 `sh_match_id → matches_match_id` 桥 → P4 的 old→new 映射**优先取自它**。
- **`match_id_en` 列**（wdl/handicap/total_goals 三表自带）：通道2 已在用 → canonical EN 名**优先取自它**，而非按队名重推。
- ⚠️ `score_history` 无 `match_id_en` → 需经桥表 / 名称翻译补齐，是迁移的**难点表**（85 万行）。

---

## 7. 日期归一（D）

- **主锚 = `matches.match_id` 日期口径（竞彩北京日）**（§2.2）。
- 转换表（单点模块）：`竞彩北京日 / 500 欧洲日 / SofaScore UTC 日 → canonical_date`，各源偏移规则写死一处。
- 迁移时：四张时序表中文键里的日期按转换表折算，与 team_id 拼成三元组。
- **主风险**：凌晨场跨日（北京 03:00 开赛 = 欧洲当地前一日）→ 必须用真实样本对拍（§8）。

---

## 8. 对拍集

- 以 **C-20260930-002 已登记的 d-1 案例**为基准集，验证日期换算方向正确。
- 补充样本：都灵 vs 乌迪内斯（review 键 `2026-10-13_Torino_Udinese` vs 历史键 `2026-10-12_都灵_乌迪内斯`，实测 d-1 容差命中 6 快照）。
- 5 场德甲（500 日期 10-16 / 竞彩北京日 10-17，C-109 归一案例）。

---

## 9. 兜底退出计划

- `resolve_matches_row` + `get_odds_timeline` 的 ±1 容差与名称回退，标注为 **"历史兼容层，新数据不应触发"**。
- 与 **2d 回退计数器**绑定：**P2 生效后 L1/L2 归零 → 可安全移除兜底层**；仍非零 → P2 有漏网，不得移除。

---

## 10. 未决边界（本轮全库取证后裁定）

> 原 4 条为"窗口前必须确认"；本轮经全库取证已裁定（1 条前提被推翻）。残留项单列"仍开放"。

| # | 原边界问题 | 裁定 | 取证依据 |
|---|---|---|---|
| **B1** | 写守卫 canonical 集来源：新建权威表 vs 复用 `fbref_match_mapping` | **用 P0 单一权威源 `team_names.py`**（已存在，C-20261014-096，docstring 声明"全库唯一允许定义球队别名的位置"）。**不复用 `fbref_match_mapping`**——它是**比赛级**映射且覆盖率仅 30%，不能当球队集合。⚠️ 同时修正提问口径：守卫断言的是"**两侧队名可否归一**"（球队级），**不是**"match_id 是否在白名单"（比赛级）——canonical_match_id 是**算出来的**，不是查出来的 | `team_names.py` 存在 + docstring；matches 有 fbref 映射 = 5,496/18,321 = **30.0%** |
| **B2** | 低级别联赛边界：fbref 未覆盖场次 → 拒写 or 降级 | **前提被推翻**：matches 仅含五大联赛（西甲 3887/意甲 3874/英超 3870/法甲 3549/德甲 3109）+ league=None 32 条，**不含低级别联赛**。故边界重定义为**按"队名可否归一"判定**：队名可归一 → **允许写入**（event_id 可为空）；队名无法归一（新队/拼写异常）→ **拒写 + 告警**。fbref 的 70% 未覆盖是"历史场次无 event_id"，**不是"低级别"**。league=None 的 32 条单独核查 | 联赛分布实测；fbref 30% 覆盖性质 |
| **B3** | canonical_date 是否绑定版本 | **不绑**。date 是**规则算出的值**、非持久标识 → 只需**规则模块版本化**（模块内 `VERSION` 常量）；**持久标识 `team_id` 才需版本化**（§2.1）。两者分开，勿混用同一套版本机制 | — |
| **B4** | `score_history` 补齐路径：桥表 vs 名称翻译 | **两级：桥表优先 → 名称翻译兜底**。桥表可覆盖 9,080/13,516 = **67.2%**；剩余 32.8% 走名称翻译（同通道3）；两级均失败 → **不入迁移、记遗留清单**（⚠️ **覆盖率门分母须锁定**，不得因不可桥行放宽门限） | `match_id_mapping` 实测 67.2%；`score_history` 列 = id/match_id/timestamp/score/odds（**无 `match_id_en`**） |

### 仍开放 → 本轮已裁定（2026-10-16）

| # | 项 | 裁定 | 理由 |
|---|---|---|---|
| **R1** | `score_history` 桶装分批粒度（85 万行，最大表） | **按日期窗（赛季）分批**，每桶独立覆盖率门 + 独立回滚 | 时序表天然按时间分区；按联赛会同桶跨赛季且单联赛桶仍巨大；日期窗回滚颗粒度最细 |
| **R2** | `teams` team_id 稳定化改造前是否需冻结快照 | **需要**：改造前先 `snapshot teams → teams_snapshot_pre_p2`（team_id / canonical_en / canonical_cn） | 改造瞬间若发生身份错配可回查基线；成本极低 |

### 窗口排序（C-108c 状态更新：已于 2026-10-19 执行）

> **C-108c 已执行**（2026-10-19，C-20261019-154/155）：`aggregate_team_history` 分母改 `Σw_avail` 落盘 + 全量重建 + 配套重训，窗口 A 六步全绿。change_log C-20261015-108c 定义行已更改为 ✅（G1 亮灯条件满足）。
> 故 **P2/P4 为下一窗口（窗口 B）**，G1(C-108c 结案 ✅)+G2(碰撞=0) 双绿后由 `window_b_readiness_check.py` 自动亮灯提醒，开窗仍人工决策。执行序：
> **窗口A = C-108c + 配套重训（已完成）→ 窗口B = P2/P4 + 配套重训**。

> 裁定后 §11 执行顺序补注：**B4 的"桥表优先"应在 ③ score_history 迁移前先跑一次桥表覆盖率实测**（`p2_p4_dryrun.py` 已内置），锁定 67.2% 与不可桥清单，作为该表覆盖率门的分母基线。

### G2 碰撞清零规则（C-20261020-166，窗口 B 前置清零）

> 窗口 B 点火前必须 G2=0。清零规则已执行验证（两轮：DELETE=2571 / UPDATE=156），复跑 G2=0 ✅。

| 表 | 清零规则 | 处置动作 |
|:---|:---|:---|
| matches | 逐对比较 actual_* 非空字段数，保留更全行，缺失字段 COALESCE 补入 | DELETE 劣势行 |
| model_predictions | 按 canonical 分组套级处理：保留 timestamp 较新整套；互补 prediction_type 改键合并（UPDATE match_id），重叠类型仅留新套 | DELETE 旧套 + UPDATE 互补行 |
| post_match_review | 保留 CN 新行（用户裁决：wdl_correct/pred_wdl 矛盾登记为观察项） | DELETE EN 旧行 |
| matches_archive | 保留 created_at 较新行 | DELETE 旧行 |
| ab_test_log | 复合主键 (experiment_id,unit_key,variant) 无冲突，直接改 match_id 为 canonical | UPDATE match_id |
| prematch_data_quality | 按 canonical 分组：保留 completeness+status 更优整组，或 generated_at 较新整组，删另一组全部行 | DELETE 劣势组全部行 |

**两个强制校验（干跑必须通过）：**
1. model_predictions 保留套 prediction_type 覆盖 ≥ 两套并集——互补行改键合并不删除
2. ab_test_log 复合主键无冲突——冲突行进人工清单

**数据质量观察项**：post_match_review 埃弗顿_切尔西场 `pred_wdl=None` 但 `wdl_correct=1`（EN 旧行），违反 C-065/C-068 口径约定（无预测时 wdl_correct 应 NULL）。裁决保留 CN 新行（wdl_correct=0），矛盾登记为观察项，不静默接受。

### 预注册项（C-20261020-167）

**① 9,114 排除清单的长期处置**：
迁移脚本 `p2_p4_migrate.py` 构建全局映射时，23,416 个 CN 键中 14,302 可映射→EN canonical，9,114 排除（`normalize_team_name` 对历史/降级队名返回原值，非 339 行而是 9,114 去重键）。排除清单 = 旧键保留，不强制迁移。**台账写死**：迁移后这 9,114 条仍走 CN 旧键，是否/何时手工补映射（补 `team_names.py` canonical 表）排窗口 C 准备批。

**② B 版模型边界登记**（窗口 B/C 点火**必做项**，C-20261028-235 强化为必做 + SSOT 接线）：
重训落地即登记——①`scripts/model_anchors.py` 写入 `B_VERSION_TS`（锚点 SSOT，批 3 训练链
自动写入，禁止手工臆填；写入时同步扩展 `segment_of` 出 B 版段）；②`wdl_bias_monitor_log.md`
记 B 版 ts 分段；③影子线 jsonl 按 A/B 版分层读（shadow_jsonl_eval / tg_calibration_shadow_eval
已具备 S0~S3 代际分层表，C-235）。fresh-150/C-013/Plan 3 池子再划一段，12 月裁决按 A/B 版分层出结论。

### 迁移夜任务闸门（C-20261020-168，A+ 方案）

> **起因**：`check_chains_stopped` 是**点火时刻一次性检查**（psutil cmdline 子串），**不是窗口锁**。迁移 23:30→~02:00，期间任何新启动的写库任务门禁拦不住。故改为"迁移窗口内禁用全部写库计划任务 + 逐项验证 Disabled"。

**① 迁移窗口内禁用清单（已执行，2026-10-20 20:57~21:00 实测）**

| 计划任务 | 原触发 | 写库对象 | 风险 |
|---|---|---|---|
| `TraeCode_ReportRegen_2330` | 每日 23:30 | prematch_data_quality | 撞点火同一分钟 |
| `SoccerModel_PostMatchReview` | 每小时 :00 | post_match_review / matches | 23:00/00:00/01:00 全在窗口内 |
| `SoccerModel_TrainOrchestrator` | 每日 02:30 | 模型产物 | 验收后 30 分钟自动重训，破坏"只迁移不重训" |
| `SoccerModel_P1BShadow` | 每日 13:00 | p1b cursor | B4 正在重映射其 cursor，防止半路覆盖 |
| `T005v3_AutoRetrain` | 每日 08:00 | 模型产物 | 防明早自动重训 |
| `SportteryLiveCollector` | **每 2 小时** | wdl/handicap/total_goals/**score_history** | **22:05/00:05/02:05 直写四张迁移核心表**（本次全量排查新发现，A+ 清单外的第 6 项） |

> 排查方法：`Get-ScheduledTask` 全量过滤 `State -ne Disabled` 且 `Actions` 含 `zuqiu` 路径，再逐个读 `Triggers.Repetition.Interval`，凡 `PT2H` 之类的重复触发器一律禁用——不能只看任务名。
> 排除项：`EdgeCDP-AliveCheck/Keepalive`（仅浏览器）、`FiveLeagues_DB_Backup`（03:00，验收后）、`ConceptDrift/ReliabilityGate/P0ELiveTrial`（明早 08:30 后）、`FiveLeagues_PM2_Startup`（登录触发）、`TraeCode_PrematchReport_2030`（22:50 链停时一并 Disable）。pm2 daemon 实测空载（无子进程）。

**② 恢复条件（写死）**

```
三绿验收（census 对拍 + G2=0 + 孤儿 sweep）→ 明早 12:04 午间批首跑观察 → 按用途时间恢复
```

| 任务 | 恢复时点 |
|---|---|
| `SoccerModel_PostMatchReview` | 02:00 三绿验收后立即（消化积压） |
| `SoccerModel_P1BShadow` | 02:00 三绿验收后立即 |
| `TraeCode_PrematchReport_2030` / `TraeCode_ReportRegen_2330` | **10-21 19:00 前**（给迁移后第一晚 20:30 链当安全网） |
| `SportteryLiveCollector` | 10-21 首跑观察通过后（勿在午间批前恢复，避免污染 B3 live 复核） |
| `SoccerModel_TrainOrchestrator` / `T005v3_AutoRetrain` | **下一自然重训窗口**（与 B 版重训同日恢复） |

**③ 迁移后首跑观察清单（10-21 12:04 午间批 + 20:30 链）**
1. chain exit=0
2. 抽查一场特征值 vs 迁移前一致（B3 的 live 复核）
3. 影子 jsonl 新行使用 EN canonical 键
4. report 文件 ↔ DB 行 join 正常（`reconcile_match_reports.py`）

**④ 台账口径（写死）**
- **迁移日（10-20/21）≠ B 版模型日**。版本边界 = **重训落地日期**，不是迁移日期。
- 迁移后、重训前，在跑模型仍为 **A 版**；此段影子线与预测均按 A 版归档。
- 重训推迟挂账：下一自然重训窗口随行执行（连同准备批 C-156 阶段3 meta 接线 + Elo 时间线），届时登记 B 版边界。

### 迁移夜执行记录（C-20261020-169，2026-10-20 实施完毕）

> **结论：P4 数据迁移完成并三绿验收通过（提前于 22:30，非原定 02:00）。只迁移不重训，A 版模型在新键库上继续服务。**

**执行时间线（实际，较原定时序提前）**：
- 20:57~21:00 禁用 6 项写库计划任务（A+ 清单；后补第 7 项 PrematchReport_2030）
- 21:28 20:30 链自然收尾（exit=0，14 步全绿，早于 22:50 预期 80 分钟）
- 21:34 用户拍板"立即提前点火"→ 21:40 手工备份（checkpoint TRUNCATE + 文件级 1723MB）
- 21:45 dry-run 复核 → **发现今晚链新增 4 对 matches 碰撞**（20:00-21:28 采集写 CN 桩 + 预测写 EN 行）→ 按 C-166 matches 规则处置：保留 EN 更全行（league 已填 + 承载当晚 115 条预测子行/场），DELETE 4 条 CN 空桩（id 27567-27570）→ G2 复扫=0
- 21:47 点火第 1 轮 → **失败：`too many SQL variables`**（CASE 2×+IN 1× 每批 15 万占位符 > SQLite 32,766 上限）→ batch_size 50,000→10,000 + 修 total_changes 累计值 bug（改 delta 计算）。失败发生在首条 UPDATE 绑定阶段，库零改动
- 22:00 点火第 2 轮 → **失败：wdl_history UNIQUE(match_id,timestamp) 冲突**——G2 键级预检探不到的**批内合并碰撞**（同一队伍两个 CN 别名键 → 同一 canonical，同时间戳快照双写）。此轮 matches 表 3,841 行已成功改名后才失败（wdl 首批语句级回滚，零提交）
- 22:05~22:10 新增 ④-0 **UNIQUE 批内合并碰撞预检**（泛化读各表 UNIQUE 索引元组，分组映射）——两轮修正（排除主键列再比 payload；修 payload 下标错位 bug）后 dry-run 定量：
  - wdl 271 组 / tg 221 / score 4,704（UNIQUE 含 score 列）/ hcp 282 / odds_grid 10，model_predictions 与 lineups 为 0（索引错位期伪影）
  - 126 行 payload 不一致→逐列取证定性：**106 行仅 match_id_en 差异**（保留 en 已填行）；**10 组 odds_grid 为赛后回填污染**（2026-07 回填快照 vs 2025-08 赛前实时快照同桶冲突，保留窗口内较早快照，防泄漏）
  - 规则落码后人工清单归零，待删 5,594 行全可自动去重，逐条落审计 `reports/p2p4_unique_conflicts.md`
- 22:11 点火第 3 轮 → **成功**：④-0 去重 5,594 行 → ④ 13 子表 + sofascore 共 **634,905 行更新** → ③ B4 重映射 6 个影子 jsonl（每个 changed=24）+ 4 个 p1b cursor（英超/德甲/法甲 remapped）→ ⑤ census 14 表 diff=0 全绿 → G2=0
- 22:15 ⑥ 孤儿复扫报 ❌（29,382 键）→ **用备份库对拍定论：误报**（见下）
- 22:20 三绿验收通过（census ✅ G2 ✅ 孤儿零新增 ✅），孤儿门语义修正（C-20261020-169）

**孤儿门误报分析（备份库对拍）**：
- 孤儿 DISTINCT 键总数 53,715（迁移前）→ 29,382（迁移后），**净修复 24,333**，无任何表上升——若迁移拆散对齐对必有表上升，实际没有
- 大幅下降项（archive −3,225 / odds_grid −3,945 / 时序表各 −4,1xx）= G2 清零产生的 30,277 行孤儿经映射**重新对齐**回 canonical（B2 预注册预期）
- "新增键"全为**改名后的旧孤儿**（2016-2019 赛季覆盖缺口行从 CN 键改挂 EN 键，同一批行）
- 残留 3,638 行 CN"孤儿"= 排除键（沃尔夫斯堡_不伦瑞克等降级附加赛）→ matches 从未收录 → 迁移前即孤儿，**非断链**
- 形式化保证：迁移重命名一切存在于任何表的可映射键 → 残留 CN 键必为排除键 → 要么 matches 有同名 CN 行（对齐），要么从未存在（存量孤儿）
- **门语义修正**：孤儿门从 `==0` 改为 `≤ 迁移前基线`（迁移不新建 matches 行，存量覆盖缺口不可能归零）；基线在 ④-0 后捕获

**两个脚本 bug 修复记录（execute 路径首次真实运行暴露，dry-run 覆盖不到）**：
1. `execute_migration` batch 占位符 3×batch 超 SQLite 32,766 上限 → batch_size=10,000（上限注释已写死）
2. `conn.total_changes` 为连接级累计值，直接累加导致行数统计虚增 → 改 delta

**映射规模说明**：14,302（预注册 dry-run）→ 14,179（第 3 轮实际）差 123 = 第 2 轮已改名 matches 的"仅存在于 matches"键从 all_cn 消失，两轮映射同源同优先级，确定性一致，无对齐风险。

**B4 重映射验证**：11 个文件残留 CN 键抽查——可映射残留全部为 0；余下 32 个 CN 键均为预注册排除项（设计内保留）。

**迁移后键空间终态**：matches CN 9,077/EN 9,267；wdl 29,041/32,698；score 352,296/499,206；model_predictions 375,825/254,270；odds_grid 60,456/28,167；sofascore 6,804/12,858（CN 侧均为排除键行，登记于 C-167 ①，排窗口 C 补映射）。sofascore JOIN matches 命中 16,047/19,662（未命中 = 排除键/覆盖缺口）。

**遗留观察项（不阻塞验收）**：
- post_match_review 保留的 CN 新行 wdl_correct/pred_wdl 矛盾（C-166 观察项）随迁移键改写为 EN，观察项继续有效
- model_predictions 仅 1,816 行更新（其 CN 键多为排除键/旧赛季），B 版重训前如需全量 EN 覆盖需在窗口 C 补映射——**不视为迁移缺陷**（映射按预注册优先级穷尽）

**回滚资产**（保留至 B 版重训落地后清理）：
- `backups/odds.db.pre_p2p4_migration_20261020_221052.bak`（第 3 轮点火前全量）
- `backups/odds.db.pre_p2p4_night_20261020_214*.bak`（提前点火前手工备份）
- `backups/odds.db.pre_g2clear_20261020_180829.bak`（G2 清零前）
- 迁移报告 `reports/p2p4_migration_20261020_221052.json` + 碰撞审计 `reports/p2p4_unique_conflicts.md`
  - ⚠️ **2026-12-17 复核：迁移报告 JSON 已不存在**（碰撞审计 833KB 仍在）。若需追溯迁移明细，只能依据 §10 的行为记录与备份库对拍，无法直接取原始报告。

---

> ⚠️ **本节原为 §10.9 / §10.10，2026-12-17 拆出为独立章节 §13「P2 代价与验收指标」**（§10 原为「未决边界」，证据持续累积后已过载）。



## 11. 窗口内执行顺序（P4 ✅ 已执行 / P2 ❌ 待执行）

> **实际状态（2026-12-17 复核）**：P4 主体（原 ③~⑦）已于 2026-10-20 完成并通过三绿验收；`①` 备份仍在（3 份 1.8GB）但迁移报告 JSON 已丢失。**P2 主体（②、写守卫、⑧ 重训）仍全部未做。**
>
> **本轮备料已完成三项（冻结期内、零交付影响）**：
> - **G2 语义修正**（C-20261217-002）：拆为 **G2a 存量**（开窗门，=0 ✅）与 **G2b 新增**（P2 验收门，=110），解除「等碰撞归零才能做 P2」的死锁 → 详见 **§13.1**
> - **P2 缺席代价量化**（C-20261217-016）：身份键误判致 **28.2%** 场次被误判「500 数据缺失」，已做下游兜底；`_fid_source="team_date"` 占比可作 P2 效果的第二个观测指标 → 详见 **§13.2**
> - **P2a 观测层**（C-20261217-003）：`scripts/identity_guard.py` 已挂在两个链上写入函数，**warn-only**，不改键、不拦截、不改返回值
> - **P2 备料设计稿**（C-20261217-004）：`docs/P2_写守卫与team_id稳定化_设计稿_20261217.md` —— 写守卫 L0/L1/L2 三层、team_id「冻结现状 + 只追加」、存量 110 键正规化、验收口径、风险与回滚
>
> **窗口 C 权威执行序（以设计稿 §6 为准，本节仅摘要）**：

```
① teams_snapshot_pre_p2 快照（R2 裁定，先做）
② team_id 稳定化：去掉 DELETE FROM teams、改 INSERT OR IGNORE、新队取 max+1、canonical_cn 降为可变属性
③ 写守卫 L1 上线（TRAE_IDENTITY_GUARD_MODE=rewrite；L2 拒写待裁决，默认不启用）
④ 观察 3~7 天：G2b 是否停增（P2a 计数 + logs/identity_guard_violations.jsonl）
⑤ 存量 110 键正规化（改键合并、逐条审计；禁止 C-166 式 DELETE 清零）
⑥ 验收：G2b=0（连续 7 天）+ 存量=0 + L1/L2 归零 + 快照 166 行一致
⑦ 配套重训 + 登记 B_VERSION_TS（本次已改键，必须重训）
⑧ 兜底层（±1 容差/名称回退）暂不移除，待 L1/L2 归零后另议
```

> **P4 已完成、切勿重跑**：原 §11 的 ③严格门迁移 / ④`model_predictions` 迁移 / ⑤宽松门迁移 / ⑥覆盖率硬门 / ⑦fallback 复跑（2026-10-20 三绿验收）。
> **三项待裁决**见设计稿 §8：L2 拒写是否启用、`docs/fallback_counter_log.md` 是否窗口 C 前补挂、`odds_timing.db` 是否纳入同口径治理。

## 12. 回滚预案

- 任一阶段覆盖率下降 / 断言失败 / 碰撞未清零 → **该阶段事务 ROLLBACK**，保留前一阶段成果。
- 整库级失败 → 从 `backups/` 文件级备份还原。
- 回滚后必查：`fallback_counter_summary` L3 是否异常上升（兜底层是否被误伤）。

---

## 13. P2 代价与验收指标（证据档案）

> **本章由来**：原 §10「未决边界」在 2026-12-17 持续累积证据后过载，故把证据类内容整体迁出，独立成章。
> §10 保留边界裁定（B1~B4 / R1~R2）与历史执行记录；**证据、代价量化、验收指标一律记在此处**。后续新增同类内容请追加到本章，不要再塞回 §10。

### 13.1 G2 闸门语义修正（C-20261217-002，2026-12-17）

> **起因**：P4 完成后 G2「碰撞 = 0」长期不达标（当前 2,998 行），阻塞窗口 B；而窗口 B 承载的正是能消除碰撞的 P2 —— 形成死锁。本轮做了归因实测，确认**门本身定义有问题**。

#### 归因实测（只读，`%TEMP%\g2_attrib2.py`）

| 表 | 存量（≤2026-10-20） | 新增（>2026-10-20） | 官方 G2（行数口径） |
|---|---:|---:|---:|
| matches | **0** | 40 | 40 |
| model_predictions | **0** | 40 | 2,889 |
| ab_test_log | **0** | 17 | 34 |
| prematch_data_quality | **0** | 5 | 27 |
| sofascore_post_match_cache | **0** | 8 | 8 |
| **合计** | **0** | **110 键** | **2,998 行** |

**三条关键结论**：

1. **存量碰撞 = 0**（五表无一例外）→ 旧 G2 从未在衡量"P4 收尾是否干净"，它衡量的 100% 是"P2 还没做"。
2. 碰撞日期高度集中（`2026-10-31` / `2026-12-05` / `2026-12-08` / `2026-12-12`）→ 是**逐批新增比赛在双写**，非弥散老数据。机制即 §10 迁移夜已记录的「采集写 CN 桩 + 预测写 EN 行」。
3. 近期 CN 键**全部可归一**（`不可归一=0`）→ 不属 C-167 ① 的 9,114 排除清单，是"本可避免"的噪音。

#### 修正内容

`scripts/window_b_readiness_check.py` 的 G2 拆为两道门（`check_collisions_by_era()`）：

| 门 | 定义 | 作用 | 当前 |
|---|---|---|---|
| **G2a 存量碰撞** | 迁移日**及以前**生成的碰撞键 | **开窗门**（P4 收尾质量） | **0 ✅** |
| **G2b 新增碰撞** | 迁移日**之后**生成的碰撞键 | **P2 验收门**（写守卫是否生效） | **110 ❌** |
| G2 合计 | 行数口径，仅参考 | 观察项 | 2,998 |

判定改为 `ready = G1 and G2a == 0`。理由：P2 是**代码变更**，不会因库里碰撞多而变得更危险；把"待办"当"前置"，等于要求问题自己先消失。

#### 修正后状态

```
G1  C-108c 已结案            ✅
G2a 存量碰撞 = 0（开窗门）    ✅  0
G2b 新增碰撞 = 0（P2 验收）   ❌  110 键
```

**结论：开窗门已满足（🟢）**，但窗口内必须完成两件事才算 P2 验收通过：① 写守卫上线使 G2b 归零；② 存量 110 键在窗口内一并正规化（不得再用 C-166 式 DELETE 了事）。

#### 不可再做的事

**不要重复 C-166 式 DELETE 清零**：10-20 删 2,571 行清到 0，一个多月后又长回 2,998。每次清零删的都是真实行（`model_predictions` 为预测-of-record），治标且有害。

### 13.2 P2 缺席的实际代价：身份键误判污染归因结论（C-20261217-016，2026-12-17）

> **这是"P2 没做"造成的第三个可量化后果**（前两个：G2b 新增碰撞 110 键、Elo 中文名退化）。
> 与碰撞不同，它**不写库、不产新键**，但会**把"查不到"写成"没有"**，污染对模型不准原因的判断。

#### 现象（用户发现的自相矛盾）

| 来源 | 说法 |
|---|---|
| 赛后复盘 `docs/post_match/20261215/英超_赫尔城_vs_热刺_复盘.md` | 「数据缺失归因 **41.7%**：500.com 百家欧指 `odds500_match` **无该场映射**；500.com 投注分析无采集记录」 |
| 赛前报告 `docs/prematch_reports/20261215/英超_2026-12-15_赫尔城_vs_热刺.md` §八/§九 | 57 家公司、30 行明细、必发成交 189 万、庄家盈亏 −799,269 —— **数据齐全** |

#### 根因（键身份，不是数据缺失）

`odds500_match` 的键是**英文全名**：`2026-12-15_Hull City_Tottenham Hotspur`（fid=1420500）。
复盘归因用 `matches` 的**中文键** `2026-12-15_赫尔城_热刺` 做 `WHERE match_id=?` 精确等值 → **0 行** → `fid=None` → 判「无映射」。

实测：中文键 0 行；英文简称 `..._Hull City_Tottenham` 也 0 行（真键是 `Tottenham Hotspur`）。

#### 影响面（近一季 matches，n=1,200）

| 匹配类型 | 场次 | 占比 |
|---|---:|---:|
| 精确命中 | 847 | 70.6% |
| **仅靠队名+日期回退命中** | **339** | **28.2%** ← 此前全被误判为「500 缺失」 |
| 两级均未命中 | 14 | 1.2% |

#### 已做的下游兜底（C-20261217-016）

`attribution_engine._find_500_fid` 改两级：① 精确等值（原行为不变）② 队名（中/英）+ 日期 0/−1/+1 回退（命中来源记 `_fid_source`，可追溯）。利用 `odds500_match` 自带的 `home_team_cn/away_team_cn` 四列，**无需新增映射资产**。

#### 与 P2 的关系（重要，防误判）

| 项 | 说明 |
|---|---|
| 性质 | **下游兜底，不是治本** |
| 不替代 P2 | P2 治的是**写入端**产生混存键；本修复只是让**读取端**多一条回退路径 |
| 不回改历史 | 已出复盘报告的 41.7% 不重算（事实留痕） |
| 验收观察指标② | P2 上线后，`_fid_source="team_date"` 的占比应**逐步下降**（与 G2b 并列） |

> ⚠️ 这条也说明：**P2 缺席的代价不只是"碰撞数字变多"，还包括"所有按 match_id 反查英文键表的下游模块都会静默失效"**。已发现的三处：Elo 查表（G19）、500 映射（本条）、归因引擎其它维度（未穷举）。
