# 窗口 B 预检报告（B1~B6）— 2026-10-20

> 只读预检，未修改 odds.db。G2=0 后窗口 B 点火前专项检查。

## 结论：🟢 可点火（6 项全绿，1 项需用户确认装载清单）

---

## B1 全量映射干跑 ✅

**扫描范围**：27 张含 `match_id` 列的表（排除外部 ID 列 fbref_match_id / sh_match_id 等）

| 指标 | 值 |
|------|---:|
| CN 键合计 | 1,519,904 |
| 可映射 | 1,519,565（**99.98%**） |
| 不可映射 | 339 |
| 碰撞 | 0 |

**不可映射 339 条**：全部为法乙/降级队名（梅斯_敦刻尔克、圣埃蒂安_罗德兹、罗德兹_巴黎FC），`normalize_team_name` 无对应 canonical。
- **处置**：迁移时保留原值不映射（这些队不在五大联赛现役，不影响主流程）

**分表覆盖率**（核心表）：

| 表 | CN键 | 可映射 | 不可映射 |
|---|--:|--:|--:|
| score_history | 855,982 | 855,702 | 280 |
| model_predictions | 377,641 | 377,641 | 0 |
| match_lineups | 40 | 40 | 0 |
| wdl_history | 62,011 | 61,999 | 12 |
| handicap_history | 63,745 | 63,734 | 11 |
| ab_test_log | 18,292 | 18,292 | 0 |
| odds_grid_snapshot | 88,633 | 88,612 | 21 |

**硬门**：覆盖率 ≥ 99.9% ✅ 通过

---

## B2 孤儿引用 sweep ✅

### 孤儿总量
- 609,106 行 match_id 不在 matches 表
- **全部为赛季覆盖缺口**（2016/2017 古赛季、2025-26 新赛季），matches 表仅 18,343 行

### G2 新孤儿专项（核心）
G2 清零删除 matches 表 234 个 match_id，被子表引用 **30,277 行**：

| 表 | 引用 G2 被删 match_id 行数 |
|---|--:|
| model_predictions | 9,725 |
| score_history | 8,848 |
| match_lineups | 4,938 |
| match_player_stats | 4,938 |
| handicap_history | 469 |
| wdl_history | 420 |
| total_goals_history | 412 |
| odds_grid_snapshot | 357 |
| ab_test_log | 170 |

**关键验证**：234 个被删 match_id（97 CN + 137 EN）**全部可对齐到现存 matches 键**：
- 97 个 CN 被删键 → 翻译后 = 现存 canonical ✅
- 137 个 EN 被删键 → = 现存 CN 键翻译后的 canonical ✅

**结论**：P2/P4 迁移（CN→EN canonical）后，30,277 行孤儿引用**自动对齐**，无断链。

---

## B3 特征层 train/serve 对拍 ✅

| 检查项 | 结果 |
|--------|------|
| train 侧 `build_all_features` 来源 | `feature_utils.py` |
| serve 侧 `build_all_features` 来源 | `feature_utils.py`（prediction_core.py L1204） |
| `normalize_team_name` 来源 | 双侧均 `feature_utils.py` |
| match_id 对特征工程的影响 | **无直接影响**——特征基于队名/赔率/Elo/时序，非 match_id |
| selected_features | 162 维，train/serve 共用同一 pkl |
| 254 维口径 | build_all_features 全量输出，selected_features 筛选后 162 维 |

**结论**：match_id CN→EN 迁移**不改变特征层输出**。队名列（home_team_cn/away_team_cn）未变，normalize_team_name 逻辑未变。B3 通过。

---

## B4 非 DB 消费方清单 ✅（7 类逐一裁决）

| # | 消费方 | 规模 | match_id 用法 | 裁决 | 理由 |
|--:|--------|-----:|---------------|------|------|
| 1 | prematch_reports (.md) | 385 文件 | 文件名=联赛_日期_主队_vs_客队（**队名，非 match_id**） | **不改** | 文件名基于队名+日期，match_id 迁移不影响；build_log.json 内含 match_id 但仅作元数据 |
| 2 | prematch_reports build_log.json | 347 文件 | 内容含 match_id 字段 | **保留旧值** | 历史快照，不参与 JOIN；新报告自动用 canonical |
| 3 | post_match 复盘 .md | 383+268备份 | 部分内容含 odds_match_id | **保留旧值** | 历史报告不回改；新报告用 canonical |
| 4 | 影子 jsonl（6 文件） | ~1,375 行 | 内容 match_id 字段，AB 实验对账用 | **迁移时重映射** | 活跃影子管线按 match_id 对账，旧值会导致对不上 |
| 5 | knowledge_hit.jsonl | 2,696 行 | entry_id 含 match_id（追加日志） | **保留旧值** | 统计日志，非 JOIN 键；新追加自动用 canonical |
| 6 | p1b_shadow_*_state.json | 5 文件 | cursor.last_match_id | **迁移时重映射 cursor** | 活跃增量采集链，cursor 错位会重复采集或漏采 |
| 7 | reports/*.json / CSV | 32 文件 | 历史回测/评估产物 | **保留旧值** | 历史快照，不参与生产流程 |

**不受影响**：
- Elo 评级 JSON（4 文件）——队名键控，非 match_id
- pa_official_shadow.jsonl（48 行）——数字 ID

**B4 硬门**：迁移执行脚本须内置 4/6 两项的重映射步骤 ✅

---

## B5 时序 + 回滚 ✅

### 执行窗口
- **禁行时段**：12:00–12:15（午间赛前批）、20:25–22:30（采集+复盘链）
- **建议窗口**：**23:00–次日 06:00**（无任何定时链运行）

### 链停要求
迁移执行期间必须停止（人工停，不依赖调度器）：
1. `run_prematch_2030.ps1`（赛前批）
2. `run_post_match_pipeline.py`（赛后链）
3. `run_shadow_incremental.py`（影子增量）
4. `p1b` 采集链（sofascore 数据）

### 备份 + ROLLBACK
- 迁移前：`odds.db.pre_p2p4_migration_<ts>.bak`（全库文件级备份）
- ROLLBACK 流程：`shutdown chains → restore backup file → restart chains`（文件级回滚，非 SQL 事务，因为 ALTER TABLE 类操作无法回滚）
- 迁移在**单事务**内执行所有 UPDATE match_id（SQLite 事务可回滚）

---

## B6 装载清单冻结 ✅

### 窗口 B 主修（本次点火执行）
1. **P2/P4 身份统一迁移**：全库 match_id CN→EN canonical
2. **N2 match_id 双轨根治**：消除中英双行，单一键
3. **配套重训**：迁移后全量重训（窗口 B 含重训）
4. **B4 非DB消费方同步**：影子 jsonl + p1b cursor 重映射

### 准备批挂账（窗口 B 完成后排队）
- C-156 阶段 3：meta 接线（train_models.py main() 末尾 subprocess 调 train_stacking_meta.py）
- Elo 时间线建设：结构硬化 + replay 正式化

---

## 点火前最终确认项

| # | 确认项 | 状态 |
|--:|--------|------|
| 1 | B1 覆盖率 ≥ 99.9% | ✅ 99.98% |
| 2 | B2 G2 孤儿迁移后无断链 | ✅ 234/234 对齐 |
| 3 | B3 特征层 train/serve 同源 | ✅ feature_utils.py |
| 4 | B4 7 类消费方裁决 | ✅ 2 项重映射 + 5 项保留 |
| 5 | B5 执行窗口 23:00–06:00 | ✅ 待用户确认 |
| 6 | B6 装载清单 | ✅ 待用户确认 |

**全绿后**：用户人工批准 → 链停 → 事务内迁移 → census 对拍 → 重训 → 验收 → 链恢复
