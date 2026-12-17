# xG 源波动性族 条件增量重测 — Falsification 报告（第 7 次）

**日期**: 2026-10-29
**状态**: ❌ **不存活 — 候选关闭，状态建模方向在现有数据源上关闭**
**冻结期纪律**: 全只读 SELECT + %TEMP% 脚本，零库写 / 零模型触碰 / 零 scripts/ 改动
**预注册**: `_xg_vol_prereg_20261029.md`（本报告严格对照其 §4 配置、§5 双门槛、§6 收口条款执行）
**前序**: `_vol_incremental_test_20261029.md`（Elo 版波动性，同源家族第 6 次失败）

---

## 1. 本轮假设

xG 与 Elo 是**不同信号源**（`_vol_incremental_test_20261029.md` §7.2 遗留项明确：xG 版不受 Elo 版结论约束）。上轮 xG 版因 understat 桥接率不足（德甲 2%）判不可行；本轮桥接修复（别名表 + UTC+8h 时区对齐）后门 PASS（2023+ 总体 95.0% / 单联赛最低德甲 81.3%，见预注册 §3 执行登记），具备检验条件。

候选特征（6 维，预注册 §1 写死）：序列 `d = xG_for − xG_against`（understat 源），赛前近 6 场联赛等权无衰减——`xg_vol_6`（std）/ `xg_swing_6`（max|d|）/ `xg_alt_6`（变号率），主客各 3 维；历史 <6 场剔除不插补；不加 eff 维。

## 2. 基线与列冻结

基线 = **142 维胖基线**（50 派生 + 92 sofascore），与预注册 §2 完全同源、不增不减。全量 142 列机器 dump 见**附录 A**（脚本启动时自动输出，逐条可见）；附录 A 中赔率族 5 模式全部显式可见：

- `imp_live_w/d/l`（#35-37）、`imp_init_w/d/l`（#38-40）——`odds500_ouzhi_summary.avg_prob_*` devig 归一
- `avg_return_init/live`（#41-42）
- `disp_live_w/d/l`（#43-45）、`disp_init_w/d/l`（#46-48）
- `company_count`（#49）

同族代理（已在基线内，构成先验压制）：`h/a_goals_std`（#14-15）、`goals_stability_diff`（#16）、`sofa_rat_std_5g_*`（#72/106）、`pa_formation_std_*`（#140-141）、`pa_squad_stability_*`（#138-139）、`h/a_cons_*`+`streak_diff`（#17-23）。

## 3. 样本与实验配置（对照预注册 §4）

| 项 | 预注册值 | 实测 |
|---|---|---|
| 样本 | matches × understat 修复后桥接 2023+ 子集 | 候选 5494 → 无桥接剔除 274 → xG 历史 <6 场剔除 56 → **入样 5164** |
| 训练 | match_date ≤ 2025-12-31 | 4156 场 |
| 测试 | > 2025-12-31（OOT，禁 OOF 自比） | 1008 场，WDL = 425/270/313 |
| 赔率覆盖 | — | ouzhi_summary 99.1% |
| sofa 覆盖 | — | 100.0% |
| 模型 | LogisticRegression(C=0.1) + median 插补 + 标准化（诊断性替身） | 同左 |
| 检验 | bootstrap 300 次 95% CI；Bonferroni 第 7 次 α=0.0071 | 同左 |

**诊断替身声明 + 形式缺口声明**（预注册 §4 原文生效）：本轮读数是诊断框架内读数，非生产 Stacking 实测；生产权威读数以 C-144 为准（53.2% 命中 / RPS 0.1972 vs 市场 0.1952）。LR 证伪 ≠ 严格 Stacking 证伪；缓解 = 现役 254 维同族代理多于 142 维，"信号被同族代理吃掉"的失败机制向生产端转移为安全方向。

**保真 sanity check**：BASE AUC 0.6900，与上轮胖基线 0.6907 同量级（样本不同——本轮为 2023+ 桥接子集 5164 场 vs 上轮全样本 5796 场，数字不精确可比，仅作同量级校验）。

## 4. 结果

### 4.1 主对拍

| 模型 | AUC(主胜) | RPS | LogLoss | ECE |
|------|-----------|-----|---------|-----|
| **BASE（胖基线 142 维）** | **0.6900** | **0.20965** | **1.04427** | **0.0732** |
| BASE + xG 波动性 6 维 | 0.6893 | 0.21009 | 1.04729 | 0.0753 |
| ONLY xG（6 维孤立） | 0.5456 | 0.22743 | 1.07641 | 0.0119 |
| ONLY 市场（仅赔率 15 维） | **0.7180** | **0.20063** | 1.00236 | 0.0475 |

### 4.2 双门槛判定（预注册 §5，α=0.0071）

| 门槛 | 实测 | 判定 |
|------|------|------|
| ΔAUC bootstrap 95% CI 不含 0（正向） | [−0.00470, +0.00310] **跨 0** | ❌ |
| ΔAUC 点估计 ≥ +0.005 | **−0.00071**（反方向） | ❌ |
| **总判定** | **【死亡】** | ❌ |

辅助参考：ΔRPS 点估计 −0.00045，95% CI [−0.00134, +0.00058] 跨 0（RPS 降为好，此处亦反方向）；ΔLogLoss = +0.00302（变差）；ΔECE = +0.0021（变差）。**四项指标全部朝反方向**。

### 4.3 关键旁证

- **ONLY-xG AUC = 0.5456**：6 维 xG 波动性自身有微弱但非零的判别力（>0.5），信号**存在**；与 Elo 版孤立 AUC 0.5524 同一量级——不同信号源，同一现象。
- **加入 142 维后增量为负**：信号已被基线同族代理捕获。失败机制与 Elo 版完全一致（`goals_std` / `sofa_rat_std_5g` / `pa_formation_std` / `pa_squad_stability` 吃掉了方差信息）。
- **ONLY 市场 0.7180 > 全部模型**：C-061 口径事实第三次复现（0.7181 → 0.7180），已按裁决入 C-007/C-061 台账，不属于本轮范围。

## 5. 裁决：第七次证伪，按预注册 §6 收口 · 归档入闭合台账

> ⚠️ **完整闭合台账已归档**：`reports/_state_modeling_closure_ledger_20261029.md`（含七连败完整链条、数字骨架、挡箭牌、引用路径）。本报告 §5 以下为第 7 次原始裁决，台账为正式关闭裁决的唯一引用文档。

诚实先验（预注册 §7）兑现：第七次失败概率高，实测死亡。

**按预注册 §6 预承诺执行**：

1. **第七次证伪入链**——证伪链更新：

```
状态建模方向 · 七连败
├─ 第 1-4 次：xG / 位置 / 阵容稳定 / 信任规则                                （既有台账）
├─ 第 5 次：HMM 状态持续性显式建模        → 同一信号重参数化，无新信息
├─ 第 6 次：Elo 版波动性/一致性族         → 正交（r≈0）但零增量，被同族代理捕获
├─ 第 7 次：xG 版波动性族（换信号源重测）  → 孤立 AUC 0.5456 信号存在，增量 −0.00071
│    → 失败机制与第 6 次完全相同：同族代理已饱和
└─ 结论：状态持续性维度对【现有全部数据源】达信息饱和——换信号源不改变结论
```

2. **状态建模方向在现有数据源上关闭**：同族重参数化、窗口/衰减调整、同信号换供应商等尝试不再受理。"新数据源"仅指现役 254 维中无同族代理的新信号族（如球员级 tracking、阵容级特征），其到来时另立新假设、另立预注册，不受本条款约束。

3. 本轮为第 6→7 次的关键补强：第 6 次证伪的是"Elo 序列上的二阶信息"，留下了"xG 是不同信号源"的逃生门；本轮把逃生门关死——**失败机制跨信号源复现，收口证据完整**。本实验的价值在收口证据而非发现信号，与预注册 §7 一致。

## 6. 产出

- 本报告：`reports/_xg_vol_incremental_test_20261029.md`
- 结果 JSON：`reports/_xg_vol_step2_result.json`（含 metrics / delta_auc / delta_rps / gate / α / 三份列清单）
- 预注册：`reports/_xg_vol_prereg_20261029.md`（含命中率门两次判定登记）
- 分析脚本：`%TEMP%\_schema_chk.py` / `%TEMP%\_xg_vol_step2.py`（用后即删）
- 桥接门脚本：`%TEMP%\_xg_bridge_hitrate.py`（FAIL）/ `_xg_bridge_hitrate2.py`（PASS，见预注册 §3）

## 附录 A：142 列全清单（机器 dump，与 JSON 内 cols_derived50 + cols_sofa92 一致）

**50 派生列**（派生规则见附录 B）：

| # | 列 | # | 列 |
|---|---|---|---|
| 0-3 | h/a_avg_goals, h/a_avg_opp_goals | 24-27 | h/a_recent_form, h/a_form_trend |
| 4-9 | h/a_win_rate, h/a_draw_rate, h/a_loss_rate | 28 | form_trend_diff |
| 10-13 | goals_diff, defence_diff, form_diff, recent_form_diff | 29-34 | h/a_elo, elo_diff, h/a_mom5, mom_diff |
| 14-16 | h/a_goals_std, goals_stability_diff | 35-40 | imp_live_w/d/l, imp_init_w/d/l |
| 17-23 | h/a_cons_w/l/u, streak_diff | 41-49 | avg_return_init/live, disp_live_w/d/l, disp_init_w/d/l, company_count |

**92 sofascore 列**（#50-141，= `sofascore_team_features` 表 98 列 − 6 元数据列，含 `sofa_*_home/away` 各 34 + `pa_*` 24）：sofa_rat/xg/xa/pass_sr/longball_sr/cross_sr/dribble_sr/tackle/interception/duel_sr/aerial_sr/recovery/poss_lost/big_chance_c/big_chance_m/sprint_km/hsr_km/total_dist_km/gk_saves/gk_goals_prev/clearance/formation_consistency/rat_std_5g/fw_goals/fw_assists/fw_touches/fw_rat/mf_pass/mf_touches/mf_rat/df_interception/df_tackle/df_duel_sr/df_rat（以上主客各一，#50-117）+ pa_xi_rating/xi_xg/xi_xa/core_xg_share/core_dependency/availability/missing_impact/fatigue_7d/fatigue_14d/rest_days/squad_stability/formation_std（主客各一，#118-141）。

## 附录 B：派生规则（赛前口径，单遍扫描全历史）

- 近 20 场均值/胜率/平率/负率（min 5 场否则 NaN）；`h/a_goals_std` = 近 20 场进球 std(ddof=0)
- `recent_form` = 近 6 场积分均值（min 3 场）；`form_trend` = 近 3 场场均分 − 前 3 场场均分（满 6 场才算）
- streak：`cons_w`/`cons_l`/`cons_u`（连胜/连败/连续不败，按 (队,联赛) 键）
- Elo：K=20，主场优势 60，base 1500；`mom5` = 近 5 场 elo_change 之和
- diff 族：goals_diff = h_avg_goals − a_avg_goals；defence_diff = a_avg_opp_goals − h_avg_opp_goals；form_diff = h_win_rate − a_win_rate；goals_stability_diff = a_goals_std − h_goals_std；streak_diff = h_cons_w − a_cons_w；elo_diff = h_elo − a_elo；mom_diff = h_mom5 − a_mom5
- 赔率族：`odds500_ouzhi_summary` 原生列（带 % 文本，解析后数值化）；`imp_*` = avg_prob_* 三项 devig 归一；sofa 双路 join（fbref_match_mapping 优先，match_id_cn 兜底，同生产 `sofascore_features.py` COALESCE 口径）
- xG 族：understat `datetime` +8h 转北京日期精确桥接；d = xG_for − xG_against，赛前近 6 场等权；vol = std(ddof=0)，swing = max|d|，alt = #{sign(dᵢ)≠sign(dᵢ₋₁)}/5；历史 <6 场剔除
