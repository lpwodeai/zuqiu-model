# G2 碰撞清零 执行报告（C-20261020-165）

> 时间：2026-10-20 18:17:42
> 模式：EXECUTE（已写库）

## 总览

- DELETE 行数：**100**
- UPDATE 行数：**0**
- 强制校验① MP 套完整性警告：0 组
- 强制校验② ab_test_log PK 冲突：0 条

## 按表分布

| 表 | DELETE | UPDATE |
|:---|---:|---:|
| prematch_data_quality | 100 | 0 |

## 强制校验①：model_predictions 保留套完整性

✅ 所有 20 组保留套 prediction_type 覆盖 = 并集，无互补行丢失

## 强制校验②：ab_test_log 复合主键冲突

✅ 无 PK 冲突，68 条可安全改键

## 完整动作清单

| # | 动作 | 表 | row_id | match_id | 原因 |
|---:|:---|:---|---:|:---|:---|
| 1 | DELETE | prematch_data_quality | 1429 | 2026-10-17_SV Werder Bremen_SC Paderborn 07 | 完整度相同，CN组更新(2026-10-17 21:46:58) |
| 2 | DELETE | prematch_data_quality | 1453 | 2026-10-17_SV Werder Bremen_SC Paderborn 07 | 完整度相同，CN组更新(2026-10-17 21:46:58) |
| 3 | DELETE | prematch_data_quality | 974 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 4 | DELETE | prematch_data_quality | 984 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 5 | DELETE | prematch_data_quality | 1003 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 6 | DELETE | prematch_data_quality | 1018 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 7 | DELETE | prematch_data_quality | 1034 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 8 | DELETE | prematch_data_quality | 1045 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 9 | DELETE | prematch_data_quality | 1070 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 10 | DELETE | prematch_data_quality | 1097 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 11 | DELETE | prematch_data_quality | 1122 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 12 | DELETE | prematch_data_quality | 1146 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 13 | DELETE | prematch_data_quality | 1171 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 14 | DELETE | prematch_data_quality | 1195 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 15 | DELETE | prematch_data_quality | 1212 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 16 | DELETE | prematch_data_quality | 1220 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 17 | DELETE | prematch_data_quality | 1245 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 18 | DELETE | prematch_data_quality | 1271 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 19 | DELETE | prematch_data_quality | 1296 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 20 | DELETE | prematch_data_quality | 1320 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 21 | DELETE | prematch_data_quality | 1344 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 22 | DELETE | prematch_data_quality | 1371 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 23 | DELETE | prematch_data_quality | 1372 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 24 | DELETE | prematch_data_quality | 1380 | 2026-10-17_Le Mans_Toulouse | 完整度相同，CN组更新(2026-10-17 21:47:18) |
| 25 | DELETE | prematch_data_quality | 970 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 26 | DELETE | prematch_data_quality | 980 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 27 | DELETE | prematch_data_quality | 999 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 28 | DELETE | prematch_data_quality | 1014 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 29 | DELETE | prematch_data_quality | 1038 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 30 | DELETE | prematch_data_quality | 1063 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 31 | DELETE | prematch_data_quality | 1087 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 32 | DELETE | prematch_data_quality | 1090 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 33 | DELETE | prematch_data_quality | 1115 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 34 | DELETE | prematch_data_quality | 1139 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 35 | DELETE | prematch_data_quality | 1164 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 36 | DELETE | prematch_data_quality | 1188 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 37 | DELETE | prematch_data_quality | 1213 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 38 | DELETE | prematch_data_quality | 1238 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 39 | DELETE | prematch_data_quality | 1264 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 40 | DELETE | prematch_data_quality | 1289 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 41 | DELETE | prematch_data_quality | 1313 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 42 | DELETE | prematch_data_quality | 1337 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 43 | DELETE | prematch_data_quality | 1373 | 2026-10-17_Everton_Chelsea | 完整度相同，CN组更新(2026-10-17 21:47:25) |
| 44 | DELETE | prematch_data_quality | 1064 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 45 | DELETE | prematch_data_quality | 1088 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 46 | DELETE | prematch_data_quality | 1091 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 47 | DELETE | prematch_data_quality | 1116 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 48 | DELETE | prematch_data_quality | 1140 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 49 | DELETE | prematch_data_quality | 1165 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 50 | DELETE | prematch_data_quality | 1189 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 51 | DELETE | prematch_data_quality | 1214 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 52 | DELETE | prematch_data_quality | 1239 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 53 | DELETE | prematch_data_quality | 1265 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 54 | DELETE | prematch_data_quality | 1290 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 55 | DELETE | prematch_data_quality | 1314 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 56 | DELETE | prematch_data_quality | 1338 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 57 | DELETE | prematch_data_quality | 1374 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 58 | DELETE | prematch_data_quality | 1431 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 59 | DELETE | prematch_data_quality | 1455 | 2026-10-17_SV 07 Elversberg_FC Augsburg | 完整度相同，CN组更新(2026-10-17 21:46:55) |
| 60 | DELETE | prematch_data_quality | 1426 | 2026-10-17_Venezia_SSC Napoli | 完整度相同，CN组更新(2026-10-17 21:47:16) |
| 61 | DELETE | prematch_data_quality | 1450 | 2026-10-17_Venezia_SSC Napoli | 完整度相同，CN组更新(2026-10-17 21:47:16) |
| 62 | DELETE | prematch_data_quality | 1427 | 2026-10-17_1. FC Union Berlin_Borussia Dortmund | 完整度相同，CN组更新(2026-10-17 21:47:08) |
| 63 | DELETE | prematch_data_quality | 1451 | 2026-10-17_1. FC Union Berlin_Borussia Dortmund | 完整度相同，CN组更新(2026-10-17 21:47:08) |
| 64 | DELETE | prematch_data_quality | 1010 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 65 | DELETE | prematch_data_quality | 1033 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 66 | DELETE | prematch_data_quality | 1061 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 67 | DELETE | prematch_data_quality | 1086 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 68 | DELETE | prematch_data_quality | 1113 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 69 | DELETE | prematch_data_quality | 1138 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 70 | DELETE | prematch_data_quality | 1162 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 71 | DELETE | prematch_data_quality | 1187 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 72 | DELETE | prematch_data_quality | 1211 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 73 | DELETE | prematch_data_quality | 1236 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 74 | DELETE | prematch_data_quality | 1261 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 75 | DELETE | prematch_data_quality | 1287 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 76 | DELETE | prematch_data_quality | 1312 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 77 | DELETE | prematch_data_quality | 1336 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 78 | DELETE | prematch_data_quality | 1449 | 2026-10-17_比利亚雷亚尔_埃尔切 | 完整度相同，EN组更新(2026-10-17 21:45:24) |
| 79 | DELETE | prematch_data_quality | 1428 | 2026-10-17_Hamburger SV_VfB Stuttgart | 完整度相同，CN组更新(2026-10-17 21:47:05) |
| 80 | DELETE | prematch_data_quality | 1452 | 2026-10-17_Hamburger SV_VfB Stuttgart | 完整度相同，CN组更新(2026-10-17 21:47:05) |
| 81 | DELETE | prematch_data_quality | 1430 | 2026-10-17_FC Schalke 04_1. FSV Mainz 05 | 完整度相同，CN组更新(2026-10-17 21:47:02) |
| 82 | DELETE | prematch_data_quality | 1454 | 2026-10-17_FC Schalke 04_1. FSV Mainz 05 | 完整度相同，CN组更新(2026-10-17 21:47:02) |
| 83 | DELETE | prematch_data_quality | 1422 | 2026-10-18_乌迪内斯_莱切 | EN组更优(completeness_score=106) |
| 84 | DELETE | prematch_data_quality | 1423 | 2026-10-18_佛罗伦萨_科莫 | EN组更优(completeness_score=106) |
| 85 | DELETE | prematch_data_quality | 1420 | 2026-10-18_博洛尼亚_国际米兰 | 完整度相同，EN组更新(2026-10-18 22:19:50) |
| 86 | DELETE | prematch_data_quality | 1586 | 2026-10-18_博洛尼亚_国际米兰 | 完整度相同，EN组更新(2026-10-18 22:19:50) |
| 87 | DELETE | prematch_data_quality | 1585 | 2026-10-18_拜仁慕尼黑_莱比锡 | 完整度相同，EN组更新(2026-10-18 22:20:00) |
| 88 | DELETE | prematch_data_quality | 1393 | 2026-10-18_Valencia_Athletic Club | 完整度相同，CN组更新(2026-10-18 12:05:09) |
| 89 | DELETE | prematch_data_quality | 1417 | 2026-10-18_Valencia_Athletic Club | 完整度相同，CN组更新(2026-10-18 12:05:09) |
| 90 | DELETE | prematch_data_quality | 1496 | 2026-10-18_Valencia_Athletic Club | 完整度相同，CN组更新(2026-10-18 12:05:09) |
| 91 | DELETE | prematch_data_quality | 1531 | 2026-10-18_Valencia_Athletic Club | 完整度相同，CN组更新(2026-10-18 12:05:09) |
| 92 | DELETE | prematch_data_quality | 1557 | 2026-10-18_Valencia_Athletic Club | 完整度相同，CN组更新(2026-10-18 12:05:09) |
| 93 | DELETE | prematch_data_quality | 1389 | 2026-10-18_Real Betis_FC Barcelona | 完整度相同，CN组更新(2026-10-18 12:05:08) |
| 94 | DELETE | prematch_data_quality | 1413 | 2026-10-18_Real Betis_FC Barcelona | 完整度相同，CN组更新(2026-10-18 12:05:08) |
| 95 | DELETE | prematch_data_quality | 1492 | 2026-10-18_Real Betis_FC Barcelona | 完整度相同，CN组更新(2026-10-18 12:05:08) |
| 96 | DELETE | prematch_data_quality | 1527 | 2026-10-18_Real Betis_FC Barcelona | 完整度相同，CN组更新(2026-10-18 12:05:08) |
| 97 | DELETE | prematch_data_quality | 1556 | 2026-10-18_Real Betis_FC Barcelona | 完整度相同，CN组更新(2026-10-18 12:05:08) |
| 98 | DELETE | prematch_data_quality | 1590 | 2026-10-18_纽卡斯尔_阿斯顿维拉 | 完整度相同，EN组更新(2026-10-18 22:20:08) |
| 99 | DELETE | prematch_data_quality | 1421 | 2026-10-18_罗马_热那亚 | 完整度相同，EN组更新(2026-10-18 22:20:17) |
| 100 | DELETE | prematch_data_quality | 1587 | 2026-10-18_罗马_热那亚 | 完整度相同，EN组更新(2026-10-18 22:20:17) |