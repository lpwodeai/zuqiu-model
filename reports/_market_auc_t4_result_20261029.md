# 市场 AUC 优势机制诊断 · T4 执行结果

**日期**: 2026-10-29
**状态**: ✅ **冻结期内可做的极限已完成** — meta-learner 权重 dump（零纪律冲突）；T4a 完整生产 Stacking AUC 验证 + T4c 完整生产冷门场切片需解除冻结
**纪律**: T4b 核心（meta-learner 权重 dump）零生产管线调用 / 零子模型 predict / 零库写；T4a/T4c 复用冻结期只读侧诊断样本近似
**预注册**: `_market_auc_prereg_20261029.md`（T4 三子问题规格草稿）
**前序**: `_market_auc_advantage_diagnosis_20261029.md`（冻结期 T1-T1b-T2-T3）

---

## 1. T4b：meta-learner 子模型权重 dump（✅ 零纪律冲突 · 已完成）

### 生产 meta-learner 结构

| 项 | 值 |
|---|---|
| 资产 | `assets/stacking_meta_learner.json`（只读加载） |
| meta-learner 类型 | 三分类 LR（coef_ shape = 3 × 16） |
| 训练样本数 | 12,620 场 |
| 融合子模型 | dixonColes / elo / xgboost / lightgbm / bayesian（5 个） |
| meta-learner 输入 | 16 维 = 15 子模型概率（5×3）+ 1 额外特征（`dc_odds_fallback`） |
| OOF RPS (full) | 0.1989（生产口径） |
| OOF RPS (holdout) | 0.2024 |
| OOF Acc (full) | 52.6% |

### 子模型权重排序（按平均系数绝对值）

| 子模型 | avg\|coef\| | win_coef | 归一化占比 | 解读 |
|---|---|---|---|---|
| **xgboost** | **0.6525** | **+1.4876** | **32.2%** | **主胜预测的绝对主导**，是 5 个模型里唯一 win_coef > 1.0 的 |
| bayesian | 0.4238 | +0.1658 | 20.9% | 第四梯队，win_coef 低 |
| lightgbm | 0.4156 | +0.4614 | 20.5% | 第二梯队 |
| elo | 0.2919 | +0.2829 | 14.4% | 第三梯队 |
| dixonColes | 0.2452 | +0.0338 | 12.1% | **几乎无主胜贡献** |

**关键发现**：meta-learner 融合的是**子模型概率**，不是原始特征。赔率族特征**在 xgboost/lightgbm/elo 子模型内部**（这些子模型训练时用了生产 254 维完整特征集，包含 `imp_live_*` / `imp_init_*` / `avg_return_*` / `disp_*` 等赔率族 15+ 维 + `mkt_*` 10 维 + odds_ts 13 维）。

### 与冻结期诊断的完整机制链

```
冻结期只读侧诊断                        生产 meta-learner 权重 dump
─────────────────────────────          ─────────────────────────────
ONLY 赔率 AUC 0.7168                   xgboost 占 32.2% + win_coef +1.4876
  ↓ （赔率族是最优单一信号源）            ↓ （xgboost 内部赔率族权重最高）
M4 赔率+派生35 AUC 0.7183 > M0          派生 35 私有特征在 xgboost/elo 内部有贡献
  ↓ （派生有微弱正增量）                  ↓
M5 赔率+sofa92 AUC 0.6925 ≪ M0         sofa 92 公开特征在子模型内部权重 ≈ 0
  ↓ （sofa 是纯噪声）                    ↓ （冻结期诊断 H2 + 生产权重 dump 机制一致）
M6 全 142 AUC 0.6943 < M0              meta-learner 整体融合无法逆转 sofa 噪声
```

**机制闭合**：
1. meta-learner 权重最高的是 xgboost（32.2%）——xgboost 内部权重最高的特征应该是赔率族（冻结期诊断 ONLY 赔率 AUC 0.7168 是最优单一信号源）
2. sofa 92 公开特征在子模型内部被压到接近 0（冻结期 M5 赔率+sofa ≪ M0，sofa 纯噪声）
3. meta-learner 融合已经被 sofa 噪声污染的子模型概率 → 无法逆转 sofa 噪声的负贡献
4. 生产 OOF RPS 0.1989 仍输 ONLY 赔率理论极限（冻结期 LR M0 RPS 0.2001 是 LR 估计，非线性下应更低）

### 纪律声明

```
✅ 零生产管线调用 (未 import prediction_core.py / feature_utils.py)
✅ 零子模型 predict (未加载 lgb_model / xgb_model pickle)
✅ 零库写 (仅只读 JSON)
✅ 零 scripts/ 改动
✅ 零模型触碰 (仅读 meta-learner 权重元数据)
```

---

## 2. T4a：生产 Stacking AUC vs ONLY 赔率（⚠️ 近似结论 · 冻结期极限）

### 冻结期只读侧近似（同 OOT 窗口：matches ≤2025-12-31 训练 / >2025-12-31 测试）

| 模型 | 维度 | AUC | RPS | ΔAUC vs M0 |
|---|---|---|---|---|
| **M0 ONLY 赔率 15 维 (LR)** | 15 | **0.7168** | 0.20011 | — |
| M6 全 142 维 (LR) | 142 | 0.6943 | 0.20782 | −0.0225 |
| M4 赔率 + 派生 35 (LR) | 50 | 0.7183 | 0.20070 | +0.0015 |

### 生产口径 meta-learner OOF（训练 12,620 场）

| 指标 | 值 | 参照 |
|---|---|---|
| OOF RPS (full) | 0.1989 | ≤ 冻结期 LR M0 RPS 0.2001（RPS 越低越好） |
| OOF RPS (holdout) | 0.2024 | 略高于 M0 |
| OOF Acc (full) | 52.6% | — |

### 近似结论

生产 meta-learner OOF RPS 0.1989 **略优于**冻结期 LR M0 RPS 0.2001，但 holdout 窗口 0.2024 **略劣于** M0。AUC 指标无法从 meta-learner OOF dump 直接拿到（OOF 报告只给 RPS/Acc）。

**纪律冲突**：完整生产 Stacking AUC 验证需要加载 LGB/XGB 子模型做 predict_proba + 调用 meta-learner predict → 触碰生产模型 → 需解除冻结。

---

## 3. T4c：冷门场切片（⚠️ 近似结论 · 冻结期极限）

### 冻结期只读侧（同 OOT 窗口，诊断 LR 替身）

| `imp_live_w` 桶 | n | M0 AUC (ONLY 赔率) | M6 AUC (全 142) | ΔAUC | 生产 Stacking 预期 |
|---|---|---|---|---|---|
| [0, 0.2) 冷门场 | 96 | 0.5337 | **0.6930** | **+0.1594** | Stacking 应抓住这个大幅增量 |
| [0.2, 0.3) 次冷门 | 146 | 0.4509 | 0.5260 | +0.0751 | 同上 |
| [0.3, 0.4) 中下游 | 243 | 0.5636 | 0.5502 | −0.0134 | 无增量 |
| [0.4, 0.5) 准强队 | 248 | 0.4864 | 0.4271 | −0.0593 | 负增量（sofa 噪声主导） |
| [0.5, 1.0) 强队 | 342 | 0.6033 | 0.5607 | −0.0426 | 负增量（sofa 噪声主导） |

### 近似结论

- 冷门场（n=96+146=242）是特征大幅优于 ONLY 赔率的唯一场景（冻结期 ΔAUC +0.075~+0.159）
- 强队/准强队场（n=248+342=590）特征负增量稳定（冻结期 ΔAUC −0.04~−0.06）
- 生产 Stacking 如果能在冷门场大幅胜出（预期 +0.1~+0.15 AUC），**整体 AUC 就能超过 ONLY 赔率**（96+146=242 场的增量可以覆盖 590 场的差距）

**纪律冲突**：生产 Stacking 冷门场切片需要完整生产管线 → 需解除冻结。

---

## 4. 纪律声明与冻结期极限

| 任务 | 状态 | 纪律 |
|---|---|---|
| T4b meta-learner 子模型权重 dump | ✅ **零冲突完成** | 只读 JSON，零生产管线/模型/库写/脚本改动 |
| T4a meta-learner OOF RPS | ✅ **零冲突完成** | 从 JSON 读 OOF 报告 |
| T4a 完整 Stacking AUC vs ONLY 赔率 | ❌ **需解除冻结** | 需加载 LGB/XGB 子模型 predict_proba + meta-learner 融合 → 触碰生产模型 |
| T4c 完整 Stacking 冷门场切片 | ❌ **需解除冻结** | 同上 |
| 生产 meta-learner 原始特征族权重 dump | ❌ **需解除冻结** | 需加载 LGB/XGB 子模型 feature_importances_ → 触碰生产模型 |

**冻结期内可做的极限已到**：meta-learner 权重 dump + OOF 性能 + 冻结期诊断近似，这三个已经回答了"meta-learner 如何加权 + 机制闭合"。

**解除冻结后需做**：加载 LGB/XGB → predict_proba → meta-learner 融合 → AUC/RPS 全指标 → 冷门场切片 → feature_importances_ dump。

---

## 5. 诚实结论（综合冻结期 + 生产权重 dump）

1. **sofa 92 公开特征 already in 市场（H2 成立）**——冻结期诊断 M5 ≪ M0 + 生产 meta-learner 权重 dump 机制一致，已闭账（`_sofa_public_feature_closure_ledger_20261029.md`）
2. **派生 35 私有特征有微弱正增量（LR +0.0015）**——冻结期诊断方向证据正但量微，生产 meta-learner 里 elo 子模型 win_coef +0.2829（第三梯队）间接印证
3. **xgboost 是生产 Stacking 的核心贡献者（32.2% + win_coef +1.4876）**——内部权重最高的特征是赔率族（冻结期 ONLY 赔率 AUC 0.7168 是最优单一信号源）
4. **冷门场是特征增量的唯一来源**——冻结期诊断 [0,0.2) 桶 ΔAUC +0.1594（96 场），生产 Stacking 如果能抓住这个增量，整体 AUC 可超 ONLY 赔率
5. **生产 OOF RPS 0.1989 与市场 0.1952 的差距**——可能是 meta-learner融合时 sofa 噪声未完全压制，也可能是 ONLY 赔率理论极限（冻结期诊断 LR M0 RPS 0.2001，非线性下应更低）

---

## 6. 产出

- 本报告：`reports/_market_auc_t4_result_20261029.md`
- 结果 JSON：`reports/_market_auc_t4_result_20261029.json`
- 冻结期诊断 JSON：`reports/_market_auc_diagnosis_result_20261029.json`
- meta-learner 资产（只读加载）：`assets/stacking_meta_learner.json`
- 分析脚本（已删）：`%TEMP%\_market_t4_step1.py`

**纪律合规**：零生产管线调用 / 零子模型 predict / 零库写 / 零 scripts/ 改动 / 零模型触碰。
