# C-20261013-072 class_weight 网格重训摘要

生成时间: 2026-10-13 16:22:17
实验代号: P0-DrawDiscrim-ClassWeight
登记文档: docs/class_weight_draw_discrim_experiment.md

## 红线豁免状态

- 豁免: §15.3 红线 2 + §8.2/§13.4 重训禁平局加权（仅训练层 class_weight）
- 不含: focal loss / 输出层阈值调参（t=0.30 已证伪净收益 -1.3pp）
- 自动收回: 实验失败/达标/协议违反/共窗口污染

## 训练协议 (C-002 冻结)

- 训练窗: <2026-08-22 (无泄漏)
- 校准窗: 2026-03-01~2026-08-22 (iso 拟合, n≈401)
- 校准器: iso
- 评估窗: **不读** (EVAL-peek 防护, fresh 窗口由 shadow_eval 处理)

## 候选 pkl 落盘

| ratio | model | calibrator | meta |
|---|---|---|---|
| 1.5 | `t005v3_draw_detector_cw1.5.pkl` | `t005v3_draw_calibrator_cw1.5.pkl` | `t005v3_draw_meta_cw1.5.json` |
| 2.0 | `t005v3_draw_detector_cw2.0.pkl` | `t005v3_draw_calibrator_cw2.0.pkl` | `t005v3_draw_meta_cw2.0.json` |
| 2.5 | `t005v3_draw_detector_cw2.5.pkl` | `t005v3_draw_calibrator_cw2.5.pkl` | `t005v3_draw_meta_cw2.5.json` |
| 3.0 | `t005v3_draw_detector_cw3.0.pkl` | `t005v3_draw_calibrator_cw3.0.pkl` | `t005v3_draw_meta_cw3.0.json` |

## 校准窗 sanity 指标（非选型，仅日志诊断）

| ratio | n_val | AUC | p_push_mean | push_actual | bias | push_recall |
|---|---|---|---|---|---|---|
| 1.5 | 401 | 0.8573 | 0.237 | 0.237 | +0.000 | 0.400 |
| 2.0 | 401 | 0.8589 | 0.237 | 0.237 | +0.000 | 0.379 |
| 2.5 | 401 | 0.8616 | 0.237 | 0.237 | +0.000 | 0.368 |
| 3.0 | 401 | 0.8599 | 0.237 | 0.237 | +0.000 | 0.537 |

## 方向性预期

- ratio 越大 → Stage1 对走水样本加权越重 → p_push_mean 越高
- 若方向不符合预期（ratio↑ 但 p_push_mean↓），训练层可能存在 sample_weight 主导覆盖
- 真正的选型裁决在 fresh 窗口 n≥300 时由四门禁执行（见登记文档 §3）

## 下一步

1. 影子双算写入: scripts/class_weight_shadow_writer.py 在 generate_unified_report.py 接入
2. fresh 窗口积累: 2026-10-10 起 reports/class_weight_shadow.jsonl 自然增长
3. 四门禁裁决: fresh n≥300 时 scripts/class_weight_shadow_eval.py 执行
