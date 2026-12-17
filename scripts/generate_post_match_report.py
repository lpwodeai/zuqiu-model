# -*- coding: utf-8 -*-
"""
generate_post_match_report.py — 模块 A4：自动复盘报告生成器（P0）

===============================================
背景（已归档：原模型改进实施方案 v1.0 §三/A4 + AI复盘闭环落地指南 §2.2）：
  每场已完赛预测比赛自动生成 7 章节 markdown 复盘报告，人工只看结论。
  复用 generate_unified_report.py 报告框架（章节结构 + markdown 表格 + 中文队名归一）。

数据链路（对齐 A1/A2/A3）：
  - 赛果/归因/质量分 单一来源 = post_match_review（A1 schema，A2/A3 写入）
  - 预测数据 = model_predictions（WDL/Lambda/TG/HC/Score 行）
  - 比分 Top1/Top5 直接读 Score_top1/Score_top5 发布行；缺失标「无发布记录」
    （C-20260921-034：禁止由 λ 现场重推，保证复盘口径=发布口径）
  - 归因缺失时自动调用 AttributionEngine.run() 补算
  - 关键事件时间线：--collect 时实时采集 SofaScore incidents（可降级为提示）

报告 7 章节（C-20261001-005 对齐实际产物；v1.0 docstring 原写 8 章已过时）：
  一、比赛结果
  二、预测 vs 实际对比（WDL/比分Top1/Top5/让球/进球数Top1/Top3）
  三、AI 自动归因分析（权重排序 + 证据）
  四、数据质量检查（data_quality_score + 覆盖率）
  五、经验教训与改进建议（短/中/长期）
  六、因子库更新建议（L1/L2/L3 + 可信度）
  七、自动审核

输出路径：
  docs/post_match/{YYYYMMDD}/{联赛}_{主队}_vs_{客队}_复盘.md
  docs/post_match/{YYYYMMDD}/_summary.md   （当日命中/失败统计 + 数据完整性告警）

用法：
  python scripts/generate_post_match_report.py --date 2026-09-06
  python scripts/generate_post_match_report.py --match-id "2026-08-22_Arsenal_Coventry City"
  python scripts/generate_post_match_report.py --date 2026-09-06 --no-collect  # 跳过赛后明细采集
  python scripts/generate_post_match_report.py --date 2026-09-06 --write     # 回填 pred_*/质量分
  python scripts/generate_post_match_report.py --date 2026-09-06 --dry-run   # 只扫不写
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import unicodedata
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_DIR = Path(__file__).resolve().parent.parent
ODDS_DB = PROJECT_DIR / "data" / "odds.db"

sys.path.insert(0, str(PROJECT_DIR / "scripts"))
sys.path.insert(0, str(PROJECT_DIR / "collection"))

from post_match_schema import ensure_post_match_schema  # noqa: E402
from post_match_cache import get_post_data  # noqa: E402  C-20261002-001
from feature_utils import canonical_team_name  # noqa: E402
from attribution_engine import (  # noqa: E402
    AttributionEngine,
    get_bucket_hit_rates,
    get_match_basics,
    get_model_wdl,
    get_event_id,
    get_odds_timeline,
    get_understat_xg,
    resolve_matches_row,
)

REPORT_VERSION = "v1.0"
ATTRIBUTION_VERSION = "attribution_engine v2.0"  # C-20261021-170：通道×桶矩阵

WDL_CN = {"WDL_home": "主胜", "WDL_draw": "平局", "WDL_away": "客胜"}
ACTUAL_WDL_NORM = {"主胜": "主胜", "平局": "平局", "客胜": "客胜",
                   "胜": "主胜", "平": "平局", "负": "客胜"}


# ==================== 基础工具 ====================
def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(ODDS_DB))
    conn.row_factory = sqlite3.Row
    return conn


def _resolve_actual_hcp(conn: sqlite3.Connection, review: sqlite3.Row) -> Optional[str]:
    """C-20260921-042（v2）: 让球实际结果判定。

    优先级：① 竞彩官方赛果 matches.actual_handicap（'(-1)平' 等，权威，可覆写历史错误值）；
            ② post_match_review.actual_hcp 已有值；③ handicap 盘口 + 比分推导。
    口径：上盘赢/走水/下盘赢（与 run_post_match_pipeline.hcp_result_label 一致）。

    历史问题：matches.handicap 部分场次被亚盘 0.25 档污染，导致 review.actual_hcp 曾写错
    （如「1:0、让 -1」被写成上盘赢，实为走水）；今将 actual_handicap 提为最高优先级修正之。
    """
    # 1. 优先竞彩官方赛果文本（不受 matches.handicap 亚盘污染影响，可修正错误值）
    cur = conn.cursor()
    # C-20261016-110b: 跨源键错位回退（英文键 review 查不到 matches 中文键行）
    mrow = resolve_matches_row(conn, review["match_id"], review_row=dict(review))
    result = None

    actual_hcp_text = None
    if mrow:
        actual_hcp_text = mrow.get("actual_handicap") or None
    if actual_hcp_text:
        ah = str(actual_hcp_text)
        if "平" in ah or "走" in ah:
            result = "走水"
        elif "胜" in ah:
            result = "上盘赢"
        elif "负" in ah:
            result = "下盘赢"

    # 2. 已有值（历史复盘）
    if result is None and review["actual_hcp"]:
        result = review["actual_hcp"]

    # 3. handicap 盘口 + 比分推导
    if result is None:
        score = review["actual_score"]
        if not score or ":" not in str(score):
            return None
        parts = str(score).split(":")
        if len(parts) != 2:
            return None
        try:
            home_goals, away_goals = int(parts[0]), int(parts[1])
        except ValueError:
            return None

        hcp_line = mrow.get("handicap") if mrow else None
        if hcp_line is None:
            return None
        try:
            hcp_val = float(hcp_line)
        except (ValueError, TypeError):
            # 中文串如 "受让半球" 无法直接解析
            return None

        # C-20261013-064：亚盘非整数盘禁止推导让球胜平负（口径错位）
        # 竞彩官方让球胜平负为整数盘（-1/+1等），亚盘 0.25 档（-0.25/+0.75等）
        # 属于不同体系，用其推导会产生错误结论
        if not hcp_val.is_integer():
            return None

        adjusted = home_goals + hcp_val
        if adjusted > away_goals:
            result = "上盘赢"
        elif adjusted == away_goals:
            result = "走水"
        else:
            result = "下盘赢"

    # 回写 DB（幂等 UPDATE；①/③ 解析结果都落库，可覆写历史错误值）
    cur.execute(
        "UPDATE post_match_review SET actual_hcp=? WHERE match_id=?",
        (result, review["match_id"]),
    )
    conn.commit()
    return result


def pct(x: Any, nd: int = 1) -> str:
    if x is None:
        return "—"
    try:
        return f"{float(x) * 100:.{nd}f}%"
    except (TypeError, ValueError):
        return "—"


def fnum(x: Any, nd: int = 2) -> str:
    if x is None or x == "":
        return "—"
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def _load_json(value: Optional[str]) -> Any:
    if not value:
        return None
    try:
        return json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return None


def _tg_label_to_goals(label: Optional[str]) -> Optional[int]:
    """C-20260921-035：进球数 label → 整数（"4球"→4，"7+球"→7）；解析失败返回 None。"""
    if not label:
        return None
    m = re.match(r"\s*(\d+)\s*\+?球?", str(label))
    return int(m.group(1)) if m else None


def single_rps(probs: List[float], actual_idx: int) -> float:
    """单场 RPS（probs=[主胜,平,客胜]，actual_idx 0/1/2；对齐 stratified_evaluation._rps）。"""
    if len(probs) != 3 or actual_idx not in (0, 1, 2):
        return float("nan")
    cum_p = [probs[0], probs[0] + probs[1]]
    cum_a = [1.0 if actual_idx == 0 else 0.0, 1.0 if actual_idx <= 1 else 0.0]
    return sum((pa - pp) ** 2 for pp, pa in zip(cum_p, cum_a)) / 2.0


def single_logloss(probs: List[float], actual_idx: int) -> float:
    if len(probs) != 3 or actual_idx not in (0, 1, 2):
        return float("nan")
    return -math.log(max(probs[actual_idx], 1e-9))


def prob_rank(probs: List[float], actual_idx: int) -> Optional[int]:
    """实际结果概率在 3 向中的排名（1=最高）。"""
    if len(probs) != 3 or actual_idx not in (0, 1, 2):
        return None
    higher = sum(1 for i, p in enumerate(probs) if i != actual_idx and p > probs[actual_idx])
    return higher + 1


# ==================== 数据读取 ====================
def load_review_rows(conn: sqlite3.Connection, match_date: Optional[str],
                     match_id: Optional[str]) -> List[sqlite3.Row]:
    """扫 post_match_review 目标场次（--date 或 --match-id）。"""
    cur = conn.cursor()
    if match_id:
        cur.execute("SELECT * FROM post_match_review WHERE match_id=?", (match_id,))
    else:
        cur.execute(
            "SELECT * FROM post_match_review WHERE match_date=? ORDER BY match_id", (match_date,)
        )
    rows = cur.fetchall()
    # 去重：同一 match_id 可能因队名变体被重复写入，只保留首条
    seen: set = set()
    deduped: List[sqlite3.Row] = []
    for r in rows:
        key = r["match_id"]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(r)
    return deduped


def _resolve_sibling_pred_mid(conn: sqlite3.Connection, match_id: str) -> Optional[str]:
    """只读：解析同一场物理比赛的另一个预测键（CN/EN 双轨）。

    背景（C-20261213-001）：generate_unified_report_v2.0 主预测链路与
    t006_score_predictor_v5 比分网格链路会把同一场比赛的预测分别写到 EN/CN 两套
    match_id 下 → 复盘行按主键查不到 WDL_home，pred_wdl 留空、summary 命中率全「未判定」。
    当主键无 WDL_home 时，按 日期±2天 + 队名 token 重叠（复用 _resolve_stat500 同款
    防误配「唯一最高分」逻辑），从 model_predictions 中找到带 WDL_home 的兄弟键。
    不重命名任何 match_id，仅读侧解析。
    """
    m = re.match(r"^(\d{4}-\d{2}-\d{2})_(.+?)_(.+)$", match_id or "")
    if not m:
        return None
    date = m.group(1)
    home_raw, away_raw = m.group(2), m.group(3)
    try:
        from attribution_engine import _cn_to_en_team
        home_en = _cn_to_en_team(home_raw) or home_raw
        away_en = _cn_to_en_team(away_raw) or away_raw
    except Exception:  # noqa: BLE001
        home_en, away_en = home_raw, away_raw
    rh, ra = _norm_en_team(home_en), _norm_en_team(away_en)
    dates = [date]
    try:
        d0 = datetime.strptime(date, "%Y-%m-%d")
        for delta in (1, -1, 2, -2):
            dates.append((d0 + timedelta(days=delta)).strftime("%Y-%m-%d"))
    except ValueError:
        pass
    best: Optional[str] = None
    best_score = second = 0
    seen: set = set()
    for cand_date in dates:
        for cand in conn.execute(
                "SELECT DISTINCT match_id FROM model_predictions "
                "WHERE match_id LIKE ? AND prediction_type='WDL_home'",
                (cand_date + "%",)):
            cmid = cand["match_id"]
            if cmid == match_id or cmid in seen:
                continue
            seen.add(cmid)
            cm = re.match(r"^(\d{4}-\d{2}-\d{2})_(.+?)_(.+)$", cmid or "")
            if not cm:
                continue
            ho = len(rh & _norm_en_team(cm.group(2)))
            ao = len(ra & _norm_en_team(cm.group(3)))
            if ho < 1 or ao < 1:
                continue
            score = ho + ao
            if score > best_score:
                second, best_score, best = best_score, score, cmid
            elif score > second:
                second = score
    if best and best_score > second:  # 唯一最高分，防误配
        return best
    return None


def load_predictions(conn: sqlite3.Connection, match_id: str) -> Dict[str, Any]:
    """从 model_predictions 读取 WDL/Lambda/TG/HC 预测（最新 model_name）。

    C-20261213-001：同一场比赛预测可能分裂在 CN/EN 两套 match_id（主预测链路写 EN，
    比分网格链路写 CN）。主键查不到 WDL_home 时，自动解析兄弟键并合并读取，
    保证复盘口径=发布口径。不重命名任何 match_id，仅读侧聚合；已对齐场次行为不变。
    """
    cur = conn.cursor()
    # 主键优先：保持已对齐场次行为完全不变
    cur.execute(
        "SELECT model_name FROM model_predictions WHERE match_id=? "
        "AND prediction_type='WDL_home' ORDER BY id DESC LIMIT 1", (match_id,),
    )
    row = cur.fetchone()
    model_name = row["model_name"] if row else None

    mids: List[str] = [match_id]
    if not model_name:
        # 主键无 WDL → 尝试 CN/EN 兄弟键（C-20261213-001 键对齐）
        sibling = _resolve_sibling_pred_mid(conn, match_id)
        if sibling:
            mids.append(sibling)
            cur.execute(
                "SELECT model_name FROM model_predictions WHERE match_id IN (%s) "
                "AND prediction_type='WDL_home' ORDER BY id DESC LIMIT 1"
                % ",".join("?" * len(mids)),
                mids,
            )
            row = cur.fetchone()
            model_name = row["model_name"] if row else None

    pred: Dict[str, Any] = {"model_name": model_name}

    if model_name:
        placeholders = ",".join("?" * len(mids))
        cur.execute(
            "SELECT prediction_type, prediction, probability FROM model_predictions "
            "WHERE match_id IN (%s) AND model_name=? ORDER BY id DESC"
            % placeholders,
            mids + [model_name],
        )
        for pt, prediction, probability in cur.fetchall():
            # 同一 prediction_type 在主键/兄弟键都有时，取 id 最新行（ORDER BY id DESC 已保证首条）
            if pt not in pred:
                pred[pt] = {"prediction": prediction,
                            "probability": float(probability) if probability is not None else None}

    # C-20261011-040: 主发布者缺 TG_top1/TG_top3 时（历史断层，如 v2.0 时代未回写），
    # 回退读取该类型任意最新发布行（含 prematch_md_backfill 回填行）。跨主键+兄弟键取最新。
    for pt in ("TG_top1", "TG_top3"):
        if pt in pred:
            continue
        placeholders = ",".join("?" * len(mids))
        cur.execute(
            "SELECT prediction, probability FROM model_predictions "
            "WHERE match_id IN (%s) AND prediction_type=? ORDER BY id DESC LIMIT 1"
            % placeholders,
            mids + [pt],
        )
        _row = cur.fetchone()
        if _row:
            pred[pt] = {"prediction": _row["prediction"],
                        "probability": float(_row["probability"]) if _row["probability"] is not None else None}

    # WDL 三向
    wdl = {}
    for pt in ("WDL_home", "WDL_draw", "WDL_away"):
        if pt in pred:
            wdl[pt] = pred[pt]["probability"]
    if len(wdl) == 3:
        pred["wdl_probs"] = [wdl["WDL_home"], wdl["WDL_draw"], wdl["WDL_away"]]
        pred["pred_wdl"] = WDL_CN[max(wdl, key=wdl.get)]
        pred["pred_wdl_prob"] = max(wdl.values())

    # 比分（只读真实发布行；C-20260921-034：禁止由 λ 现场重推，保证复盘=发布口径）
    t1_row = pred.get("Score_top1")
    t5_row = pred.get("Score_top5")
    t5_items = _load_json(t5_row["prediction"]) if t5_row else None
    if t1_row and t1_row.get("prediction"):
        pred["pred_score_top1"] = t1_row["prediction"]
    if isinstance(t5_items, list) and t5_items:
        pred["pred_score_top5"] = [x.get("score") for x in t5_items]
        pred["score_probs"] = {
            x.get("score"): x.get("prob")
            for x in t5_items
            if x.get("score") is not None and x.get("prob") is not None
        }
    # Score_* 两发布行均缺失时：不造预测，报告端标「无发布记录」，命中统计按 None 剔除

    # 总进球（C-20260921-035：只读 TG_top1/TG_top3 真实发布行，禁止现场重推；
    # 旧 TG_over/under 底层概率仅作数据保留，不再生成大/小球结论）
    tg1_row = pred.get("TG_top1")
    tg3_row = pred.get("TG_top3")
    tg3_items = _load_json(tg3_row["prediction"]) if tg3_row else None
    if tg1_row and tg1_row.get("prediction"):
        pred["pred_tg_top1"] = tg1_row["prediction"]          # label，如 "4球"
        pred["pred_tg_top1_goals"] = _tg_label_to_goals(tg1_row["prediction"])
    if isinstance(tg3_items, list) and tg3_items:
        pred["pred_tg_top3"] = [x.get("label") for x in tg3_items if x.get("label")]
        pred["pred_tg_top3_goals"] = [x.get("goals") for x in tg3_items if x.get("goals") is not None]
        pred["tg_top3_probs"] = {
            x.get("label"): x.get("prob")
            for x in tg3_items
            if x.get("label") is not None and x.get("prob") is not None
        }
    # 两发布行均缺失时：不造预测，报告端标「无发布记录」，命中统计按 None 剔除
    po = pred.get("TG_over_2_5", {}).get("probability")
    pu = pred.get("TG_under_2_5", {}).get("probability")
    if po is not None and pu is not None:
        pred["tg_ou_probs"] = {"大球": po, "小球": pu}

    # 让球
    hc = {pt: pred[pt]["probability"] for pt in ("HC_upper", "HC_draw", "HC_lower") if pt in pred}
    if len(hc) == 3:
        pred["pred_hcp"] = {"HC_upper": "上盘赢", "HC_draw": "走水", "HC_lower": "下盘赢"}[max(hc, key=hc.get)]
        pred["hcp_probs"] = hc

    return pred


def compute_review_fields(conn: sqlite3.Connection, review: sqlite3.Row, pred: Dict[str, Any]) -> Dict[str, Any]:
    """计算 wdl_correct / score_top1_hit / score_top5_cover / hcp_correct
    / tg_top1_hit / tg_top3_cover（C-20260921-035）
    + 质量分（RPS/LogLoss/概率排名/校准偏差）。"""
    actual_wdl = ACTUAL_WDL_NORM.get(review["actual_wdl"]) if review["actual_wdl"] else None
    fields: Dict[str, Any] = {}

    # 方向
    pred_wdl = pred.get("pred_wdl")
    fields["wdl_correct"] = (1 if (pred_wdl and actual_wdl and pred_wdl == actual_wdl) else 0) if (pred_wdl and actual_wdl) else None

    # 比分
    actual_score = str(review["actual_score"]) if review["actual_score"] else None
    top1 = pred.get("pred_score_top1")
    top5 = pred.get("pred_score_top5") or []
    fields["score_top1_hit"] = (1 if (top1 and actual_score and top1 == actual_score) else 0) if (top1 and actual_score) else None
    fields["score_top5_cover"] = (1 if (actual_score and actual_score in top5) else 0) if (top5 and actual_score) else None

    # 让球（C-20260921-042: _resolve_actual_hcp 内部按 ①actual_handicap 优先，
    # 可覆写亚盘污染期间写错的历史 actual_hcp 值）
    pred_hcp = pred.get("pred_hcp")
    actual_hcp = _resolve_actual_hcp(conn, review)
    fields["actual_hcp_resolved"] = actual_hcp  # 供报告渲染使用
    # G12（C-20261214-020）：pred_hcp 随复盘落库，方向不再丢失
    fields["pred_hcp"] = pred_hcp
    # G13（C-20261214-020）：走水=退款，不判对错；历史 hcp_correct 不改写（本函数对历史行写入 None 会被跳过）
    fields["hcp_push"] = (1 if actual_hcp == "走水" else 0) if actual_hcp else None
    if actual_hcp == "走水":
        fields["hcp_correct"] = None
    else:
        fields["hcp_correct"] = (1 if (pred_hcp and actual_hcp and pred_hcp == actual_hcp) else 0) if (pred_hcp and actual_hcp) else None

    # 总进球精确档位（C-20260921-035：Top1 命中 / Top3 覆盖；口径同 Score 模式）
    actual_tg = review["actual_tg"]
    tg1_goals = pred.get("pred_tg_top1_goals")
    tg3_goals = pred.get("pred_tg_top3_goals") or []
    if actual_tg is not None:
        actual_tg = int(actual_tg)
        fields["tg_top1_hit"] = (
            1 if (tg1_goals is not None and tg1_goals == actual_tg) else 0
        ) if tg1_goals is not None else None
        fields["tg_top3_cover"] = (
            1 if actual_tg in tg3_goals else 0
        ) if tg3_goals else None
    else:
        fields["tg_top1_hit"] = None
        fields["tg_top3_cover"] = None

    # 质量分
    wdl_probs = pred.get("wdl_probs")
    if wdl_probs and actual_wdl:
        idx = {"主胜": 0, "平局": 1, "客胜": 2}[actual_wdl]
        fields["single_rps"] = single_rps(wdl_probs, idx)
        fields["single_logloss"] = single_logloss(wdl_probs, idx)
        fields["prob_rank"] = prob_rank(wdl_probs, idx)
        # 校准偏差：实际结果概率 vs 该方向概率档历史命中率
        pt_actual = {"主胜": "WDL_home", "平局": "WDL_draw", "客胜": "WDL_away"}[actual_wdl]
        p_actual = wdl_probs[idx]
        fields["calibration_gap"] = _calibration_gap(conn, pt=pt_actual, p=p_actual)

    return fields


def _calibration_gap(conn: Optional[sqlite3.Connection], pt: str, p: float) -> Optional[Dict[str, Any]]:
    """实际结果概率 vs 概率档历史命中率（A3 分桶口径，C-20261016-106 双窗）。

    优先校准后(post-Platt)窗口；post 样本不足(n<10)时回退 pre 旧账并显式标记
    「未校准时代样本，仅参考」——防止旧样本替新模型背书。
    """
    if conn is None:
        return None
    hit_rates = get_bucket_hit_rates(conn)
    if p >= 0.70:
        bkey = "0.70"
    elif p >= 0.60:
        bkey = "0.60"
    elif p >= 0.50:
        bkey = "0.50"
    else:
        bkey = "0.40"
    key = f"{pt}_{bkey}"
    post_rates, pre_rates = hit_rates.get("post", {}), hit_rates.get("pre", {})
    post_n = hit_rates.get("post_n", {}).get(key, 0)
    pre_n = hit_rates.get("pre_n", {}).get(key, 0)
    out: Dict[str, Any] = {"bucket": key, "model_prob": round(p, 4)}
    if key in pre_rates:
        out["bucket_hit_rate_pre"] = round(pre_rates[key], 4)
        out["bucket_n_pre"] = pre_n
    if key in post_rates:
        rate = post_rates[key]
        out["bucket_hit_rate_post"] = round(rate, 4)
        out["bucket_n_post"] = post_n
        out["bucket_hit_rate"] = round(rate, 4)
        out["gap"] = round(p - rate, 4)
        out["era"] = "post-calibration"
        return out
    if key in pre_rates:
        rate = pre_rates[key]
        out["bucket_hit_rate"] = round(rate, 4)
        out["gap"] = round(p - rate, 4)
        out["era"] = "pre-calibration"
        out["note"] = f"校准后样本不足(n={post_n}<10)，展示未校准时代旧账，仅参考"
        return out
    return {"note": "insufficient-history", "bucket": key, "model_prob": round(p, 4)}


def compute_data_quality(conn: sqlite3.Connection, review: sqlite3.Row, pred: Dict[str, Any],
                         post_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """数据质量评分（0-1）+ 覆盖率明细。"""
    score = 1.0
    issues: List[str] = []
    cover: List[Dict[str, str]] = []

    event_id = get_event_id(conn, review["match_id"])

    # SofaScore 赛前特征
    if event_id:
        cover.append({"type": "SofaScore 球员特征", "status": "✅", "note": f"event_id={event_id}"})
    else:
        score -= 0.2
        issues.append("无 fbref_match_mapping 映射，SofaScore 特征无法关联")
        cover.append({"type": "SofaScore 球员特征", "status": "⚠️", "note": "无映射"})

    # 竞彩时序赔率
    basics = get_match_basics(conn, review["match_id"])
    odds_hist = get_odds_timeline(conn, review["match_id"], basics) if basics else None
    if odds_hist:
        cover.append({"type": "竞彩时序赔率", "status": "✅", "note": f"{odds_hist['snapshots']}个时间点"})
        if odds_hist["snapshots"] < 2:
            score -= 0.1
            issues.append(f"竞彩快照仅 {odds_hist['snapshots']} 条（<2），缺开盘→即时漂移")
    else:
        score -= 0.2
        issues.append("竞彩时序赔率缺失（无 wdl_history 匹配）")
        cover.append({"type": "竞彩时序赔率", "status": "⚠️", "note": "无数据"})

    # xG（C-20261016-110：三级回退 understat → sofascore → xgscore，note 标注实际来源）
    xg = get_understat_xg(conn, basics) if basics else None
    if xg:
        src = xg.get("xg_source") or "understat"
        cover.append({"type": "xG 数据", "status": "✅",
                      "note": f"{xg['home_xg']:.2f}:{xg['away_xg']:.2f}（来源 {src}）"})
    else:
        score -= 0.1
        issues.append("xG 缺失（understat/sofascore/xgscore 三级回退均无）")
        cover.append({"type": "xG 数据", "status": "⚠️", "note": "三级回退均无数据"})

    # 赛后明细（C-20261002-001：缓存命中或实时采集均算已入库，不扣分）
    if post_data:
        cover.append({"type": "赛后技术统计/时间线", "status": "✅", "note": "已入库 sofascore_post_match_cache"})
    else:
        cover.append({"type": "赛后技术统计/时间线", "status": "—", "note": "未入库（默认 --collect 重跑可采集落库）"})

    # 预测数据
    if pred.get("wdl_probs"):
        cover.append({"type": "模型 WDL 预测", "status": "✅", "note": pred.get("model_name") or ""})
    else:
        score -= 0.2
        issues.append("model_predictions 无 WDL 预测行")
        cover.append({"type": "模型 WDL 预测", "status": "⚠️", "note": "无"})

    # C-20261022-190：结果源审计（只展示来源，不参与评分——冻结期零行为口径）
    mrow = conn.execute(
        "SELECT actual_score, actual_wdl FROM matches WHERE match_id=?",
        (review["match_id"],),
    ).fetchone()
    if mrow and (mrow["actual_score"] or "").strip():
        cover.append({"type": "结果回填(matches)", "status": "✅", "note": "canonical 已回填"})
    else:
        cover.append({"type": "结果回填(matches)", "status": "⚠️",
                      "note": "未回填；本报告结果源=SofaScore 缓存（非 canonical matches）"})

    out = {
        "score": round(max(0.0, min(1.0, score)), 2),
        "coverage": cover,
        "issues": issues,
        "alert": score < 0.7,
    }
    # C-20261022-190：赔率读取审计（只加字段、不设计分）
    if odds_hist:
        out["odds_audit"] = {
            "source_keys": odds_hist.get("source_keys") or [odds_hist.get("odds_id")],
            "snapshot_times": odds_hist.get("snapshot_times") or [],
        }
    return out


# ==================== 章节渲染 ====================
def _header(review: sqlite3.Row, fields: Dict[str, Any], confidence: Optional[int]) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    half = review["actual_half_score"] or "—"
    # C-20261001-006：标题/对阵行与文件名走同一归一函数，消除简称/全称双轨
    # （review 表存赛果源原始中文名，如「瓦伦西亚/曼联」；文件名经 canonical_team_name
    # 归一为「巴伦西亚/曼彻斯特联」）。队名身份仍以 review 字段为权威，此处只做展示归一。
    home_disp = canonical_team_name(review["match_id"], review["home_team"], is_home=True)
    away_disp = canonical_team_name(review["match_id"], review["away_team"], is_home=False)
    return (
        f"# 赛后复盘报告 — {home_disp} vs {away_disp}\n\n"
        f"> 报告版本: {REPORT_VERSION}\n"
        f"> 生成时间: {now}\n"
        f"> 比赛: {review['league'] or '—'} {review['match_date'] or ''}\n"
        f"> 对阵: {home_disp} (主) vs {away_disp} (客)\n"
        f"> 实际比分: {review['actual_score'] or '—'}（半场 {half}）\n"
        f"> 可信度: {f'{confidence}级' if confidence else '—'}\n"
    )


def _section1_result(review: sqlite3.Row, post_data: Optional[Dict[str, Any]],
                     stat500: Optional[sqlite3.Row] = None,
                     post_state: Optional[str] = None) -> str:
    tg = review["actual_tg"] if review["actual_tg"] is not None else "—"
    hcp = review["actual_hcp"] or "—"
    wdl = review["actual_wdl"] or "—"
    half = review["actual_half_score"] or "—"
    s = (
        "\n---\n\n## 一、比赛结果\n\n"
        "| 维度 | 实际结果 |\n|------|---------|\n"
        f"| 全场比分 | {review['actual_score'] or '—'} |\n"
        f"| 半场比分 | {half} |\n"
        f"| 胜平负 | {wdl} |\n"
        f"| 让球结果 | {hcp} |\n"
        f"| 总进球 | {tg}球 |\n"
    )

    # 单场技术统计对比（C-20260923-063: odds500_stat 12 组指标，按 match_id 直查）
    s += "\n### 单场技术统计对比（500.com）\n\n"
    if stat500 is not None:
        s += "| 指标 | 主队 | 客队 |\n|------|:----:|:----:|\n"
        _has_any = False
        for label, key in (
            ("进攻", "attack"), ("危险进攻", "danger"), ("射门", "shots"),
            ("射正", "shots_on"), ("任意球", "fk"), ("角球", "corners"),
            ("越位", "offsides"), ("犯规", "fouls"), ("黄牌", "yellow"),
            ("红牌", "red"), ("控球率", "possession"),
        ):
            h, a = stat500["home_" + key], stat500["away_" + key]
            if (h is None or h == "") and (a is None or a == ""):
                continue
            _has_any = True
            s += f"| {label} | {h if h not in (None, '') else '—'} | {a if a not in (None, '') else '—'} |\n"
        if not _has_any:
            s += "> odds500_stat 记录存在但 12 组指标全空（采集不完整）\n"
    else:
        s += "> ⚠️ 500.com 赛后技术统计未回补（跑 500.com 赛后采集流程后重生成复盘报告可见）\n"

    # 关键事件时间线
    s += "\n### 关键事件时间线\n\n"
    inc = (post_data or {}).get("incidents") or {}
    goals = inc.get("goals") or []
    cards = inc.get("cards") or []
    if not goals and not cards:
        # C-20261002-001：区分「已采集但无事件」与「未采集」三态，旧文案一律称 event_id 缺失属误导
        if post_data is not None:
            s += "> ℹ️ SofaScore 赛后明细已采集：本场无进球/红牌类关键事件（如 0:0 且无红牌，属正常）\n"
        else:
            _miss_msg = {
                "no_mapping": "> ⚠️ 赛后明细缺失：fbref_match_mapping 无该场 event_id 映射，无法采集 SofaScore incidents\n",
                "fetch_failed": "> ⚠️ 赛后明细采集失败（SofaScore 请求异常或比赛未完赛，未落库）；重跑复盘生成（默认 --collect）可重试\n",
                "no_cache": "> ⚠️ 赛后明细未入库（sofascore_post_match_cache 无缓存且本次为 --no-collect）；重跑复盘生成（默认 --collect）自动采集落库\n",
            }
            s += _miss_msg.get(post_state or "no_cache", _miss_msg["no_cache"])
        return s
    s += "| 时间 | 事件 | 影响 |\n|------|------|------|\n"
    events: List[tuple] = []
    for g in goals:
        side = "主队" if g.get("side") == "home" else "客队"
        events.append((g.get("minute") or 0, f"{side}进球", f"{g.get('home_score')}:{g.get('away_score')}"))
    for c in cards:
        side = "主队" if c.get("side") == "home" else "客队"
        ct = str(c.get("card_type", "")).lower()
        card_cn = {"red": "红牌", "yellow": "黄牌", "yellowred": "两黄变红"}.get(ct, ct)
        events.append((c.get("minute") or 0, f"{side}{card_cn}", ""))
    for minute, event, score in sorted(events, key=lambda e: e[0]):
        s += f"| {minute}' | {event} | {score} |\n"
    return s


def _section2_vs_actual(review: sqlite3.Row, pred: Dict[str, Any], fields: Dict[str, Any]) -> str:
    s = "\n---\n\n## 二、预测 vs 实际对比\n\n"
    s += "| 维度 | 预测 | 实际 | 是否正确 | 偏差说明 |\n|------|------|------|:--------:|---------|\n"

    def _mark(v: Optional[int]) -> str:
        if v is None:
            return "—"
        return "✅" if v == 1 else "❌"

    pred_wdl = pred.get("pred_wdl")
    pred_wdl_prob = pred.get("pred_wdl_prob")
    wdl_row = f"{pred_wdl}({pct(pred_wdl_prob)})" if pred_wdl else "—"
    act_wdl = ACTUAL_WDL_NORM.get(review["actual_wdl"]) if review["actual_wdl"] else None
    wdl_dev = ""
    if pred_wdl and act_wdl and pred_wdl != act_wdl:
        wdl_dev = f"模型预测{pred_wdl}，实际{act_wdl}"
    s += f"| 胜平负 | {wdl_row} | {act_wdl or '—'} | {_mark(fields.get('wdl_correct'))} | {wdl_dev} |\n"

    top1 = pred.get("pred_score_top1")
    top1_prob = ""
    if pred.get("score_probs") and top1:
        top1_prob = f"({pct(pred['score_probs'].get(top1, 0))})"
    top1_display = f"{top1}{top1_prob}" if top1 else "无发布记录"
    s += f"| 比分 Top1 | {top1_display} | {review['actual_score'] or '—'} | " \
         f"{_mark(fields.get('score_top1_hit'))} | {'发布比分未入库，未参与复盘' if not top1 else '—'} |\n"

    top5 = pred.get("pred_score_top5") or []
    top5_str = "、".join(top5) if top5 else "无发布记录"
    s += f"| 比分 Top5 覆盖 | {top5_str} | {review['actual_score'] or '—'} | " \
         f"{_mark(fields.get('score_top5_cover'))} | {'发布比分未入库，未参与复盘' if not top5 else '—'} |\n"

    pred_hcp = pred.get("pred_hcp")
    act_hcp = review["actual_hcp"] or "—"
    hcp_dev = ""
    if pred_hcp and act_hcp != "—" and pred_hcp != act_hcp:
        hcp_dev = f"模型{pred_hcp}，实际{act_hcp}"
    # G13：走水=退款，不显示 ✓/✗
    _hcp_mark = "退款" if (fields.get("hcp_push") == 1 or act_hcp == "走水") else _mark(fields.get('hcp_correct'))
    s += f"| 让球 | {pred_hcp or '—'} | {act_hcp} | {_hcp_mark} | {hcp_dev} |\n"

    # C-20260921-035：总进球改精确档位 Top1 / Top3 覆盖（旧大小球结论停用）
    tg1 = pred.get("pred_tg_top1")
    tg1_prob = ""
    if pred.get("tg_top3_probs") and tg1:
        tg1_prob = f"({pct(pred['tg_top3_probs'].get(tg1, 0))})"
    tg1_display = f"{tg1}{tg1_prob}" if tg1 else "无发布记录"
    act_tg = review["actual_tg"]
    act_tg_str = f"{act_tg}球" if act_tg is not None else "—"
    tg1_dev = "—" if not tg1 or act_tg is None else (
        "—" if pred.get("pred_tg_top1_goals") == int(act_tg)
        else f"模型预测{tg1}，实际{act_tg}球"
    )
    s += f"| 进球数 Top1 | {tg1_display} | {act_tg_str} | " \
         f"{_mark(fields.get('tg_top1_hit'))} | {'发布进球数未入库，未参与复盘' if not tg1 else tg1_dev} |\n"

    tg3 = pred.get("pred_tg_top3") or []
    tg3_str = "、".join(tg3) if tg3 else "无发布记录"
    tg3_goals = pred.get("pred_tg_top3_goals") or []
    tg3_dev = "—" if not tg3 or act_tg is None else (
        "—" if int(act_tg) in tg3_goals
        else f"实际{act_tg}球不在Top3"
    )
    s += f"| 进球数 Top3 覆盖 | {tg3_str} | {act_tg_str} | " \
         f"{_mark(fields.get('tg_top3_cover'))} | {'发布进球数未入库，未参与复盘' if not tg3 else tg3_dev} |\n"

    # 预测质量评分
    s += "\n### 预测质量评分\n\n"
    s += "| 指标 | 数值 | 基准 | 评价 |\n|------|:----:|:----:|------|\n"
    rps = fields.get("single_rps")
    ll = fields.get("single_logloss")
    pr = fields.get("prob_rank")
    calib = fields.get("calibration_gap")
    s += f"| 单场 RPS | {fnum(rps)} | 0.1984 | {'⚠️ 偏高' if rps is not None and rps > 0.1984 else '✅ 正常'} |\n"
    s += f"| 单场 LogLoss | {fnum(ll)} | 1.056 | {'⚠️ 偏高' if ll is not None and ll > 1.056 else '✅ 正常'} |\n"
    if pr:
        s += f"| 概率排名 | 第{pr}名 | — | 实际结果概率排名 |\n"
    else:
        s += "| 概率排名 | — | — | 无 WDL 三向概率 |\n"
    if calib:
        if "note" in calib:
            s += f"| 校准偏差 | 样本不足 | — | {calib.get('bucket')} 桶历史命中率不足 20 样本 |\n"
        else:
            gap = calib["gap"]
            flag = "⚠️ 高估" if gap > 0.15 else "✅ 正常"
            s += f"| 校准偏差 | {pct(calib['gap'])} | — | 模型{calib['model_prob']:.0%} vs 历史命中率{pct(calib['bucket_hit_rate'])} → {flag} |\n"
    else:
        s += "| 校准偏差 | — | — | 无历史分桶数据 |\n"
    return s


def _lambda_chain_review(conn: sqlite3.Connection, review: sqlite3.Row,
                         pred: Dict[str, Any]) -> str:
    """C-20260923-063: λ 告警的赛后复核（赛前报告 §四 风险提示的闭环）。

    触发条件：赛前 Lambda_alert=1（λ主客差>1.2）。复核方法：模型 λ主/λ客
    对比赛后真实 xG（Understat，缺失时 xgscore.io fallback），|λ-xG|≤0.5
    视为链路合理，>0.5 指明高估/低估方向。
    """
    la = pred.get("Lambda_alert", {}).get("prediction")
    # Lambda_alert 发布行为文本消息（如「λ差值告警: λ主客差=4.511 > 1.2 ...」），
    # 非布尔标志；发布行存在且消息非空即视为触发
    alerted = la is not None and str(la).strip() != ""
    if not alerted:
        return ""
    lh = pred.get("Lambda_home", {}).get("prediction")
    la_ = pred.get("Lambda_away", {}).get("prediction")
    if lh is None or la_ is None:
        return "\n### λ 链路赛后复核\n\n> ⚠️ 触发了 λ 告警但 Lambda_home/away 无发布记录，无法复核\n"
    try:
        lh, la_ = float(lh), float(la_)
    except (TypeError, ValueError):
        return "\n### λ 链路赛后复核\n\n> ⚠️ Lambda 发布值非法，无法复核\n"
    basics = get_match_basics(conn, review["match_id"])
    xg = get_understat_xg(conn, basics) if basics else None
    s = "\n### λ 链路赛后复核\n\n"
    if not xg:
        s += "> ⚠️ 赛后真实 xG 不可得（understat/sofascore/xgscore 三级回退均无），无法定量复核\n"
        return s
    dh, da = abs(lh - xg["home_xg"]), abs(la_ - xg["away_xg"])
    verdict_h = "✅ 链路合理" if dh <= 0.5 else f"⚠️ {'高估' if lh > xg['home_xg'] else '低估'}（偏差 {dh:.2f}）"
    verdict_a = "✅ 链路合理" if da <= 0.5 else f"⚠️ {'高估' if la_ > xg['away_xg'] else '低估'}（偏差 {da:.2f}）"
    s += "| 侧 | 模型 λ | 赛后实际 xG | 偏差 \\|λ-xG\\| | 判定 |\n|------|:----:|:----:|:----:|------|\n"
    s += f"| 主队 | {lh:.2f} | {xg['home_xg']:.2f} | {dh:.2f} | {verdict_h} |\n"
    s += f"| 客队 | {la_:.2f} | {xg['away_xg']:.2f} | {da:.2f} | {verdict_a} |\n"
    s += f"\n> xG 来源：{xg.get('xg_source') or 'understat'}（C-20261016-110 三级回退）\n"
    if dh <= 0.5 and da <= 0.5:
        s += "\n> 注：单场 λ-xG 比对仅作展示；C-20261016-107 取证单场判据全场失效（基线噪声 82%），系统性复核由队级滚动监控器承担（lambda_rolling_monitor，≥5 场/队，E3 起算）。\n"
    else:
        s += "\n> 注：单场 λ-xG 比对仅作展示；C-20261016-107 取证单场判据全场失效（基线噪声 82%），系统性复核由队级滚动监控器承担（lambda_rolling_monitor，≥5 场/队，E3 起算）。\n"
    return s


def _section3_attribution(review: sqlite3.Row, attribution: Optional[Dict[str, Any]],
                          conn: Optional[sqlite3.Connection] = None,
                          pred: Optional[Dict[str, Any]] = None) -> str:
    s = "\n---\n\n## 三、AI 自动归因分析\n"
    if not attribution or not attribution.get("attributions"):
        s += "\n> ⚠️ 无归因数据（先运行 A3 attribution_engine --collect --write 或本脚本自动补算）\n"
    else:
        # C-20261021-170：⑱ 边界二 caveat 强制注记（v2.0 机器可读 + 文案层固定渲染）
        s += ("\n> 本归因为**已知维度内的最强解释**，不等同于比赛真实根因；权重为命中维度间的相对分配，"
              "未覆盖维度（如战术调整、临场密集丢球时段、裁判尺度等）不参与权重计算。"
              "单场猜错≠模型坏——仅同类样本连续方向一致残差才考虑系统性调整。\n")
        channels = attribution.get("channels")
        if channels:
            # v2.0 通道×桶矩阵渲染
            s += "\n### 通道 × 桶 归因矩阵\n\n"
            s += "| 通道 | 主归因桶 | 最强证据维度 | 可信度 |\n|:----:|:--------:|-------------|:------:|\n"
            for ch in ("WDL", "TG", "Score", "Handicap"):
                c = channels.get(ch)
                if c:
                    s += (f"| {ch} | {c['primary_cause_label']} | {c['primary_type']} "
                          f"| {c['confidence_level']} 级 |\n")
                else:
                    s += f"| {ch} | —（无该通道偏差） | — | — |\n"
            for ch in ("WDL", "TG", "Score", "Handicap"):
                c = channels.get(ch)
                if not c:
                    continue
                s += f"\n### {ch} 通道归因明细（主桶：{c['primary_cause_label']}）\n\n"
                s += "| 归因类型 | 桶 | 权重 | 核心说明 |\n|---------|:--:|:----:|---------|\n"
                for a in sorted(c["attributions"], key=lambda a: a.get("channel_weight", a["weight"]), reverse=True):
                    cw = a.get("channel_weight", a["weight"])
                    s += (f"| {a['type']} | {a.get('bucket_label','—')} | {cw:.1f}% "
                          f"| {a.get('description','')} |\n")
                for a in sorted(c["attributions"], key=lambda a: a.get("channel_weight", a["weight"]), reverse=True):
                    ev = a.get("evidence") or {}
                    if ev:
                        s += f"\n**{a['type']} 证据**：\n"
                        for k, v in ev.items():
                            try:
                                v_str = json.dumps(v, ensure_ascii=False, default=str)
                            except (TypeError, ValueError):
                                v_str = str(v)
                            s += f"- {k}: {v_str}\n"
        else:
            # v1.x 旧结构 fallback（历史 attribution_json 重渲染兼容）
            attrs = sorted(attribution["attributions"], key=lambda a: a["weight"], reverse=True)
            s += "\n### 归因权重排序\n\n"
            s += "| 排名 | 归因类型 | 权重 | 核心说明 |\n|:----:|---------|:----:|---------|\n"
            for i, a in enumerate(attrs, 1):
                s += f"| {i} | {a['type']} | {a['weight']:.1f}% | {a.get('description','')} |\n"
            s += "\n### 详细归因分析\n"
            for i, a in enumerate(attrs, 1):
                s += f"\n#### {i}. {a['type']}（权重 {a['weight']:.1f}%）\n\n"
                s += f"**描述**：{a.get('description','')}\n\n"
                ev = a.get("evidence") or {}
                if ev:
                    s += "**证据**：\n"
                    for k, v in ev.items():
                        try:
                            v_str = json.dumps(v, ensure_ascii=False, default=str)
                        except (TypeError, ValueError):
                            v_str = str(v)
                        s += f"- {k}: {v_str}\n"
                s += "\n"
    if conn is not None and pred:
        s += _lambda_chain_review(conn, review, pred)
    return s


def _section4_quality(review: sqlite3.Row, dq: Dict[str, Any]) -> str:
    s = "\n---\n\n## 四、数据质量检查\n\n"
    s += "| 数据类型 | 状态 | 说明 |\n|---------|:----:|------|\n"
    for c in dq["coverage"]:
        s += f"| {c['type']} | {c['status']} | {c['note']} |\n"
    s += f"\n**数据质量评分**：{dq['score']} / 1.0\n"
    if dq.get("odds_audit"):
        oa = dq["odds_audit"]
        times = oa.get("snapshot_times") or []
        s += f"\n**赔率读取审计**：source_keys = {oa.get('source_keys')}；快照 {len(times)} 个"
        if times:
            s += f"（{times[0]} → {times[-1]}）"
        s += "\n"
    if dq["issues"]:
        s += "\n**数据问题说明**：\n"
        for iss in dq["issues"]:
            s += f"- {iss}\n"
    if dq["alert"]:
        s += "\n> 🚨 **数据完整性告警**：评分 <0.7，本场不纳入性能统计（对齐 A6 门禁）\n"
    return s


def _section5_lessons(review: sqlite3.Row, attribution: Optional[Dict[str, Any]],
                      fields: Dict[str, Any]) -> str:
    s = "\n---\n\n## 五、经验教训与改进建议\n"
    types = [a["type"] for a in (attribution or {}).get("attributions", [])] if attribution else []

    short: List[str] = []
    mid: List[str] = []
    long: List[str] = []

    if "数据缺失归因" in types:
        short.append("**补采赛前特征**：该场关键特征缺失率>20%，下一场先校验 sofascore_team_features 覆盖率再预测")
    if "赔率异动归因" in types:
        short.append("**赛前1小时重查竞彩赔率**：临场异动>5% 时人工复核方向判断，必要时更新时序特征")
    if "阵容异动归因" in types:
        short.append("**赛前1小时重新拉取首发**：实际首发与基准差异>3人时更新阵容可用性特征")
    if "平局过度自信" in str(attribution):
        short.append("**平局方向谨慎**：模型平局概率系统性高于市场，重赛前对平局概率>市场5pp 的场次降权")
    if not short:
        short.append("**保持现状**：无显著单场异常，维持既有预测流程")

    if "运气偏差归因" in types:
        mid.append("**运气偏差不可优化**：xG 与实际进球偏差记录即可，不反馈模型调参")
    if "异常事件归因" in types:
        mid.append("**事件影响评估**：红牌/点球对比分影响显著，复盘时纳入异常事件标签")
    if "战意归因" in types:
        mid.append("**战意特征增强**：爆冷场次胜方跑动显著更高，探索跑动/逼抢投入度特征")

    if "校准偏移归因" in types or any(k in types for k in ("模型局限性归因",)):
        long.append("**概率校准跟踪**：持续监控概率档命中率，系统性高估方向进入重训候选")
    if fields.get("wdl_correct") == 0:
        long.append("**方向误判样本累积**：定期回溯方向误判场次，识别共同特征")

    s += "\n### 短期改进（下一场即可应用）\n\n"
    for i, t in enumerate(short, 1):
        s += f"{i}. {t}\n"
    s += "\n### 中期改进（1-2 周内）\n\n"
    for i, t in enumerate(mid or ["**暂无**：无中等周期改进项"], 1):
        s += f"{i}. {t}\n"
    s += "\n### 长期改进（1 月以上）\n\n"
    for i, t in enumerate(long or ["**暂无**：无长期改进项"], 1):
        s += f"{i}. {t}\n"
    return s


def _section6_factors(review: sqlite3.Row, attribution: Optional[Dict[str, Any]],
                      confidence: Optional[int]) -> str:
    """C-20261016-109: 整块中性化——本块为自动模板命题，从未经 A5 人工审核、不进知识库。
    旧版硬编码"可信度 2/3/4"冒充知识库分级（≥4 显示"建议写入"），属假口径，已删除。
    运气偏差条目删除（归因维度 4 正文已述，建议块重复发死文案）。"""
    s = "\n---\n\n## 六、因子库候选命题（自动模板，未经 A5 审核）\n\n"
    s += "| 命题 | 层级 | 联赛 | 口径状态 |\n|---------|:----:|------|------|\n"
    types = [a["type"] for a in (attribution or {}).get("attributions", [])] if attribution else []
    rows: List[tuple] = []

    if "赔率异动归因" in types:
        rows.append(("竞彩临场 drift 指示性（hit/rev/neutral）对预测方向的价值", "L2 特征工程", review["league"],
                     "待 C-110 月度面板裁决（drift_indicative 已逐场落 attribution_json），未经 A5 审核"))
    if "阵容异动归因" in types:
        rows.append(("实际首发与基准差异>3 人与预测偏差的关系", "L2 特征工程", review["league"],
                     "未经 A5 审核，不写入因子库"))
    if "平局过度自信" in str(attribution):
        rows.append(("模型平局概率系统性高于市场的校准方向", "L3 样本权重", review["league"],
                     "由 wdl_bias_monitor 跟踪（C-20261006-014）"))
    if "战意归因" in types:
        rows.append(("爆冷胜场次胜方跑动/投入度特征的增量价值", "L2 特征工程", "全局",
                     "未经 A5 审核，不写入因子库"))

    if not rows:
        s += "| — | — | — | 无候选命题 |\n"
    else:
        for item, level, league, note in rows:
            s += f"| {item} | {level} | {league or '—'} | {note} |\n"
    s += "\n**口径规则**：本块为自动模板命题，**未写入因子库、无可信度分级**；任何命题须经 A5 confidence_review 人工审核至 ≥4 级方可写入因子库。\n"
    return s


def _section7_sign(review: sqlite3.Row, confidence: Optional[int],
                   fields: Optional[Dict[str, Any]] = None,
                   dq: Optional[Dict[str, Any]] = None) -> str:
    """C-20260921-042: 自动审核替代人工签字——基于数据驱动规则自动判定。
    C-20260922-049: 三态判定重构——区分数据不足 / 冷门误判 / 真异常。

    判定规则（C-049 三态）：
      ✅ 通过：RPS≤0.1984 且 LogLoss≤1.056 且 数据质量≥0.8 且 校准偏差≤15%
      ⏸️ 数据不足：数据质量<0.5（对齐 A6 门禁，不纳入统计，非模型问题）
      ❌ 异常：DQ≥0.5 且 (RPS≥0.50 或 LogLoss≥2.0)，极端误判需排查
      ⚠️ 待改进：DQ≥0.5 且 RPS/LogLoss 偏高但未达极端（含冷门误判，单场随机性大）
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    s = "\n---\n\n## 七、自动审核\n\n"
    s += "| 项目 | 内容 |\n|------|------|\n"
    s += f"| 复盘生成时间 | {now} |\n"
    s += f"| 归因引擎版本 | {ATTRIBUTION_VERSION} |\n"
    s += f"| 可信度评级 | {confidence if confidence else '—'} 级 |\n"

    # 收集审核指标
    checks: List[tuple] = []  # (指标名, 数值, 基准, 通过?)
    rps = fields.get("single_rps") if fields else None
    ll = fields.get("single_logloss") if fields else None
    calib = fields.get("calibration_gap") if fields else None
    dq_score = dq.get("score") if dq else None

    rps_pass = rps is not None and rps <= 0.1984
    checks.append(("单场 RPS", fnum(rps), "≤0.1984", rps_pass))

    ll_pass = ll is not None and ll <= 1.056
    checks.append(("单场 LogLoss", fnum(ll), "≤1.056", ll_pass))

    if dq_score is not None:
        dq_pass = dq_score >= 0.8
        checks.append(("数据质量分", f"{dq_score:.2f}", "≥0.80", dq_pass))
    else:
        checks.append(("数据质量分", "—", "≥0.80", False))

    if calib and "gap" in calib:
        calib_pass = calib["gap"] <= 0.15
        checks.append(("校准偏差", pct(calib["gap"]), "≤15%", calib_pass))
    else:
        checks.append(("校准偏差", "—", "≤15%", True))

    # 方向命中
    wdl_correct = fields.get("wdl_correct") if fields else None
    if wdl_correct is not None:
        checks.append(("方向预测", "✅命中" if wdl_correct == 1 else "❌未命中", "—", wdl_correct == 1))

    # C-20260922-049: 三态判定——区分数据不足 / 冷门误判 / 真异常
    # 数据不足：DQ<0.5，对齐 A6 门禁，不纳入统计，不算模型问题
    # 真异常：DQ≥0.5 且 (RPS≥0.50 或 LogLoss≥2.0)，极端误判需排查
    # 冷门误判：DQ≥0.5 且 RPS/LogLoss 偏高但未达极端，单场随机性大
    data_insufficient = dq_score is not None and dq_score < 0.5
    model_severe = (
        not data_insufficient
        and (
            (rps is not None and rps >= 0.50)
            or (ll is not None and ll >= 2.0)
        )
    )
    all_pass = all(c[3] for c in checks if c[0] != "方向预测")
    any_fail = any(not c[3] for c in checks if c[0] != "方向预测")

    if data_insufficient:
        verdict = "⏸️ 数据不足"
        verdict_note = (
            f"数据完整性不足（DQ={dq_score:.2f}<0.5），本场不纳入性能统计"
            f"（对齐 A6 门禁），请补采数据后复评，非模型问题"
        )
    elif model_severe:
        verdict = "❌ 异常"
        severe_items = []
        if rps is not None and rps >= 0.50:
            severe_items.append(f"RPS={rps:.3f}≥0.50")
        if ll is not None and ll >= 2.0:
            severe_items.append(f"LogLoss={ll:.3f}≥2.0")
        verdict_note = (
            f"极端误判（{'、'.join(severe_items)}），数据完整但模型方向严重错误，需排查"
        )
    elif all_pass:
        verdict = "✅ 通过"
        verdict_note = "所有核心指标达标"
    elif any_fail:
        verdict = "⚠️ 待改进"
        fails = [c[0] for c in checks if not c[3] and c[0] != "方向预测"]
        verdict_note = (
            f"未达标项: {', '.join(fails)}（含冷门误判，单场随机性大）"
        )
    else:
        verdict = "⚠️ 待改进"
        verdict_note = "部分指标缺失，建议补充数据后复评"

    s += f"| 自动审核结论 | **{verdict}** |\n"
    s += f"| 审核依据 | {verdict_note} |\n"

    s += "\n### 审核指标明细\n\n"
    s += "| 指标 | 数值 | 基准 | 判定 |\n|------|:----:|:----:|:----:|\n"
    for name, val, baseline, passed in checks:
        flag = "✅" if passed else "❌"
        s += f"| {name} | {val} | {baseline} | {flag} |\n"

    s += f"\n> 审核规则（C-049 三态）：RPS≤0.1984、LogLoss≤1.056、数据质量≥0.80、校准偏差≤15% "
    s += f"全部达标→✅通过；DQ<0.5→⏸️数据不足（不纳入统计）；"
    s += f"DQ≥0.5 且 RPS≥0.50 或 LogLoss≥2.0→❌异常（极端误判）；"
    s += f"其余未达标项→⚠️待改进（含冷门误判，单场随机性大）。"
    s += f"方向命中不参与通过/失败判定。\n"

    s += "\n---\n\n*报告由 generate_post_match_report.py 自动生成（C-20260921-042 自动审核）*\n"
    return s


def build_report(review: sqlite3.Row, pred: Dict[str, Any], fields: Dict[str, Any],
                 attribution: Optional[Dict[str, Any]],
                 dq: Dict[str, Any],
                 post_data: Optional[Dict[str, Any]] = None,
                 conn: Optional[sqlite3.Connection] = None,
                 stat500: Optional[sqlite3.Row] = None,
                 post_state: Optional[str] = None) -> str:
    confidence = attribution.get("confidence_level") if attribution else None
    parts = [
        _header(review, fields, confidence),
        _section1_result(review, post_data, stat500, post_state=post_state),
        _section2_vs_actual(review, pred, fields),
        _section3_attribution(review, attribution, conn=conn, pred=pred),
        _section4_quality(review, dq),
        _section5_lessons(review, attribution, fields),
        _section6_factors(review, attribution, confidence),
        _section7_sign(review, confidence, fields=fields, dq=dq),
    ]
    return "\n".join(parts) + "\n"


# ==================== 归因补算 ====================
def ensure_attribution(conn: sqlite3.Connection, review: sqlite3.Row,
                       post_data: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """attribution_json 缺失时自动调用 A3 归因引擎补算。"""
    if review["attribution_json"]:
        return _load_json(review["attribution_json"])
    engine = AttributionEngine(conn_odds=conn)
    try:
        return engine.run(review["match_id"], post_data=post_data)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("a4").warning(f"归因补算失败: {e}")
        return None
    finally:
        engine.close()


# ==================== 汇总页 ====================
def _dedupe_reviews(reviews: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同一场物理比赛可能同时存在中文/英文两套 match_id 复盘行（不同预测口径/采集源），
    C-20261206-001：汇总统计按（联赛+中文主客队名）去重，避免命中率/RPS 重复计数。
    保留优先级：已回填预测字段且质量分更高者；同分时保留先出现者（保持原有顺序稳定）。
    """
    best: Dict[tuple, tuple] = {}
    for r in reviews:
        rv = r["review"]
        key = (rv["league"] or "", rv["home_team"] or "", rv["away_team"] or "")
        fields = r.get("fields") or {}
        has_pred = 1 if (fields.get("wdl_correct") is not None
                         or fields.get("single_rps") is not None) else 0
        try:
            dq_score = float((r.get("dq") or {}).get("score") or 0)
        except (TypeError, ValueError):
            dq_score = 0.0
        rank = (has_pred, dq_score)
        cur = best.get(key)
        if cur is None or rank > cur[0]:
            best[key] = (rank, r)
    return [item[1] for item in best.values()]


def build_summary(reviews: List[Dict[str, Any]], output_dir: Path) -> str:
    reviews = _dedupe_reviews(reviews)
    n = len(reviews)
    ok_wdl = sum(1 for r in reviews if r["fields"].get("wdl_correct") == 1)
    ok_t1 = sum(1 for r in reviews if r["fields"].get("score_top1_hit") == 1)
    ok_t5 = sum(1 for r in reviews if r["fields"].get("score_top5_cover") == 1)
    ok_hcp = sum(1 for r in reviews if r["fields"].get("hcp_correct") == 1 and r["fields"].get("hcp_push") != 1)
    ok_tg1 = sum(1 for r in reviews if r["fields"].get("tg_top1_hit") == 1)
    ok_tg3 = sum(1 for r in reviews if r["fields"].get("tg_top3_cover") == 1)
    alert_rows = [r for r in reviews if r.get("dq", {}).get("alert")]

    rps_vals = [r["fields"]["single_rps"] for r in reviews
                if r["fields"].get("single_rps") is not None and not math.isnan(r["fields"]["single_rps"])]
    ll_vals = [r["fields"]["single_logloss"] for r in reviews
               if r["fields"].get("single_logloss") is not None and not math.isnan(r["fields"]["single_logloss"])]

    date = output_dir.name
    s = f"# 赛后复盘汇总 — {date}\n\n"
    if alert_rows:
        # 对齐 A6 门禁：数据完整性不足时加「[缺数据]」红标
        s += (f"> 🚨 **[[缺数据]] 数据完整性告警**：{len(alert_rows)}/{n} 场评分 <0.7，已排除出性能统计，"
              f"请运营回踩补采（`--no-skip-existing` 重跑 A2 后重生成）\n")
    s += f"> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
    s += f"> 当日复盘场次: {n}\n"
    s += f"> 数据完整性告警: {len(alert_rows)} 场\n"
    s += "\n---\n\n## 当日命中/失败统计\n\n"
    s += "| 维度 | 命中 | 失败 | 未判定 | 命中率 |\n|------|:----:|:----:|:------:|:------:|\n"

    def _row(label, ok, total):
        miss = total - ok
        none_n = n - total
        rate = f"{pct(ok / total)}" if total else "—"
        return f"| {label} | {ok} | {miss} | {none_n} | {rate} |\n"

    s += _row("胜平负方向", ok_wdl, sum(1 for r in reviews if r["fields"].get("wdl_correct") is not None))
    s += _row("比分 Top1", ok_t1, sum(1 for r in reviews if r["fields"].get("score_top1_hit") is not None))
    s += _row("比分 Top5 覆盖", ok_t5, sum(1 for r in reviews if r["fields"].get("score_top5_cover") is not None))
    s += _row("让球", ok_hcp, sum(1 for r in reviews if r["fields"].get("hcp_correct") is not None and r["fields"].get("hcp_push") != 1))
    s += _row("进球数 Top1", ok_tg1, sum(1 for r in reviews if r["fields"].get("tg_top1_hit") is not None))
    s += _row("进球数 Top3 覆盖", ok_tg3, sum(1 for r in reviews if r["fields"].get("tg_top3_cover") is not None))
    s += "\n> 让球口径（C-20261214-020）：走水（hcp_push=1）视为**退款**，已从分子与分母剔除；现网历史 `hcp_correct` 未改写。\n"

    if rps_vals:
        s += f"\n**平均单场 RPS**：{sum(rps_vals)/len(rps_vals):.4f}（n={len(rps_vals)}）\n"
    if ll_vals:
        s += f"**平均单场 LogLoss**：{sum(ll_vals)/len(ll_vals):.4f}（n={len(ll_vals)}）\n"

    # 归因主因分布（人工只看结论 → 当日偏差根因聚合）
    # C-20261021-170：v2.0 按通道×桶聚合；v1.x 旧结构按单主因聚合
    s += "\n---\n\n## 归因主因分布\n\n"
    has_v2 = any((r.get("attribution") or {}).get("channels") for r in reviews)
    if has_v2:
        bucket_counts: Dict[str, Dict[str, int]] = {}
        for r in reviews:
            attr = r.get("attribution") or {}
            labels = attr.get("primary_cause_label") or {}
            if isinstance(labels, dict):
                for ch, lb in labels.items():
                    if lb:
                        bucket_counts.setdefault(ch, {})
                        bucket_counts[ch][lb] = bucket_counts[ch].get(lb, 0) + 1
        for ch in ("WDL", "TG", "Score", "Handicap"):
            if ch not in bucket_counts:
                continue
            s += f"\n**{ch} 通道主归因桶分布**\n\n"
            s += "| 归因桶 | 场次 | 占比 |\n|--------|:----:|:----:|\n"
            ch_total = sum(bucket_counts[ch].values())
            for lb, cnt in sorted(bucket_counts[ch].items(), key=lambda kv: kv[1], reverse=True):
                s += f"| {lb} | {cnt} | {pct(cnt / ch_total) if ch_total else '—'} |\n"
    cause_counts: Dict[str, int] = {}
    for r in reviews:
        attr = r.get("attribution") or {}
        cause = attr.get("primary_cause", "—") if attr else "—"
        if isinstance(cause, dict):
            # v2.0：flatten 最强维度类型作旧式主因展示
            cause = attr.get("primary_type") or "—"
        cause_counts[cause] = cause_counts.get(cause, 0) + 1
    s += "\n**跨通道最强证据维度分布**（兼容口径）\n\n"
    s += "| 归因主因 | 场次 | 占比 |\n|---------|:----:|:----:|\n"
    for cause, cnt in sorted(cause_counts.items(), key=lambda kv: kv[1], reverse=True):
        s += f"| {cause} | {cnt} | {pct(cnt / n) if n else '—'} |\n"

    # 可信度分布
    s += "\n## 可信度分布\n\n"
    conf_counts: Dict[str, int] = {}
    for r in reviews:
        attr = r.get("attribution") or {}
        conf = str(attr.get("confidence_level", "—")) if attr else "—"
        conf_counts[conf] = conf_counts.get(conf, 0) + 1
    s += "| 可信度 | 场次 |\n|:------:|:----:|\n"
    for conf in sorted(conf_counts, key=lambda c: (c == "—", c)):
        s += f"| {conf} 级 | {conf_counts[conf]} |\n"

    # 数据完整性告警明细（对齐 A6：<0.7 不纳入性能统计）
    if alert_rows:
        s += "\n## 数据完整性告警明细\n\n"
        s += "| 场次 | 数据质量分 | 告警原因 |\n|------|:------:|---------|\n"
        for r in alert_rows:
            dq = r.get("dq", {})
            issues = "；".join(dq.get("issues", [])[:3]) or "—"
            s += f"| {r['review']['match_id']} | {dq.get('score', '—')} | {issues} |\n"
        s += "\n> 🚨 上述场次已排除出命中率/质量分统计（对齐 A6 质量门禁）；数据缺失类问题只反馈采集器，不反馈模型调参。\n"

    s += "\n---\n\n## 场次列表\n\n"
    s += "| 场次 | 比分 | 方向 | 归因主因 | 可信度 | 数据质量 |\n|------|------|:----:|---------|:------:|:------:|\n"
    for r in reviews:
        mid = r["review"]["match_id"]
        fname = r.get("report_file", "")
        link = f"[{mid}]({fname})" if fname else mid
        attr = r.get("attribution") or {}
        primary = attr.get("primary_cause", "—") if attr else "—"
        if isinstance(primary, dict):
            # C-20261021-170：v2.0 紧凑格式（通道:桶）
            labels = attr.get("primary_cause_label") or {}
            primary = "/".join(f"{ch}:{lb}" for ch, lb in labels.items() if lb) or "—"
        conf = attr.get("confidence_level", "—") if attr else "—"
        wdl_ok = "✅" if r["fields"].get("wdl_correct") == 1 else ("❌" if r["fields"].get("wdl_correct") == 0 else "—")
        dq = r.get("dq", {})
        dq_str = f"{dq.get('score', '—')}" + ("🚨" if dq.get("alert") else "")
        s += f"| {link} | {r['review']['actual_score'] or '—'} | {wdl_ok} | {primary} | {conf} | {dq_str} |\n"
    return s


# ==================== 主流程 ====================
def run_report(match_date: Optional[str], match_id: Optional[str],
               do_collect: bool, do_write: bool, dry_run: bool,
               logger: logging.Logger) -> Dict[str, Any]:
    conn = _get_conn()
    try:
        ensure_post_match_schema(conn)
        rows = load_review_rows(conn, match_date, match_id)
        if not rows:
            logger.info(f"post_match_review 无目标场次（date={match_date} match_id={match_id}）")
            return {"total": 0}

        # C-20261015-108d: 复盘前 500 stat 覆盖预检——批量扫目标场次的 odds500_stat 是否已采集，
        # 避免复盘先生成后 stat 才入库导致技术统计空（10-13 考文垂 vs 纽卡斯尔实例：复盘 10-14 12:01，stat 10-15 13:06 入库，差 25h）。
        # 此处只打 warning 不阻塞生成——stat 未到的场次复盘里会渲染占位符，用户可补采后重跑。
        _warn_stat500_gaps(conn, rows, logger)

        if match_date:
            out_dir = PROJECT_DIR / "docs" / "post_match" / match_date.replace("-", "")
        else:
            d = str(rows[0]["match_date"] or match_id[:10] or datetime.now().strftime("%Y-%m-%d"))
            out_dir = PROJECT_DIR / "docs" / "post_match" / d.replace("-", "")
        out_dir.mkdir(parents=True, exist_ok=True)

        summaries: List[Dict[str, Any]] = []
        for row in rows:
            mid = row["match_id"]
            logger.info(f"[{mid}] 生成复盘报告 ...")
            pred = load_predictions(conn, mid)
            fields = compute_review_fields(conn, row, pred)

            # C-20261002-001：缓存优先（sofascore_post_match_cache），do_collect 时 miss 才实时采集落库
            post_data, post_state = get_post_data(conn, mid, logger, allow_fetch=do_collect)

            attribution = ensure_attribution(conn, row, post_data=post_data)
            dq = compute_data_quality(conn, row, pred, post_data=post_data)

            # C-20260921-042: 用 resolved actual_hcp 构造 mutable review dict
            # （resolved 优先 actual_handicap，可覆写历史写错的值再渲染）
            review_dict = dict(row)
            if fields.get("actual_hcp_resolved"):
                review_dict["actual_hcp"] = fields["actual_hcp_resolved"]

            if dry_run:
                logger.info(f"[{mid}] [dry-run] 将写入: 方向={'✅' if fields.get('wdl_correct')==1 else '❌'} "
                            f"RPS={fnum(fields.get('single_rps'))}")
                summaries.append({"review": row, "fields": fields, "attribution": attribution, "dq": dq})
                continue

            # 汇总字段补全（写回用）
            if fields.get("single_rps") is not None or fields.get("wdl_correct") is not None:
                _fill_review_fields(conn, mid, fields, pred)

            report = build_report(review_dict, pred, fields, attribution, dq, post_data=post_data,
                                  conn=conn,
                                  post_state=post_state,
                                  stat500=_resolve_stat500(conn, mid, logger))
            safe_home = _safe_name(canonical_team_name(mid, row["home_team"], is_home=True))
            safe_away = _safe_name(canonical_team_name(mid, row["away_team"], is_home=False))
            fname = f"{row['league'] or '未知'}_{safe_home}_vs_{safe_away}_复盘.md"
            fpath = out_dir / fname
            fpath.write_text(report, encoding="utf-8")
            logger.info(f"[{mid}] 已写出 {fpath.name}")
            summaries.append({"review": row, "fields": fields, "attribution": attribution,
                              "dq": dq, "report_file": fname})

        if not dry_run and summaries:
            summary_md = build_summary(summaries, out_dir)
            # C-20261015-106：复盘数据覆盖缺口警报行（>48h 完赛缺 500 统计 → summary 顶部可见）
            try:
                from stat_coverage_gate import count_gaps
                _gconn = sqlite3.connect(ODDS_DB)
                try:
                    _gby, _gtotal = count_gaps(_gconn)
                finally:
                    _gconn.close()
                if _gtotal:
                    _gd = "、".join(f"{d}({n})" for d, n in _gby[:5])
                    summary_md = (f"> 🔴 **数据缺口警报**：近 30 天 {_gtotal} 场已完赛场次缺 500 "
                                  f"赛后统计（{_gd}）——Cookie 失效/反爬拦截，人工刷 Cookie 后跑 "
                                  f"`final_500_collector --pages stat` 回补再重生成复盘（C-105）。\n\n"
                                  ) + summary_md
                    logger.warning(f"数据缺口警报: {_gtotal} 场缺统计")
            except Exception as _ge:  # noqa: BLE001
                logger.debug(f"覆盖门检查跳过: {_ge}")
            (out_dir / "_summary.md").write_text(summary_md, encoding="utf-8")
            logger.info(f"已写出 {out_dir / '_summary.md'}")

        return {"total": len(rows), "reports": len(summaries)}
    finally:
        conn.close()


def _fill_review_fields(conn: sqlite3.Connection, match_id: str, fields: Dict[str, Any],
                        pred: Optional[Dict[str, Any]] = None) -> None:
    """回填 pred_*/质量分到 post_match_review（幂等 UPDATE）。

    C-20260921-034：pred 非空时同步修正 pred_score_top1/pred_score_top5
    （旧实现把 λ 重推的伪预测写入了这两列）。
    C-20260921-035：总进球改 pred_tg_top1/pred_tg_top3 + tg_top1_hit/tg_top3_cover
    （旧 pred_tg/tg_correct 大小球口径停用）。
    """
    sets, params = [], []
    for col in ("wdl_correct", "score_top1_hit", "score_top5_cover", "hcp_correct",
                "tg_top1_hit", "tg_top3_cover", "hcp_push"):
        if fields.get(col) is not None:
            sets.append(f"{col}=?")
            params.append(int(fields[col]))
    # G12：pred_hcp 为 TEXT，单独追加
    if fields.get("pred_hcp"):
        sets.append("pred_hcp=?")
        params.append(fields["pred_hcp"])
    for col in ("single_rps", "single_logloss"):
        v = fields.get(col)
        if v is not None and not math.isnan(v):
            sets.append(f"{col}=?")
            params.append(round(float(v), 6))
    if fields.get("prob_rank") is not None:
        sets.append("prob_rank=?")
        params.append(int(fields["prob_rank"]))
    if pred is not None:
        if pred.get("pred_score_top1"):
            sets.append("pred_score_top1=?")
            params.append(pred["pred_score_top1"])
        t5 = pred.get("pred_score_top5")
        if t5:
            sets.append("pred_score_top5=?")
            params.append(json.dumps(t5, ensure_ascii=False))
        # C-20260921-035：总进球精确档位（只写真实发布行对应的预测）
        if pred.get("pred_tg_top1"):
            sets.append("pred_tg_top1=?")
            params.append(pred["pred_tg_top1"])
        tg3 = pred.get("pred_tg_top3")
        if tg3:
            sets.append("pred_tg_top3=?")
            params.append(json.dumps(tg3, ensure_ascii=False))
    if not sets:
        return
    params.append(match_id)
    cur = conn.cursor()
    cur.execute(f"UPDATE post_match_review SET {', '.join(sets)} WHERE match_id=?", params)
    conn.commit()


def _norm_en_team(name: Optional[str]) -> set:
    """英文队名归一为小写 token 集合（去重音、标点），用于跨数据源匹配。"""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def _warn_stat500_gaps(conn: sqlite3.Connection, rows: List[sqlite3.Row],
                       logger: Optional[logging.Logger]) -> None:
    """C-20261015-108d: 复盘前批量预检 odds500_stat 覆盖，miss 打 warning。

    和 _resolve_stat500 一致走英文队名双轨 fallback，只打日志不阻塞生成——
    stat 未到的场次复盘里会渲染占位符，用户可补采后重跑。
    """
    if not logger:
        return
    missing: List[str] = []
    for row in rows:
        mid = row["match_id"]
        if _resolve_stat500(conn, mid, logger=None) is None:
            missing.append(mid)
    if missing:
        logger.warning(
            f"[stat500 覆盖预检] {len(missing)}/{len(rows)} 场缺 500.com 技术统计，"
            f"复盘中这些场次的 §一 技术统计将渲染占位符。"
            f"跑 `collection/final_500_collector.py --rounds ...` 补采后重跑复盘可补齐。"
        )
        for mid in missing[:10]:  # 最多列 10 场，避免日志刷屏
            logger.warning(f"  缺 stat: {mid}")
        if len(missing) > 10:
            logger.warning(f"  ... 还有 {len(missing) - 10} 场")


def _resolve_stat500(conn: sqlite3.Connection, match_id: str,
                     logger: Optional[logging.Logger] = None):
    """按 review(SofaScore 规范) match_id 取 500 技术统计，兼容英文队名双轨。

    直查 miss 时经 odds500_match 按日期 + 英文队名 token 重叠解析到 500 短名 match_id
    （C-20261002-002：Hull City→Hull、Málaga CF→Malaga、Deportivo de A Coruña→La Coruna、
    SC Paderborn 07→Paderborn 等，23 场 stat 已在库但 review match_id 关联不上）。
    要求主/客 token 各自至少 1 个交集且总分当日唯一最高，防止误配。
    """
    row = conn.execute("SELECT * FROM odds500_stat WHERE match_id=?", (match_id,)).fetchone()
    if row:
        return row
    m = re.match(r"^(\d{4}-\d{2}-\d{2})_(.+?)_(.+)$", match_id)
    if not m:
        return None
    date = m.group(1)
    home_raw, away_raw = m.group(2), m.group(3)
    # C-20261203-002/003：复盘 match_id 多为中文队名，旧逻辑只做英文 token 交集 → 恒 miss。
    # 现三级回退：①中文列精确（500 侧同源中文名）②中文→英文后再 token ③英文原样 token；
    # 日期允许 ±2 天漂移（时区/跨日开赛），仍要求唯一最高分。
    try:
        from attribution_engine import _cn_to_en_team
        home_en = _cn_to_en_team(home_raw) or home_raw
        away_en = _cn_to_en_team(away_raw) or away_raw
    except Exception:
        home_en, away_en = home_raw, away_raw
    rh, ra = _norm_en_team(home_en), _norm_en_team(away_en)
    dates = [date]
    try:
        d0 = datetime.strptime(date, "%Y-%m-%d")
        for delta in (1, -1, 2, -2):
            dates.append((d0 + timedelta(days=delta)).strftime("%Y-%m-%d"))
    except ValueError:
        pass
    best = None
    best_score = second = 0
    for cand_date in dates:
        for cand in conn.execute(
                "SELECT match_id, home_team_cn, away_team_cn FROM odds500_match WHERE match_date=?",
                (cand_date,)):
            cand_mid = cand["match_id"]
            if cand["home_team_cn"] == home_raw and cand["away_team_cn"] == away_raw:
                row = conn.execute("SELECT * FROM odds500_stat WHERE match_id=?", (cand_mid,)).fetchone()
                if row:
                    if logger:
                        logger.info(f"[{match_id}] 500 stat 经中文队名+日期窗口命中 {cand_mid}")
                    return row
            cm = re.match(r"^(\d{4}-\d{2}-\d{2})_(.+?)_(.+)$", cand_mid or "")
            if not cm:
                continue
            ho = len(rh & _norm_en_team(cm.group(2)))
            ao = len(ra & _norm_en_team(cm.group(3)))
            if ho < 1 or ao < 1:
                continue
            score = ho + ao
            if score > best_score:
                second, best_score, best = best_score, score, cand_mid
            elif score > second:
                second = score
    if best and best_score > second:
        row = conn.execute("SELECT * FROM odds500_stat WHERE match_id=?", (best,)).fetchone()
        if row and logger:
            logger.info(f"[{match_id}] 500 stat 经英文队名双轨解析命中 {best}")
        return row
    return None


def _safe_name(name: Optional[str]) -> str:
    if not name:
        return "未知"
    return "".join(c for c in str(name) if c not in r'\/:*?"<>|')


def main() -> None:
    parser = argparse.ArgumentParser(description="模块 A4：自动复盘报告生成器（7 章节 markdown）")
    parser.add_argument("--date", type=str, default=None, metavar="YYYY-MM-DD",
                        help="批量生成当日复盘报告（扫 post_match_review.match_date）")
    parser.add_argument("--match-id", type=str, default=None, metavar="MATCH_ID",
                        help="单场生成（优先级高于 --date）")
    parser.add_argument("--no-collect", action="store_true",
                        help="跳过采集 SofaScore 赛后明细（默认自动采集）")
    parser.add_argument("--write", action="store_true",
                        help="回填 pred_*/质量分到 post_match_review（默认回填，兼容参数）")
    parser.add_argument("--dry-run", action="store_true", help="只扫不写文件")
    args = parser.parse_args()

    if not args.date and not args.match_id:
        parser.error("必须提供 --date 或 --match-id 之一")

    logger = logging.getLogger("generate_post_match_report")
    if not logger.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        logger.addHandler(h)
    logger.setLevel(logging.INFO)

    # C-20260921-042: --collect 改为默认行为（用 --no-collect 跳过）
    do_collect = not args.no_collect
    stats = run_report(args.date, args.match_id, do_collect, args.write, args.dry_run, logger)
    print("=" * 70)
    print(f"复盘报告生成汇总")
    print(f"  目标场次      : {stats['total']}")
    print(f"  生成报告      : {stats['reports']}")
    print("=" * 70)


if __name__ == "__main__":
    main()
