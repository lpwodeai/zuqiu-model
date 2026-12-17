# λ-src-tiers 候选 + C-161 分桶演进 设计稿

> 变更单：C-20261021-178（修订版）→ C-182 交叉 SSOT 修正
> **裁决修正**（2026-10-21 17:45）：原标题"bisect+分桶"存在命名冲突——Plan 3 已注册的 `solve_lambda_split_bisection`（λh/λa 比值二分分割）是完全不同的 bisect，本文档的"λ 信息源可信度分级"**改名 λ-src-tiers 候选**，与 Plan 3 分开。三维分桶先跑通单维度（C-161 演进），动态 clamp 放宽是独立变量（二次放大病在 hp 乘数不在 clamp）。
> **SSOT 交叉引用**（C-182 新增，所有系统状态 claim 必须引用 runtime_state_SSOT.md）：
>   S-1/S-2/S-3 = Stacking 走 L1 LR meta-learner（L2 永不触发）
>   L-2/L-3 = 生产 λ = NEW_SEASON_FIRST_ROUND_AVG_GOALS=3.6 × hp（不是 t006 v5 的 2.6 硬编码）
>   P-1/P-2 = 生产比分走 v4 ScorePredictor + unified_engine（**无 IPF**）
>   R-1~R-4 = DC ρ 三链分裂（C1=-0.10 / C2=-0.15 / C3=-0.30，键匹配逻辑不一致）
> 执行窗：Plan 3 后（12 月），不阻塞当前 19:00 门
> 前置：C-175 ρ 统一 R1 SSOT 重构

---

## 一、λ-src-tiers 候选（原"bisect"改名，与 Plan 3 完全分离）

### 1.1 命名冲突实锤

| 项 | Plan 3 bisect（已注册） | λ-src-tiers（本候选） |
|---|---|---|
| 对象 | λh/λa 比值二分（solve_lambda_split_bisection） | λ 信息来源可信度分级 |
| 代码 | 已实现（t006 solve_lambda_core + prediction_core 封装） | 需改 calc_lambda_from_odds 返回结构 |
| 裁决 | 等 fresh n≥300（12 月） | 独立候选，另立预注册 |
| 物理意义 | 锁死总量+二分去水胜负差→λh/λa | 市场信息源从高到低四级可信度→独立 fallback |

**裁决**：λ-src-tiers 是**独立候选**，不与 Plan 3 bisect 打包，12 月裁决时不被命名污染。

### 1.2 λ-src-tiers 四级定义

```
等级 0（最高）= WDL 赔率 + TG 赔率 双齐全
  → λ 来源 = calc_lambda_from_odds(WDL) + adjust_lambda_for_mid_score(TG)
  → ρ 取联赛查表（LEAGUE_RHO）
  → 下游任务标注 source_confidence = "high"

等级 1 = 仅有 WDL 赔率（TG 缺失）
  → λ 来源 = calc_lambda_from_odds(WDL) + adjust_lambda_for_mid_score(None)
  → ρ 取联赛查表
  → 下游任务标注 source_confidence = "medium"

等级 2 = 仅有让球赔率（WDL + TG 缺失）
  → λ 来源 = 让球赔率隐含 λ → solve_lambda_core(ph, pa, total=让球隐含总量)
  → ρ 取 fallback 值（待 C-175 统一）
  → 下游任务标注 source_confidence = "low" + 强制 DC fallback

等级 3（最低）= 全缺失
  → λ 来源 = 联赛平均 λ（lg_stats[L]["home"], lg_stats[L]["away"]）
  → ρ 取 fallback 值
  → 下游任务标注 source_confidence = "极低" + 强制 DC fallback + 四任务标 "uncertain"
```

### 1.3 λ-src-tiers 候选的独立价值

- 高可信场 → λ 来源明确，下游任务不用走 fallback
- 低可信场 → 独立走 fallback，bug 影响面缩到桶内（病灶1缓解）
- 极低可信场 → 标注 "uncertain"，报告显示时降级展示
- **不改变 Plan 3 bisect 的任何逻辑**——两者正交：src-tiers 是"λ 从哪来"，bisect 是"λ 怎么分"

---

## 二、动态 clamp 放宽/收紧（独立变量，方向可疑）

**裁决**：原"高可信→放宽 clamp [0.2, 4.0]"方向**可疑**——二次放大病在 hp 乘数（`avg_goals * hp`），不在 clamp。放宽 clamp 只会让极端 hp（hp→3.5×3.5=12.25）不被截断，治不了根。

**修正**：
- clamp 范围**保持不变**（统一 [0.3, 3.5]），由 C-175 R1 SSOT 统一管理
- 可信度分级只影响**是否走 fallback**，不影响 clamp 范围
- 如果要放宽 clamp，必须先证伪"二次放大在 hp 乘数不在 clamp"的假设（Plan 3 前只读实验）

---

## 三、分桶演进（先单维度，后三维）

### 3.1 分桶 = C-161 演进（先跑通单维度）

C-161（λ 可靠性曲线）当前只按 λ_magnitude 单一维度分桶。**三维桶（λ_magnitude × source_confidence × league_rho_magnitude）是 C-161 的扩展**，不另立：

```
Phase 1（当前）: C-161 单维度（λ_magnitude）
  → 分桶: [0.5,1.5) / [1.5,2.5) / [2.5,4.0]
  → 指标: λ bias + G1 Top1 命中率

Phase 2（Plan 3 后）: 加入第二维度 source_confidence
  → 分桶: λ_magnitude × src_tiers 双维度（12 桶）
  → 指标: 桶级 λ bias + 桶级 G1~G5 + 桶级 PCA 共线性

Phase 3（更远）: 加入第三维度 league_rho_magnitude
  → 分桶: 三维 24 桶
  → 指标: 全桶级指标 + 桶间交互效应
```

### 3.2 为什么先单维度

**小步快跑**原则：三维桶 = 24 桶，但 fresh 池 n≥200 时单桶只有 n≈8，不足以做桶级统计。先跑通单维度（n≈67/桶），等 Plan 3 后 fresh-n≥300 再谈双维度。

### 3.3 Phase 1 单维度基线实测（2026-10-21，C-161 深化）

**数据源**：`scripts/lambda_reliability_monitor.py` §七 桶级预测质量（JOIN post_match_review，n=307）

**全样本（pre-bisect，307 场）桶级读数**：

| λ和 桶 | n | 桶内 λ和 均值 | 实际进球均值 | 总量偏差 | Score Top1 | WDL 正确 | LogLoss |
|---|---|---|---|---|---|---|---|
| <2.2 | 3 | 2.100 | 2.000 | -0.10 | 33.3% | 33.3% | 1.0862 |
| 2.2-2.6 | 25 | 2.473 | 2.462 | -0.01 | 28.0% | 44.0% | 1.0174 |
| 2.6-3.0 | 47 | 2.790 | 2.542 | -0.25 | 10.6% | 36.2% | 1.1580 |
| 3.0-3.4 | 52 | 3.195 | 3.088 | -0.11 | 13.5% | 36.5% | 1.0549 |
| ≥3.4 | 180 | 4.345 | 3.358 | **-0.99** | **7.2%** | **60.6%** | **0.9046** |

**双维度发现（非分桶，来自同一数据）**：

1. **λ 校准偏差集中于尾部**：低四桶偏差 -0.01~-0.25（近校准），≥3.4 桶偏差 **-0.99**（结构性高估）
2. **比分预测在高 λ 场显著劣化**：≥3.4 桶 Top1=7.2% vs 低四桶均值 21.4%（差 **+14.1pp**）→ 尾部高估导致比分模型在极端 λ 场精度骤降
3. **反直觉：WDL 在高 λ 场反而最好**：≥3.4 桶 WDL=60.6% vs 低四桶均值 37.5%（差 **+23.0pp**）
   - 物理解释：高 λ 场 = 强弱分明场 → 胜负方向易判（WDL 好），但总进球量大且离散度高 → 比分难猜（Top1 差）
   - 对 bisect 的含义：bisect 裁剪尾部高估是**总量校准**，不是比分精度的直接解——比分精度需要 ρ_bv 估计或 IPF 同时兼顾

**Phase 1 基线对 Phase 2/3 的启示**：
- 单维度 λ_magnitude 已暴露**结构性双重现象**：尾部 λ 高估 + 比分精度骤降 + WDL 精度反而好
- Phase 2 加入 source_confidence 维度后，可以验证：**低可信场是否尾部高估更严重**（可信场 source_confidence 高 → λ 更准 → 尾部偏差小）
- 三维桶（Phase 3）需要 fresh-n≥300 后再开，否则单桶 n<10 无统计力

---

## 四、对拍脚本（implied_lambda_crosscheck.py）

### 4.1 裁决降级为"一致性 tripwire"（不是互证）

**裁决理由**：原脚本把四通道隐含 λ 反推做"互证"，但 TG 和比分从同一 λ 派生 → 反推 λ 必然≈原 λ（恒等式不是互证）。真正有独立信息的是：

| 通道 | 独立信息？ | 物理意义 |
|---|---|---|
| Stacking WDL 反推 λ vs λ 链 | ✅ 有 | = C-119 自检行的数学版（Stacking 5 子模型融合 vs λ 链直接算，两者信息源不同） |
| 让球反推 λ | ✅ 有 | 让球赔率的隐含强度差 vs λ 链的 WDL 隐含强度差 |
| TG 反推 λ | ❌ 恒等式 | TG 从 λ 派生 → λ 从 TG 反推必然≈原 λ |
| 比分 Top5 反推 λ | ❌ 恒等式 | Top5 从 λ+ρ 派生 → λ 从 Top5 反推必然≈原 λ（ρ 已知） |

**修正**：对拍脚本只展示**有独立信息的两组对比**（Stacking WDL vs λ 链 + 让球 vs λ 链），TG 和比分通道标注为"恒等式，跳过"。

### 4.2 IPF 反证实验（提前跑，不等 Plan 3）

**裁决**：IPF 反证是纯网格数学的只读实验（锁 HCP/TG 边缘重加权 vs 锁 WDL 边缘），不碰生产 λ、不需要等 Plan 3——**现在就能出数**。

```
IPF 反证实验设计：
  正向 IPF（当前）: 用 WDL 重加权网格 → 锁 WDL 边缘（= t006 L109-124）
  反向 IPF（实验）: 用 HCP（handicap=0 的 draw 概率）重加权网格 → 锁 HCP draw 边缘

  对比指标：
    - 正向 IPF 的 WDL 边缘 vs Stacking WDL（精确相等，验证 IPF 收敛）
    - 反向 IPF 的 WDL 边缘 vs Stacking WDL（如果差 > 3pp → IPF 传导链有结构性偏置）
    - 正向 IPF 的 HCP draw vs 反向 IPF 的 HCP draw（如果差 > 2pp → 让球校准有独立空间）
```

---

## 五、执行节奏（修订版）

```
今天（2026-10-21，全部零模型/只读）：
  ① 核实 L1028 meta 降级判据 + 报告方法串对齐 → 已完成（meta 存在，走 L1）
  ② 跨任务一致性面板 = C-119 扩展 → 对拍脚本修正恒等式
  ③ 口径 SSOT 登记（三条权威读数）
  ④ 双变量闸门 0（读搁置档案）+ 闸门 2 补主指标 + ρ_bv 协议 → 已完成
  ⑤ IPF 反证只读实验 → 提前跑
  ⑥ C-161 单维度曲线继续（三维桶后议）
  ⑦ λ-src-tiers 改名另立候选 → 本文档

11 月中下旬：C-013 裁决 + 继承复测
12 月：Plan 3 裁决（原 bisect 语义不变 = λh/λa 比值分割）
窗口 C：校准包（WDL 校准）
之后：非 WDL 学习层候选
```

---

## 六、关联条目

| 关联 | 说明 |
|---|---|
| C-175（ρ 统一） | λ-src-tiers 前置；分桶维度 C 的 ρ 载体 |
| C-177（闸门 2） | ρ_bv 估计协议 |
| C-161（λ 可靠性曲线） | 分桶演进母本（单维度先跑通） |
| Plan 3 bisect（λh/λa 比值分割） | 完全独立的候选，不与 λ-src-tiers 打包 |
| 病灶 1+2 | λ-src-tiers 缓解单点故障影响面；对拍脚本量化共线性 |
| 病灶 3（IPF 偏差传导） | IPF 反证实验验证结构性偏置 |
