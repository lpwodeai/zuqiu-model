# P0.6：`lambda_trace` 落地（λ 溯源字段）

> **日期**：2026-12-17 ｜ **变更号**：C-20261217-015 ｜ **性质**：**代码改动（纯记录，零数值影响）**
> **上游**：C-20261217-014（P0.8）
> **目标**：把 §四（score）与 §五（tg）各自实际使用的 λ 落成结构化字段，使「两处 λ 为何不同」可直接对拍。

---

## 一、先更正 P0.8 的一处判断

P0.8 §四 称「§四 的 λ 无结构化字段，只进 method 字符串」——**这是错的**。

实测 [prediction_core.py L2609-2610](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L2609-L2610)：

```python
'lambda_home': lambda_home,
'lambda_away': lambda_away,
```

**§四 与 §五 都有结构化 λ 字段**，不存在字段不对称。因此 P0.8「根因＝字段不对称」这条结论**作废**。

真正的缺口是另一件事：**A-002 的 trace 在 L1490 被直接丢弃**（`lambda_home, lambda_away, _ = ...`），所以看不到 stage1/stage2/bisect_guard 的过程。

---

## 二、改动（1 处，纯追加）

### 2.1 实现过程中发现的第 2 处纠正：`result['lambda_trace']` **已存在**

[L2831](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L2831) 早已由 P1-13 写入：

```python
result['lambda_trace'] = lambda_trace      # A-002 全过程 + raw
```

**赛后复盘脚本依赖该字段。** 初版实现用 `result['lambda_trace'] = {...}` 会**整体覆盖**它 → 已改为**追加**，并回退了 L1490 的 `_a002_trace` 改名（恢复原 `_`）。

### 2.2 最终改动

[L3034-3048](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L3034-L3048)，在 `result['tg']` 赋值后：

```python
# 不得覆盖：L2831 已由 P1-13 写入 A-002 trace（赛后复盘依赖），此处仅追加键
if not isinstance(result.get('lambda_trace'), dict):
    result['lambda_trace'] = {}
result['lambda_trace']['score_lambda'] = [score.lambda_home, score.lambda_away]
result['lambda_trace']['tg_lambda']    = [tg.lambda_home,    tg.lambda_away]
result['lambda_trace']['tg_input_lambda'] = [lambda_home, lambda_away]
```

**净效果**：既有 `base/final/stage1_wdl/stage2_tg/stage_bisect_guard/raw` 全部保留，只**新增 3 个键**。

---

## 三、零数值影响验证

| 检查 | 结果 |
|---|---|
| `py_compile` | ✅ 通过 |
| `pyflakes` 未定义名 | ✅ **无**（仅 6 条历史遗留：unused import / f-string 无占位符，均非本次改动行） |
| trace 块内是否有赋值语句 | ✅ **无**（静态断言：块内不含 `lambda_home =` / `lambda_away =`） |
| A-002 实算 λ | **1.1750 / 1.9222** —— 与 P0.5、P0.7 完全一致，**未变** |
| trace 结构 | 既有关键全保留；新增 `score_lambda` / `tg_lambda` / `tg_input_lambda` ✅ |
| **是否覆盖 L2831** | ✅ **否**——区间内覆盖式赋值 **0** 次（仅条件守卫 + 3 次追加） |
| L2831 原赋值 | ✅ 原样保留 `result['lambda_trace'] = lambda_trace` |

---

## 四、这层现在能回答什么

首次真实预测后，`result['lambda_trace']` 将直接给出：

| 字段 | 回答的问题 |
|---|---|
| `score_lambda` | §四 到底在用什么 λ |
| `tg_lambda` | §五 到底在用什么 λ |
| 两者是否相等 | **直接判定「两处 λ 不同」是内部产生还是报告链外部产生** |
| `tg_input_lambda` | 传给总进球层的输入 λ（应与 `score_lambda` 比对） |
| `stage_bisect_guard`（既有） | 兜底是否触发、锁的总量是多少 |
| `stage2_tg.tg_expected`（既有） | Stage2 想对齐的 TG 期望值 |

**这正是 P0/P0.5/P0.7/P0.8 四轮推测所缺的那块拼图。**

---

## 五、局限（写死）

1. **未跑真实 `predict_unified` 端到端**——需要完整 `match` + `odds_data` 装配；本轮只做编译、静态断言、A-002 单函数复现。字段实际是否非 None，待首次实际预测确认。
2. `_a002` 的跨作用域兜底**未在真实调用中验证**（需确认 L1490 与 L3032 是否同一函数作用域）。
3. 该字段**只进内存 result**，未落 `model_predictions`、未进 `input_snapshot_json`——若需持久化，参考 `elo_trace` 的 B1 做法另做。
4. 未改任何 λ 计算、未改报告渲染、未改资产。

---

## 六、与既有条目的关系

| 条目 | 关系 |
|---|---|
| C-20261217-014（P0.8） | 本文 §一 **更正**其「字段不对称」结论 |
| C-20261217-012（P0.5） | `bisect_guard` 结论不受影响 |
| C-20261217-002（B1 elo_trace） | 同一模式（可观测性透传），但本次**未接入快照 JSON** |
