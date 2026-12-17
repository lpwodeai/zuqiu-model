# M0-3 TG 先验断供审计报告

> 任务：定位 M0-2 证实的"生产 λ 三档钉死"中 75%（9 月 100%）TG 先验断供的根因；Plan 3（C-042，bisect λ 分割 `_total_locked`）前置条件
> 审计窗：2026-08-16 ~ 2026-10-13（matches 按 match_date 落窗，五大联赛 n=298）
> 性质：**只读审计**，不改任何代码/配置/数据，不登记 change_log；临时脚本已删除
> 生成：2026-10-13

---

## 〇、TL;DR（一句话根因）

**断供根因 = 「有数据、桥不上」：落库/回测链 `score_prediction_module.analyze_match_score` 用 matches 的英文 SofaScore 全名 match_id 直接等值查询中文键的 `total_goals_history`（`scripts/score_prediction_module.py:258`），26/27 赛季命中率实测 0/298（0.0%）——既不走 `match_id_en` 桥，也不走 `build_match_alignment` 四通道（通道3 可达 87.9%）；TG 采集从未停更（最新快照 2026-10-12 21:33）。**

---

## 一、六问逐答

### Q1 断点定位：Stage2 TG 先验查询用哪个键？

**答：用 matches.match_id 原值等值直查，零桥接。**

生产/落库 λ 链（产出 2.60 钉死行的链路）：

```
backfill_t006_score_persistence.py（或历史批次）
  → score_prediction_module.run_full_score_backtest(persist=True)      # :384
  → analyze_match_score(match_id)                                       # :234
      ├─ total_goals_history WHERE match_id = ?        # :258 ★断点：英文 mid 直查中文键表
      ├─ wdl_history / handicap_history 同口径直查      # :248/:253（同病）
      └─ load_production_wdl_probs（model_predictions） # :212
  → predict_score_distribution(tg_history=[])                           # :115
  → predict_score_distribution_v5(wdl, total_goals_expected=None)       # t006_score_predictor_v5.py:246
  → total = 2.6（默认）→ solve_lambda_core → λ_sum = 2.60 落库
```

- **键**：`matches.match_id`（26/27 赛季 = UTC 日期 + SofaScore 英文全名，DATA-015/C-090），直接 `=` 查询 `total_goals_history.match_id`（竞采写入，26/27 = 中文格式 `{date}_{中文主}_{中文客}`，DATA-011）。
- **是否走 match_id_en 桥**：否。`:258` 是裸 `WHERE match_id = ?`，未引用 `match_id_en` 列、未查 `match_id_mapping` 桥表。
- **是否走 build_match_alignment 通道3**：否。全函数无 import/call `build_match_alignment`（FEAT-010「禁止自定义单通道 JOIN」在该模块被违反）。
- **实测**：窗口 298 场，该直查口径命中 **0（0.0%）**；同批数据经四通道对齐可达 **262（87.9%）**（通道分布：通道2=46，通道3=216，不可达=36）。结论即任务假设的"有数据、桥不上"。

旁证（同一断点的历史形态）：2.80 档（WDL 缺失回退）与 2.60 档同批写入（2026-09-09 09:55 批、10-06 12:11 批）——`wdl_history` 同 CN 键、同直查（`:248`），`load_production_wdl_probs` 当时亦无行 → `predict_score_distribution:159-173` v4 回退 λ=(1.54,1.26)。

### Q2 2.60 钉死常数出处

**答：硬编码字面量，非 config。**

- `scripts/t006_score_predictor_v5.py:255`：`total = 2.6`（`predict_score_distribution_v5` 函数体内字面量）。
- 同文件 `:257`：`total = 0.5 * 2.6 + 0.5 * min(4.5, max(2.0, float(total_goals_expected)))`——设计性 0.5×2.6 收缩，把有 TG 信号场也往 2.6 拉（3.55 = 0.5×2.6+0.5×4.5 顶格的出处）。
- 回测代码内复刻：`:386`、`:570`（`total = 2.6`）；v4 回退常数 2.8 在 `score_prediction_module.py:15/161-162` 与 `t006:374`。
- config.yaml 核查：无 score λ total 默认值；`lambda_boost_grid: [..., 2.6, ...]`（:64，搜索网格，无关）、`avg_total_goals: 2.43~3.24`（:373-413，联赛统计口径，非默认先验）。**2.6 是纯代码常量，改 config 无效。**

### Q3 TG 预测器是否同病？——两条 λ/供给路径对照

**答：不同病。T-004 TG 模块三路供给全部走桥，窗口可达 87.9%；病的只有 Score 落库链的单通道直查。**

```
路径A（Score 落库/回测链，病）：
  total_goals_history(中文键) ──X 直等号(英文键,0%)──> analyze_match_score → tg_expected=None
                                                        → total=2.6 → λ 钉死 → model_predictions(Lambda/score grid)

路径B（Score 日常 serving 链，健康，10 月 E[g]≈3.02）：
  generate_unified_report.find_sporttery_match_id / find_any_sporttery_match_id   # :488-544
    （_normalize_team_for_wdl 4级模糊 + LIKE %_{中文主}_{中文客} + 日期±3 容差）
  → build_sporttery_odds 取 total_goals_history 中文行                            # :592-604
  → odds_data["tg_odds"] → predict_score_v5.tg_implied_expected（正确去水，clamp[1.5,4.5]，无0.5收缩）
    # t006_score_predictor_v5.py:136-149,192-195；TG 缺失即 ValueError（C-027 契约，不静默兜底）

路径C（T-004 TG 预测器，健康）：
  训练/回测特征：tg_features.py:46,93 → build_match_alignment 四通道（含通道3）→ 87.9% 供给
  生产 serving：同路径B的 odds_data（同一 build_sporttery_odds 供给）
  市场基准侧：market_benchmark_tg（C-20261005-009④）经 team_mapping EN→CN 直读 total_goals_history
```

含义：修 Score 链断点不影响 TG 模块现有供给；但修复使 Score 链恢复 TG 先验后，λ 链（市场信号）与 T-004（唯一正信号模块）将首次在同一信息集上可比较/可组合，修复价值不止 Top1。

### Q4 断供场次分布对照：「数据在但桥断」vs「真没采」

**答：总体是「数据在但桥断」。** TG 采集未停（窗口内中文键 distinct 场次：8 月 120 / 9 月 231 / 10 月 43；最新快照 2026-10-12 21:33）；直查口径 0/298，四通道 262/298。

月 × 联赛覆盖率矩阵（n / 直查命中[=analyze_match_score 口径] / 四通道可达）：

| 月 | 联赛 | n | 直查 | 四通道 | 覆盖率 |
|---|---|---:|---:|---:|---:|
| 2026-08 | 德甲 | 9 | 0 | 7 | 77.8% |
| 2026-08 | 意甲 | 18 | 0 | 18 | 100.0% |
| 2026-08 | 法甲 | 18 | 0 | 10 | 55.6% |
| 2026-08 | 英超 | 19 | 0 | 17 | 89.5% |
| 2026-08 | 西甲 | 28 | 0 | 28 | 100.0% |
| 2026-09 | 德甲 | 27 | 0 | 21 | 77.8% |
| 2026-09 | 意甲 | 32 | 0 | 32 | 100.0% |
| 2026-09 | 法甲 | 25 | 0 | 19 | 76.0% |
| 2026-09 | 英超 | 31 | 0 | 28 | 90.3% |
| 2026-09 | 西甲 | 42 | 0 | 42 | 100.0% |
| 2026-10 | 德甲 | 9 | 0 | 7 | 77.8% |
| 2026-10 | 意甲 | 10 | 0 | 10 | 100.0% |
| 2026-10 | 法甲 | 9 | 0 | 5 | 55.6% |
| 2026-10 | 英超 | 10 | 0 | 9 | 90.0% |
| 2026-10 | 西甲 | 11 | 0 | 9 | 81.8% |
| **合计** | | **298** | **0 (0.0%)** | **262** | **87.9%** |

不可达 36 场精确归因（逐场核对中文键行）：
- **真没采 24 场**：同日±1 无对应中文 tgh 行（竞彩未开该场 TG 盘）。其中 Brighton & Hove Albion 相关 6 场全灭（库内「布赖顿/布莱顿」0 行——采集侧系统性缺口，值得另案核查采集器过滤）；法甲早轮/小对阵 14 场；其余零星。
- **桥断（译名表缺口）10 场**：全部是帕德博恩（库内 6 行中文键）/埃沃斯堡（6 行，含写入变体「埃尔沃斯堡」）相关——`feature_utils.TEAM_NAME_MAP` 无 `SC Paderborn 07`/`SV 07 Elversberg` 英文键（`export_team_name_map.build_export_maps` 只从英文键建 cn→en，中文别名链无英文锚可挂），通道3 无法译名。注：这批 matches 行挂「德甲」标签但含德乙队，疑为德国杯场次标签口径问题（另案）。
- **桥断（重复行歧义被拒）2 场**：`2026-10-10_Málaga CF_Espanyol` 与 `2026-10-10_Malaga_Espanyol` 重复行（DATA-015 所述残留污染源），中文行 `2026-10-09_马拉加_西班牙人` 同时候选两者 → 通道3 唯一候选守卫正确拒绝（守卫在工作，属漏配非错配）。

对 M0-2 的修正：M0-2 表述为「预测时点的供给断档」——本审计证实**当前库内四通道口径 9 月可达 90%+（129 场钉死场中 112 通道3 + 部分通道2）**，钉死批次（09-09/10-06 回灌）执行时数据已在库，断在查询侧单通道，而非采集时点。

### Q5 三档 λ 与场次属性交叉（修复后回测分桶基线）

`model_predictions`（model_name=`t006_score_predictor_v5`，Lambda_home+away 同场配对，窗口内）：

| λ_sum | 机制 | 写入批次（MIN(ts)） | 8月德甲 | 8月意甲 | 8月法甲 | 8月英超 | 8月西甲 | 9月德甲 | 9月意甲 | 9月法甲 | 9月英超 | 9月西甲 | 合计 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2.60 | TG 先验断供→默认 2.6 | 09-09 09:55 / 10-06 12:11 | 3 | 7 | 8 | 6 | 6 | 21 | 30 | 19 | 24 | 35 | **159** |
| 2.80 | WDL 缺失→v4 回退 (1.54,1.26) | 09-09 09:30 / 10-06 12:10 | 0 | 0 | 8 | 9 | 19 | 0 | 0 | 0 | 0 | 2 | **38** |
| 3.55 | tg_expected=Σg×原始赔率 bug→顶格 | 09-09 09:55（单批 3 秒） | 0 | 10 | 1 | 1 | 2 | 0 | 0 | 0 | 0 | 0 | **14** |
| 268.00 | 腐败行（Inter_Monza，M0-2 已剔） | 09-09 09:55 | 0 | 1 | 0 | 0 | 0 | | | | | | 1 |

- 2.60 档 159 场当前 TG 四通道可达 142（通道3=112、通道2=30、不可达 17）——修复后回测的主受益桶；9 月 129 场占比 81%。
- 3.55 档 14 场（全部 09-09 单批写入；意甲 08-23~25 轮次为主 + 08-29 四场）：当时这些场 TG 可直查命中（中文键时代/迁移前状态），bug 顶格；当前其 match_id 已统一英文（直查 0%），该行保存的是历史写入口径的化石。确切写入上下文（迁移前中文键落库后被 C-090 统一改键）为一致性推断，未逐行核对迁移脚本——不影响修复方向。
- 非窗口历史赛季（中文键时代）Lambda 行另有两座大山：2.80×5015、3.55×8911，及 λ_sum 145~440 的极端值若干（v4 回退与同一 tg_expected bug 在中文键赛季的全量发作；极端值来自更早期其他写入口径，超出本审计范围）。**历史回测若复用这些行须整体重算。**

### Q6 通道3译名兜底误配风险评估

**答：抽查 30 场映射 0 错配；结构性失败模式是「漏配」（守卫拒绝），不是「错配」；译名表未停更但有德乙队缺口。**

- **映射依据**：`feature_utils.TEAM_NAME_MAP`（约 190 条硬编码，`feature_utils.py:21-162`）→ `export_team_name_map.build_export_maps()` 归一（NFKD 去重音/剔标点/小写，英文键取较短者）得 cn→en/en→cn；通道3 匹配条件（`feature_utils.py:2415-2436`）：中文 match_id 拆日期+双队名 → ①canon 等值（`normalize_team_name` 中文归一 ↔ matches 官方名 `_official_canon`）或 ②译名 token 被官方名 token 覆盖（等值/前缀/编辑距离≤2，限长≥5 token）；日期窗 ±1 天；**唯一候选才落映射**。
- **译名表维护状态**：未停更。26/27 升班马齐（桑德兰/利兹/伯恩利、莱万特/埃尔切/奥维耶多、萨索洛/比萨、汉堡/科隆、洛里昂/巴黎FC/梅斯），且含 2026-27 R3 短名补全段（`:74-79` 拉科鲁尼亚/马拉加/桑坦德竞技）。缺口：德乙队（帕德博恩、埃沃斯堡/埃尔沃斯堡）无英文键——Q4 的 10 场桥断。
- **抽查**：窗口内通道3 映射 325 条（→216 个唯一目标场；多中文变体行共映一场，如「布伦特福德_托特纳姆热刺」与「布伦特福德_热刺」同映 `Brentford_Tottenham Hotspur`——写入侧双口径，对齐侧无害）。按日期序抽前 30 场逐队对照译名 vs 官方名：**30/30 正确，误配率 0/30**。唯一标记项 `西班牙人→espanol`（官方 Espanyol）系 build_export_maps 取较短英文名所致，通道3 自身的编辑距离≤2 规则（`_edit2`，len≥5）实际接受，映射结果正确——属译名表良性歧义，非错配。
- **残余错配风险点**（启用通道3 前须知）：
  1. 唯一候选守卫在 matches 有重复行（Málaga 案）时拒绝映射——保守方向正确，代价是漏配；
  2. ±1 天日期窗 + 双队约束下，同日同队不同赛事（联赛/杯赛）理论可撞车，五大联赛窗内未观测到实例；
  3. 中文写入侧变体持续分叉（如「云达不来梅/云达不莱梅」「埃尔沃斯堡/埃沃斯堡」同日双行），当前均被别名链吸收，但依赖人工维护——建议修复时顺手把帕德博恩/埃沃斯堡英文键补上；
  4. 与 C-20261005-011「莱切 vs 莱斯特城」类同名歧义：通道3 走 canon 等值 + matches 权威键，不受该歧义影响（两队在 TEAM_NAME_MAP 中分别映射 Lecce/Leicester City）。

**风险结论：启用通道3 的错配风险低（抽样 0/30 + 守卫保守），2.60 钉死（保守错误）换成通道3 漏配残存（仍回退 2.6）是可接受的；真正要防的是绕过唯一候选守卫或放宽日期窗的"提覆盖率"冲动。**

---

## 二、修复方向建议（审计结论，非实施方案）

1. **首选：桥接上 build_match_alignment 四通道**——把 `score_prediction_module.analyze_match_score` 的三张时序表查询（`:248/:253/:258`）从裸 `=` 改为先经 `build_match_alignment(conn, table)` 解析（或复用 serving 链的 `find_sporttery_match_id`/`find_any_sporttery_match_id` 模糊桥，口径与日常链统一，见 Q3 路径B）。预期 TG 先验供给 0%→87.9%，λ_sum 从 2.60 钉死回到市场水平（M0-2 估计 E[g]→2.95~3.0）；同时治愈同断点的 2.80 档（wdl_history 同桥）。
   - 附随必做：修 `score_prediction_module.py:151-157` Σg×原始赔率 bug（改 1/odds 去水），否则桥通后 14 场型 3.55 会批量重演；复核 `t006:257` 0.5×2.6 收缩。
   - 译名表补 `SC Paderborn 07`/`SV 07 Elversberg`（+「埃尔沃斯堡」已在别名链）英文键，消掉 10 场桥断漏配。
2. **次选/并行：match_id_en 回填根治**——C-20261005-009 回填仅 18% 因 team_name_map.json 队名格式缺口；通道2 当前贡献 46 场，若译名表格式对齐可提升，但边际价值低于方案1（通道3 已覆盖其大部）。
3. **真没采的 24 场**（Brighton 系 6 + 法甲小对阵 14 + 零星）：属采集/竞彩开盘缺口，桥修不好；Brighton 系统性 0 行建议另案核查采集器。
4. **对 Plan 3（C-042）的解锁口径**：修复前 `_total_locked` 在 75% 场次恒为 2.6，bisect 分割无意义；修复落库后须按 Q5 分桶重算 λ（159 场 2.60 桶中 142 场可得真实 TG 先验），再以重算后的总量做 bisect。历史赛季 3.55×8911/极端值行不可复用，回测须整体重算。
5. **不变量**：禁止为提覆盖率放宽通道3 的唯一候选守卫与 ±1 天日期窗；TG 缺失场次的正确行为是 serving 链的 ValueError 哨兵（C-027）而非静默 2.6——落库链修复后应对齐该契约（无 TG 即不落 λ 行或显式标记回退），避免钉死值再次混入 `_total_locked` 统计。

---

## 三、数据完整性与局限

1. 窗口口径 = matches 表 match_date∈[2026-08-16, 2026-10-13]（n=298，含重复污染行与疑似的杯赛误标行），与 M0-2 判定集（post_match_review 263 场）口径不同，故 2.60 档计数 159 vs M0-2 的 149、9 月 129 vs 122——分母差异，机制结论一致。
2. 3.55 档 14 场的写入上下文（09-09 批次时 matches 键形态与 C-090 迁移改键范围的对应）为一致性推断，未逐行核对迁移脚本；不影响"当前直查 0%、四通道 87.9%"的实测结论。
3. 通道3 抽查 30/325 条按日期序取样（非随机），覆盖五联赛；误配率点估计 0%，95% 上界约 9.5%（n=30）——结构性证据（唯一候选守卫+双队约束）支持实际远低于上界。
4. 「真没采 24 场」的判据是同日±1 无对应中文键行；竞彩是否实际开盘未与外部源核对，Brighton 6 场全灭更倾向采集侧缺口。

---

*数据来源：`data/odds.db`（matches / total_goals_history / model_predictions / match_id_mapping）；代码证据：`scripts/score_prediction_module.py`（:115-177,:234-273,:258 断点）、`scripts/t006_score_predictor_v5.py`（:136-149,:192-195,:246-258,:255 常数）、`scripts/feature_utils.py`（:2274-2438 四通道,:21-162 TEAM_NAME_MAP）、`scripts/export_team_name_map.py`（:29-102）、`scripts/tg_features.py`（:46,:85-117）、`scripts/generate_unified_report.py`（:488-544,:547-604）、`scripts/backfill_t006_score_persistence.py`；交叉引用：reports/m0_2_lambda_evidence_20261013_213656.md、docs/change_log.md C-20261005-009/C-20261006-005、docs/project_memory.md DATA-011/012/015、FEAT-010/014。临时脚本（_tmp_m03_*.py 共 5 个）已删除。*
