# M0-1 比分口径考古：Score_top1 落库血缘审计

> 性质：只读审计，不含任何代码/配置/数据改动，不动 change_log.md
> 数据源：`data/odds.db` → `model_predictions` 表（622,749 行）；生产/复盘代码静态核查
> 窗口：2026-08-16 ~ 2026-10-13（按 match_id 日期前缀）

---

## 一、落库表定位

Score_top1 落库于 **`data/odds.db` 的 `model_predictions` 表**（prediction_type='Score_top1'，全量 14,898 行）。
`five_leagues.db` 的 prediction_history/model_versions/match_reviews 均为 0 行，与比分无关。

**全库 Score_top1 只有两个 model_name（写者）**：

| model_name | Score_top1 行数 | 性质 |
|---|---:|---|
| `t006_score_predictor_v5` | 14,625 | 离线回填链路（backfill 脚本批量写） |
| `generate_unified_report_v2.0` | 273 | 生产报告链路（v4，逐场写） |

**关键结论：落库层不存在第三条 unified_engine 链路。** unified_engine 只是 v4 链路内部的比分矩阵引擎（`prediction_core.py` L360/L370 `get_unified_engine()`，`max_goals=7`），不独立落库。

## 二、混写批次时间线（按写入时间）

| 写入时间 | model_name | 行数(Score_top1) | 覆盖比赛日 | 备注 |
|---|---|---:|---|---|
| 2026-08-16 ~ 10-13 逐日 | generate_unified_report_v2.0 | 273（窗口内场次） | 2026-08-16..10-13 | 生产 v4 链路；8-9 月部分为 is_replay=1 历史 replay 回填，10-09 起 model_version 字段带值 |
| **2026-09-09 09:55** | t006_score_predictor_v5 | **14,473** | 2016-08-13..2026-09-07 | `backfill_t006_score_persistence.py` 无参全量回填，6×6 网格 36 行/场 |
| **2026-10-06 12:11** | t006_score_predictor_v5 | 108 | 2026-09-08..09-21 | C-20261006-005 缺口回填（指定窗口参数） |
| **2026-10-09 22:32 / 10-11 20:12 / 10-13 16:36** | t006_score_predictor_v5 | 44 | 2026-10-10..10-13 | 增量回填；**8×8 网格 64 行/场**（内部 MAXG=7 全量透传，Score_grid_6_x/7_x 仅见于这 46 场） |

**窗口内（2026-08-16~10-13）共 287 场有 Score_top1 落库**：

| 归属 | 场次 | 占比 |
|---|---:|---:|
| 双链路同场均写（混写） | **242** | 84.3% |
| 仅 v4 报告链路 | 31 | 10.8% |
| 仅 v5 回填 | 14 | 4.9% |
| 合计 v4 覆盖 / v5 覆盖 | 273 / 256 | 95.1% / 89.2% |

混写实锤：242 场同一场 match_id 下两套 Score_top1 并存；其中 **82 场（34%）两链路 Top1 比分不一致**（例：2026-08-23 国米 vs 蒙扎 v5=5:5 vs v4=1:1；08-30 皇马 vs 马拉加 v5=2:0 vs v4=5:0）。

## 三、>5 球行硬约束二分：7:0 来源链路

**全库 Score_top1 中 max(home,away)>5 的行共 4 行，全部来自 `generate_unified_report_v2.0`**：

| match_id | pred | prob | 写入时间 |
|---|---|---:|---|
| 2026-08-29 拜仁 vs 斯图加特 | 7:0 | 0.117 | 2026-08-29 (replay) |
| 2026-09-19 拜仁 vs 柏林联合 | 7:0 | 0.128 | 2026-09-18 (replay) |
| 2026-10-10 奥格斯堡 vs 拜仁 | 0:7 | 0.0989 | 2026-10-09 22:21 |
| 2026-10-11 巴萨 vs 赫塔费 | 7:0 | 0.1061 | 2026-10-09 22:33 |

v5 侧 0 行 >5 球——硬约束成立：v5 候选输出层封顶 5 球（`scripts/t006_score_predictor_v5.py` L269 `{... if h <= max_goals(=5) and a <= max_goals}`；落库写者 `scripts/score_prediction_module.py` L326-365 `save_score_prediction`）。注意 v5 的 8×8 Score_grid 行（46 场）只是网格概率透传，**不进 Top1 候选**。

**7:0 的代码路径证据（生产 v4 链路自生，非锚点注入）**：
- `scripts/prediction_core.py` `ScorePredictor.predict`（L2172-2299，T-006 v4）：
  - 比分网格 `max_goals=7`（L2188 `CalcEngine.poisson_score_predict(..., max_goals=7)`；或 L2182-2186 unified engine 同 max_goals=7）→ **7:0/0:7 本来就在网格内**；
  - L2202-2255 WDL→比分乘法重加权：极端 λ 偏斜场（奥格斯堡 vs 拜仁 λ=0.29/7.12，见该场赛前报告 §四）优势方向族 ratio 被放大约 1/0.9x 倍，7 球格概率反超 1:1 成为 argmax。
- **排除 tail_anchor_injection**：`_inject_tail_anchors` 仅存于 `scripts/advanced_model_trainer.py`（L1408 定义，L1752/L1932 调用），两处均为**离线验证/调参循环**（n_val 评估集），无生产报告或落库调用；`config.yaml` 的 `score_matrix_tuning.tail_anchor_injection`（L77）与 `poisson_max_goals: 10`（L320）**在 scripts/ 下无任何读取者，是死配置**。深度复盘报告 §维度2 中"锚点注入劫持 argmax"的归因应修正为：**v4 网格本身 8×8 + WDL 乘法重加权**。

## 四、260 场判定实际是哪套比分 —— v4 链路，v5 对复盘不可见

复盘生成器 `scripts/generate_post_match_report.py` `load_predictions`（L249-267）的链路选择逻辑：
```python
SELECT model_name FROM model_predictions WHERE match_id=?
  AND prediction_type='WDL_home' ORDER BY id DESC LIMIT 1   # L252-254
# 然后只读该 model_name 名下的全部预测行（含 Score_top1）
```
而 **WDL_home 全库唯一写者 = `generate_unified_report_v2.0`**（295 行，2026-08-16~10-11）。v5 回填不写 WDL 行（`score_prediction_module.py` L337 注释明言"WDL 产物由统一报告生成器写入"）。

窗口 287 场逐一模拟该选择逻辑：**273 场选中 v4 且有 Score_top1，12 场选中 v4 但无行，2 场无 WDL 行——0 场落到 v5**。

抽查坐实：`docs/post_match/20261010/德甲_奥格斯堡_vs_拜仁慕尼黑_复盘.md` L47「比分 Top1 | 0:7(9.9%)」与 DB 中 v4 行（0:7, prob=0.0989）精确吻合。

**结论：复盘判定的 260 场 = generate_unified_report_v2.0（v4 生产链路）的比分。** 深度复盘报告 §0 口径备注"预测来自…T-006 v5 网格 argmax，已由 t006_top1_gap_diag 交叉验证 335/335"是**错误归属**——gap_diag 验证的是 v5 回填集内部一致性，与复盘读取的行无关。报告中出现 7:0/0:7 并非"混进了 v5 不可能产出的行"，而是判定对象本来就不是 v5。

## 五、复盘口径 vs 用户报告 §四口径：同源（二值结论）

**同源。** 两边写自同一个 `top5` 对象：

| 消费方 | 代码位置 | 数据来源 |
|---|---|---|
| 用户赛前报告 §四 比分 Top5 | `scripts/generate_unified_report.py` L1213 `top_scores = score.get("top5")`（L1690-1694 C-041 注记同挂此对象） | prediction_core 返回的 score dict |
| 落库 Score_top1 | `scripts/prediction_db_writer.py` L242-247 `scoreTop5[0]` → prediction_type='Score_top1' | 同一 score dict |

`prediction_core.py` L2259-2296（C-20261011-041 方向族重排）注释明确："top5[0] 同步移动 → **落库 Score_top1=scoreTop5[0] 展示与落库自动一致**"。即 10/12 起叠加的 C-041 重排对展示和落库是同一动作，不产生口径分裂。

唯一偏差（非口径分裂）：赛前报告若重跑，概率值可能与首写落库行有微小差异（INSERT OR IGNORE 幂等保留首写；奥格斯堡场报告 10.3% vs DB 9.9%），**比分本身不变**。

## 六、总结论

1. **混写存在但无判定危害**：model_predictions 的 Score_top1 确有 v4 生产 + v5 回填两条链路双写（窗口 84.3% 场次双写、34% 不一致），但复盘读取逻辑经 WDL_home 选主，**只可能读到 v4**。
2. **7:0 来源 = v4 生产链路自生**：prediction_core T-006 v4 max_goals=7 网格 + WDL 乘法重加权；tail_anchor_injection 是离线训练代码 + 死配置，与生产无关。
3. **260 场判定 = v4 链路比分**；深度复盘报告 §0 的"v5 网格 argmax"归属声明错误，应改为"generate_unified_report_v2.0（T-006 v4）"。
4. **复盘口径与用户报告 §四同源**，均为 prediction_core 同一 top5 对象，C-041 重排两边同步；无需担心"监控口径 vs 用户口径两条线"。
