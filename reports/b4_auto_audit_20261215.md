# B4 auto 条目批量核对 v2（2026-12-15 15:45）

- 基准表：`post_match_review`（自动扫描的真实数据源）
- 交叉校验：`matches`（第二源，不一致 → SOURCE_CONFLICT）
- 判定汇总：OK 58、UNRESOLVED 4

| 判定 | match_id | 联赛 | 断言 | 复盘实际 | 比分 | matches 比分 | 备注 |
|---|---|---|---|---|---|---|---|
| UNRESOLVED | 2026-09-06_Hull_Aston Villa | 英超 | 平局 | — | — | — | post_match_review 无该 match_id |
| UNRESOLVED | 2026-09-06_Schalke 04_FC Bayern München | 德甲 | 平局 | — | — | — | post_match_review 无该 match_id |
| UNRESOLVED | 2026-09-12_1. FC Union Berlin_Schalke 04 | 德甲 | 客胜 | — | — | — | post_match_review 无该 match_id |
| UNRESOLVED | 2026-10-17_拉科鲁尼亚_莱万特 | None | 平局 | — | — | — | post_match_review 无该 match_id |
| OK | 2026-08-22_Nottingham Forest_Leeds United | 英超 | 客胜 | 客胜 | 0:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-23_Atlético Madrid_Villarreal | 西甲 | 平局 | 平局 | 2:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-23_Le Mans_Stade Brestois | 法甲 | 平局 | 平局 | 2:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-23_Nice_Lorient | 法甲 | 平局 | 平局 | 0:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-23_Parma_Cagliari | 意甲 | 客胜 | 客胜 | 0:1 | 0:1 | — |
| OK | 2026-08-23_Troyes_Paris FC | 法甲 | 平局 | 平局 | 0:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-23_Udinese_Como | 意甲 | 平局 | 平局 | 1:1 | 1:1 | — |
| OK | 2026-08-23_Valencia_Celta Vigo | 西甲 | 平局 | 平局 | 0:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-24_Stade Rennais_Paris Saint-Germain | 法甲 | 平局 | 平局 | 2:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-25_Bologna_Lazio | 意甲 | 客胜 | 客胜 | 0:1 | 0:1 | — |
| OK | 2026-08-29_RB Leipzig_Borussia M'gladbach | 德甲 | 主胜 | 主胜 | 3:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-29_RC Strasbourg_RC Lens | 法甲 | 主胜 | 主胜 | 2:1 | 2:1 | — |
| OK | 2026-08-30_Auxerre_Angers | 法甲 | 客胜 | 客胜 | 1:3 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-30_Chelsea_Brighton & Hove Albion | 英超 | 主胜 | 主胜 | 4:3 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-30_Fiorentina_Frosinone | 意甲 | 客胜 | 客胜 | 0:3 | 0:3 | — |
| OK | 2026-08-30_Lorient_Troyes | 法甲 | 客胜 | 客胜 | 1:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-30_Olympique Lyonnais_Le Havre | 法甲 | 平局 | 平局 | 1:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-30_Paris FC_Nice | 法甲 | 主胜 | 主胜 | 3:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-30_Stade Brestois_Toulouse | 法甲 | 平局 | 平局 | 2:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-30_Tottenham Hotspur_Newcastle United | 英超 | 客胜 | 客胜 | 0:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-08-31_Lazio_Genoa | 意甲 | 主胜 | 主胜 | 1:0 | 1:0 | — |
| OK | 2026-09-01_Osasuna_Getafe | 西甲 | 主胜 | 主胜 | 1:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-05_Brighton & Hove Albion_Leeds United | 英超 | 平局 | 平局 | 1:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-06_AS Roma_Atalanta | 意甲 | 主胜 | 主胜 | 2:1 | 2:1 | — |
| OK | 2026-09-06_FC Schalke 04_FC Bayern München | 德甲 | 平局 | 平局 | 0:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-06_Hull City_Aston Villa | 英超 | 平局 | 平局 | 0:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-06_Inter_SSC Napoli | 意甲 | 主胜 | 主胜 | 3:2 | 3:2 | — |
| OK | 2026-09-06_Parma_Monza | 意甲 | 平局 | 平局 | 1:1 | 1:1 | — |
| OK | 2026-09-07_Espanyol_Sevilla | 西甲 | 平局 | 平局 | 1:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-07_Juventus_AC Milan | 意甲 | 平局 | 平局 | 1:1 | 1:1 | — |
| OK | 2026-09-12_1. FC Union Berlin_FC Schalke 04 | 德甲 | 客胜 | 客胜 | 1:3 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-12_Genoa_Frosinone | 意甲 | 平局 | 平局 | 1:1 | 1:1 | — |
| OK | 2026-09-13_1. FC Köln_SV Werder Bremen | 德甲 | 平局 | 平局 | 1:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-13_Atalanta_Cagliari | 意甲 | 客胜 | 客胜 | 1:2 | 1:2 | — |
| OK | 2026-09-13_Le Havre_Angers | 法甲 | 平局 | 平局 | 0:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-13_Le Mans_RC Lens | 法甲 | 平局 | 平局 | 2:2 | 2:2 | — |
| OK | 2026-09-13_Paris FC_Olympique Lyonnais | 法甲 | 平局 | 平局 | 0:0 | 0:0 | — |
| OK | 2026-09-13_Tottenham Hotspur_Everton | 英超 | 平局 | 平局 | 0:0 | 0:0 | — |
| OK | 2026-09-14_Sassuolo_Juventus | 意甲 | 主胜 | 主胜 | 3:2 | 3:2 | — |
| OK | 2026-09-16_Deportivo Alavés_Valencia | 西甲 | 客胜 | 客胜 | 0:1 | 0:1 | — |
| OK | 2026-09-18_Málaga CF_Villarreal | 西甲 | 客胜 | 客胜 | 1:3 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-19_Brentford_Chelsea | 英超 | 主胜 | 主胜 | 3:0 | 3:0 | — |
| OK | 2026-09-19_Brighton & Hove Albion_Arsenal | 英超 | 主胜 | 主胜 | 3:0 | — | matches 无同场（仅复盘表有） |
| OK | 2026-09-19_Eintracht Frankfurt_SC Freiburg | 德甲 | 平局 | 平局 | 2:2 | 2:2 | — |
| OK | 2026-09-19_Monza_Sassuolo | 意甲 | 主胜 | 主胜 | 2:1 | 2:1 | — |
| OK | 2026-09-20_AS Roma_Inter | 意甲 | 平局 | 平局 | 2:2 | 2:2 | — |
| OK | 2026-09-20_Frosinone_Como | 意甲 | 主胜 | 主胜 | 2:0 | 2:0 | — |
| OK | 2026-09-21_SC Paderborn 07_TSG Hoffenheim | 德甲 | 主胜 | 主胜 | 3:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-10-10_Aston Villa_Brentford | 英超 | 平局 | 平局 | 2:2 | 2:2 | — |
| OK | 2026-10-10_Borussia Dortmund_SV Werder Bremen | 德甲 | 平局 | 平局 | 2:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-10-10_Ipswich Town_Fulham | 英超 | 主胜 | 主胜 | 2:1 | 2:1 | — |
| OK | 2026-10-11_AS Monaco_Toulouse | 法甲 | 平局 | 平局 | 2:2 | — | matches 无同场（仅复盘表有） |
| OK | 2026-10-11_Manchester United_Tottenham Hotspur | 英超 | 平局 | 平局 | 1:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-10-12_Cagliari_Juventus | 意甲 | 平局 | 平局 | 1:1 | 1-1 | — |
| OK | 2026-10-13_Coventry City_Newcastle United | 英超 | 主胜 | 主胜 | 4:1 | — | matches 无同场（仅复盘表有） |
| OK | 2026-10-18_La Coruna_Levante UD | 西甲 | 平局 | 平局 | 1:1 | 1:1 | — |
| OK | 2026-10-18_Le Havre_Auxerre | 法甲 | 客胜 | 客胜 | 1:3 | — | matches 无同场（仅复盘表有） |
| OK | 2026-10-19_Venezia_SSC Napoli | 意甲 | 主胜 | 主胜 | 1:0 | 1:0 | — |
