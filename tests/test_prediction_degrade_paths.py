# -*- coding: utf-8 -*-
"""prediction_core 降级链契约测试（C-20261026 降级链审计剩余路径）。

纪律（同 test_prediction_core.py C-218 契约）：
  ① 只用 tmp_path + monkeypatch 模块属性注入坏值/缺失态，绝不触碰生产
     assets/ 与生产 data/odds.db；
  ② 只断言「单场/单次调用」的降级结果，不断言 `_lgb_failed` / `_xgb_failed` /
     `_bayes_failed` 的实例级永久置位——那是 P2 待改缺陷，写断言等于把 bug
     冻结进契约；
  ③ 每条路径断言当前代码的实际行为，并带 schema 护栏。

路径编号沿用降级链审计编号。
"""
import json
import logging
import pickle
import sqlite3
import types

import numpy as np
import pandas as pd
import pytest

import prediction_core as pc
from prediction_core import (
    CalcEngine,
    HandicapPredictor,
    ScorePredictor,
    TotalGoalsPredictor,
    WDLPredictor,
    _apply_platt_to_wdl,
    _load_platt_calibration,
    _select_platt_params,
    load_bayesian_model,
    load_t005v3_model,
)


# ============================================================
# 公共夹具
# ============================================================

def _wdl_odds(win=2.0, draw=3.4, lose=3.5):
    # 注意：L1214/L470 的三元表达式优先级使 records 为空时 close 被忽略、
    # 回退默认赔率 (2.0/3.4/3.0)，故此处保留一条 records 以锚定生产形态。
    rec = {'win': win, 'draw': draw, 'lose': lose}
    return {
        'close': dict(rec),
        'open': dict(rec),
        'records': [dict(rec)],
    }


def _odds_data(**over):
    data = {
        'wdl_odds': _wdl_odds(),
        'handicap_odds': {
            'line': -0.5,
            'close': {'win': 1.9, 'draw': 3.4, 'lose': 3.7},
            'open': {},
            'records': [],
        },
        'score_odds': {'records': []},
        'tg_odds': {'records': []},
    }
    data.update(over)
    return data


def _wdl_models():
    """WDL 模型全缺（lgb/xgb 为 None）→ 不触特征矩阵/生产 DB。"""
    return {'lgb_model': None, 'xgb_model': None, 'scaler': None,
            'features': [], 'status': 'degraded'}


def _quiet_external(monkeypatch, tmp_path):
    """阻断生产资产与外部依赖：ASSETS_DIR→tmp、贝叶斯/Platt 缓存清空。"""
    monkeypatch.setattr(pc, 'ASSETS_DIR', str(tmp_path / 'assets'))
    monkeypatch.setattr(pc, '_BAYESIAN_MODELS_CACHE', {})
    monkeypatch.setattr(pc, '_PLATT_CACHE', {})


# ============================================================
# #2 可用子模型 < 2 → 保留赔率基线概率
# ============================================================

class TestWdlTooFewSubModels:
    """#2 L1497-1498：可用子模型不足 2 个 → 不融合，保留赔率隐含概率。

    说明：默认 STACKING_META_MODELS 下 dixonColes/elo 无条件产出，
    `available_models < 2` 实际不可达（死分支）。此处通过临时收窄
    STACKING_META_MODELS 注入「可用子模型不足」态，验证该分支的输出契约。
    """

    def test_keeps_odds_baseline(self, tmp_path, monkeypatch, caplog):
        _quiet_external(monkeypatch, tmp_path)
        monkeypatch.setattr(pc, 'STACKING_META_MODELS',
                            ['xgboost', 'lightgbm', 'bayesian'])
        predictor = WDLPredictor(_wdl_models())
        odds = _odds_data()

        with caplog.at_level(logging.WARNING, logger='prediction_core'):
            out = predictor.predict(
                {'home_team': 'A', 'away_team': 'B',
                 'home_team_cn': '甲', 'away_team_cn': '乙', 'league': '英超'},
                odds)

        # schema 护栏
        for k in ('home_prob', 'draw_prob', 'away_prob', 'probabilities',
                  'prediction', 'confidence', 'method', 'sub_models'):
            assert k in out
        # 实际行为：保留赔率基线，不做任何融合
        hp, dp, ap = pc.odds_to_implied_prob(2.0, 3.4, 3.5)
        assert out['home_prob'] == pytest.approx(hp, abs=1e-9)
        assert out['draw_prob'] == pytest.approx(dp, abs=1e-9)
        assert out['away_prob'] == pytest.approx(ap, abs=1e-9)
        assert out['method'] == '赔率隐含概率'
        # 分支确被走到（WARNING），且 dixonColes/elo 仍在 sub_models 中
        assert any('可用模型不足' in r.getMessage() for r in caplog.records)
        assert out['sub_models']['dixonColes'] is not None
        assert out['sub_models']['elo'] is not None


# ============================================================
# #5 贝叶斯 json 缺失/异常 → sub_probs 无 bayesian 分量
# ============================================================

class TestBayesianDegrade:
    """#5 L1001-1012 / L1303-1305"""

    def test_missing_json_returns_none(self, tmp_path, monkeypatch):
        _quiet_external(monkeypatch, tmp_path)
        assert load_bayesian_model('英超') is None
        # 缺失态写入缓存（单测直接可观测，不涉及永久熔断）
        assert pc._BAYESIAN_MODELS_CACHE['英超'] is None

    def test_load_exception_returns_none(self, tmp_path, monkeypatch):
        _quiet_external(monkeypatch, tmp_path)
        assets = tmp_path / 'assets'
        assets.mkdir(parents=True, exist_ok=True)
        (assets / 'bayesian_model_英超.json').write_text('{}', encoding='utf-8')

        import bayesian_hierarchical_model as bhm

        def _boom(_path):
            raise ValueError('corrupt bayesian json')

        monkeypatch.setattr(bhm.BayesianHierarchicalModel, 'load', staticmethod(_boom))
        assert load_bayesian_model('英超') is None

    def test_wdl_sub_probs_have_no_bayesian(self, tmp_path, monkeypatch):
        """推理异常 → predict 不产出 bayesian 分量，但主输出 schema 完整。"""
        _quiet_external(monkeypatch, tmp_path)

        def _boom(_league):
            raise RuntimeError('bayesian predict boom')

        monkeypatch.setattr(pc, 'load_bayesian_model', _boom)
        out = WDLPredictor(_wdl_models()).predict(
            {'home_team': 'A', 'away_team': 'B',
             'home_team_cn': '甲', 'away_team_cn': '乙', 'league': '英超'},
            _odds_data())

        assert 'bayesian' not in out['sub_models']
        for k in ('win', 'draw', 'lose'):
            assert isinstance(out['probabilities'][k], float)


# ============================================================
# #9 特征缺失 → 中性向量(0) + sofa/pa 缺失哨兵(-1.0)
# ============================================================

class _FakeScaler:
    def __init__(self, n_features):
        self.n_features_in_ = n_features

    def transform(self, X):
        return X


class _CapturingLGB:
    """记录实际送入 LGB 的特征矩阵（验证中性向量/哨兵值）。"""

    def __init__(self):
        self.captured = None

    def predict(self, X):
        self.captured = np.asarray(X, dtype=float).copy()
        return np.array([[0.20, 0.30, 0.50]])


class TestWdlFeatureFallbackNeutralVector:
    """#9 L1352-1410：缓存未命中 → 中性 0 向量 + sofa_/pa_ = -1.0 缺失哨兵。"""

    FEATURES = ['pa_a', 'sofa_b', 'home_recent_wins']

    def test_neutral_zero_and_missing_sentinel(self, tmp_path, monkeypatch):
        _quiet_external(monkeypatch, tmp_path)
        # 把 __file__ 指向 tmp，使 fallback 的 data/odds.db 硬编码路径落在临时目录
        monkeypatch.setattr(pc, '__file__',
                            str(tmp_path / 'scripts' / 'prediction_core.py'))
        data_dir = tmp_path / 'data'
        data_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(data_dir / 'odds.db'))
        conn.execute(
            """CREATE TABLE sofascore_team_features (
                 league TEXT, home_team_cn TEXT, away_team_cn TEXT,
                 match_date TEXT, sofa_b REAL, pa_a REAL)""")
        # pa_a 为 NULL → 缺失哨兵 -1.0 保留；sofa_b 有值 → 注入
        conn.execute(
            "INSERT INTO sofascore_team_features VALUES "
            "('英超', '甲队', '乙队', '2026-08-01', 2.5, NULL)")
        conn.commit()
        conn.close()

        import feature_utils as fu
        monkeypatch.setattr(
            fu, 'load_match_data_odds',
            lambda *a, **k: pd.DataFrame({'home_team_name': [], 'away_team_name': []}))
        monkeypatch.setattr(
            fu, 'build_all_features',
            lambda *a, **k: (pd.DataFrame(columns=self.FEATURES), None))

        lgb = _CapturingLGB()
        models = {'lgb_model': lgb, 'xgb_model': None,
                  'scaler': _FakeScaler(len(self.FEATURES)),
                  'features': list(self.FEATURES), 'status': 'loaded'}
        out = WDLPredictor(models).predict(
            {'home_team': 'A', 'away_team': 'B',
             'home_team_cn': '甲队', 'away_team_cn': '乙队', 'league': '英超'},
            _odds_data())

        assert lgb.captured is not None
        vec = lgb.captured[0]
        # pa_ 无值 → 缺失哨兵；sofa_ 有值 → 实际注入；其余 → 中性 0
        assert vec[0] == pytest.approx(-1.0)
        assert vec[1] == pytest.approx(2.5)
        assert vec[2] == pytest.approx(0.0)
        # LGB 输出映射 win/draw/lose（索引 2/1/0）
        assert out['sub_models']['lightgbm'] == pytest.approx(
            {'win': 0.5, 'draw': 0.3, 'lose': 0.2})


# ============================================================
# #10 Platt 校准文件缺失 → 概率不变
# ============================================================

class TestPlattMissingCalibration:
    """#10 L1106-1125：校准文件缺失 → 参数 None → 概率不变。"""

    def test_missing_file_keeps_probabilities(self, tmp_path, monkeypatch):
        _quiet_external(monkeypatch, tmp_path)
        assert _load_platt_calibration('xgboost') is None
        assert _select_platt_params(None, '英超') is None

        wdl = {'win': 0.52, 'draw': 0.24, 'lose': 0.24}
        assert _apply_platt_to_wdl(wdl, None) == wdl


# ============================================================
# #13/#14 λ 拆分 bisect 的两种回退
# ============================================================

class TestLambdaSplitFallbacks:
    """#13 L545-549 二分抛异常回退 legacy；#14 L548-549 无市场 WDL 跳过。"""

    @staticmethod
    def _oi():
        return pc.odds_to_implied_prob(2.0, 3.4, 3.5)

    def test_bisect_exception_falls_back_to_legacy(self, monkeypatch):
        monkeypatch.setattr(pc, 'LAMBDA_SPLIT_MODE', 'bisect')

        def _boom(*a, **k):
            raise RuntimeError('bisection no convergence')

        monkeypatch.setattr(pc.CalcEngine, 'solve_lambda_split_bisection',
                            staticmethod(_boom))
        lh, la, trace = CalcEngine.adjust_lambda_for_mid_score(
            1.6, 1.1, _odds_data())

        hp, _, ap = self._oi()
        scale_h = max(0.7, min(1.8, 0.5 + hp * 1.5))
        scale_a = max(0.7, min(1.8, 0.5 + ap * 1.5))
        assert trace['final']['split_mode'] == 'legacy'
        assert 'stage_bisect' not in trace
        assert lh == pytest.approx(1.6 * scale_h, abs=1e-9)
        assert la == pytest.approx(1.1 * scale_a, abs=1e-9)
        assert trace['final']['lambda_home'] == pytest.approx(lh, abs=1e-4)

    def test_bisect_without_market_wdl_skips(self, monkeypatch):
        monkeypatch.setattr(pc, 'LAMBDA_SPLIT_MODE', 'bisect')
        lh, la, trace = CalcEngine.adjust_lambda_for_mid_score(1.5, 1.5, None)

        assert trace['stage_bisect_skipped'] == 'no_market_wdl_keep_symmetric'
        assert 'stage_bisect' not in trace
        assert trace['final']['split_mode'] == 'legacy'
        # 对称先验：主客同 λ 保持对称
        assert lh == pytest.approx(1.5 * 0.995, abs=1e-9)
        assert la == pytest.approx(lh, abs=1e-12)


# ============================================================
# #20 走水校准器 pkl 缺失 → 旧 8% 硬下限
# ============================================================

class _ConstProbaModel:
    def __init__(self, proba, n_features_in_=71):
        self._proba = np.asarray([proba], dtype=float)
        self.n_features_in_ = n_features_in_

    def predict_proba(self, X):
        return self._proba


class _ConstCalibrator:
    def __init__(self, value):
        self.value = value

    def predict(self, arr):
        return np.full(np.shape(arr), self.value, dtype=float)


class TestDrawCalibratorMissing:
    """#20 L914-915 校准器缺失 → draw_calibrator=None；L2169 旧 8% 下限生效。"""

    def test_loader_degrades_calibrator_only(self, tmp_path, monkeypatch):
        assets = tmp_path / 'assets'
        assets.mkdir(parents=True, exist_ok=True)
        with open(assets / 't005v3_draw_detector.pkl', 'wb') as f:
            pickle.dump(types.SimpleNamespace(n_features_in_=71), f)
        with open(assets / 't005v3_direction_predictor.pkl', 'wb') as f:
            pickle.dump(types.SimpleNamespace(n_features_in_=71), f)
        (assets / 't005v2_final_elo_ratings.json').write_text(
            json.dumps({'elo_ratings': {}, 'elo_momentum': {}}), encoding='utf-8')

        monkeypatch.setattr(pc, 'T005V3_DRAW_MODEL_PATH',
                            str(assets / 't005v3_draw_detector.pkl'))
        monkeypatch.setattr(pc, 'T005V3_DIR_MODEL_PATH',
                            str(assets / 't005v3_direction_predictor.pkl'))
        monkeypatch.setattr(pc, 'T005V3_ELO_PATH',
                            str(assets / 't005v2_final_elo_ratings.json'))
        monkeypatch.setattr(pc, 'T005V3_DRAW_CALIBRATOR_PATH',
                            str(assets / 'missing_draw_calibrator.pkl'))

        out = load_t005v3_model()
        assert out['status'] == 'loaded'
        assert out['draw_model'] is not None
        assert out['dir_model'] is not None
        assert out['draw_calibrator'] is None

    def test_floor_applies_without_calibrator(self):
        predictor = HandicapPredictor({
            'draw_model': _ConstProbaModel([0.99, 0.01]),
            'dir_model': _ConstProbaModel([0.60, 0.40]),
            'draw_calibrator': None,
            'elo_ratings': {}, 'elo_momentum': {},
        })
        out = predictor._predict_t005v3_handicap(np.zeros((1, 71)))

        assert out['calib_p_draw'] is None
        assert out['raw_p_draw'] == pytest.approx(0.01)
        # 注意：8% 下限在归一化前施加，归一化后实际约 7.5%（见报告差异清单）
        assert out['probabilities']['走水'] == pytest.approx(0.08 / 1.07, abs=1e-6)
        assert out['probabilities']['走水'] > 0.01

    def test_no_floor_with_calibrator(self):
        predictor = HandicapPredictor({
            'draw_model': _ConstProbaModel([0.99, 0.01]),
            'dir_model': _ConstProbaModel([0.60, 0.40]),
            'draw_calibrator': _ConstCalibrator(0.02),
            'elo_ratings': {}, 'elo_momentum': {},
        })
        out = predictor._predict_t005v3_handicap(np.zeros((1, 71)))

        assert out['calib_p_draw'] is not None
        # 无硬下限：走水保留校准值 0.02（低于 8% 旧下限）
        assert out['probabilities']['走水'] < 0.08
        assert out['probabilities']['走水'] == pytest.approx(0.02, abs=1e-6)


# ============================================================
# #21 v2 矩阵 key 未命中 → 43 维历史特征全 0
# ============================================================

class TestV2HistFeatureMiss:
    """#21 L2067-2072：v2 矩阵未命中/供给异常 → form/rest/cards/opponent_lag 全 0。"""

    KEY = '2026-08-01_A_B'

    @staticmethod
    def _match():
        return {'home_team': 'A', 'away_team': 'B',
                'home_team_cn': 'A', 'away_team_cn': 'B',
                'match_date': '2026-08-01'}

    @staticmethod
    def _predictor():
        return HandicapPredictor({
            'draw_model': _ConstProbaModel([0.9, 0.1]),
            'dir_model': _ConstProbaModel([0.5, 0.5]),
            'draw_calibrator': None,
            'elo_ratings': {}, 'elo_momentum': {},
        })

    @staticmethod
    def _hist_cols():
        import hcp_features_v2 as h2
        return (h2.V2_FEATURE_GROUPS['form'] + h2.V2_FEATURE_GROUPS['rest']
                + h2.V2_FEATURE_GROUPS['cards'] + h2.V2_FEATURE_GROUPS['opponent_lag'])

    def _assert_hist_zeros(self, X):
        names = list(pc.T005V3_ALL_FEATURES)
        assert X.shape == (1, len(names))
        for col in self._hist_cols():
            assert X[0, names.index(col)] == pytest.approx(0.0), col

    def test_key_miss_reduces_hist_to_zero(self, monkeypatch):
        import hcp_features_v2 as h2
        hist_cols = self._hist_cols()
        empty = pd.DataFrame(index=pd.Index([], dtype=object), columns=hist_cols)
        monkeypatch.setattr(h2, 'get_serving_feature_matrix', lambda *a, **k: empty)

        X, quality = self._predictor()._build_t005v3_feature_vector(
            self._match(), _odds_data(), is_mock=False)
        self._assert_hist_zeros(X)
        assert quality['completeness'] < 1.0

    def test_supply_exception_reduces_hist_to_zero(self, monkeypatch):
        import hcp_features_v2 as h2

        def _boom(*a, **k):
            raise RuntimeError('v2 matrix unavailable')

        monkeypatch.setattr(h2, 'get_serving_feature_matrix', _boom)
        X, _ = self._predictor()._build_t005v3_feature_vector(
            self._match(), _odds_data(), is_mock=False)
        self._assert_hist_zeros(X)

    def test_key_hit_injects_hist_features(self, monkeypatch):
        """对照组：命中 key → 43 维实际注入，确认未命中断言不是无条件 0。"""
        import hcp_features_v2 as h2
        hist_cols = self._hist_cols()
        hit = pd.DataFrame([[1.0] * len(hist_cols)],
                           index=pd.Index([self.KEY]), columns=hist_cols)
        monkeypatch.setattr(h2, 'get_serving_feature_matrix', lambda *a, **k: hit)

        X, _ = self._predictor()._build_t005v3_feature_vector(
            self._match(), _odds_data(), is_mock=False)
        names = list(pc.T005V3_ALL_FEATURES)
        assert X[0, names.index('home_recent_wins')] == pytest.approx(1.0)
        assert X[0, names.index('h2h_total_matches')] == pytest.approx(1.0)


# ============================================================
# #23 T-006 比分模型抛异常 → 转赔率隐含概率
# ============================================================

class TestScoreModelException:
    """#23 L2342-2347"""

    @staticmethod
    def _score_odds():
        return {'records': [{
            'win_odds': {'2:1': 8.0},
            'draw_odds': {'1:1': 6.0},
            'lose_odds': {'0:1': 9.0},
        }]}

    def test_falls_back_to_odds_implied(self, monkeypatch):
        monkeypatch.setattr(pc, 'USE_UNIFIED_ENGINE', False)

        def _boom(*a, **k):
            raise RuntimeError('score model boom')

        monkeypatch.setattr(pc.CalcEngine, 'poisson_score_predict',
                            staticmethod(_boom))
        out = ScorePredictor().predict(
            _odds_data(score_odds=self._score_odds()), 1.6, 1.1)

        for k in ('top5', 'most_likely', 'most_likely_prob', 'method'):
            assert k in out
        assert out['method'] == '赔率隐含概率'
        assert out['top5']
        assert out['most_likely'] == out['top5'][0]['score']
        # 赔率倒数归一化：总概率和 = 1
        assert sum(p['prob'] for p in out['top5']) <= 1.0 + 1e-9
        assert out['top5'][0]['prob'] == pytest.approx(
            (1.0 / 6.0) / (1 / 8.0 + 1 / 6.0 + 1 / 9.0), abs=1e-9)


# ============================================================
# #24 无比分赔率 / 概率全无效 → top5=[] + 数据不足
# ============================================================

class TestScoreInsufficient:
    """#24 L2346 / L2361-2362"""

    @staticmethod
    def _assert_insufficient(out):
        assert out['top5'] == []
        assert out['most_likely'] == 'N/A'
        assert out['most_likely_prob'] == 0.0
        assert out['method'] == '数据不足'

    def test_no_score_records(self):
        self._assert_insufficient(
            ScorePredictor().predict(_odds_data(score_odds={'records': []})))

    def test_all_odds_invalid(self):
        out = ScorePredictor().predict(_odds_data(score_odds={'records': [{
            'win_odds': {'2:1': 0}, 'draw_odds': {'1:1': None},
            'lose_odds': {'0:1': 0}}]}))
        self._assert_insufficient(out)


# ============================================================
# #25 总进球 Poisson λ 抛异常 → 转赔率隐含概率
# ============================================================

class TestTotalGoalsLambdaException:
    """#25 L2472-2478"""

    def test_falls_back_to_odds_implied(self, monkeypatch):
        monkeypatch.setattr(pc, 'USE_UNIFIED_ENGINE', False)

        def _boom(*a, **k):
            raise RuntimeError('poisson lambda boom')

        monkeypatch.setattr(pc.CalcEngine, 'calc_total_goals_from_lambda',
                            staticmethod(_boom))
        tg_odds = {'records': [{'goals': {
            '0': 9.0, '1': 6.0, '2': 4.0, '3': 4.5,
            '4': 7.0, '5': 12.0, '6': 20.0, '7+': 30.0}}]}
        out = TotalGoalsPredictor().predict(
            _odds_data(tg_odds=tg_odds), 1.6, 1.1)

        for k in ('goals', 'top3', 'over_25_prob', 'prediction', 'method'):
            assert k in out
        assert out['method'] == '赔率隐含概率'
        assert out['goals']
        assert out['prediction'] == out['top3'][0]['label']
        assert 0.0 < out['over_25_prob'] < 1.0
        total = sum(1.0 / v for v in tg_odds['records'][0]['goals'].values())
        assert out['goals']['0'] == pytest.approx((1 / 9.0) / total, abs=1e-9)


# ============================================================
# #12 shadow 隔离 → 只写 error 字段，不产主输出
# ============================================================

class TestShadowIsolation:
    """#12 L1884-1885 / L2689-2690 / L2734-2735 / L2755-2756 / L2790-2791 /
    L2812-2813：影子双算异常只落 `{'error': ...}`，主输出不受影响。"""

    def test_hcp_class_weight_shadow_error_only(self, monkeypatch):
        import class_weight_shadow_writer as cwsw

        monkeypatch.setattr(cwsw, 'is_shadow_enabled', lambda: True)

        def _boom(*a, **k):
            raise RuntimeError('shadow cw boom')

        monkeypatch.setattr(cwsw, 'compute_shadow_predictions', _boom)

        predictor = HandicapPredictor({
            'draw_model': _ConstProbaModel([0.90, 0.10]),
            'dir_model': _ConstProbaModel([0.60, 0.40]),
            'draw_calibrator': None,
            'elo_ratings': {}, 'elo_momentum': {},
        })
        out = predictor.predict(
            {'home_team': 'A', 'away_team': 'B',
             'home_team_cn': '甲', 'away_team_cn': '乙'},
            _odds_data(), is_mock=True)

        assert set(out['_shadow_class_weight']) == {'error'}
        assert 'RuntimeError' in out['_shadow_class_weight']['error']
        # 主输出仍在（D3 市场复制路径）
        assert out['method'].startswith('T-005 v3 D3')
        assert out['prediction'] in ('上盘赢', '走水', '下盘赢')
        assert out['home_win_prob'] + out['draw_prob'] + out['away_win_prob'] \
            == pytest.approx(1.0, abs=1e-9)

    def test_predict_unified_all_shadow_errors_isolated(self, tmp_path, monkeypatch):
        """5 处 predict_unified shadow 双算同时失败，主输出四维度仍完整。"""
        _quiet_external(monkeypatch, tmp_path)
        monkeypatch.setattr(pc, 'MC_SCORE_INJURY_SHADOW', True)
        monkeypatch.setattr(pc, 'MC_SCORE_INJURY_ADJUST', False)
        monkeypatch.setattr(pc, 'LAMBDA_SPLIT_SHADOW', True)
        monkeypatch.setattr(pc, 'LAMBDA_SPLIT_MODE', 'legacy')
        monkeypatch.setattr(pc, 'TG_CALIB_SHADOW', True)
        monkeypatch.setattr(pc, 'T006_SHADOW_V5', True)
        monkeypatch.setattr(pc, 'USE_UNIFIED_ENGINE', False)

        # 比赛条件因子：制造伤病 λ 差（触发 _shadow_score_injury 双算）
        import features.match_condition_features as mcf

        class _FakeCondition:
            def __init__(self, *a, **k):
                pass

            def build_match_conditions(self, **kw):
                return {
                    'weather': {'attack_impact': 1.0, 'defence_impact': 1.0},
                    'home_injury': 1.2, 'away_injury': 1.0,
                    'home_key_player': 1.0, 'away_key_player': 1.0,
                }

            def close(self):
                pass

        monkeypatch.setattr(mcf, 'MatchConditionFeatures', _FakeCondition)

        # 冷门因子库外呼隔离（避免读生产 DB / 改变主概率）
        import upset_factor_engine as ue
        monkeypatch.setattr(
            ue, 'compute_upset_risk_score',
            lambda *a, **k: {'upset_risk_score': 0.0,
                             'upset_data_missing': 1, 'upset_alert': False})

        # ① score_injury：shadow 第二次调用抛异常
        _orig_score = pc.ScorePredictor.predict
        _score_calls = {'n': 0}

        def _flaky_score(self, *a, **k):
            _score_calls['n'] += 1
            if _score_calls['n'] >= 2:
                raise RuntimeError('shadow score boom')
            return _orig_score(self, *a, **k)

        monkeypatch.setattr(pc.ScorePredictor, 'predict', _flaky_score)

        # ② lambda_split：二分反演抛异常
        def _boom_bisect(*a, **k):
            raise RuntimeError('shadow bisect boom')

        monkeypatch.setattr(pc.CalcEngine, 'solve_lambda_split_bisection',
                            staticmethod(_boom_bisect))

        # ③ v5 shadow：抛异常
        import t006_score_predictor_v5 as v5

        def _boom_v5(*a, **k):
            raise RuntimeError('shadow v5 boom')

        monkeypatch.setattr(v5, 'predict_score_v5', _boom_v5)

        # ④ tg_calib：校准因子查询抛异常
        import tg_lambda_calibrator as tlc

        def _boom_calib(*a, **k):
            raise RuntimeError('shadow tg calib boom')

        monkeypatch.setattr(tlc, 'get_calib_factor_hierarchical', _boom_calib)

        # ⑤ tg_wodds：TG 第二次调用（w_odds 影子）抛异常
        _orig_tg = pc.TotalGoalsPredictor.predict
        _tg_calls = {'n': 0}

        def _flaky_tg(self, *a, **k):
            _tg_calls['n'] += 1
            if _tg_calls['n'] >= 2:
                raise RuntimeError('shadow tg wodds boom')
            return _orig_tg(self, *a, **k)

        monkeypatch.setattr(pc.TotalGoalsPredictor, 'predict', _flaky_tg)

        core = pc.PredictionCore({
            'wdl': _wdl_models(),
            't005': {'draw_model': None, 'dir_model': None,
                     'draw_calibrator': None, 'elo_ratings': {},
                     'elo_momentum': {}, 'status': 'degraded'},
            'epl': None,
        })
        result = core.predict_unified(
            {'home_team': 'A', 'away_team': 'B',
             'home_team_cn': '甲', 'away_team_cn': '乙',
             'league': '英超', 'match_date': '2026-08-01'},
            _odds_data(tg_odds={'records': [{'goals': {
                '0': 9.0, '1': 6.0, '2': 4.0, '3': 4.5,
                '4': 7.0, '5': 12.0, '6': 20.0, '7+': 30.0}}]}))

        shadow_keys = ('_shadow_score_injury', '_shadow_lambda_split',
                       '_shadow_v5', '_shadow_tg_calib', '_shadow_tg_wodds')
        for key in shadow_keys:
            assert set(result[key]) == {'error'}, key
            assert 'Error' in result[key]['error'], key

        # 主输出四维度 schema 不被影子污染
        for k in ('home_prob', 'draw_prob', 'away_prob', 'prediction', 'method'):
            assert k in result['wdl']
        for k in ('line', 'home_win_prob', 'draw_prob', 'away_win_prob',
                  'prediction', 'method'):
            assert k in result['hcp']
        for k in ('top5', 'most_likely', 'most_likely_prob', 'method'):
            assert k in result['score']
        for k in ('goals', 'top3', 'over_25_prob', 'prediction', 'method'):
            assert k in result['tg']
        assert result['score']['top5']
        assert result['tg']['top3']


# ============================================================
# 公共夹具（第二批：#3/#6/#11/#22）
# ============================================================

def _quiet_wdl(monkeypatch, tmp_path):
    """_quiet_external + 重置 Stacking meta 缓存（模块级缓存会跨用例残留）。"""
    _quiet_external(monkeypatch, tmp_path)
    monkeypatch.setattr(pc, '_STACKING_META_CACHE', {'loaded': False, 'data': None})


def _neutral_upset(monkeypatch):
    """隔离冷门因子库（不读生产 DB、不改主概率），聚焦被测降级分支。"""
    import upset_factor_engine as ue
    monkeypatch.setattr(ue, 'compute_upset_risk_score',
                        lambda *a, **k: {'upset_risk_score': 0.0,
                                         'upset_data_missing': 1,
                                         'upset_alert': False})


_WDL_MATCH = {'home_team': 'A', 'away_team': 'B',
              'home_team_cn': '甲', 'away_team_cn': '乙', 'league': '英超'}


# ============================================================
# #3 Stacking 融合整体异常 → 保留赔率基线概率
# ============================================================

class TestWdlStackingFusionException:
    """#3 L1501-1504：融合大 try（L1248-1500）抛异常 → 不崩，保留赔率基线。

    注入面说明（当前实现的实际行为）：lgb/xgb/bayes/epl 四处子模型推理各有
    内层 try（L1294 / L1309 / L1429 / L1460）会自行吞掉异常，无法冒泡到外层；
    能触达外层融合 try 的只有 λ/DC/SSM/Elo/meta 等融合链自身的计算。故此处
    让 Dixon-Coles 子模型计算抛异常，模拟「某个子模型推理失败拖垮整段融合」。
    """

    MATCH = _WDL_MATCH

    def test_fusion_exception_keeps_odds_baseline(self, tmp_path, monkeypatch, caplog):
        _quiet_wdl(monkeypatch, tmp_path)
        _neutral_upset(monkeypatch)

        def _boom(*a, **k):
            raise RuntimeError('dixon-coles fusion boom')

        monkeypatch.setattr(pc.CalcEngine, 'calc_win_draw_lose_dixon_coles',
                            staticmethod(_boom))
        with caplog.at_level(logging.WARNING, logger='prediction_core'):
            out = WDLPredictor(_wdl_models()).predict(self.MATCH, _odds_data())

        # schema 护栏
        for k in ('home_prob', 'draw_prob', 'away_prob', 'probabilities',
                  'prediction', 'confidence', 'method', 'sub_models',
                  'epl_reference', 'upset_risk_score'):
            assert k in out
        # 实际行为：融合中断后回退到函数入口即算好的赔率隐含概率
        hp, dp, ap = pc.odds_to_implied_prob(2.0, 3.4, 3.5)
        assert out['home_prob'] == pytest.approx(hp, abs=1e-9)
        assert out['draw_prob'] == pytest.approx(dp, abs=1e-9)
        assert out['away_prob'] == pytest.approx(ap, abs=1e-9)
        assert out['method'] == '赔率隐含概率'
        assert out['probabilities'] == pytest.approx(
            {'win': hp, 'draw': dp, 'lose': ap}, abs=1e-9)
        assert any('Stacking失败' in r.getMessage() for r in caplog.records)
        # 异常点（DC）之前的 Poisson 子模型已产出，但未参与融合
        assert out['sub_models']['poisson'] is not None
        assert 'dixonColes' not in out['sub_models']

    def test_normal_fusion_differs_from_odds_baseline(self, tmp_path, monkeypatch):
        """反向对照：不注入异常 → 走 Stacking 主路径，概率偏离赔率基线。"""
        _quiet_wdl(monkeypatch, tmp_path)
        _neutral_upset(monkeypatch)

        out = WDLPredictor(_wdl_models()).predict(self.MATCH, _odds_data())

        assert out['method'].startswith('5模型 Stacking')
        assert out['sub_models']['dixonColes'] is not None
        assert out['sub_models']['elo'] is not None
        hp, dp, ap = pc.odds_to_implied_prob(2.0, 3.4, 3.5)
        assert abs(out['home_prob'] - hp) > 1e-3
        assert out['home_prob'] + out['draw_prob'] + out['away_prob'] \
            == pytest.approx(1.0, abs=1e-9)


# ============================================================
# #6 EPL 参考源缺失 / 推理失败 → epl_reference=None
# ============================================================

class TestEplReferenceDegrade:
    """#6 L944-989（加载）+ L1306-1315（推理）：EPL 参考源缺失/失败 → None，
    不参与 Stacking，主输出仍由其余 WDL 子模型产出。"""

    MATCH = _WDL_MATCH

    @staticmethod
    def _epl_model(lgb):
        return {'lgb_model': lgb, 'scaler': _FakeScaler(2),
                'features': ['f1', 'f2'], 'status': 'loaded'}

    @staticmethod
    def _patch_epl_feature_source(monkeypatch):
        """把 _predict_epl 的数据源指向内存 DataFrame（不读生产 odds.db）。"""
        import feature_utils as fu
        df = pd.DataFrame([{'home_team_name': 'A', 'away_team_name': 'B'}])
        X_all = pd.DataFrame([[1.0, 2.0]], columns=['f1', 'f2'])
        monkeypatch.setattr(fu, 'load_match_data_odds', lambda *a, **k: df)
        monkeypatch.setattr(fu, 'build_all_features', lambda *a, **k: (X_all, None))

    def test_missing_epl_assets_returns_none(self, tmp_path, monkeypatch):
        """assets/epl/ 目录不存在 → load_epl_model() 返回 None。"""
        _quiet_wdl(monkeypatch, tmp_path)
        assert not (tmp_path / 'assets' / 'epl').exists()
        assert pc.load_epl_model() is None

    def test_inference_failure_keeps_reference_none(self, tmp_path, monkeypatch, caplog):
        class _BoomLGB:
            def predict_proba(self, X):
                raise RuntimeError('epl lgb boom')

        _quiet_wdl(monkeypatch, tmp_path)
        _neutral_upset(monkeypatch)
        self._patch_epl_feature_source(monkeypatch)
        with caplog.at_level(logging.ERROR, logger='prediction_core'):
            out = WDLPredictor(_wdl_models(),
                               epl_model=self._epl_model(_BoomLGB())).predict(
                self.MATCH, _odds_data())

        assert out['epl_reference'] is None
        assert 'epl' not in out['sub_models']
        assert any('推理异常' in r.getMessage() for r in caplog.records)
        # 主输出不受 EPL 影响
        for k in ('home_prob', 'draw_prob', 'away_prob', 'prediction', 'method'):
            assert k in out
        assert out['method'].startswith('5模型 Stacking')
        assert out['home_prob'] + out['draw_prob'] + out['away_prob'] \
            == pytest.approx(1.0, abs=1e-9)

    def test_degraded_epl_bundle_skips_reference(self, tmp_path, monkeypatch):
        _quiet_wdl(monkeypatch, tmp_path)
        _neutral_upset(monkeypatch)

        out = WDLPredictor(_wdl_models(),
                           epl_model={'status': 'degraded'}).predict(
            self.MATCH, _odds_data())

        assert out['epl_reference'] is None
        assert out['method'].startswith('5模型 Stacking')

    def test_loaded_epl_fills_reference_but_not_stacking(self, tmp_path, monkeypatch):
        """反向对照：EPL 模型可用且推理成功 → epl_reference 有值，仍不参与 Stacking。"""
        class _ProbaLGB:
            def predict_proba(self, X):
                return np.array([[0.20, 0.30, 0.50]])

        _quiet_wdl(monkeypatch, tmp_path)
        _neutral_upset(monkeypatch)
        self._patch_epl_feature_source(monkeypatch)

        out = WDLPredictor(_wdl_models(),
                           epl_model=self._epl_model(_ProbaLGB())).predict(
            self.MATCH, _odds_data())

        assert out['epl_reference'] == pytest.approx(
            {'win': 0.5, 'draw': 0.3, 'lose': 0.2})
        assert 'epl' not in out['sub_models']
        assert out['method'].startswith('5模型 Stacking')


# ============================================================
# #11 upset_risk 调整异常 → 不做调整，概率保持原值
# ============================================================

class TestUpsetAdjustmentException:
    """#11 L1548-1572：冷门风险调整抛异常 → 不改概率。

    异常实际发生在 apply_inference_confidence_adjustment（而非
    compute_upset_risk_score——后者已在 L1535 成功返回 score）；
    upset_risk_score_val 在异常前已算出=0.5，照常写进返回值
    （报告会展示高风险但概率未调整）。

    C-20261026-222 冻结边界例外条款首次适用前，日志曾误写
    「upset_risk_score 计算失败」——现已订正为正确函数名
    apply_inference_confidence_adjustment。
    """

    MATCH = _WDL_MATCH

    @staticmethod
    def _run(monkeypatch, score, missing=0):
        import upset_factor_engine as ue
        monkeypatch.setattr(
            ue, 'compute_upset_risk_score',
            lambda *a, **k: {'upset_risk_score': score,
                             'upset_data_missing': missing,
                             'upset_alert': False})
        return WDLPredictor(_wdl_models()).predict(_WDL_MATCH, _odds_data())

    def test_adjust_exception_keeps_probabilities(self, tmp_path, monkeypatch, caplog):
        _quiet_wdl(monkeypatch, tmp_path)
        # 原值 = 冷门风险 0（不触发调整）时的融合概率
        base = self._run(monkeypatch, 0.0)

        def _boom(*a, **k):
            raise RuntimeError('upset adjust boom')

        import upset_factor_engine as ue
        monkeypatch.setattr(ue, 'apply_inference_confidence_adjustment', _boom)
        # 实际行为差异：降级分支用 log_model(..., 'warn')（logger.warn 弃用别名），
        # 命中 pytest.ini 的 error::DeprecationWarning → 会把「降级不调整」变成
        # 二次抛出。生产环境仅告警不崩；此处用 pytest.warns 锚定该实际行为。
        with caplog.at_level(logging.WARNING, logger='prediction_core'):
            with pytest.warns(DeprecationWarning, match="'warn' method is deprecated"):
                out = self._run(monkeypatch, 0.5)

        # schema 护栏
        for k in ('home_prob', 'draw_prob', 'away_prob', 'prediction',
                  'upset_risk_score', 'upset_data_missing', 'upset_alert',
                  'method'):
            assert k in out
        # 实际行为：调整抛异常 → 概率一字不改
        assert out['home_prob'] == pytest.approx(base['home_prob'], abs=1e-12)
        assert out['draw_prob'] == pytest.approx(base['draw_prob'], abs=1e-12)
        assert out['away_prob'] == pytest.approx(base['away_prob'], abs=1e-12)
        assert out['prediction'] == base['prediction']
        assert out['method'] == base['method']
        # 异常前已算出的风险分不重置（见类注释）
        assert out['upset_risk_score'] == pytest.approx(0.5)
        assert out['upset_data_missing'] == 0
        assert any('降级不调整' in r.getMessage() for r in caplog.records)

    def test_no_exception_does_adjust(self, tmp_path, monkeypatch):
        """反向对照：同样的 0.5 风险分、调整函数正常 → 最高概率被压缩。"""
        _quiet_wdl(monkeypatch, tmp_path)
        base = self._run(monkeypatch, 0.0)
        out = self._run(monkeypatch, 0.5)

        assert out['upset_risk_score'] == pytest.approx(0.5)
        assert max(out['home_prob'], out['draw_prob'], out['away_prob']) \
            < max(base['home_prob'], base['draw_prob'], base['away_prob']) - 1e-6
        assert out['home_prob'] != pytest.approx(base['home_prob'], abs=1e-6)
        assert out['home_prob'] + out['draw_prob'] + out['away_prob'] \
            == pytest.approx(1.0, abs=1e-9)


# ============================================================
# #22 T-005 v3 三件套 degraded + 级联让球降级
# ============================================================

class TestT005v3BundleDegraded:
    """#22 L895-941：draw/dir/elo 任一缺失 → 整包 status='degraded'，
    并级联到 HandicapPredictor 的赔率隐含概率 / 数据不足分支（不崩）。

    记录差异：loaded 返回含 'draw_calibrator' 键，degraded 返回不含该键
    （L937-941）。下游统一用 .get('draw_calibrator')，故不会 KeyError。
    """

    MATCH = _WDL_MATCH

    @staticmethod
    def _write_assets(assets, *, draw=True, direction=True, elo=True):
        assets.mkdir(parents=True, exist_ok=True)
        if draw:
            with open(assets / 't005v3_draw_detector.pkl', 'wb') as f:
                pickle.dump(types.SimpleNamespace(n_features_in_=71), f)
        if direction:
            with open(assets / 't005v3_direction_predictor.pkl', 'wb') as f:
                pickle.dump(types.SimpleNamespace(n_features_in_=71), f)
        if elo:
            (assets / 't005v2_final_elo_ratings.json').write_text(
                json.dumps({'elo_ratings': {}, 'elo_momentum': {}}),
                encoding='utf-8')

    @staticmethod
    def _patch_paths(monkeypatch, assets):
        monkeypatch.setattr(pc, 'T005V3_DRAW_MODEL_PATH',
                            str(assets / 't005v3_draw_detector.pkl'))
        monkeypatch.setattr(pc, 'T005V3_DIR_MODEL_PATH',
                            str(assets / 't005v3_direction_predictor.pkl'))
        monkeypatch.setattr(pc, 'T005V3_ELO_PATH',
                            str(assets / 't005v2_final_elo_ratings.json'))
        monkeypatch.setattr(pc, 'T005V3_DRAW_CALIBRATOR_PATH',
                            str(assets / 't005v3_draw_calibrator.pkl'))

    def _load(self, tmp_path, monkeypatch, **flags):
        assets = tmp_path / 'assets'
        self._write_assets(assets, **flags)
        self._patch_paths(monkeypatch, assets)
        return load_t005v3_model()

    @staticmethod
    def _assert_degraded_bundle(out):
        assert out['status'] == 'degraded'
        for k in ('draw_model', 'dir_model', 'elo_ratings', 'elo_momentum'):
            assert k in out
        assert out['draw_model'] is None
        assert out['dir_model'] is None
        assert out['elo_ratings'] == {}
        assert out['elo_momentum'] == {}

    def test_missing_draw_model_degrades(self, tmp_path, monkeypatch):
        self._assert_degraded_bundle(
            self._load(tmp_path, monkeypatch, draw=False))

    def test_missing_direction_model_degrades(self, tmp_path, monkeypatch):
        self._assert_degraded_bundle(
            self._load(tmp_path, monkeypatch, direction=False))

    def test_missing_elo_snapshot_degrades(self, tmp_path, monkeypatch):
        self._assert_degraded_bundle(
            self._load(tmp_path, monkeypatch, elo=False))

    def test_full_bundle_loads(self, tmp_path, monkeypatch):
        """反向对照：三件套齐全（校准器缺失可容忍）→ status='loaded'。"""
        out = self._load(tmp_path, monkeypatch)
        assert out['status'] == 'loaded'
        assert out['draw_model'] is not None
        assert out['dir_model'] is not None
        assert out['draw_calibrator'] is None
        assert 'draw_calibrator' in out

    def test_degraded_bundle_cascades_to_odds_fallback(self, tmp_path, monkeypatch):
        degraded = self._load(tmp_path, monkeypatch, draw=False)
        out = HandicapPredictor(degraded).predict(
            self.MATCH, _odds_data(), is_mock=True)

        for k in ('line', 'home_win_prob', 'draw_prob', 'away_win_prob',
                  'prediction', 'confidence', 'method'):
            assert k in out
        assert out['method'] == '赔率隐含概率 (T-005 v3 降级)'
        hp, dp, ap = pc.odds_to_implied_prob(1.9, 3.4, 3.7)
        assert out['home_win_prob'] == pytest.approx(hp, abs=1e-9)
        assert out['draw_prob'] == pytest.approx(dp, abs=1e-9)
        assert out['away_win_prob'] == pytest.approx(ap, abs=1e-9)
        assert out['prediction'] == '上盘赢'

    def test_degraded_bundle_with_bad_odds_insufficient(self, tmp_path, monkeypatch):
        degraded = self._load(tmp_path, monkeypatch, direction=False)
        bad_odds = _odds_data(handicap_odds={
            'line': -0.5, 'close': {}, 'open': {}, 'records': []})
        out = HandicapPredictor(degraded).predict(
            self.MATCH, bad_odds, is_mock=True)

        assert out['prediction'] == '数据不足'
        assert out['confidence'] == 0
        assert (out['home_win_prob'], out['draw_prob'], out['away_win_prob']) \
            == (0, 0, 0)
        assert '降级' in out['method']

    def test_full_bundle_uses_model_path(self, tmp_path, monkeypatch):
        """反向对照：模型齐全 → 走 T-005 v3 D3 主路径，而非降级分支。"""
        models = {
            'draw_model': _ConstProbaModel([0.90, 0.10]),
            'dir_model': _ConstProbaModel([0.60, 0.40]),
            'draw_calibrator': None,
            'elo_ratings': {}, 'elo_momentum': {},
        }
        out = HandicapPredictor(models).predict(
            self.MATCH, _odds_data(), is_mock=True)

        assert out['method'].startswith('T-005 v3 D3')
        assert out['prediction'] in ('上盘赢', '走水', '下盘赢')
        assert out['home_win_prob'] + out['draw_prob'] + out['away_win_prob'] \
            == pytest.approx(1.0, abs=1e-9)
