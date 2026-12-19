# 赛果回填修复 + 复盘 --collect 补采（2026-12-18）

> **触发**：核查 `docs/post_match/20261215/西甲_西班牙人_vs_塞尔塔_复盘.md` 时发现
> ①`matches.actual_score` 有值但 `home_goals/away_goals` 全为 NULL；②复盘自述"结果回填 ✅"不成立。
> **性质**：数据修复（写库）+ 代码根因修复；**零模型改动、零 γ/λ/阈值/资产变更、无重训**。

---

## 一、赛果数值字段回填（已完成）

### 1.1 缺陷规模（修复前实测）

| 口径 | 行数 |
|---|---:|
| `matches` 总行 | 18,765 |
| `actual_score` 非空 | 18,744 |
| **`home_goals` 非空** | **6,015（仅 32.0%）** |
| 可解析但缺数值 | **12,693** |
| 不可解析（`无效场次`） | 43 |

⇒ 下游任何按 `home_goals/away_goals` 读赛果的逻辑（回测、诊断、我的 λ 验证脚本）**只覆盖三分之一样本**。

### 1.2 根因（代码级确认）

`UPDATE matches` 语句共 4 处，其中 **3 处漏写 `home_goals/away_goals`**：

| 脚本 | 原语句写入列 | 是否写数值 |
|---|---|:---:|
| `backfill_match_results_propagate.py` L274 | actual_score / actual_wdl / actual_total_goals / actual_handicap | ❌ |
| `backfill_results_sofascore.py` L278 | 同上 | ❌ |
| `backfill_3matches_result_teamstats.py` L144 | actual_score / actual_wdl / actual_total_goals | ❌ |
| `writeback_review_results.py` L60 | 含 home_goals / away_goals | ✅ |

⇒ 只有一条回填通路写数值列，其余三条只写字面赛果。

### 1.3 修复动作

新增 `scripts/fix_matches_goals_backfill.py`（一次性数据修复）：

- **口径**：只补 `home_goals/away_goals`；**不改** `actual_score / actual_wdl / actual_total_goals / actual_handicap`（不扩大改动面）
- **备份**：`backups/matches_goals_backfill_20261218.json`（2.29 MB，含 12,693 行原值 + 不可解析清单 + 矛盾清单，可逐行回滚）
- **一致性预检**：解析比分 → 推 wdl，与 `actual_wdl` 比对；先归一措辞（`主胜`≡`胜`、`客胜`≡`负`）后 **矛盾 0 行**
- **事务**：单事务，异常即 ROLLBACK

### 1.4 修复结果

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| `home_goals` 非空 | 6,015 | **18,705** |
| 更新行数 | — | **12,693** |
| 仍缺 | 12,729 | **43**（= 不可解析数，全为「无效场次」） |
| `home+away ≠ actual_total_goals` | — | **2**（既存遗留，见 §四） |

目标场两条键均已补齐：`2026-12-15_西班牙人_塞尔塔` 与 `2026-12-15_Espanyol_Celta Vigo` → `1 / 1`。

### 1.5 防复发（代码修复）

三处 `UPDATE` 均补 `home_goals=?, away_goals=?`，并各自用 `try/except` 解析比分（不可解析写 NULL 不阻断）。
幂等守卫同步放宽：`AND (actual_score IS NULL OR actual_score='' OR home_goals IS NULL OR away_goals IS NULL)`
—— 原守卫只认"赛果为空"，导致"赛果有值但数值缺"的行永远补不上，这正是积压 1.27 万行的机制。

`py_compile` 三个脚本 + 修复脚本全部通过。

---

## 二、复盘 `--collect` 补采（**失败，负结果**）

### 2.1 执行

```
python scripts/generate_post_match_report.py --match-id 2026-12-15_西班牙人_塞尔塔
```

新报告已写出（197 行，生成时间 2026-12-18 15:41:14），但**赛后明细仍为空**。

### 2.2 失败链（逐级实测）

| 数据源 | 结果 |
|---|---|
| SofaScore event 16462529 | `curl_cffi` → **403**；切 CDP（用户 Edge）后端 → **403 CHALLENGE（Akamai）** → 立即中止不再重试 |
| xgscore.io（日期候选 12-14） | **403**（重试 2 次） |
| xgscore.io（日期候选 12-15） | **403**（重试 2 次） |
| 500.com stat | ✅ 命中（中文队名 + 日期窗口 → `2026-12-15_Espanyol_Celta Vigo`） |

⇒ 属**外部反爬拦截**（Akamai challenge），非本地缺陷。重跑无法解决，需要换采集通道或等风控解除。

### 2.3 一个必须知道的机制缺陷：归因不可复现

新复盘除"生成时间 / 告警文案 / 校准偏差 5.8%→6.0%"外**内容实质未变**，原因在 `generate_post_match_report.py` L1138：

```python
if review["attribution_json"]:
    return _load_json(review["attribution_json"])
```

⇒ **归因不重算**，直接复用 `post_match_review` 里 12-16 写入的旧 JSON。

于是出现一个悖论式后果：

- 12-16 那次 `_xgscore_fallback` **实时抓取成功**，拿到 `home_xg=2.40 / away_xg=1.23`
- 但**未落库**（`xgscore_match_stats` 至今无该场）
- 今天抓不到了，却仍显示 2.40/1.23 —— 因为它来自旧 JSON

**这不只是"数据缺失"，是"结论不可复现"**：同一场复盘，昨天能算出运气偏差，今天算不出，而文档看不出来源。按 §1.2 同类逻辑，`attribution_json` 里的 xG 是**孤证**。

**本轮决定：不强制重算归因**（清空 `attribution_json` 重跑会把运气偏差归因变成"未触发"，反而丢失 12-16 那次真实抓取的证据）。缺陷登记，等采集通道恢复后再一次性重算并落库。

---

## 三、与"复盘缺少什么"那份清单的对照

| 上轮指出的缺口 | 本轮状态 |
|---|---|
| `home_goals/away_goals` 为 NULL | ✅ 已修（12,693 行） |
| §四「结果回填 ✅」名不副实 | ✅ 现在真正成立 |
| 赛后明细/事件时间线缺失 | ❌ 仍缺（Akamai 403，外部原因） |
| xG 自述矛盾（§三 2.40 vs §四 无数据） | ⚠️ 机制已查明（实时抓取不落库 + 归因复用旧 JSON），未消除 |
| 同场两套预测（英文键 2:1 / 中文键 1:1） | ❌ 未处理（属 P2 身份层，冻结期不动） |
| 阵容数据有但未用于归因 | ❌ 未处理（同上） |

---

## 四、遗留清单

1. **43 行「无效场次」**：`actual_score='无效场次'`，无比分可解析 → 不补数值，保留原状（清单见备份 JSON 的 `unparsable`）
2. **2 行 total 不一致**（既存，非本轮引入）：
   - `2025-12-15_Auxerre_Lille`：`actual_score='负其它'`、`2:4`、`actual_total_goals=7`
   - `2026-04-26_Le Havre_Metz`：`actual_score='平其它'`、`4:4`、`actual_total_goals=7`
   - 两者赛果是"其它"玩法口径，总进球来自另一个口径 → 需业务口径裁定，本轮不动
3. **比分分隔符混用**：库内同时存在 `1:1`（冒号）与 `3-1`（短横线）两种，修复脚本已兼容，但**写入口径未统一**
4. **赛后明细采集通道**：SofaScore / xgscore 双 403，需另找通道（本机 CDP 已试，同样被 Akamai 拦）
5. **归因 xG 不落库**：建议解冻后给 `_xgscore_fallback` 加写缓存（当前只读缓存不写）
