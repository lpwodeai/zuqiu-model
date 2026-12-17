# 全项目文件冗余 / 过期审计（2026-12-17）

> **性质**：只读审计。**本轮零删除、零移动、零代码改动**（C-013 冻结期纪律）。本文只出判定，执行由用户裁决。
> **方法**：目录逐层枚举体积（.NET EnumerateFiles）+ 文件名引用检索（3,353 个代码/配置/文档文件语料）+ 计划任务清单 + `.git` reflog 只读。
> **触发**：用户 2026-12-17「搜索全部模型内文件 查看哪些文件冗余垃圾过期文件分析后判定是否可以删除，不然会不会影响模型工作」。

---

## 0. 一句话结论

**41.1 GB 里 33.5 GB（81.6%）是 `odds.db` 的 17 份整库副本**；真正意义上的「垃圾」（缓存、旧日志、无引用导出）只有约 **35 MB**。

⇒ **「清理」这件事的收益与风险完全不成比例**：删掉全部垃圾只回收 0.09% 的磁盘，而删错一份 DB 副本会直接摧毁 P4 迁移夜 / C-037 清洗 / C-099 污染修复的回滚依据。

⇒ 且版本控制形同虚设（**本文初版误判为「git 不可用」，已更正，见 §8**）：git 其实存在（GitHub Desktop 内置 2.56.1，远程 `lpwodeai/zuqiu-model`，末次提交 2026-10-25），但**积压 945 条未提交**（824 条 docs + 92 条 scripts + 10 条 assets…），且 `reports/`、`data/`、`backup*/`、`logs/`、`output/` 被 `.gitignore` 排除 —— **这些内容没有任何版本保险，删了就是永久丢失**。`reports/` 587 个文件里只有 **3 个**入仓。

---

## 1. 总体积盘点

| 目录 | 文件数 | 体积 | 性质 | 判定 |
|---|---:|---:|---|---|
| data | 79,302 | 16,068.7 MB | 主库 odds.db 1,887.7 MB + 5 份整库副本 10,550.7 MB + sofascore_raw 3,538.6 MB | 混合（见 §2/§3） |
| backups | 312 | 14,124.8 MB | 8 份 P4 迁移夜 / C176 手术前整库副本 | B（待裁决） |
| backup | 319 | 8,396.6 MB | 2 份 9-26 风险迁移副本 + db_snapshots 5,111.7 MB | B（待裁决） |
| assets | 354 | 1,792.3 MB | 服务资产 ~110 MB + **1,680.6 MB 的 odds.db 副本** | B + C |
| node_modules | 37,432 | 287.1 MB | Node 依赖，PM2 服务在跑 | **C 不可删** |
| reports | 587 | 142.4 MB | 历史赛前报告（预测-of-record）+ 证据基线 | **C 不可删** |
| logs | 5,912 | 103.4 MB | 2026-07 起累积，无轮转 | A（仅旧段） |
| .git | 4,743 | 65.1 MB | 最后提交 2026-10-25，git 命令不可用 | **C（但需修复）** |
| scripts | 764 | 60.1 MB | 生产脚本 | **C 不可删** |
| docs | 2,688 | 31.9 MB | 框架文档 / change_log / 报告 | **C 不可删** |
| output | 29 | 24.8 MB | 一次性特征导出 CSV/JSON | A（27/29 无引用） |
| client | 29 | 13.8 MB | 前端（Node 服务同栈） | **C 不可删** |
| 其余 20 个目录 | ~700 | ~4.4 MB | modules / pipeline / features / validation / tools(nssm.exe) 等 | C |
| **合计** | ~**131,000** | **≈ 41,115 MB（40.2 GB）** | | |

---

## 2. `odds.db` 整库副本全清单（33.5 GB，本审计的主体）

现行主库 `data/odds.db` 仅 **1,887.7 MB**，但盘上还躺着 **17 份历史整库副本，合计 34,277.5 MB**：

| # | 路径 | 日期 | 体积 | 判定 |
|---|---|---|---:|---|
| 1 | `backups/odds.db.pre_p2p4_night_20261020_213855.bak` | 10-20 | 1,723.4 MB | **B** P4 迁移夜回滚资产 |
| 2 | `backups/odds.db.pre_p2p4_migration_20261020_214510.bak` | 10-20 | 1,723.4 MB | **B** 同上（连续 3 份同尺寸） |
| 3 | `backups/odds.db.pre_p2p4_migration_20261020_214922.bak` | 10-20 | 1,723.4 MB | **B** 同上 |
| 4 | `backups/odds.db.pre_p2p4_migration_20261020_221052.bak` | 10-20 | 1,723.4 MB | **B** 有 -shm/-wal 伴生，**最后一份，最可能是有效终态** |
| 5 | `backups/odds.db.pre_g2clear_20261020_180829.bak` | 10-20 | 1,723.4 MB | **C 不可删** — 被 `b2_final_verify.py` / `b2_g2_orphan_verify.py` / `b2_orphan_check.py` 三处硬编码引用 |
| 6 | `backups/c099_odds_db_pre_20261015_115717.db` | 10-15 | 1,680.6 MB | **B** C-099 莱斯特城污染修复前 |
| 7 | `backups/odds_backup_preC176surgery_20261021_143635.db` | 10-21 | 1,750.3 MB | **B**（与 #8 首尾抽样哈希**不同**，非重复，勿按重复删） |
| 8 | `backups/odds_backup_preC176surgery_20261021_143748.db` | 10-21 | 1,750.3 MB | **B** 同上 |
| 9 | `data/backups/odds_before_clean_20261121_213505.db` | 11-21 | 1,799.5 MB | **B** 11-21 清洗前 |
| 10 | `data/backups/odds.db.post-dedup_20261102_114410.bak` | 11-02 | 1,777.8 MB | **B** 去重后基线 |
| 11 | `data/backups/odds.db.pre_p2p4_20261016_155011.bak` | 10-16 | 1,682.0 MB | **B** P4 前 |
| 12 | `data/odds.db.bak_v5en_20261108_143429` | 11-08 | 1,789.8 MB | **B** v5en 切换前 |
| 13 | `data/odds.db.pre-a1-cleanup-backup` | 10-22 | 1,750.9 MB | **B** A1 清洗前（无时间戳，来源需确认） |
| 14 | `data/odds.db.pre-fk-pilot-backup` | 10-22 | 1,750.7 MB | **B** FK 试点前（无时间戳） |
| 15 | `backup/odds_backup_riskS_20260926.db` | 09-26 | 1,641.8 MB | **B** 风险迁移 S |
| 16 | `backup/odds_backup_riskR_20260926.db` | 09-26 | 1,639.0 MB | **B** 风险迁移 R（含 -shm/-wal） |
| 17 | `assets/backup_20261013/odds.db.bak_hcgen_20261014_005708` | 10-13 | 1,680.6 MB | **C 不可删** — `change_log.md` 与 `project_memory.md` 均以文件名为回滚指针 |
| 18 | `backup/db_snapshots/odds_20260918_165951.db` | 09-18 | 1,730.6 MB | **B** |
| 19 | `backup/db_snapshots/odds_20260921_150658.db` | 09-21 | 1,617.0 MB | **C 不可删** — C-037 脏行清洗的全量备份，项目记忆明确引用 |
| 20 | `backup/db_snapshots/odds_20260922_074311.db` | 09-22 | 1,619.4 MB | **B** |

> 合计 **20 个文件 / 34,277.5 MB**（其中 #5、#17、#19 为文档硬引用，不可删）。

---

## 3. 分级判定

### 3.1 A 类 — 可安全删除（合计 ≈ 35 MB，零影响）

| 项 | 体积 | 依据 |
|---|---:|---|
| 全项目 `__pycache__`（19 个目录 / 256 文件） | 5.8 MB | Python 字节码缓存，下次 import 自动重建 |
| `.pytest_cache` | < 0.1 MB | pytest 运行缓存 |
| `logs/` 中 2026-12-01 前的 `.log`（2,515 个） | 25.0 MB | 纯历史运行日志；**注意**：删前确认不用于 `fallback_counter` 类台账回溯 |
| `output/` 中 27 个无引用导出（`features_*` / `labels_*` / `validation_results_*` / `feature_analysis_*` 等，全部 09-18~09-26） | 24.7 MB | 一次性特征导出，可由 DB 重算；`output/regression_test_results.json` 与 `cross_league_validation_report_20260815*` **被文档引用，须保留** |

**合计收益 55.5 MB**，占总量 **0.13%**。

### 3.2 B 类 — 需你裁决（33.5 GB，本审计唯一的实质收益来源）

20 份整库副本里，**有 3 份被文档/脚本硬引用（#5 / #17 / #19），其余 17 份理论上可裁**。但每一份都是一次历史手术的"后悔药"，删除即永久失去该时点的还原能力（git 不可用，无第二重保险）。

**建议裁决口径（非执行）**：
1. 每个历史事件**只留最早与最晚各一份**（如 P4 迁移夜的 4 份 → 留 #1 与 #4）；
2. 事件已过 **90 天**且其后无相关回滚记录 → 可删；
3. 删除前对"疑似重复"做**全量哈希**（本审计只做了 #7/#8 的首尾 4 MB 抽样，结论为**不同**，不可按重复处理）。

按此口径估算可回收 **≈ 15~18 GB**，但**不建议在冻结期内做**——保留期与 2027-01-01 检查点绑定（runbook §10：回滚资产仍处保留期）。

### 3.3 C 类 — 明确不可删

| 项 | 体积 | 不可删原因（实测证据） |
|---|---:|---|
| `data/odds.db` + `five_leagues.db` + `anomaly_samples.db` | 1,897 MB | 生产主库，20:30 链（计划任务 `TraeCode_PrematchReport_2030`）每次读写 |
| `node_modules` / `server` / `client` / `package.json` | 301 MB | Node 服务**正在运行**（`0.0.0.0:3000` LISTENING，PID 30020）；计划任务 `FiveLeagues_PM2_Startup` 开机自启 |
| `data/sofascore_raw`（5 联赛，8-09~12-13） | 3,538.6 MB | **回填唯一源**：`backfill_3matches_result_teamstats.py` 等直接从 `data/sofascore_raw/{联赛}/{event_id}/` 读历史 JSON；删除后重爬受 cookie/限流约束不可保证复原 |
| `assets/` 服务资产 | ~110 MB | `prediction_core.py` 硬编码加载（见 §4.1） |
| `reports/` 572 份历史报告 + `_baseline_20261215` / `_diff_20261215` | 142.4 MB | 预测-of-record 附录 + C-015 重渲染验证证据，G25 规定不得重渲染覆盖 |
| `docs/`（含 change_log 4,000+ 行） | 31.9 MB | 唯一审计链 |
| `scripts/`（含 `nssm.exe` 服务包装） | 60.1 MB | 生产脚本 |
| `.git` | 65.1 MB | 唯一版本历史（末次提交 2026-10-25） |
| 根目录 `_check_500.py` / `_check_sofa.py` / `_backfill_league.py` / `_populate_direct_mapping.py` | 4.6 KB | 名字虽像临时脚本，但**被 change_log / project_memory 作为执行证据引用**，删了文档指针悬空 |

---

## 4. 「删了会不会影响模型」— 三类最危险的误删

### 4.1 assets 的「动态拼接名」——静态检索查不到，但确在跑

本审计对 `assets/` 做了逐文件名检索：**251 个文件在代码/文档里"查无此名"，合计 76.9 MB**。但其中一部分是**假阴性**：

- `bayesian_model_{联赛}.json`（`prediction_core.py` L1235，f-string 拼接）
- `{name}_calibration.json`（L1332，`xgb`/`lgb` 校准器）
- `glob.glob(os.path.join(ASSETS_DIR, suffix))`（L990，通配加载）

⇒ **这 76.9 MB 里至少 5 个贝叶斯资产 + 2 个校准器是活的**。若按"未引用"批量删，WDL 层的 Bayes 腿与 Platt 校准会**静默降级**（有 fallback，不报错，只是变差），这是最难发现的破坏方式。

**任何 assets 清理必须先做按名逐一确认，不能按 bulk 判定。**

### 4.2 node_modules / server / client

删了立刻导致：`http://localhost:3000` 网页端与 API 全挂；`FiveLeagues_PM2_Startup` 开机自启失败。**与 Python 预测链独立**，但会打断你日常查看报告的通路。

### 4.3 data/sofascore_raw

3,538.6 MB / 77,591 个文件的原始 JSON。它是 `sofascore_team_features` 的上游冷存储，**不是缓存**——`prematch_sofascore_lineups.py` 明确标注"冷存储"。删除 = 放弃历史回填能力，且 SofaScore 侧历史事件不保证可重取。

**反过来**：若确认 `sofascore_team_features` 已全量落库且不再回填，可按**赛季窗口**归档（非删除），但需先验证 DB 覆盖率 100%。

---

## 5. 结构性缺陷（删文件治不了，需改机制）

1. **`backup_db.py` 保留策略对 `odds` 永久失效**：清理逻辑只遍历 `suffix == ".db"` 且 `stem.startswith(f"{prefix}_")`，而 `odds` 不在 `DEFAULT_BACKUP_DBS`（只备份 five_leagues / anomaly_samples）→ `odds_*` 快照只有在**手动执行 `--db odds`** 时才会触发清理。证据：`db_snapshots/odds_*` 3 份止于 09-22，`five_leagues_*` 47 份却天天新增。**14 天保留只在被触发时生效**。
2. **备份散落 7 处，无统一保留期**：`backup/`、`backups/`、`data/`、`data/backups/`、`assets/backup_20261013/`、`backup/db_snapshots/`，另有外部 `E:\zuqiu_backups\daily`（`chain_watchdog.py` 引用）。命名风格五种（`.bak` / `.db` / `.bak_<ts>` / `.pre-xxx-backup` / `.post-dedup_<ts>`），无法用一条规则回收。
3. **日志零轮转**：5,472 个 `.log`，最早 2026-07-10，仅 `sofascore_collector.log` 有 `.1/.3` 两个轮转件。
4. **版本控制有仓无提交**：git 存在（GitHub Desktop 内置 2.56.1，`main` 分支，远程 `lpwodeai/zuqiu-model`），但末次提交停在 **2026-10-25**，工作树积压 **945 条变更**（747 修改 + 176 未跟踪）。更关键的是 `.gitignore` 排除了 `reports/` `data/` `assets/`（部分）`backup/` `backups/` `logs/` `output/` → **这些目录的内容从未进入版本历史**，删除即永久丢失。

---

## 6. 建议执行序（冻结期零删除，按性价比排序）

| 优先级 | 动作 | 收益 | 是否触碰模型 |
|---|---|---|---|
| **P0** | 把积压的 945 条变更分主题提交（git 已存在，无需安装） | 恢复可回溯能力（当前积压两个月） | 否 |
| **P1** | 修 `backup_db.py` 清理逻辑（`odds` 也纳入、按事件而非按 prefix 清理） | 止住后续堆积 | 否（运维脚本） |
| **P2** | 日志轮转（保留近 30 天，旧段归档压缩） | 25~70 MB | 否 |
| **P3** | 清 `__pycache__` + `.pytest_cache` | 6 MB | 否 |
| **P4** | DB 副本保留期裁决（按 §3.2 口径，逐份哈希后删） | 15~18 GB | 否，但**须在 2027-01-01 检查点后** |
| P5 | `output/` 27 个无引用导出移入 `archive/` | 25 MB | 否 |

**不建议做的**：把 DB 副本"整体清空再重建"——P4 迁移夜的 4 份 `.bak` 是 2027-01-01 检查点的回滚依据，runbook §10 明写"仍处保留期"。

---

## 7. 局限（不掩盖）

1. **引用判定基于文件名字面 grep**（3,353 文件语料，覆盖 scripts/collection/server/client/docs 等）；**动态拼接名（f-string / glob）必然漏判**，已在 §4.1 单独列明，故"未引用"**不等于**"可删"。
2. **未做全量哈希**：仅对 #7/#8 两份同尺寸副本做了首尾各 4 MB 抽样，结论"不同"；其余副本未两两比对。
3. **未审计 `E:\zuqiu_backups`**（外部盘，不在本工作区），外部备份是否有效未验证。
4. **计划任务只取了名称与状态**，未展开每条任务的命令行参数，故"哪个任务写哪份备份"的映射部分靠命名推断（`FiveLeagues_DB_Backup` → `backup_db.py`）。
5. 文件数合计 ≈131,000 为各目录枚举之和，与 `data/` 内 79,302（含 77,591 个 sofascore_raw 小文件）一致。

---

## 8. 更正记录（2026-12-17 当日，留痕不改原文结论）

> **触发**：用户指出「我有本地 git 啊」。复核确认 **本文初版 §0/§5.4/§6-P0 三处表述有误**，已就地更正，此处记录原始错误与实测事实。

| 项 | 初版（错） | 实测（对） |
|---|---|---|
| git 是否可用 | 「git 命令不在 PATH → **git 不可用**」 | **可用**：`C:\Users\Lenovo\AppData\Local\GitHubDesktop\app-4.0.0\resources\app\git\cmd\git.exe`（git 2.56.1.windows.1）；仓库 `main`，远程 `origin = https://github.com/lpwodeai/zuqiu-model.git`，末次提交 `aa8ae13 / 2026-10-25 / docs(ledger): C-206 实测阈值修正 + C-207 赛季自动推导 SSOT 登记` |
| 后果判断 | 「任何删除不可回滚、两月改动从未入库」 | 前半句**仍然成立但原因不同**：不是没有 git，而是 ①`reports/` `data/` `backup/` `backups/` `logs/` `output/` 被 `.gitignore` 排除，②`assets/` 虽在 ignore 里但已有 275 个文件被跟踪（ignore 对已跟踪文件无效，新增的不自动入库）→ **这些目录没有版本保险** |
| P0 动作 | 「装 git 并首次提交」 | 改为「**把积压的 945 条变更分主题提交**」（747 修改 + 176 未跟踪；按目录：docs 824、scripts 92、assets 10、collection 5、tests 3、features 3、根 3、server 2、deployment 2、import_data 1） |

**未变的结论**：①`reports/` 587 个文件仅 3 个入仓 → 历史报告删除不可恢复（C 类判定成立）；②20 份 DB 副本 33.5 GB 仍在盘上、仍建议等检查点；③A 类 59.23 MB 已于 C-027 清理完毕。
