# 真实首发反事实对拍：WDL 概率敏感性（C-112 前置评估）

- 生成时间：2026-10-15 22:27:36 | 数据：`data/odds.db`（只读）
- 窗口：model_predictions WDL_home ≥ 2026-10-01（实际 2026-10-10~13）；候选 47 场，阵容门通过 47 场，有效对拍 47 场
- 推理路径：**子模型近似**。XGBoost/LightGBM 用 `20261007_193924` 版本 pkl 重算（预测窗口内生产生效版本）；Dixon-Coles/Elo/贝叶斯直接复用赛前报告 md 渲染值（三者不消费 pa_*）；LR meta-learner 融合（同生产）。特征行走生产同一构建链（load_match_data_odds + prime 虚拟行 + build_all_features），pa_* 即 sofascore_team_features 落库值
- Platt 校准模式：`platt`（以重算子模型 vs 报告渲染值平均绝对误差择优：platt=0.56pp(n=94), raw=0.56pp(n=94)）；基线复现误差（Stacking 前子模型平均）≈ 0.61pp；整链复现误差（基线 Stacking vs 报告融合行）≈ 2.15pp
- 校正口径：pa_xi_* 用真实首发×赛前加权基线重算；pa_availability/pa_missing_impact 按生产公式重算（missing = 核心池 − 整场出场名单）；其余 7 维 pa 不变，其余 244 维特征不变

## 汇总

| 指标 | 值 |
|---|---|
| 有效样本 | 47 |
| 平均 \|Δprob\|（三向平均） | 0.11 pp |
| 平均最大 \|Δprob\|（每场三向取最大再平均） | 0.17 pp |
| P50 / P90 最大 \|Δprob\| | 0.06 / 0.43 pp |
| argmax 翻转 | 0/47（0.0%） |

## 按 \|Δpa_missing_impact\| 分桶（每场取主客两侧最大值）

| 桶 | 场次 | 平均最大 Δpp | 翻转 |
|---|---:|---:|---:|
| <2% | 21 | 0.22 | 0 |
| 2-10% | 15 | 0.08 | 0 |
| >10% | 11 | 0.19 | 0 |

## Go / No-Go

- 判据：平均最大 Δ<1pp 且零翻转 → 维持现状；Δ≥1pp 或有翻转 → 立项 C-112
- 实测：平均最大 Δ = **0.17 pp**，翻转 **0** 场 → **维持现状（C-112 暂不立项）**

### 关键观察

- Δ 的主要驱动是 **pa_xi_*（XI 强度）**而非 pa_missing_impact：Δ 最大的 3 场中 3 场 |Δpa_missing_impact|<2%（如 Borussia Dortmund vs SV Werder Bremen Δ=1.08pp 而 Δmiss=0.000）——真实首发改变了推算 XI 的评分/xG 强度
- 因此按 |Δpa_missing_impact| 分桶不单调（missing_impact 仅是 254 维中 2 维）；若立项 C-112，价值主要在「XI 强度用真实首发」，而非伤停影响度口径

## 每场明细

| 日期 | 对阵 | Δ主胜pp | Δ平局pp | Δ客胜pp | 最大Δpp | 翻转 | 基线方向 | Δmiss(h) | Δmiss(a) | 融合 |
|---|---|---:|---:|---:|---:|:---:|:---:|---:|---:|---|
| 2026-10-10 | Borussia Dortmund vs SV Werder Bremen | +1.08 | -0.54 | -0.55 | 1.08 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-10 | Lille vs Le Havre | +0.86 | -0.51 | -0.35 | 0.86 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-10 | Aston Villa vs Brentford | -0.58 | -0.18 | +0.77 | 0.77 | 否 | 客胜 | 0.000 | 0.006 | meta(5/5) |
| 2026-10-11 | AS Monaco vs Toulouse | +0.56 | -0.23 | -0.32 | 0.56 | 否 | 主胜 | 0.208 | 0.000 | meta(5/5) |
| 2026-10-11 | Como vs AS Roma | -0.44 | +0.33 | +0.11 | 0.44 | 否 | 客胜 | 0.000 | 0.035 | meta(5/5) |
| 2026-10-10 | Málaga CF vs Espanyol | -0.40 | -0.02 | +0.42 | 0.42 | 否 | 客胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-11 | Crystal Palace vs Nottingham Forest | +0.29 | +0.08 | -0.38 | 0.38 | 否 | 客胜 | 0.000 | 0.009 | meta(5/5) |
| 2026-10-10 | Chelsea vs Bournemouth | -0.36 | +0.11 | +0.24 | 0.36 | 否 | 主胜 | 0.273 | 0.060 | meta(5/5) |
| 2026-10-10 | Ipswich Town vs Fulham | +0.18 | +0.09 | -0.27 | 0.27 | 否 | 客胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-11 | Stade Brestois vs Angers | +0.26 | -0.16 | -0.10 | 0.26 | 否 | 主胜 | 0.058 | 0.000 | meta(5/5) |
| 2026-10-11 | 1. FC Köln vs Borussia M'gladbach | -0.24 | +0.15 | +0.09 | 0.24 | 否 | 主胜 | 0.258 | 0.005 | meta(5/5) |
| 2026-10-11 | Paris Saint-Germain vs Le Mans | -0.24 | +0.13 | +0.11 | 0.24 | 否 | 主胜 | 0.028 | 0.141 | meta(5/5) |
| 2026-10-11 | RB Leipzig vs Eintracht Frankfurt | -0.23 | +0.07 | +0.16 | 0.23 | 否 | 主胜 | 0.125 | 0.000 | meta(5/5) |
| 2026-10-10 | Sunderland vs Brighton & Hove Albion | -0.18 | -0.06 | +0.23 | 0.23 | 否 | 客胜 | 0.340 | 0.011 | meta(5/5) |
| 2026-10-11 | Lorient vs Paris FC | +0.20 | -0.15 | -0.05 | 0.20 | 否 | 客胜 | 0.011 | 0.000 | meta(5/5) |
| 2026-10-13 | Atalanta vs Venezia | -0.17 | +0.08 | +0.08 | 0.17 | 否 | 主胜 | 0.000 | 0.029 | meta(5/5) |
| 2026-10-11 | Nice vs RC Strasbourg | +0.12 | -0.07 | -0.05 | 0.12 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-12 | Real Racing Club vs Valencia | +0.08 | -0.12 | +0.04 | 0.12 | 否 | 主胜 | 0.352 | 0.000 | meta(5/5) |
| 2026-10-10 | Deportivo Alavés vs Atlético Madrid | +0.11 | -0.02 | -0.09 | 0.11 | 否 | 客胜 | 0.000 | 0.011 | meta(5/5) |
| 2026-10-11 | Liverpool FC vs Manchester City | +0.10 | -0.09 | -0.02 | 0.10 | 否 | 客胜 | 0.080 | 0.000 | meta(5/5) |
| 2026-10-10 | Rayo Vallecano vs Athletic Club | -0.08 | +0.06 | +0.02 | 0.08 | 否 | 客胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-11 | SC Freiburg vs FC Schalke 04 | +0.04 | -0.07 | +0.03 | 0.07 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-10 | 1. FC Union Berlin vs SV 07 Elversberg | -0.04 | +0.06 | -0.02 | 0.06 | 否 | 主胜 | 0.094 | 0.000 | meta(5/5) |
| 2026-10-10 | RC Lens vs Olympique Lyonnais | +0.06 | -0.02 | -0.04 | 0.06 | 否 | 主胜 | 0.037 | 0.000 | meta(5/5) |
| 2026-10-11 | Lecce vs Bologna | -0.05 | +0.06 | -0.01 | 0.06 | 否 | 客胜 | 0.089 | 0.000 | meta(5/5) |
| 2026-10-10 | SC Paderborn 07 vs VfB Stuttgart | -0.03 | +0.06 | -0.03 | 0.06 | 否 | 客胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-13 | Levante UD vs Sevilla | +0.05 | -0.04 | -0.01 | 0.05 | 否 | 客胜 | 0.000 | 0.026 | meta(5/5) |
| 2026-10-10 | FC Augsburg vs FC Bayern München | -0.05 | +0.02 | +0.04 | 0.05 | 否 | 客胜 | 0.270 | 0.000 | meta(5/5) |
| 2026-10-11 | SSC Napoli vs Frosinone | +0.05 | -0.03 | -0.02 | 0.05 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-10 | Arsenal vs Leeds United | +0.05 | -0.02 | -0.02 | 0.05 | 否 | 主胜 | 0.011 | 0.000 | meta(5/5) |
| 2026-10-12 | Cagliari vs Juventus | +0.04 | +0.01 | -0.04 | 0.04 | 否 | 客胜 | 0.000 | 0.012 | meta(5/5) |
| 2026-10-11 | Hull City vs Everton | +0.02 | -0.01 | -0.01 | 0.02 | 否 | 客胜 | 0.036 | 0.000 | meta(5/5) |
| 2026-10-13 | Torino vs Udinese | +0.02 | -0.01 | -0.00 | 0.02 | 否 | 主胜 | 0.000 | 0.012 | meta(5/5) |
| 2026-10-13 | Coventry City vs Newcastle United | -0.00 | -0.00 | +0.01 | 0.01 | 否 | 客胜 | 0.000 | 0.300 | meta(5/5) |
| 2026-10-10 | 1. FSV Mainz 05 vs Bayer 04 Leverkusen | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 客胜 | 0.000 | 0.108 | meta(5/5) |
| 2026-10-10 | Genoa vs Fiorentina | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 客胜 | 0.037 | 0.000 | meta(5/5) |
| 2026-10-10 | TSG Hoffenheim vs Hamburger SV | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.008 | 0.019 | meta(5/5) |
| 2026-10-11 | FC Barcelona vs Getafe | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-11 | Inter vs Parma | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.000 | 0.003 | meta(5/5) |
| 2026-10-11 | Lazio vs Monza | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.017 | 0.000 | meta(5/5) |
| 2026-10-11 | Manchester United vs Tottenham Hotspur | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.000 | 0.049 | meta(5/5) |
| 2026-10-11 | Real Madrid vs Villarreal | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.000 | 0.000 | meta(5/5) |
| 2026-10-11 | Real Sociedad vs Deportivo de A Coruña | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.000 | 0.364 | meta(5/5) |
| 2026-10-11 | Stade Rennais vs Auxerre | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.028 | 0.000 | meta(5/5) |
| 2026-10-12 | Real Betis vs Osasuna | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 主胜 | 0.000 | 0.049 | meta(5/5) |
| 2026-10-12 | Sassuolo vs AC Milan | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 客胜 | 0.034 | 0.016 | meta(5/5) |
| 2026-10-12 | Troyes vs Olympique de Marseille | +0.00 | +0.00 | +0.00 | 0.00 | 否 | 客胜 | 0.015 | 0.042 | meta(5/5) |

---

> 脚注1：真实首发为赛后回溯值，代理「临场官方首发」；球员统计仍为赛前可得（无泄漏），
> 但生产赛前拿到的官方名单口径与赛后首发不完全一致 → 本 Δ 为**上限估计**。
> 脚注2：XGBoost/LightGBM 重算基于生产同链特征行；子模型复现误差 ≈ 0.61pp、整链复现误差 ≈ 2.15pp（vs 报告渲染值），
> 主要来自批次差异（生产分批 prime + 当时历史截断面）。Platt 双模式误差完全一致，
> 原因：`_load_platt_calibration` 按 `xgboost_/lightgbm_calibration.json` 找文件，
> 而 assets 实际文件名为 `xgb_/lgb_calibration.json`（2026-10-14 生成）→ 两模式均未校准，
> 恰与预测当时（校准文件尚不存在）的生产行为一致，对拍双变体同口径。
> 脚注3：融合用报告渲染的 DC/Elo/贝叶斯 + 重算 XGB/LGB；若报告缺子模型行则该场剔除。