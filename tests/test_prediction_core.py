# -*- coding: utf-8 -*-
"""prediction_core 内核模块回归测试（防底层改动漂移）。

覆盖：
- CalcEngine.adjust_lambda_for_mid_score（A-002 λ 调整 + P1-13 告警钩子）
- CalcEngine.calc_lambda_from_odds（λ 基础计算）
- LAMBDA_DIFF_ALERT_THRESHOLD 常量
- 降级链契约（C-20261026-218）：让球短路 / 让球数据不足 / 总进球数据不足 /
  Stacking 回退固定权重 / 模型加载 degraded（临时资产目录注入）
"""
import logging
import pytest

from prediction_core import (
    CalcEngine,
    LAMBDA_DIFF_ALERT_THRESHOLD,
)


# ============================================================
# 常量测试
# ============================================================

class TestLambdaAlertThreshold:
    """P1-13: λ 差值告警阈值常量"""

    def test_threshold_value(self):
        """阈值应为 1.2"""
        assert LAMBDA_DIFF_ALERT_THRESHOLD == 1.2


# ============================================================
# CalcEngine.adjust_lambda_for_mid_score 测试
# ============================================================

class TestAdjustLambda:
    """A-002 λ 调整 + P1-13 告警钩子"""

    def test_basic_adjustment_no_odds(self):
        """无 odds_data 时应使用默认 win=0.33 缩放"""
        lh, la, trace = CalcEngine.adjust_lambda_for_mid_score(2.0, 1.5, odds_data=None)
        # win_home=0.33 → wdl_scale = max(0.7, min(1.8, 0.5+0.33*1.5)) = max(0.7, min(1.8, 0.995)) = 0.995
        # tg_scale=1.0（无 tg_odds）
        assert lh == pytest.approx(2.0 * 0.995, abs=1e-4)
        assert la == pytest.approx(1.5 * 0.995, abs=1e-4)
        # P1-13: trace 结构完整性校验
        assert "base" in trace
        assert "stage1_wdl" in trace
        assert "stage2_tg" in trace
        assert "final" in trace
        assert trace["stage1_wdl"]["source"] == "fallback_0.33"
        assert trace["final"]["alert_triggered"] is False

    def test_lambda_diff_alert_triggered(self, caplog):
        """P1-13: λ 差值 > 1.2 时应触发告警"""
        with caplog.at_level(logging.WARNING):
            CalcEngine.adjust_lambda_for_mid_score(3.0, 1.0, odds_data=None)
        # 调整后 λ 差值仍 > 1.2
        alert_logs = [r for r in caplog.records if 'λ告警' in r.getMessage()]
        assert len(alert_logs) == 1
        assert '1.2' in alert_logs[0].getMessage()

    def test_lambda_diff_alert_not_triggered(self, caplog):
        """P1-13: λ 差值 < 1.2 时不应触发告警"""
        with caplog.at_level(logging.WARNING):
            CalcEngine.adjust_lambda_for_mid_score(1.5, 1.0, odds_data=None)
        # 调整后差值 ≈ 0.5 * 0.995 ≈ 0.4975 < 1.2
        alert_logs = [r for r in caplog.records if 'λ告警' in r.getMessage()]
        assert len(alert_logs) == 0

    def test_lambda_clamp_range(self):
        """λ 应在 0.3-3.5 范围内（由 calc_lambda_from_odds 保证）"""
        # 极端赔率测试
        lh, la, trace = CalcEngine.adjust_lambda_for_mid_score(3.5, 0.3, odds_data=None)
        # 0.3 * 0.995 ≈ 0.2985 < 0.3，但 adjust 不再 clamp（clamp 在 calc_lambda_from_odds）
        # 这里只验证 adjust 不会产生 NaN
        assert lh == pytest.approx(3.5 * 0.995, abs=1e-4)
        assert la == pytest.approx(0.3 * 0.995, abs=1e-4)
        assert lh > 0 and la > 0


# ============================================================
# CalcEngine.calc_lambda_from_odds 测试
# ============================================================

class TestCalcLambdaFromOdds:
    """λ 基础计算（从赔率隐含概率）"""

    def test_basic_lambda(self):
        """标准赔率应产出合理 λ 值"""
        odds_data = {
            'wdl_odds': {
                'close': {'win': 2.0, 'draw': 3.5, 'lose': 3.5},
                'records': [],
            }
        }
        lh, la = CalcEngine.calc_lambda_from_odds(odds_data)
        # hp = 1/2.0 = 0.5, ap = 1/3.5 ≈ 0.286
        # avg_goals * hp, avg_goals * ap
        assert 0.3 <= lh <= 3.5
        assert 0.3 <= la <= 3.5
        assert lh > la  # 主队赔率低 → λ 更高

    def test_lambda_fallback_no_close(self):
        """无 close 时应回退到默认赔率"""
        odds_data = {
            'wdl_odds': {
                'close': None,
                'records': [],
            }
        }
        lh, la = CalcEngine.calc_lambda_from_odds(odds_data)
        # 默认 win=2.0, draw=3.4, lose=3.0
        assert 0.3 <= lh <= 3.5
        assert 0.3 <= la <= 3.5

    def test_lambda_clamp(self):
        """极端赔率应被 clamp 到 0.3-3.5"""
        odds_data = {
            'wdl_odds': {
                'close': {'win': 1.01, 'draw': 51.0, 'lose': 51.0},
                'records': [],
            }
        }
        lh, la = CalcEngine.calc_lambda_from_odds(odds_data)
        assert lh <= 3.5
        assert la >= 0.3


# ============================================================
# C-20261026-218: 降级链契约测试
# 纪律：
#   ① 临时资产目录注入（tmp_path + monkeypatch），不触碰生产 assets/
#   ② 只断言契约（method 串 / 输出 schema / 降级取值），不断言熔断缺陷
#      `_lgb_failed`/`_xgb_failed` 永久置位行为——那是 P2 待改项，
#      现在写断言等于把缺陷冻结进契约
# ============================================================
import numpy as np  # noqa: E402
import prediction_core as pc  # noqa: E402
from prediction_core import (  # noqa: E402
    HandicapPredictor,
    TotalGoalsPredictor,
    apply_stacking_meta_learner,
)

HCP_PLACEHOLDER_KEYS = ('line', 'home_win_prob', 'draw_prob', 'away_win_prob',
                        'prediction', 'confidence', 'open', 'close', 'method')


class TestHandicapDegrade:
    """P1-a: 让球两条生产可触发的降级分支"""

    def _predictor(self):
        # 模型全缺 → 必然走到降级分支，不触模型推理
        return HandicapPredictor({'draw_model': None, 'dir_model': None,
                                  'draw_calibrator': None,
                                  'elo_ratings': {}, 'elo_momentum': {}})

    def test_hcp_line_none_short_circuit(self):
        """#15 竞彩未开让球盘短路（C-20261013-068）——输出占位 + 不产概率"""
        out = self._predictor().predict(
            {'home_team': 'A', 'away_team': 'B'},
            {'handicap_odds': {'line': None, 'close': None,
                               'records': [], 'open': {}}})
        # schema 护栏：占位结果必须字段完整（防未来分支返回残缺 schema）
        for k in HCP_PLACEHOLDER_KEYS:
            assert k in out
        assert out['line'] is None
        assert out['home_win_prob'] is None
        assert out['draw_prob'] is None
        assert out['away_win_prob'] is None
        assert out['confidence'] is None
        assert out['prediction'] == '竞彩未开让球盘'
        assert 'C-20261013-068' in out['method']

    def test_no_valid_odds_marks_insufficient(self):
        """#19 T-005 降级且赔率无效 → 数据不足 + 概率全 0（writer 走未判定口径）"""
        out = self._predictor().predict(
            {'home_team': 'A', 'away_team': 'B'},
            {'handicap_odds': {'line': -0.5, 'close': None,
                               'records': [], 'open': {}}})
        for k in HCP_PLACEHOLDER_KEYS:
            assert k in out
        assert out['prediction'] == '数据不足'
        assert out['home_win_prob'] == 0
        assert out['draw_prob'] == 0
        assert out['away_win_prob'] == 0
        assert '降级' in out['method']


class TestTotalGoalsInsufficient:
    """P1-a: 总进球无 TG 记录（生产高频触发）"""

    def test_no_tg_records_marks_insufficient(self):
        out = TotalGoalsPredictor().predict({'tg_odds': {'records': []}})
        for k in ('goals', 'top3', 'over_25_prob', 'prediction', 'method'):
            assert k in out
        assert out['goals'] == {}
        assert out['top3'] == []
        assert out['over_25_prob'] == 0.0
        assert out['prediction'] == '数据不足'
        assert out['method'] == '数据不足'


class TestStackingDegrade:
    """P1-b: meta-learner 5/5 硬门槛 → 缺失即回退固定权重（契约来自 docstring）"""

    @staticmethod
    def _fake_meta():
        return {
            'models': list(pc.STACKING_META_MODELS),
            'feature_names': ['xgboost__win'],
            'intercept_': np.zeros(3),
            'coef_': np.zeros((3, 1)),
        }

    def _sub_probs(self, n):
        return {m: {'win': 0.4, 'draw': 0.3, 'lose': 0.3}
                for m in list(pc.STACKING_META_MODELS)[:n]}

    def test_meta_requires_all_five(self, monkeypatch):
        """5/5 → 返回概率；4/5 → None（调用方据此走固定权重）"""
        monkeypatch.setattr(pc, '_load_stacking_meta_learner', self._fake_meta)
        full = apply_stacking_meta_learner(self._sub_probs(5))
        assert full is not None
        assert abs(sum(full.values()) - 1.0) < 1e-9
        assert apply_stacking_meta_learner(self._sub_probs(4)) is None

    def test_fixed_weights_fallback_normalizes(self):
        """固定权重回退：2~4 个模型时权重重归一化，概率和恒为 1"""
        sub = self._sub_probs(3)
        stacked = CalcEngine.stack_wdl_probabilities(sub, pc.STACKING_WEIGHTS)
        assert abs(sum(stacked[k] for k in ('win', 'draw', 'lose')) - 1.0) < 1e-9


class TestLoaderDegraded:
    """P1-b: 资产缺失注入 → status='degraded'（生产不可达的灾难路径）"""

    def test_wdl_loader_degraded_on_empty_assets(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pc, 'ASSETS_DIR', str(tmp_path))
        out = pc.load_wdl_model()
        assert out['status'] == 'degraded'
        assert out['lgb_model'] is None
        assert out['xgb_model'] is None
        assert out['features'] == []

    def test_t005_loader_degraded_on_missing_pkl(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pc, 'T005V3_DRAW_MODEL_PATH',
                            str(tmp_path / 'missing_draw_detector.pkl'))
        out = pc.load_t005v3_model()
        assert out['status'] == 'degraded'
        assert out['draw_model'] is None
        assert out['dir_model'] is None
