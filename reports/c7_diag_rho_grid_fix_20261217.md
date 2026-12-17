# B4 + C2 尾项：诊断口径修正报告

> **日期**：2026-12-17 ｜ **变更号**：C-20261217-007 ｜ **性质**：**只改诊断脚本，零 serving 影响**
> **授权**：用户 2026-12-17「执行吧」（承接 B4 诊断 ρ 失真 + C2 尾项）
> **上游**：`hardcoded_constants_risk_audit_20261217.md` B4/C2 ／ `c2_score_grid_spec_audit_20261217.md`

---

## 一、改动清单（4 文件）

| 文件 | 改动 | 性质 |
|---|---|---|
| [`low_score_diagnosis.py`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/low_score_diagnosis.py#L116) | `prob_of()` **去掉 `0 <= h <= 5` 硬钳位**，改由 grid 自身决定范围；docstring 同步 | **实质修复**（近期场次漏读 6/7 球格） |
| [`zip_score_model.py`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/zip_score_model.py#L44) | 仅修正过期注释：`MAX_GOALS=5` 是**本脚本 ZIP 模型自身**网格，≠ 入库口径 | 注释（**数值未改**） |
| [`dixon_coles_validation.py`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/dixon_coles_validation.py#L50) | 新增 `_league_rho()`；`evaluate` 在 `rho=None` 时按该场 league 取 `LEAGUE_RHO`；调用点 `-0.30 → None` | **实质修复**（B4） |
| [`_analyze_score_issue.py`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/_analyze_score_issue.py#L17) | 仅加口径注释，**数值未改** | 标注 |

### 为什么 `MAX_GOALS` 保持 5

它是 `poisson_grid` / `zip_grid` / `cell_prob` 的**建模网格**，属于该诊断模型本身的规格。把它改成 7 会**改变模型输出**，超出"修正过期注释"的授权范围。真正该改的是"读入库网格时的钳位"，已在 `prob_of` 修掉。

---

## 二、验证记录

| 检查 | 结果 |
|---|---|
| `py_compile`（4 文件） | ✅ |
| `pyflakes` undefined name | ✅ 无 |
| `prob_of` 36 格 `(6,0)` | 0.0（该网格本无此格）✓ |
| `prob_of` 64 格 `(6,0)` / `(7,7)` | **0.015625 / 0.015625**（旧实现强制返回 0）✓ |
| `prob_of` 越界 `(8,0)` / 负数 | 0.0 ✓ |
| **0..5 区间逐格与旧实现相等** | ✅ 零回归（36 格历史场次结论不变） |
| `_league_rho` 五联赛 | 英超 −0.08 / 西甲 −0.12 / 意甲 −0.15 / 德甲 −0.05 / 法甲 −0.10 ✓ |
| `_league_rho(None)` / 未知联赛 | −0.30（兜底，保持原行为）✓ |
| `evaluate([], model="poisson")` | ✅ 不报错 |
| `zip_score_model.MAX_GOALS` | 仍为 5 ✓ |

---

## 三、影响面

| 场景 | 影响 |
|---|---|
| **live serving** | **零** —— 未触碰 `prediction_core` / `t006_score_predictor_v5` / `unified_prediction_engine` |
| 低比分诊断（36 格历史场次） | **零回归**（逐格相等已验证） |
| 低比分诊断（64 格近期场次） | **修正**：不再把 6/7 球格读成 0 |
| `dixon_coles_validation` 的 DC 口径 | **变更**：由固定 −0.30 改为该场联赛 ρ（英超 −0.08 等）；未知联赛仍 −0.30 |
| `_analyze_score_issue.py` | 无变化（仅注释） |

> ⚠️ **诊断输出会变**：`dixon_coles_validation.py` 的 DC 行数值将与历史留档不同，**这是有意纠正**，不是回归。旧数值对应的是"生产从不使用的 ρ"，新数值才对齐线上。

---

## 四、未做与局限

1. **未实跑全量诊断**：`dixon_coles_validation.py` 需连库跑历史，本轮只做静态编译 + 函数级验证；数值层面的差异幅度未测。
2. **`lambda_trace_review.py` 未改**：它属 ρ 文档 C7 族，但不在本轮审计清单内，留待统一处理。
3. **per-row league 解析仅覆盖 `dixon_coles` 分支**：`model="poisson"` 分支本就不用 ρ，未加逻辑。
4. **`LOW_SCORE_CELLS` 仍为 6 格**（0:0/1:0/0:1/1:1/2:0/0:2）：低比分格定义未扩展，属功能范围而非口径缺陷。
5. ~~**未验证 `row.get("league")` 的实际取值形态**：若库内为 NULL，则退回 −0.30。~~ → ✅ **已核（2026-12-17，C-20261217-008）**：`matches` 18,765 行 league **空值 0**，仅五个联赛取值，故 `_league_rho()` 对全部历史场次均命中生产值，不会退回 −0.30。**残留**：五大联赛之外的新联赛名仍会兜底 −0.30（当前库内不存在）。

---

## 五、明确不做

- ❌ 未改任何 serving 文件
- ❌ 未改 `zip_score_model.MAX_GOALS`（会改模型）
- ❌ 未改 `_analyze_score_issue.py` 的数值（一次性脚本，仅标注）
- ❌ 未重算历史网格、未写库、未改资产
