"""模型代际锚点 SSOT（C-20261028-235）

全仓唯一定义处。任何脚本需要按模型代际过滤/分段，一律 from model_anchors import ...，
禁止在业务脚本里再硬编码锚值（锚点双份 = 又一条双轨，C-235 审计结论）。

锚点出处：
  FRESH_150_START = 2026-10-07           预注册 C-20261006-013（10-06），次日起算 fresh-150
                                         （历史窗：2026-11-04 起标「已 peek」，仅描述不作裁决）
  FRESH_150_V2_START = 2026-11-04 08:49  C-013 窗口重置 v2（2026-11-04 裁决）= 回测签署截止，
                                         其后预测未被 peek，主检验窗口
  E3_START        = 2026-10-14           C-20261014-083（E3/Plan3 fresh-300 池起点，C-072 同锚）
  A_VERSION_TS    = 2026-10-19 12:25:00  reports/wdl_bias_monitor_log.md [20261019_1230] 段登记：
                                         6 条影子 jsonl 一律以 ts ≥ 该值为 A 版段
  B_VERSION_TS    = None                 未定（下一自然重训窗口；批 3 由训练链自动写入本文件，
                                         与 C-156 meta 接线同批；窗口 B/C 点火清单含必做项）

代际分段（按预测生成时间戳，非比赛日）：
  S0  前 fresh 代    ts <  FRESH_150_START
  S1  fresh-150 代   FRESH_150_START <= ts < E3_START
  S2  E3 代          E3_START <= ts < A_VERSION_TS
  S3  A 版代         ts >= A_VERSION_TS
"""
from __future__ import annotations

FRESH_150_START = "2026-10-07"
E3_START = "2026-10-14"
A_VERSION_TS = "2026-10-19 12:25:00"
FRESH_150_V2_START = "2026-11-04 08:49"  # C-013 窗口重置 v2（旧 FRESH_150_START 已 peek，仅描述）
B_VERSION_TS = None  # 未定：批 3 落地时由训练链写入，禁止手工臆填

SEGMENTS = ("S0", "S1", "S2", "S3")
SEGMENT_LABELS = {
    "S0": "前 fresh 代(<10-07)",
    "S1": "fresh-150 代(10-07~10-13)",
    "S2": "E3 代(10-14~10-19 12:25)",
    "S3": "A 版代(>=10-19 12:25)",
}


def segment_of(ts: object) -> str | None:
    """预测生成时间戳 → 代际段（S0/S1/S2/S3）。

    ts 形如 '2026-10-21 12:07:33' 或 '2026-10-21'；ISO 字符串字典序比较。
    空值/None 返回 None（调用方自行决定是否计数）。
    """
    s = str(ts or "").strip()
    if not s:
        return None
    if s < FRESH_150_START:
        return "S0"
    if s < E3_START:
        return "S1"
    if s < A_VERSION_TS:
        return "S2"
    return "S3"
