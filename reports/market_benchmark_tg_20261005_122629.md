# 市场基准扩展 T-004 总进球 — 模型 over/under 2.5 vs 大小球共识

**生成时间**: 2026-10-05 12:26:29

- 模型侧锚点: `generate_unified_report_v2.0`、`is_replay=0`、`TG_over_2_5`/`TG_under_2_5`
- 市场侧锚点: `total_goals_history` 专用大小球盘（goals_0..goals_7_plus）直接反推 P(over 2.5)
- 无泄漏门禁: 仅取 timestamp < match_date 的 pre-match 快照（防盘中/赛后泄漏）
- 桥接键: 英 match_id → `team_mapping` → 中 match_id（缺失 0 场中文名映射）

## 一、总体指标（配对样本 n=72）

| 指标 | 数值 |
| --- | --- |
| Brier_model | 0.2504 |
| Brier_market | 0.2383 |
| RPS_skill（>0=模型优） | -0.0507 |
| argmax命中 模型 | 0.556 |
| argmax命中 市场 | 0.542 |
| CLV mean（实际方向） | +0.0071 |
| CLV median | +0.0082 |

## 二、分联赛

| league   |   n |   Brier_model |   Brier_market |   skill |
|:---------|----:|--------------:|---------------:|--------:|
| 意甲     |  22 |        0.2649 |         0.2491 | -0.0634 |
| 西甲     |  22 |        0.2287 |         0.2201 | -0.0388 |
| 英超     |  11 |        0.2734 |         0.2535 | -0.0784 |
| 德甲     |   9 |        0.1736 |         0.1757 |  0.0121 |
| 法甲     |   8 |        0.325  |         0.3081 | -0.0548 |

## 三、口径与限制（重要）

- 本脚本直接用 `total_goals_history` 专用大小球盘（goals_0..goals_7_plus）反推 P(over 2.5)，
  比此前 `score_history`（正确比分盘）间接反推更直接、更接近真实大小球市场共识。
- C-20261004-009 排查已确认：`total_goals_history` 采集未停更（覆盖至 2026-09-20），
  此前"止于 05-25"为 `match_id_en` 桥接列停更导致的误诊；本脚本桥接不依赖该列。
- 市场侧快照为 pre-match（timestamp < match_date，约 t-24h），早于模型 12:04 午间
  批处理预测时刻（约 t-8h），故**市场侧相对模型存在约 16~18h 信息劣势**——对「模型
  跑赢市场」的判读偏保守（若模型仍输，则是更强的 edge 不足信号；若模型赢，需扣除该
  信息优势）。
- T-004 结论仅限 over/under 2.5 一条线，不外推 T-006 比分完整分布。
