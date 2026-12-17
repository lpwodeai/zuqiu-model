# HC 行代际标注落库报告

- 执行时间：2026-10-14 00:57（Asia/Shanghai）
- 任务来源：C-20261014-079 分代取证后续——为 model_predictions 表 HC（让球胜平负）行落代际标注，防止让球分析混读两代模型产物
- 执行范围：仅 `data\odds.db` 的 `model_predictions` 表（加 1 列 + UPDATE 打标），未动其他任何表/库/代码/config

## 1. 备份

| 项 | 值 |
|---|---|
| 源文件 | `data\odds.db` |
| 备份路径 | `assets\backup_20261013\odds.db.bak_hcgen_20261014_005708` |
| 大小校验 | 源=1,762,205,696 B，备份=1,762,205,696 B，一致 |

## 2. HC 行识别规则

依据 `scripts\prediction_db_writer.py` L176-189（C-20261013-068 守卫后的写入逻辑）：HC 三方向行为 `prediction_type IN ('HC_upper','HC_draw','HC_lower')`，prediction 标签为 `上盘赢/走水/下盘赢`，且全部由 `generate_unified_report_v2.0` 写入。

```sql
-- HC 行识别（精确命中 795 行 = 265 场 × 3 方向，与 C-078 坐实量级一致）
SELECT ... FROM model_predictions
WHERE prediction_type IN ('HC_upper','HC_draw','HC_lower')
  AND model_name = 'generate_unified_report_v2.0';
```

落库前验证（只读）：
- 全库 `HC_%` 行共 795 行，`model_name` 全部为 `generate_unified_report_v2.0`，无其他 writer 混入；
- 三个方向各 265 行，按 match_id 分组每场恰好 3 行，无残缺/重复；
- `model_predictions` 表无 `match_date` 列，`match_id` 格式为 `YYYY-MM-DD_主队_客队`。与 `matches` 表 join 验证：765 行可 join 上，其中 762 行 `substr(match_id,1,10) = matches.match_date`；唯一不一致场次 `2026-10-12_Elche_Celta Vigo`（matches 记 10-11），两个日期均 >= 2026-10-06，不影响分代归属；另有 10 场（均在 2026-09-13~16，pre_d2 区）未在 matches 表中。
- 故采用自包含口径 `substr(match_id,1,10)` 作为 match_date，不依赖 matches 表覆盖率。
- 边界无歧义：pre_d2 最晚日期 2026-09-21，d2_iso 最早日期 2026-10-10，09-22~10-09 无 HC 数据。

## 3. 执行的变更

```sql
ALTER TABLE model_predictions ADD COLUMN generation TEXT;

UPDATE model_predictions
SET generation = CASE
    WHEN substr(match_id,1,10) < '2026-10-06' THEN 'pre_d2'
    ELSE 'd2_iso' END
WHERE prediction_type IN ('HC_upper','HC_draw','HC_lower')
  AND model_name = 'generate_unified_report_v2.0';
```

- UPDATE 前确认将影响行数 = 795（预期 ~795±50 内，符合红线要求）；
- UPDATE rowcount = 795，单事务 COMMIT。

## 4. 更新后校验

| 校验项 | 结果 |
|---|---|
| 表总行数 | before=622,749 → after=622,749（不变） |
| 打标分布 | `pre_d2` = 738 行（246 场）；`d2_iso` = 57 行（19 场）；其余 621,954 行保持 NULL |
| 非 HC 行 generation 非 NULL 行数 | 0 |
| 打标与规则不一致行数 | 0（全量复核 `(日期<10-06 且 gen<>'pre_d2') OR (日期>=10-06 且 gen<>'d2_iso')` = 0） |
| 最新日期抽查 | 2026-10-13/10-12/10-11 全部为 d2_iso |
| 最早日期抽查 | 2026-08-16/08-17/08-18 全部为 pre_d2 |

抽查样本（各代 3 行，肉眼核对日期归属正确）：

| generation | id | match_id | prediction_type | prediction | probability |
|---|---|---|---|---|---|
| pre_d2 | 647493 | 2026-08-16_Real Racing Club_Villarreal | HC_lower | 下盘赢 | 0.5214 |
| pre_d2 | 626838 | 2026-09-12_RC Strasbourg_AS Monaco | HC_lower | 下盘赢 | 0.5750 |
| pre_d2 | 638933 | 2026-09-20_Leeds United_Crystal Palace | HC_draw | 走水 | 0.4490 |
| d2_iso | 658632 | 2026-10-11_Crystal Palace_Nottingham Forest | HC_lower | 下盘赢 | 0.5754 |
| d2_iso | 654436 | 2026-10-10_RC Lens_Olympique Lyonnais | HC_lower | 下盘赢 | 0.6765 |
| d2_iso | 655966 | 2026-10-10_Ipswich Town_Fulham | HC_upper | 上盘赢 | 0.6614 |

## 5. 消费方影响检查（只读，未改任何脚本）

全库 grep `model_predictions` 命中 62 个 .py 文件，结论：

1. **INSERT 侧全部显式列名，加列无影响**：`prediction_db_writer.py`（L146-151、L348-351）、`backfill_la_liga_r1.py`、`rebackfill_la_liga_r1_real.py`、`clear_prediction_field.py` 均为 `INSERT INTO model_predictions (列名...) VALUES ...` 显式列名写法；无省略列名的裸 INSERT。无 pandas `read_sql` 直读该表。
2. **SELECT * 仅 2 处，均为一次性诊断脚本，无逻辑影响**：
   - `scripts\archive\_probe.py`（归档探针，`dict(r)` 打印，多一个键仅影响打印内容）
   - `scripts\db_inspect_r1.py`（R1 一次性检查，整行 print，多一列仅影响输出宽度）
3. **主链路复盘/评估脚本均为显式列名查询，零影响**：`generate_post_match_report.py`（L253-275 显式 `prediction_type, prediction, probability`）、`market_benchmark_hc.py`、`ev_backtest.py`、`dual_track_backtest.py`、`attribution_engine.py`、`post_match_schema.py` 等。

备注（供主 agent 决策，本次未动）：HC 写入方 `prediction_db_writer.py` 未在本次范围内改动，后续新写入的 HC 行 `generation` 将为 NULL；如需新行自动打标，需另行在写入侧补 `CASE WHEN substr(match_id,1,10)...` 或调用方传参。

## 6. 字段语义约定

| generation 值 | 含义 |
|---|---|
| `pre_d2` | match_date < 2026-10-06，旧代：dir_model + 8% floor（已退役） |
| `d2_iso` | match_date >= 2026-10-06，新代：D2 市场复制 + iso 校准器 |
| NULL | 非 HC 行（不打标） |
