# P2a：身份写守卫观测层实施报告（warn-only）

> **日期**：2026-12-17 ｜ **变更号**：C-20261217-003 ｜ **关联**：C-20261217-002（G2 语义修正）、G19、`docs/P2_P4_身份统一迁移runbook.md` §3/§10.9
> **授权**：用户 2026-12-17「按这个方案来，先执行第 2 步 P2a 插桩」。
> **范围纪律**：**只观测**。不修改任何 match_id、不拦截任何写入、不改变任何函数返回值、不写业务库、不改特征。
> **核心承诺**：**零交付数值影响**（§三已验证返回值逐字不变、异常入参不抛错）。

---

## 一、为什么是 warn-only

正式写守卫（P2）会**改键或拒写** → 改 `build_match_alignment` 对齐覆盖 → 改特征矩阵 → **必须重训**，撞 C-090/092 铁律与 C-013 冻结。

但 P2 的**前提数据**现在完全没有：不知道哪个写入方在产 CN 键、每日产多少。没有这份观测，P2 无法设计、上线后也无法验收。

⇒ 拆出只观测不改行为的 P2a，与 B1（Elo 查表观测）同一思路。

## 二、改动清单（1 新增 + 2 接线）

| 文件 | 改动 |
|---|---|
| [`scripts/identity_guard.py`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/identity_guard.py)（**新增**） | `audit_match_id()` 观测入口、`_fold()` 归一折算、`_load_en_keys()` 惰性加载英文键集、`flush()` 计数落盘、`get_stats()`、`--scan` 离线归因 |
| [`sporttery_live_collector.py L217-225`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/sporttery_live_collector.py#L217-L225) | `build_match_id()` 内加一行观测调用（`writer="sporttery_live_collector"`），**返回值不变** |
| [`prediction_db_writer.py L95-103`](file:///f:/zuqiu/五大联赛专属模型/五大联赛专属模型/scripts/prediction_db_writer.py#L95-L103) | `make_match_id()` 内同上（`writer="prediction_db_writer"`），**返回值不变** |

选这两个点，因为它们就是全部 match_id 的集中生成函数——正好对应 §10.9 观测到的「采集写 CN 桩 + 预测写 EN 行」双写。

### 安全设计（确保零影响）

1. **不返回值、不抛异常**：`audit_match_id` 整体包在 try/except 内，任何失败只打印一行 `[identity_guard][ERR]`，调用方继续。
2. **导入失败即静默跳过**：两处接线均为 `try: from identity_guard import ... except: pass`。
3. **不占用写入方事务**：英文键集用独立 `mode=ro` 连接加载一次，之后走内存 set。
4. **开关**：`TRAE_IDENTITY_GUARD=0` 整体关闭；`TRAE_IDENTITY_GUARD_LIMIT` 控制告警条数（默认 30）。
5. **落盘节流**：5 秒一次，临时文件 + `os.replace` 原子替换。

### 观测字段（`logs/identity_guard_counters.json`）

```json
{"writers": {"sporttery_live_collector": {
  "calls": 0, "foldable": 0, "collision": 0, "unresolvable": 0,
  "last_seen": "...", "samples": ["2026-12-05_切尔西_利物浦 -> 2026-12-05_Chelsea_Liverpool FC"]}}}
```

- `calls` 总调用 / `foldable` 可归一 CN 键 / **`collision` 归一回已存在的英文键（= 同场双键，即 G2b 的源头）** / `unresolvable` 不可归一

## 三、验证记录（`%TEMP%\p2a_verify.py`）

| 检查 | 结果 |
|---|---|
| `py_compile`（3 文件） | ✅ |
| `pyflakes` undefined name | ✅ 无 |
| 已知碰撞键 `2026-12-05_切尔西_利物浦` | ✅ `collision=True`，折回 `2026-12-05_Chelsea_Liverpool FC` |
| 未碰撞的可归一键 `托特纳姆热刺_纽卡斯尔` | ✅ `foldable=True`、`collision=False` |
| 英文键 | ✅ `{'cn': False}`，不误报 |
| **`make_match_id` 返回值** | ✅ `'2026-12-05_Chelsea_Liverpool FC'` **逐字等于改动前** |
| 空白折叠用例 | ✅ `'  Leeds   United '` → `'Leeds United'`，与改动前一致 |
| 计数落盘 | ✅ `logs/identity_guard_counters.json` 生成，`selftest: calls=6/foldable=4/collision=2` |
| 开关 | ✅ `ENABLED=False` → `{'skipped': True}` |
| **异常入参** | ✅ `None` / `12345` / 无下划线键 **均不抛错** |
| 离线 `--scan` 归因 | ✅ 与 §10.9 完全一致：matches 40 / model_predictions 40 / ab_test_log 17 / prematch 5 / sofascore 8 |

### 自测发现并修复的缺陷

`normalize_team_name()` 对**未知队名返回 `None`**，而我的 `_fold()` 原判定是 `h2 == h`。`None != '某不存在队'` → 被误判为"可归一"，折出假键 `2026-12-05_None_None`。

- **影响**：碰撞计数不受影响（`None_None` 不可能撞上真实英文键），但 `unresolvable` 分类错误；
- **已修**：`if not h2 or not a2: return None`；
- **同步修复**：`window_b_readiness_check._fold_key()` 有同一逻辑，一并改（G2a/G2b 复算后仍为 `0 / 110`，未变）。

## 四、这层现在能给什么

1. **每日新增噪音的写入方归因**：`collision` 计数按 `writer` 分开，谁在产双写一目了然。
2. **P2 上线后的验收口径**：写守卫生效 → 该 writer 的 `collision` 应归零，可直接对照 G2b。
3. **例外路径发现**：`unresolvable` 非零说明出现新队/拼写异常，正是 §3 写守卫"拒写+告警"的触发条件。
4. **不依赖链上跑批**：任何时候 `python scripts/identity_guard.py --scan` 都能出全局归因。

## 五、局限与未做（如实声明）

| 项 | 说明 |
|---|---|
| **多进程计数会互相覆盖** | 计数文件按最后写入者为准，进程间不合并。采集器与预测侧并发时，只能看到各自最近一次的数（告警行仍都在 stdout 日志里）。如需精确日累计，应改追加式 JSONL——**未做** |
| **只读 `matches` 表判定碰撞** | `_load_en_keys()` 仅取 `matches` 的英文键；对 `model_predictions` 独有的英文键不判定。当前两者同源，影响可忽略 |
| **不区分"新写"与"重算"** | 链路重跑会重复计数，`calls` 不等于当日新增场次 |
| **正式写守卫（P2）未做** | 需改键/拒写 + 配套重训，排窗口 C |
| **`teams_snapshot_pre_p2` 与 team_id 稳定化未做** | 仍为 `INSERT OR REPLACE` + 排序分配 |
| **端到端真实跑批未验证** | 需等 20:30 链或采集器自然触发；当前已验证函数级返回不变与观测生效 |

**风险留痕**：若 `team_names.py` 缺失或导入失败，`_fold()` 返回 `None`，该次记为 `unresolvable`——**不会误报碰撞，也不会影响写入**。
