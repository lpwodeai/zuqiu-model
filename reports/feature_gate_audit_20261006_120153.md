# 特征准入闸年度体检报告（WDL 生产特征集）

> 生成: 20261006_120153 ｜ D-20261006-052 轨 A ｜ 特征构建: build_all_features(slim_odds, ts_odds, consensus_odds) ｜ 样本 n=18163 ｜ 维度 254

## 层 1：注册校验（D-009）

- 已注册: 134/254
- 未注册: **120**（清单如下）

| 未注册特征 |
|---|
| odds_ts_devig_win_drift |
| odds_ts_devig_draw_drift |
| odds_ts_devig_lose_drift |
| odds_ts_devig_win_close |
| odds_ts_hcp_volatility |
| odds_ts_hcp_devig_home_drift |
| odds_ts_hcp_devig_home_close |
| odds_ts_ou25_volatility |
| odds_ts_ou25_devig_over_drift |
| odds_ts_ou25_devig_over_close |
| odds_ts_xmkt_wdl_hcp_gap |
| odds_ts_xmkt_direction_agree |
| strength_closeness |
| strength_gap_indicator |
| strength_balance |
| draw_odds_stability |
| odds_volatility_balance |
| draw_vol_relative |
| sofa_rat_5g_home |
| sofa_xg_5g_home |
| sofa_xa_5g_home |
| sofa_pass_sr_5g_home |
| sofa_longball_sr_5g_home |
| sofa_cross_sr_5g_home |
| sofa_dribble_sr_5g_home |
| sofa_tackle_5g_home |
| sofa_interception_5g_home |
| sofa_duel_sr_5g_home |
| sofa_aerial_sr_5g_home |
| sofa_recovery_5g_home |
| sofa_poss_lost_5g_home |
| sofa_big_chance_c_5g_home |
| sofa_big_chance_m_5g_home |
| sofa_sprint_km_5g_home |
| sofa_hsr_km_5g_home |
| sofa_total_dist_km_5g_home |
| sofa_gk_saves_5g_home |
| sofa_gk_goals_prev_5g_home |
| sofa_clearance_5g_home |
| sofa_formation_consistency_home |
| sofa_rat_std_5g_home |
| sofa_fw_goals_5g_home |
| sofa_fw_assists_5g_home |
| sofa_fw_touches_5g_home |
| sofa_fw_rat_5g_home |
| sofa_mf_pass_5g_home |
| sofa_mf_touches_5g_home |
| sofa_mf_rat_5g_home |
| sofa_df_interception_5g_home |
| sofa_df_tackle_5g_home |
| sofa_df_duel_sr_5g_home |
| sofa_df_rat_5g_home |
| sofa_rat_5g_away |
| sofa_xg_5g_away |
| sofa_xa_5g_away |
| sofa_pass_sr_5g_away |
| sofa_longball_sr_5g_away |
| sofa_cross_sr_5g_away |
| sofa_dribble_sr_5g_away |
| sofa_tackle_5g_away |
| sofa_interception_5g_away |
| sofa_duel_sr_5g_away |
| sofa_aerial_sr_5g_away |
| sofa_recovery_5g_away |
| sofa_poss_lost_5g_away |
| sofa_big_chance_c_5g_away |
| sofa_big_chance_m_5g_away |
| sofa_sprint_km_5g_away |
| sofa_hsr_km_5g_away |
| sofa_total_dist_km_5g_away |
| sofa_gk_saves_5g_away |
| sofa_gk_goals_prev_5g_away |
| sofa_clearance_5g_away |
| sofa_formation_consistency_away |
| sofa_rat_std_5g_away |
| sofa_fw_goals_5g_away |
| sofa_fw_assists_5g_away |
| sofa_fw_touches_5g_away |
| sofa_fw_rat_5g_away |
| sofa_mf_pass_5g_away |
| sofa_mf_touches_5g_away |
| sofa_mf_rat_5g_away |
| sofa_df_interception_5g_away |
| sofa_df_tackle_5g_away |
| sofa_df_duel_sr_5g_away |
| sofa_df_rat_5g_away |
| pa_xi_rating_home |
| pa_xi_rating_away |
| pa_xi_xg_home |
| pa_xi_xg_away |
| pa_xi_xa_home |
| pa_xi_xa_away |
| pa_core_xg_share_home |
| pa_core_xg_share_away |
| pa_core_dependency_home |
| pa_core_dependency_away |
| pa_availability_home |
| pa_availability_away |
| pa_missing_impact_home |
| pa_missing_impact_away |
| pa_fatigue_7d_home |
| pa_fatigue_7d_away |
| pa_fatigue_14d_home |
| pa_fatigue_14d_away |
| pa_rest_days_home |
| pa_rest_days_away |
| pa_squad_stability_home |
| pa_squad_stability_away |
| pa_formation_std_home |
| pa_formation_std_away |
| mkt_imp_win |
| mkt_imp_draw |
| mkt_imp_lose |
| mkt_dev_win |
| mkt_dev_draw |
| mkt_dev_lose |
| mkt_dev_abs |
| mkt_dispersion |
| mkt_company_count |
| mkt_return |

## 层 2：内部冗余簇（|r|>0.8）

- 高相关对数: **2539**

| 特征 A | 特征 B | \|r\| |
|---|---|---|
| elo_home_expected | elo_away_expected | 1.000 |
| tg_over_25_prob | tg_under_25_prob | 1.000 |
| odds_confidence | wdl_favorite_prob | 1.000 |
| has_hcp_odds | has_tg_odds | 1.000 |
| sofa_rat_5g_away | pa_xi_rating_away | 1.000 |
| sofa_rat_5g_home | pa_xi_rating_home | 1.000 |
| score_over_25_prob | score_expected_goals | 0.999 |
| tg_over_25_prob | tg_expected | 0.999 |
| tg_under_25_prob | tg_expected | 0.999 |
| sofa_duel_sr_5g_away | sofa_df_duel_sr_5g_away | 0.998 |
| sofa_duel_sr_5g_home | sofa_df_duel_sr_5g_home | 0.998 |
| sofa_duel_sr_5g_away | sofa_aerial_sr_5g_away | 0.997 |
| sofa_duel_sr_5g_home | sofa_aerial_sr_5g_home | 0.997 |
| sofa_rat_5g_home | sofa_mf_rat_5g_home | 0.997 |
| sofa_rat_5g_away | sofa_mf_rat_5g_away | 0.997 |
| sofa_mf_rat_5g_home | pa_xi_rating_home | 0.997 |
| sofa_pass_sr_5g_home | sofa_duel_sr_5g_home | 0.997 |
| sofa_pass_sr_5g_away | sofa_duel_sr_5g_away | 0.997 |
| sofa_mf_rat_5g_away | pa_xi_rating_away | 0.997 |
| sofa_rat_5g_away | sofa_df_rat_5g_away | 0.997 |
| sofa_rat_5g_home | sofa_df_rat_5g_home | 0.997 |
| sofa_duel_sr_5g_home | sofa_duel_sr_5g_away | 0.997 |
| elo_diff | elo_ratio | 0.997 |
| sofa_df_rat_5g_away | pa_xi_rating_away | 0.997 |
| sofa_df_rat_5g_home | pa_xi_rating_home | 0.997 |
| has_hcp_odds | odds_coverage | 0.997 |
| has_tg_odds | odds_coverage | 0.997 |
| sofa_duel_sr_5g_home | pa_core_dependency_home | 0.996 |
| sofa_pass_sr_5g_home | pa_xi_rating_home | 0.996 |
| sofa_duel_sr_5g_away | pa_core_dependency_away | 0.996 |
| ... | 共 2539 对，仅列前 30 | |

## 层 3：importance 淘汰候选（gain 占比 <1%）

- 低于阈值: **251/254** 维（合计 gain 占比 80.3%）

| 特征 | gain 占比 |
|---|---|
| has_wdl_odds | 0.00% |
| has_hcp_odds | 0.00% |
| has_tg_odds | 0.00% |
| odds_coverage | 0.00% |
| wdl_favorite | 0.00% |
| wdl_favorite_prob | 0.00% |
| sofa_sprint_km_5g_home | 0.00% |
| sofa_hsr_km_5g_home | 0.00% |
| sofa_total_dist_km_5g_home | 0.00% |
| sofa_total_dist_km_5g_away | 0.00% |
| sofa_hsr_km_5g_away | 0.00% |
| is_weekend | 0.00% |
| sofa_sprint_km_5g_away | 0.00% |
| league_西甲 | 0.01% |
| is_late_season | 0.01% |
| league_英超 | 0.01% |
| league_德甲 | 0.03% |
| home_recent_form | 0.03% |
| league_意甲 | 0.04% |
| league_法甲 | 0.04% |
| is_early_season | 0.04% |
| home_consecutive_wins | 0.04% |
| h2h_matches | 0.04% |
| away_away_win_rate | 0.04% |
| h2h_last_result | 0.05% |
| away_recent_form | 0.05% |
| away_consecutive_wins | 0.05% |
| h2h_away_streak | 0.06% |
| tg_under_25_prob | 0.06% |
| recent_form_diff | 0.06% |
| is_mid_season | 0.06% |
| home_home_goals | 0.06% |
| away_home_advantage | 0.06% |
| sofa_formation_consistency_home | 0.07% |
| wdl_implied_win | 0.07% |
| sofa_formation_consistency_away | 0.07% |
| pa_xi_xg_away | 0.08% |
| strength_gap_indicator | 0.08% |
| h2h_home_streak | 0.08% |
| hcp_kelly_win | 0.08% |
| pa_xi_xa_away | 0.08% |
| tg_expected | 0.09% |
| wdl_kelly_win | 0.09% |
| home_consecutive_losses | 0.09% |
| sofa_xg_5g_away | 0.09% |
| away_consecutive_undefeated | 0.10% |
| home_home_win_rate | 0.10% |
| sofa_xa_5g_away | 0.10% |
| home_consecutive_undefeated | 0.11% |
| pa_core_xg_share_home | 0.11% |
| odds_confidence | 0.11% |
| pa_availability_home | 0.11% |
| odds_ts_xmkt_direction_agree | 0.11% |
| strength_closeness | 0.12% |
| pa_xi_xa_home | 0.12% |
| hcp_implied_win | 0.12% |
| wdl_implied_lose | 0.12% |
| elo_away_expected | 0.13% |
| hcp_implied_lose | 0.13% |
| sofa_xa_5g_home | 0.13% |
| wdl_kelly_lose | 0.13% |
| wdl_draw_change_rate | 0.13% |
| pa_xi_xg_home | 0.14% |
| pa_missing_impact_away | 0.14% |
| day_of_week | 0.14% |
| pa_core_xg_share_away | 0.14% |
| hcp_implied_draw | 0.14% |
| odds_entropy | 0.15% |
| away_form_trend | 0.15% |
| wdl_implied_draw | 0.16% |
| away_consecutive_losses | 0.16% |
| wdl_lose_change_rate | 0.17% |
| sofa_xg_5g_home | 0.17% |
| pa_availability_away | 0.17% |
| pa_rest_days_home | 0.18% |
| away_away_goals | 0.18% |
| home_form_trend | 0.18% |
| hcp_win_change_rate | 0.18% |
| hcp_kelly_draw | 0.18% |
| wdl_win_change_rate | 0.19% |
| hcp_lose_change_rate | 0.20% |
| hcp_kelly_lose | 0.20% |
| month | 0.20% |
| pa_rest_days_away | 0.20% |
| away_home_win_rate | 0.21% |
| tg_over_25_prob | 0.21% |
| home_home_advantage | 0.21% |
| elo_ratio | 0.21% |
| undefeated_diff | 0.21% |
| wdl_kelly_draw | 0.22% |
| h2h_goal_diff_avg | 0.22% |
| odds_ts_devig_win_drift | 0.22% |
| away_home_goals | 0.22% |
| pa_squad_stability_away | 0.22% |
| h2h_away_win_rate | 0.23% |
| sofa_gk_goals_prev_5g_away | 0.23% |
| odds_ts_devig_lose_drift | 0.24% |
| pa_fatigue_7d_home | 0.24% |
| elo_home_expected | 0.25% |
| score_entropy | 0.25% |
| odds_ts_hcp_devig_home_close | 0.25% |
| sofa_pass_sr_5g_away | 0.26% |
| elo_draw_prob | 0.26% |
| home_away_win_rate | 0.26% |
| sofa_gk_goals_prev_5g_home | 0.26% |
| h2h_draw_rate | 0.26% |
| streak_diff | 0.26% |
| sofa_mf_pass_5g_away | 0.26% |
| hcp_draw_change_rate | 0.27% |
| pa_squad_stability_home | 0.27% |
| pa_fatigue_7d_away | 0.27% |
| home_win_rate | 0.28% |
| score_top3_concentration | 0.29% |
| sofa_mf_pass_5g_home | 0.30% |
| h2h_home_win_rate | 0.30% |
| draw_odds_stability | 0.30% |
| wdl_win_volatility | 0.30% |
| sofa_rat_5g_away | 0.30% |
| odds_ts_devig_draw_drift | 0.31% |
| sofa_fw_goals_5g_home | 0.31% |
| wdl_draw_volatility | 0.31% |
| form_trend_diff | 0.31% |
| pa_missing_impact_home | 0.32% |
| pa_formation_std_home | 0.32% |
| pa_core_dependency_away | 0.32% |
| pa_xi_rating_away | 0.32% |
| sofa_mf_touches_5g_away | 0.33% |
| mkt_dev_lose | 0.33% |
| odds_ts_xmkt_wdl_hcp_gap | 0.33% |
| sofa_rat_5g_home | 0.33% |
| sofa_fw_touches_5g_home | 0.34% |
| sofa_longball_sr_5g_home | 0.34% |
| wdl_early_trend | 0.34% |
| away_loss_rate | 0.34% |
| away_avg_goals | 0.34% |
| sofa_longball_sr_5g_away | 0.35% |
| sofa_mf_touches_5g_home | 0.35% |
| odds_ts_hcp_devig_home_drift | 0.35% |
| pa_xi_rating_home | 0.35% |
| sofa_df_interception_5g_home | 0.36% |
| wdl_win_acceleration | 0.36% |
| mkt_dev_win | 0.37% |
| sofa_duel_sr_5g_home | 0.37% |
| pa_core_dependency_home | 0.37% |
| score_over_25_prob | 0.37% |
| score_expected_goals | 0.37% |
| elo_diff | 0.38% |
| h2h_avg_goals_home | 0.38% |
| odds_volatility_balance | 0.38% |
| odds_ts_ou25_volatility | 0.38% |
| away_win_rate | 0.38% |
| wdl_total_change | 0.38% |
| sofa_big_chance_c_5g_home | 0.38% |
| wdl_mid_stability | 0.39% |
| home_away_goals | 0.39% |
| sofa_fw_assists_5g_home | 0.39% |
| odds_ts_hcp_volatility | 0.40% |
| sofa_tackle_5g_away | 0.40% |
| sofa_tackle_5g_home | 0.40% |
| sofa_poss_lost_5g_away | 0.40% |
| sofa_recovery_5g_home | 0.41% |
| sofa_aerial_sr_5g_home | 0.41% |
| sofa_pass_sr_5g_home | 0.41% |
| mkt_company_count | 0.41% |
| pa_fatigue_14d_away | 0.41% |
| sofa_df_duel_sr_5g_away | 0.41% |
| wdl_update_frequency | 0.41% |
| goals_diff | 0.41% |
| sofa_interception_5g_away | 0.41% |
| sofa_fw_goals_5g_away | 0.42% |
| sofa_mf_rat_5g_home | 0.42% |
| bookmaker_margin | 0.42% |
| sofa_duel_sr_5g_away | 0.42% |
| sofa_df_interception_5g_away | 0.42% |
| pa_formation_std_away | 0.42% |
| sofa_clearance_5g_home | 0.42% |
| away_games_played | 0.42% |
| home_games_played | 0.43% |
| score_draw_prob | 0.43% |
| away_elo | 0.43% |
| sofa_gk_saves_5g_home | 0.43% |
| h2h_avg_total_goals | 0.44% |
| sofa_df_duel_sr_5g_home | 0.44% |
| sofa_big_chance_m_5g_away | 0.45% |
| venue_diff | 0.45% |
| elo_confidence | 0.45% |
| h2h_avg_goals_away | 0.46% |
| pa_fatigue_14d_home | 0.46% |
| sofa_big_chance_m_5g_home | 0.46% |
| sofa_interception_5g_home | 0.46% |
| sofa_fw_rat_5g_away | 0.46% |
| wdl_late_trend | 0.46% |
| sofa_poss_lost_5g_home | 0.47% |
| sofa_fw_touches_5g_away | 0.47% |
| sofa_df_tackle_5g_away | 0.47% |
| sofa_aerial_sr_5g_away | 0.48% |
| odds_ts_ou25_devig_over_drift | 0.48% |
| draw_vol_relative | 0.48% |
| sofa_dribble_sr_5g_home | 0.49% |
| home_elo | 0.49% |
| sofa_big_chance_c_5g_away | 0.50% |
| value_bet_away | 0.50% |
| mkt_dev_abs | 0.50% |
| wdl_lose_volatility | 0.50% |
| form_diff | 0.51% |
| defence_diff | 0.51% |
| away_avg_opp_goals | 0.51% |
| away_weighted_win_rate | 0.52% |
| sofa_df_rat_5g_home | 0.53% |
| wdl_sudden_jump | 0.53% |
| sofa_rat_std_5g_away | 0.53% |
| odds_ts_devig_win_close | 0.54% |
| home_weighted_win_rate | 0.54% |
| odds_ts_ou25_devig_over_close | 0.54% |
| mkt_dev_draw | 0.54% |
| sofa_recovery_5g_away | 0.56% |
| sofa_fw_rat_5g_home | 0.56% |
| home_avg_goals | 0.56% |
| sofa_cross_sr_5g_away | 0.57% |
| sofa_df_rat_5g_away | 0.57% |
| score_mode_prob | 0.57% |
| weighted_goals_diff | 0.57% |
| away_goals_std | 0.58% |
| sofa_fw_assists_5g_away | 0.58% |
| value_bet_home | 0.58% |
| home_goals_std | 0.58% |
| sofa_clearance_5g_away | 0.60% |
| sofa_mf_rat_5g_away | 0.61% |
| strength_balance | 0.63% |
| home_draw_rate | 0.63% |
| sofa_cross_sr_5g_home | 0.64% |
| sofa_df_tackle_5g_home | 0.65% |
| home_weighted_avg_goals | 0.66% |
| sofa_gk_saves_5g_away | 0.66% |
| score_home_win_prob | 0.66% |
| goals_stability_diff | 0.67% |
| away_draw_rate | 0.68% |
| away_weighted_avg_goals | 0.68% |
| sofa_rat_std_5g_home | 0.68% |
| home_avg_opp_goals | 0.69% |
| weighted_form_diff | 0.69% |
| home_opponent_avg_win_rate | 0.70% |
| mkt_return | 0.71% |
| home_loss_rate | 0.71% |
| mkt_dispersion | 0.72% |
| opponent_strength_diff | 0.73% |
| sofa_dribble_sr_5g_away | 0.78% |
| away_elo_momentum | 0.84% |
| away_opponent_avg_win_rate | 0.84% |
| home_elo_momentum | 0.87% |
| score_away_win_prob | 0.87% |

### Top10 重要性

| 特征 | gain 占比 |
|---|---|
| mkt_imp_win | 9.11% |
| mkt_imp_lose | 8.91% |
| mkt_imp_draw | 1.65% |
| score_away_win_prob | 0.87% |
| home_elo_momentum | 0.87% |
| away_opponent_avg_win_rate | 0.84% |
| away_elo_momentum | 0.84% |
| sofa_dribble_sr_5g_away | 0.78% |
| opponent_strength_diff | 0.73% |
| mkt_dispersion | 0.72% |

## 解读

- 未注册特征：违反 D-009，需补登记或从特征集移除。
- 高相关对：每对保留业务含义更直接的一个，另一个可进下线候选（参考 D-017 流程）。
- 低重要性特征：不立即删除——先在 shadow 环境验证移除后 RPS 无回归（小样本窗内 importance 有噪声）。
- 本体检建议每年或每轮大特征变更后重跑一次。