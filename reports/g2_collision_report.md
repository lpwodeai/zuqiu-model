# G2 碰撞只读分析报告（C-20261020-164）

> 生成时间：2026-10-20 21:44:52｜只读，未写库

> 判定口径：真重复=同物理场且关键字段一致（可自动清零）；伪冲突=同 canonical 键但字段矛盾（人工裁决）；归一化 bug=两队名归一到同 canonical 但非同一队（修 team_names.py）

## 一、总览

| 表 | 碰撞行对 | 真重复(自动) | 伪冲突(人工) | 归一化bug |
|:---|---:|---:|---:|---:|
| matches | 0 | 0 | 0 | 0 |
| model_predictions | 0 | 0 | 0 | 0 |
| post_match_review | 0 | 0 | 0 | 0 |
| matches_archive | 0 | 0 | 0 | 0 |
| ab_test_log | 0 | 0 | 0 | 0 |
| prematch_data_quality | 0 | 0 | 0 | 0 |
| **合计** | **0** | **0** | **0** | **0** |

## 二、各表详情

### matches

- 碰撞行对：**0**
- 真重复（可自动清零）：0
- 伪冲突（需人工裁决）：0
- 归一化 bug：0
- 建议清零规则：赛果(wdl/score/tg)全一致 → 保留字段更全的行(优先含 actual_* 非空多者)，COALESCE 补入缺失字段；norm_bug 不修数据修 team_names.py

### model_predictions

- 碰撞行对：**0**
- 真重复（可自动清零）：0
- 伪冲突（需人工裁决）：0
- 归一化 bug：0
- prediction_type 重叠分析：无 prediction_type 重叠（互补型）
- 套级分组数：0
- 建议清零规则：套级处理：prediction_type 重叠 → 保留 timestamp 最新的整套（同场比赛不同时点预测快照，概率微差正常），删另一套；互补型 → 改 CN 键为 canonical 两套共存；同 timestamp 同概率冲突 → 人工

### post_match_review

- 碰撞行对：**0**
- 真重复（可自动清零）：0
- 伪冲突（需人工裁决）：0
- 归一化 bug：0
- 建议清零规则：赛果+预测语义一致 → 保留 created_at 较新行；不一致 → 人工

### matches_archive

- 碰撞行对：**0**
- 真重复（可自动清零）：0
- 伪冲突（需人工裁决）：0
- 归一化 bug：0
- 建议清零规则：赛果+归档原因语义一致 → 保留 created_at 较新行；不一致 → 人工

### ab_test_log

- 碰撞行对：**0**
- 真重复（可自动清零）：0
- 伪冲突（需人工裁决）：0
- 归一化 bug：0
- 建议清零规则：复合主键(experiment_id,unit_key,variant)不冲突 → 直接改 match_id；PK 冲突 → 人工裁决保留哪个 variant

### prematch_data_quality

- 碰撞行对：**0**
- 真重复（可自动清零）：0
- 伪冲突（需人工裁决）：0
- 归一化 bug：0
- 建议清零规则：completeness 或 status 完整度不同 → 保留更全行（COALESCE 补入缺失）；完整度相同且字段全同 → 保留任一行；完整度相同但字段矛盾 → 人工

## 三、结论与下一步

- 自动清零预期：**0** 条（真重复，按各表规则合并/删除）
- 人工裁决预期：**0** 条（伪冲突，逐条判定）
- 归一化 bug 修复：**0** 条（修 team_names.py，不动数据）
- 清零后 G2 预期：**0** 条残留（待 team_names.py 修复后重跑）

> 下一步：用户裁决清零规则 → 预注册到 runbook → 干跑(备份) → 人工过伪冲突清单 → 正式清零 → 验收 G2=0