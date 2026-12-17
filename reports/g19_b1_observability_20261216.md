# G19 / B1：Elo 查表可观测性实施报告

> **日期**：2026-12-16  ｜  **变更号**：C-20261216-002  ｜  **关联**：G19、C-20261216-001（取证）、C-20261215-017（D3）、C-20261215-013（隔日重渲染漂移）
> **授权**：用户 2026-12-16 明确指示「执行 B1 并生成报告」（C-013 冻结期内的例外授权，仅限 B1 可观测性块）。
> **范围纪律**：**只做 B1**。未引入任何 CN↔EN 映射兜底（B2）、未钉快照版本（B3）、未动评分递推（B4）、未改 `hi` 等平局常数（标定）、未重训、未写库。
> **核心承诺**：**零交付数值影响**。已由逐位对拍证明（§三）。

---

## 一、为什么先做 B1

取证（C-20261216-001 补记）发现：`model_predictions.input_snapshot_json` 只有 `match_date / feature_version / config_version / handicap / wdl_snapshots / wdl_open / wdl_close` 七键，**完全不含 Elo 字段**，因此存盘侧无法直接回答「这场 Elo 到底读到什么评分、是否命中快照」，只能靠 `d = 200·log10(p_home/p_away)` 反推。同时 `elo_ratings.get(team, 1500)` 未命中时**静默回落默认值，无日志、无计数**。

⇒ 没有可观测性，B2（身份契约）与 B4（评分漂移治理）的效果都无法验证。B1 是它们的前置。

## 二、改动清单（2 个文件，9 处）

### `scripts/prediction_core.py`

| 位置 | 改动 |
|---|---|
| [L68-139](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L68-L139) | **新增模块级审计设施**：`ELO_LOOKUP_AUDIT`（默认开，`TRAE_ELO_AUDIT=0` 可关）、`ELO_LOOKUP_LOG_LIMIT=20`（未命中告警限流防刷屏）、`ELO_LOOKUP_STATS`（进程级计数）、`_LAST_ELO_TRACE`、`_elo_lookup_with_audit()`、`get_elo_lookup_stats(reset=False)` |
| [L752-755](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L752-L755) | `calc_win_draw_lose_elo` 原四处 `dict.get` → `_elo_lookup_with_audit(..., caller='WDL')`，**取值完全一致** |
| [L2224-2226](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L2224-L2226) | T-005 v3 特征侧同样改接审计（`caller='T005v3'`），后续 `elo_diff = home_elo - away_elo` 等**一行未动** |
| [L1037-1045](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L1037-L1045) | `load_t005v3_model` 返回新增 `elo_snapshot_meta`（cutoff_date / k_factor / home_advantage / default_elo / teams） |
| [L1323](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L1323) | `predict` 内初始化 `elo_trace = None`（异常路径保持 None，安全降级） |
| [L1379-1380](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L1379-L1380) | 读取 `elo_snapshot_meta`（缺失为 None，不影响计算） |
| [L1408-1412](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L1408-L1412) | Elo WDL 计算后取回本场 trace、附快照元数据，并写入 `_LAST_ELO_TRACE['WDL_final']`（跨函数传递通道） |
| [L2797-2799](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_core.py#L2797-L2799) | **修正后位置**：`result['wdl'] = wdl_predictor.predict(...)` 之后取回 `_LAST_ELO_TRACE['WDL_final']` 赋给 `result['elo_trace']`（初版跨作用域引用见 §3.4） |

### `scripts/generate_unified_report.py`

| 位置 | 改动 |
|---|---|
| [L3828-3833](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/generate_unified_report.py#L3828-L3833) | `input_snapshot_json` 新增 `"elo_trace": result.get("elo_trace")`——**纯搬运，零重算零重逻辑** |

### 新增审计字段（`input_snapshot_json.elo_trace`）

```json
{
  "caller": "WDL",
  "home_team_key": "蒙扎", "away_team_key": "Juventus",
  "home_hit": false, "away_hit": true,
  "lookup": "one_sided",
  "home_elo": 1500, "away_elo": 1677.77,
  "home_momentum": 0, "away_momentum": -8.25,
  "elo_diff_served": -169.52,
  "snapshot_teams": 417,
  "default_elo_fallback": 1500,
  "snapshot_meta": {"cutoff_date": "2026-12-15", "k_factor": 32,
                    "home_advantage": 65.0, "default_elo": 1500, "teams": 417}
}
```

`lookup` 三态：`both_hit`（双方命中）/ `both_miss`（双方退化 1500）/ `one_sided`（**单边命中，产生虚假强弱差，最危险**）。

**新增的日志告警**（`warning` 级，每进程最多 20 条）：

```
[WDL模型] [Elo查表] G19审计[WDL]: one_sided home="蒙扎"(hit=False) away="Juventus"(hit=True) 快照417键；未命中方静默回落默认 Elo=1500/momentum=0
```

## 三、验证记录（`%TEMP%\b1_verify.py`、`%TEMP%\b1_json_test.py`）

### 3.1 零数值影响对拍 —— **逐位相等（非近似）**

用「改动前原始实现」与现实现对比，7 个用例覆盖全部命中分支：

| 用例 | 分支 | 结果 |
|---|---|---|
| Burnley vs Juventus | both_hit（动量均命中） | ✅ 逐位一致 |
| Cagliari vs Juventus | both_hit ratings、Cagliari 动量缺键 | ✅ |
| 蒙扎 vs 卡利亚里 | both_miss → (0.3846, 0.2308, 0.3846) | ✅ |
| Burnley vs 热刺 | one_sided（客未命中） | ✅ |
| 帕尔马 vs Juventus | one_sided（主未命中） | ✅ |
| Everton vs Everton | 同队、d 仅由动量构成 | ✅ |
| 不存在的队A vs 不存在的队B | 极端 both_miss | ✅ |

判定用 `new[k] == old[k]`（精确相等），**不是容差比较**。

### 3.2 其余验证

- **trace 断言**：`(he, ae, hm, am)` 与原 `get` 取值一致；`lookup`/`home_hit`/`away_hit`/`elo_diff_served` 计算正确。
- **进程级统计**：`calls=8, both_hit=3, both_miss=2, one_sided=3`，`miss_teams` 计数正确；`get_elo_lookup_stats()` 可读、`reset` 可用。
- **审计关闭**：`ELO_LOOKUP_AUDIT=False` 时数值仍逐位一致，且**不计数**（calls 8→8）。
- **空快照降级**：`{}` 输入仍输出 (0.384615, 0.230769, 0.384615)，与原一致。
- **语法编译**：`py_compile prediction_core.py generate_unified_report.py` 通过。
- **落库 JSON**：`elo_trace` 序列化/反序列化正确；`snapshot_meta.cutoff_date` 保留；缺失时落 `null` 不报错（旧结果/异常路径安全）。

### 3.3 未验证项（如实声明）

- **端到端真实预测的落库仍未跑**：需执行预测并写 `model_predictions`，冻结期内禁止写库。`elo_trace` 的实际入库需在解冻后首场预测（或获授权的回放）验证。
- `one_sided` 告警限流为每进程 20 条，批量回放时**完整分布须读 `ELO_LOOKUP_STATS` 或落库字段**，不能只数日志条数。

### 3.4 缺陷修正（**初版有运行时 NameError，已修复**）

**初版错误**：`elo_trace` 在 `WDLPredictor.predict` 内赋值（L1323），却在 `PredictionCore.predict_unified` 内直接引用（原 L2709-2712）——**两个不同函数作用域**，运行时必然 `NameError: name 'elo_trace' is not defined`。

**为何初版验证没抓到**：§3.1 的 7 个用例只测了叶子函数 `CalcEngine.calc_win_draw_lose_elo`，`py_compile` 只查语法、不查未定义名。**这是验证设计缺陷，不是偶然。**

**修正**：改为模块级单线程通道传递
1. `WDLPredictor.predict` 内构造 trace 后写 `_LAST_ELO_TRACE['WDL_final']`；
2. `predict_unified` 在 `result['wdl'] = self.wdl_predictor.predict(...)` **之后**读取并赋 `result['elo_trace']`（原位置删除）。

**复验（`%TEMP%\b1_runtime.py`，真实模型 + 真实赔率、纯内存零写库）**：

| 检查 | 结果 |
|---|---|
| `py_compile` | ✅ |
| `pyflakes` undefined name | ✅ **无 undefined name**（仅既有未用导入/f-string 提示） |
| `WDLPredictor.predict` 产出 `WDL_final` | ✅ 含 `snapshot_meta` |
| `predict_unified` 带出 `result['elo_trace']` | ✅ 非 None，且与 `WDL_final` 的 `lookup`/`elo_diff_served` 一致 |
| 完整四维预测跑通 | ✅ WDL/让球/比分/总进球 均返回 |
| `input_snapshot_json` 体积 | **1592 字符**（其中 `elo_trace` 401 字符），可控 |
| 进程统计 | `calls=2, both_miss=2`（样本为中文名场次，见 §3.5） |

**样本与产物**：`2026-12-16_西班牙人_塞尔塔`，`method=5模型 Stacking (3/5: dixonColes, elo, bayesian)`，`hp/dp/ap = 0.4156/0.2692/0.3152`。

### 3.5 运行时新增证据（重要，影响 B2/B3 判断）

1. **中文队名在真实链路中确实 both_miss**：`home_team_key="西班牙人"`、`away_team_key="塞尔塔"` → `lookup=both_miss`、`elo_diff_served=0`。叠加 `C-20261216-001` 取证（中文 match_id 场存盘 Elo 非退化），**再次印证生产 `predict` 传给 Elo 查表的是英文名、不是 match_id 内嵌中文名**。⇒ 若生产任何路径改为传中文名，Elo 腿立刻退化为恒定值。这正是 B2a 的防护价值。
2. **Elo 快照今日被重建，且无版本号**：本轮运行时 `snapshot_meta.cutoff_date` 读到 **2026-12-16**，而同日早先取证读到的是 **2026-12-15**；文件 mtime **2026-12-16 20:48:47**、size 32328 → **32331**、keys 恒 417。⇒ **快照在 20:48 前后被自动重建，无 `snapshot_version`、无 change_log 登记。** 这实证了 `C-20261215-013`「隔日重渲染漂移」的机制，也确认 B3 治的是**每天在发生**的静默重建，而非一次性历史事件。

## 四、交付后的新能力

1. **G19 身份查表影响面从此可直接统计**，不必反推：
   ```sql
   SELECT json_extract(input_snapshot_json,'$.elo_trace.lookup') AS lookup, COUNT(*)
   FROM model_predictions WHERE match_id LIKE '2026-%' GROUP BY lookup;
   ```
2. **单边命中（one_sided）场次可被点名**——这是产生虚假强弱差、进而污染冷门调整层的最危险子集。
3. **快照版本可追溯**：`snapshot_meta.cutoff_date` + `teams` 随行落库，为 B3「快照版本钉住」和 C-20261215-013 的「隔日重渲染漂移」归因提供直接证据。
4. **复盘可复现性增强**：存盘侧首次记录实际参与计算的 `home_elo/away_elo/momentum`，无需再假设评分。

## 五、未做事项与后续

| 项 | 状态 |
|---|---|
| B2 身份契约（CN↔EN 映射兜底、别名消除、predict 输入身份断言） | **未做**，改变交付数值，须预注册 + 解冻 |
| B3 快照版本钉住（重建纪律、回放钉版本） | **未做**，B1 已提供所需元数据 |
| B4 评分漂移治理（全量重算 vs 增量递推、与 XGB/LGB elo 特征对齐） | **未做**，须预注册 |
| `hi` 平局常数标定（0.30→0.38，C-20261216-001 §一） | **未做**，须预注册；建议与 B2/B4 合并一次影子期 |
| 端到端落库验证 | 待解冻后首场预测，或获授权的回放窗口 |

**注意**：B1 上线后，**新产生的预测才会带 `elo_trace`**；历史 366 场仍无该字段，其 Elo 审计仍须沿用 C-20261216-001 的反推口径，两者不可混用比较。
