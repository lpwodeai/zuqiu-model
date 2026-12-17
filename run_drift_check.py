# -*- coding: utf-8 -*-
"""漂移监控 · 每月 meta-learner 权重 dump (零纪律冲突)
==========================================================
规格: reports/_drift_monitoring_spec_20261029.md
频率: 每月一次 (冻结期内可运行, 零纪律冲突)
纪律: 只读 stacking_meta_learner.json + 比对基线快照
      零生产管线调用 / 零子模型 predict / 零库写 / 零 scripts/ 改动
使用: python run_drift_check.py
输出: reports/_drift_check_YYYYMMDD_HHMMSS.json
"""
import json, os, sys
import numpy as np
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE, "assets")
REPORTS = os.path.join(BASE, "reports")

def load_meta():
    """只读加载 meta-learner JSON"""
    path = os.path.join(ASSETS, "stacking_meta_learner.json")
    with open(path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    meta["coef_"] = np.asarray(meta["coef_"], dtype=float)
    return meta

def compute_weights(meta):
    """计算子模型归一化权重 (同 T4b 脚本逻辑)"""
    coef = meta['coef_']
    feat_names = meta['feature_names']
    models = meta['models']
    sub_avg_abs = {}
    sub_win_coef = {}
    for m in models:
        vals = []
        for i, name in enumerate(feat_names):
            if "__" in name:
                model_name, cls = name.rsplit("__", 1)
                if model_name == m:
                    vals.append(abs(coef[:, i]).mean())
                    if cls == 'win':
                        sub_win_coef[m] = coef[2, i]
        if vals:
            sub_avg_abs[m] = np.mean(vals)
        else:
            sub_avg_abs[m] = 0.0
    total = sum(sub_avg_abs.values())
    normalized = {m: (v / total * 100 if total > 0 else 0.0) for m, v in sub_avg_abs.items()}
    return dict(normalized=normalized, avg_abs=sub_avg_abs, win_coef=sub_win_coef)

def load_baseline():
    """加载 T4b 基线快照"""
    path = os.path.join(REPORTS, "_market_auc_t4_result_20261029.json")
    with open(path, "r", encoding="utf-8") as f:
        diag = json.load(f)
    return diag['meta_learner_weights']

def check_drift(current, baseline):
    """逐子模型比对权重偏离度"""
    alerts = []
    for m in ['xgboost', 'lightgbm', 'elo', 'bayesian', 'dixonColes']:
        cur_w = current['normalized'].get(m, 0.0)
        base_w = baseline['sub_model_normalized'].get(m, 0.0)
        delta = cur_w - base_w
        thresholds = {
            'xgboost':    {'alarm_drop': 10, 'warn_drop': 5},
            'lightgbm':   {'alarm_drop': 10, 'warn_drop': 5},
            'elo':        {'alarm_drop': 15, 'warn_drop': 8},
            'bayesian':   {'alarm_drop': 15, 'warn_drop': 8},
            'dixonColes': {'alarm_drop': 20, 'warn_drop': 10},
        }
        t = thresholds.get(m, {'alarm_drop': 15, 'warn_drop': 8})
        level = 'OK'
        if delta < -t['alarm_drop']:
            level = '🚨 ALARM'
            alerts.append({'model': m, 'delta_pp': delta, 'level': level})
        elif delta < -t['warn_drop']:
            level = '⚠️ WARN'
        print(f"  {m:15s} 当前 {cur_w:5.1f}%  基线 {base_w:5.1f}%  Δ{delta:+.1f}pp  {level}")

    oof_now = current.get('oof_rps_full')
    oof_base = baseline.get('oof_rps_full')
    if oof_now is not None and oof_base is not None:
        delta_rps = oof_now - oof_base
        if delta_rps > 0.0021:
            print(f"  OOF RPS (full): 当前 {oof_now:.5f}  基线 {oof_base:.5f}  Δ{delta_rps:+.5f}  🚨 ALARM")
            alerts.append({'metric': 'oof_rps_full', 'delta_rps': delta_rps, 'level': '🚨 ALARM'})
        else:
            print(f"  OOF RPS (full): 当前 {oof_now:.5f}  基线 {oof_base:.5f}  Δ{delta_rps:+.5f}  OK")

    return alerts

def main():
    print("=" * 70)
    print("【漂移监控 · 每月 meta-learner 权重 dump · 零纪律冲突】")
    print(f"执行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 70)

    meta = load_meta()
    current = compute_weights(meta)
    current['oof_rps_full'] = meta.get('rps_oof_full')
    current['oof_rps_holdout'] = meta.get('rps_oof_holdout')
    current['acc_oof_full'] = meta.get('acc_oof_full')
    current['n_train'] = meta.get('n_train')

    print(f"\n当前快照 (n_train={current['n_train']}):")
    for m, w in sorted(current['normalized'].items(), key=lambda x: -x[1]):
        print(f"  {m:15s} {w:5.1f}%  win_coef={current['win_coef'].get(m, 0):+.4f}")
    if current['oof_rps_full']:
        print(f"  OOF RPS (full):  {current['oof_rps_full']:.5f}")
    if current['oof_rps_holdout']:
        print(f"  OOF RPS (holdout): {current['oof_rps_holdout']:.5f}")

    baseline = load_baseline()
    print(f"\n基线快照 (2026-10-29, n_train={baseline['n_train']}):")
    for m, w in sorted(baseline['sub_model_normalized'].items(), key=lambda x: -x[1]):
        print(f"  {m:15s} {w:5.1f}%")
    print(f"  OOF RPS (full):  {baseline['oof_rps_full']:.5f}")

    print(f"\n【漂移检测】")
    alerts = check_drift(current, baseline)

    out = dict(
        timestamp=datetime.now().isoformat(),
        baseline_date='2026-10-29',
        baseline_n_train=baseline['n_train'],
        current_n_train=current['n_train'],
        current_weights=current['normalized'],
        baseline_weights=baseline['sub_model_normalized'],
        delta_weights={m: current['normalized'].get(m, 0) - baseline['sub_model_normalized'].get(m, 0)
                       for m in ['xgboost', 'lightgbm', 'elo', 'bayesian', 'dixonColes']},
        oof_rps_now=current['oof_rps_full'],
        oof_rps_baseline=baseline['oof_rps_full'],
        alerts=alerts,
        status='ALARM' if alerts else 'OK',
        discipline='zero_production_code_touched',
        run_location=__file__,
    )
    fname = f"_drift_check_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    out_path = os.path.join(REPORTS, fname)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print(f"\n【状态】{'🚨 ALARM' if alerts else '✅ OK'} — {len(alerts)} 条告警")
    print(f"【产出】{out_path}")
    print("\n【纪律声明】")
    print("  ✅ 零生产管线调用 (未 import prediction_core.py / feature_utils.py)")
    print("  ✅ 零子模型 predict (未加载 lgb_model / xgb_model pickle)")
    print("  ✅ 零库写 (仅只读 JSON)")
    print("  ✅ 零 scripts/ 改动")

if __name__ == "__main__":
    main()
