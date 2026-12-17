# 生产 Stacking 漂移监控 · 规格草稿

**登记日期**: 2026-10-29
**性质**: 冻结期内只读侧规格（纯文档，零纪律冲突）；解冻后批次 2 执行
**前置依赖**: T4b meta-learner 权重 dump（已完成，零纪律冲突）
**规格来源**: `_market_auc_t4_result_20261029.md` meta-learner 权重发现 + 框架"持续复盘迭代 + 漂移监控"纪律补全

---

## 1. 监控目标

冻结期内已闭合的事实：
- sofa 92 公开特征 already in 市场（`_sofa_public_feature_closure_ledger_20261029.md`）
- meta-learner 权重排序：xgboost 32.2% + lightgbm 20.5% + elo 14.4% + bayesian 20.9% + dixonColes 12.1%（**当前快照**，训练样本 n=12,620）
- OOF RPS (full) 0.1989 / OOF RPS (holdout) 0.2024

**漂移监控 = 定期检查"当前快照"是否偏离这些基准**：
1. meta-learner 子模型权重是否稳定（sofa 92 权重接近 0 应保持）
2. OOF RPS 是否显著恶化（阈值 ≥ C-144 生产读数 + 2× bootstrap CI）
3. 特征族权重是否意外升高（sofa 92 如果从 0 → 非零正权重 → 说明之前的"纯噪声"结论需要重估）

---

## 2. 监控频率

| 频率 | 内容 | 纪律 |
|---|---|---|
| **每月** | meta-learner 权重 dump（只读 JSON）+ OOF RPS 快照 | 零纪律冲突 |
| **赛季中**（12/31 左右） | 完整漂移检查 + 解冻后批次 2 同步 | 触碰生产模型（需解除冻结） |
| **每赛季末**（6/30 左右） | 完整漂移检查 + 生产 Stacking 重训决策 | 触碰生产模型（需解除冻结） |

---

## 3. 监控阈值

### 3.1 meta-learner 子模型权重稳定

基准 = T4b 当前快照：

| 子模型 | 归一化占比 | win_coef | 漂移阈值 |
|---|---|---|---|
| **xgboost** | **32.2%** | **+1.4876** | 权重下降 ≥ 10pp → 异常（主导贡献被稀释） |
| lightgbm | 20.5% | +0.4614 | 权重下降 ≥ 5pp → 关注 |
| elo | 14.4% | +0.2829 | 权重变化 ≥ 5pp → 关注 |
| bayesian | 20.9% | +0.1658 | 权重变化 ≥ 10pp → 关注 |
| dixonColes | 12.1% | +0.0338 | 权重变化 ≥ 10pp → 关注 |

**触发**：xgboost 权重从 32.2% → 22%（降 10pp）→ 生产服务异常，需要立即排查

### 3.2 OOF RPS 恶化

基准 = T4b 当前快照：

| 指标 | 当前值 | 阈值 | 触发条件 |
|---|---|---|---|
| OOF RPS (full) | 0.1989 | ≥ **0.2010** | 比基准 +0.0021（≈ 1% 恶化） |
| OOF RPS (holdout) | 0.2024 | ≥ **0.2045** | 同上 |

**判定**：OOF RPS 超过阈值 → 生产 Stacking 漂移，触发解冻后重训评估

### 3.3 特征族权重漂移（需解冻后 LGB/XGB feature_importances_ dump）

基准 = 冻结期诊断发现：

| 族 | 基准权重 | 漂移阈值 | 触发条件 |
|---|---|---|---|
| 赔率族 | 应最高（冻结期 ONLY 赔率 AUC 0.7168） | 权重被非赔率族赶超 | 赔率族不再是最优信号源 → 重估 sofa 公开特征结论 |
| **sofa 92** | **应接近 0**（冻结期 M5 ≪ M0, 纯噪声） | 权重升至 ≥ 5pp | 之前的"纯噪声"结论需要重估 |
| 派生 35（Elo/形态/阵容） | 应有微弱正权重（冻结期 M4 +0.0015） | 权重降至 ≤ 0 | 派生私有特征信号消失 → 重估生产模型 |

---

## 4. 监控执行方式

### 4.1 零纪律冲突版（每月自动）

```python
# 只读 JSON, 零生产管线调用
import json
with open("assets/stacking_meta_learner.json") as f:
    meta = json.load(f)

coef = np.asarray(meta['coef_'], dtype=float)
# 计算子模型归一化权重 (同 T4b 脚本逻辑)
# 对比基准快照 → 输出漂移报告
```

**输出**：`reports/_drift_check_YYYYMMDD.json`（当前权重 + 基准 + 偏离度）

### 4.2 解冻后完整版（赛季中/末）

在 T4 三子问题规格基础上扩展：
- 加载 LGB/XGB → predict_proba → meta-learner 融合 → 完整 AUC/RPS
- LGB/XGB `feature_importances_` dump → 特征族权重
- 漂移阈值判定 → 如果触发 → 重训评估

---

## 5. 漂移处置决策树

```
每月 meta-learner 权重 dump (零纪律冲突)
├─ xgboost 权重 < 22% (降 10pp)
│    └─ 立即解冻 → 排查生产服务 + T4 完整重验
├─ OOF RPS > 0.2010
│    └─ 赛季中触发 → 解冻 → T4 完整重验
├─ sofa 92 权重升至 ≥ 5pp (解冻后才检查)
│    └─ 解冻 → 重估 sofa 公开特征结论 (可能推翻 T4b 闭账)
├─ 派生 35 权重降至 ≤ 0
│    └─ 解冻 → 重估生产模型架构
└─ 全部在阈值内
     └─ 归档 → 下月继续监控
```

---

## 6. 与已关闭结论的保护关系

漂移监控保护以下**不可推翻的冻结期闭合裁决**：

| 裁决 | 保护条件 | 漂移如果推翻它 |
|---|---|---|
| sofa 92 公开特征 already in 市场 | 生产 sofa 权重保持接近 0 | sofa 权重升至 ≥ 5pp → 需要重开 `_sofa_public_feature_closure_ledger_20261029.md` |
| 派生 35 私有特征有微弱正增量 | 派生权重保持正 | 派生权重降至 ≤ 0 → 需要重估 `_market_auc_advantage_diagnosis_20261029.md` |
| 状态建模方向七连败关闭 | 漂移监控**不触发**重开七连败 | 漂移监控只保护 WDL 模型，不保护状态建模方向（已永久关闭） |

---

## 7. 产出规格（冻结期内纯文档）

| 条目 | 路径 | 状态 |
|---|---|---|
| 本规格草稿 | `reports/_drift_monitoring_spec_20261029.md` | ✅ 冻结期内写完 |
| 基准快照（meta-learner 权重 + OOF RPS） | `reports/_market_auc_t4_result_20261029.json` | ✅ 已完成 |
| 解冻后执行脚本 | 待解冻后批次 2 | ❌ 需解除冻结 |
| 每月漂移报告模板 | `reports/_drift_check_YYYYMMDD.json` | 自动生成 |

---

## 8. 纪律声明

```
✅ 本规格是纯文档 (冻结期内可写, 零纪律冲突)
✅ 基准快照来自只读 JSON (_market_auc_t4_result_20261029.json)
✅ 零库写 / 零模型触碰 / 零 scripts/ 改动
⚠️ 解冻后完整版 (feature_importances_ dump) 需解除冻结
```

**规格撰写人**：Kimi-K3（AI 代理），用户裁决批准：2026-10-29
