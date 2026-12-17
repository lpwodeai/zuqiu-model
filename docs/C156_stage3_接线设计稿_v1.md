# C-156 阶段 3 接线设计稿 v1（2026-11-04，批 3 装载规格）

## 目的

`train_models.py` 重训基模型后自动再生 stacking meta-learner，**永久关闭 9-20 断层**（旧 meta × 新基模型）。

**与批 2 的分工（装载序已钉，不得跳过）**：批 2 重训时**手动跑** `train_stacking_meta.py`（既有脚本），本接线 = 把该动作**自动化**——批 3 只负责自动化，批 2 不能等批 3 才补手动项。

## 1. 调用点

`train_models.py` 主流程末尾：XGB/LGB 保存 + Platt 校准 JSON 写盘**之后**。基模型产物先落盘、meta 再训练（meta 依赖新基模型对训练集的推理）。

## 2. 调用规格

```python
subprocess.run(
    [sys.executable, str(PROJECT_DIR / "scripts" / "train_stacking_meta.py")],
    check=False,
    timeout=3600,
    cwd=str(PROJECT_DIR),
)
```

- `check=False`：meta 失败**不炸基模型重训**（基模型已经落盘）
- `timeout=3600s`：基模型推理 meta 集 + LR 拟合的宽松上限（meta 训练集与基模型同尺寸，推理耗时在这个量级）
- `cwd` = 项目根（与 train_models 同）
- 环境 = 当前解释器 + 同 `sys.path`

## 3. 失败处理（宁响勿静）

exit != 0 → **三件套**：

1. `stderr` 原文入训练日志（`logger.warning` 原文打印）
2. 显式打印 `"META_NOT_REGENERATED: 9-20 断层持续"`（醒目前缀，日志 grep 可定位）
3. **版本边界台账写入 `"断层持续"` 标记**（护栏 3 家族：重训落地必须登记边界，失败也要登记）

护栏理由：上次 9-20 断层就是"静默存在了 1.5 个月没发现"——**失败宁响勿静**，不许 return None 静默降级。

## 4. 版本边界登记（护栏 3 同款）

meta 再生成功 → 台账新增一代边界行：

```json
{
  "ts": "2026-11-xx_HH:MM",
  "base_gen": "xgb_model_*.pkl 文件名时间戳",
  "meta_coef_hash": "sha1(meta_learner.json)",
  "train_window": "训练窗口起止",
  "source": "batch3"
}
```

批 3 重训 = fresh 代际 +1 的登记点（meta 代际 = 基模型代际）。

## 5. 验收五条（门槛，任一不过即回滚）

1. meta json timestamp 与基模型同窗（差 < 1h）
2. meta `feature_names` 与新基模型输出对齐，系数 hash 变化
3. 9-20 断层签名诊断通过（旧 meta 系数 hash ≠ 新基模型 hash）
4. py_compile + 全量测试绿
5. **故障演练**：人为让 meta 训练失败（注释 `train_stacking_meta.py` 主逻辑）→ 验证三件套（大声告警 + 基模型重训不受影响 + 台账登记断层持续）

## 6. N1 挂钩（待裁决项，不阻塞本设计）

JS 侧 `stacking_weights.json` 写方：
- **Node 运行时退役** → N1 作废，本设计只修 Py 半边
- **Node 活跃** → 批 3 同批补 JS 写方（另出子规格），未裁决前不写死

**不阻塞本设计**：接线本身完全在 Py 链上，JS 写方状态不影响 §1-§5。

## 7. 不在本设计范围的（批 3 其他条目）

- C-186 参数迁 config 单一源（独立条目）
- N7 / N12(a,b) / N13 / P2 熔断（独立条目）
- 19 条降级路径补测（独立条目）

本设计**只覆盖 C-156 阶段 3 接线**。
