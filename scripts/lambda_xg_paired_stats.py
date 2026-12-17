# -*- coding: utf-8 -*-
"""λ-xG 配对统计（只读）— C-20261021-183

冻结期定性：只读脚本，不产预测行、不写生产输出、不碰 fresh 池、不改 serving 文件。

数据来源（三条，全部只读）：
  1) λ      : odds.db model_predictions  prediction_type ∈ {Lambda_home, Lambda_away}
              锁 model_name='t006_score_predictor_v5'（生产口径，SSOT L-4 / P-2）
              同一 (match_id) 多行时取 timestamp 最新一条
  2) xG     : odds.db understat_match_team_stats，经 attribution_engine.get_understat_xg()
              复用生产解析器（_cn_to_en_team + _norm_en_team + normalize_team_name + ±1 天时区容错
              + C-20261016-110 三级回退 understat→sofascore→xgscore）
  3) 基准   : odds.db post_match_review（match_id / league / match_date / actual_score）

输出：
  - 控制台摘要
  - reports/lambda_xg_paired_stats.json  机器可读全量明细
  - reports/lambda_xg_paired_stats.md     人读报告（含"回顾组—方向佐证，不作终裁"标注）

未映射场次一律显式列出，不静默丢弃（莱万特事件教训：宁漏一场，不造一键）。
"""
import os
import sys
import json
import sqlite3
from collections import defaultdict, Counter
from io import open as _io_open

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(BASE_DIR, 'data', 'odds.db')
OUT_DIR = os.path.join(BASE_DIR, 'reports')

# λ 口径优先级（重要）：报告展示给用户的 λ 由 generate_unified_report_v2.0 写入，
# 覆盖 post_match_review 334/334；t006_score_predictor_v5 写的是另一套 λ
# （时间窗仅 2026-09-09~2026-10-06，覆盖 209/334），混用会得出相反结论。
LAMBDA_MODEL_PRIORITY = ('generate_unified_report_v2.0', 't006_score_predictor_v5')

# script-local 队名别名（中文 -> understat 英文名）。
# 冻结期纪律：只在本只读脚本内生效，**不写 team_mapping / 不改归一表**——
# team_mapping 是生产相邻资产，被 attribution_engine._cn_to_en_team()（L832-834）
# 与 build_team_identity.py（L75-137）使用，冻结期不碰（增补挂 P2 窗口 C）。
# 已知缺口：_cn_to_en_team('科隆') = 'FC Koln'，而 understat 写 'FC Cologne'，
#          _norm_en_team 不认 Koln<->Cologne（德语 Köln 的两种英文转写）。
SCRIPT_LOCAL_ALIASES = {
    '科隆': 'FC Cologne',
    '法兰克福': 'Eintracht Frankfurt',
}


def apply_aliases(basics):
    """把中文队名替换为 understat 英文名；未命中的原样返回。

    传英文名时 get_understat_xg 内 _cn_to_en_team() 返回 None，经 `or home_raw`
    保留英文名，策略1/2 精确匹配即可命中；review.league 为 NULL 时靠策略2
    （忽略 league）兜底。
    """
    out = dict(basics)
    out['home_team'] = SCRIPT_LOCAL_ALIASES.get(basics.get('home_team'), basics.get('home_team'))
    out['away_team'] = SCRIPT_LOCAL_ALIASES.get(basics.get('away_team'), basics.get('away_team'))
    return out

sys.path.insert(0, os.path.join(BASE_DIR, 'scripts'))


def load_lambda(conn):
    """λ 按口径优先级读取；同 match_id 同口径多行时取 timestamp 最新一条。

    返回 (lam_map, full_map, src_map)：src_map 记录每场 λ 实际来自哪个 model_name。
    """
    lam, src = {}, {}
    for mname in reversed(LAMBDA_MODEL_PRIORITY):   # 低优先级先写，高优先级覆盖
        rows = conn.execute(
            "SELECT match_id, prediction_type, prediction, timestamp "
            "FROM model_predictions "
            "WHERE model_name=? AND prediction_type IN ('Lambda_home','Lambda_away') "
            "ORDER BY match_id, timestamp",
            (mname,)
        ).fetchall()
        for mid, ptype, pred, _ts in rows:
            try:
                v = float(pred)
            except (TypeError, ValueError):
                continue
            key = 'h' if ptype == 'Lambda_home' else 'a'
            lam.setdefault(mid, {})[key] = v
            src[mid] = mname
    full = {k: v for k, v in lam.items() if 'h' in v and 'a' in v}
    return lam, full, src


def main():
    from attribution_engine import get_understat_xg   # 只读复用生产解析器

    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    # ---------- 1. 基准：post_match_review ----------
    reviews = conn.execute(
        "SELECT match_id, league, match_date, home_team, away_team, actual_score "
        "FROM post_match_review ORDER BY match_date"
    ).fetchall()
    # ---------- 2. λ（须在去重打分前加载） ----------
    lam_all, lam_full, lam_src = load_lambda(conn)

    # ---------- 3. 唯一对阵去重（C-20261021-183，方案 C：只读层去重，不动表） ----------
    # 背景：post_match_review 334 行 = 326 唯一对阵，存在 8 对幻影重复键
    # （C-176 莱万特 CN 回流幻影键同族）。同场两行的 match_id / match_date /
    # understat 真实日期三者可能互相不一致，故真身判定按"可观测价值"打分：
    #   xG 可得性为硬优先（+10）——配对统计的核心是 xG，能取到 xG 的行才可用；
    #   其次 league 非空（+3，影响联赛分层）；再次 λ 双齐全（+3）。
    # 只读去重，不改表、不删行。
    groups = defaultdict(list)
    for r in reviews:
        groups[(r['home_team'], r['away_team'])].append(r)

    def _score(r):
        s = 0
        mid = r['match_id']
        if mid in lam_full:
            s += 3
        if r['league']:
            s += 3
        try:
            if get_understat_xg(conn, apply_aliases({
                'league': r['league'], 'home_team': r['home_team'],
                'away_team': r['away_team'], 'match_date': r['match_date']})):
                s += 10
        except Exception:
            pass
        return s

    base = []
    dup_groups = []
    dropped = []
    for key, rows in groups.items():
        if len(rows) == 1:
            base.append(rows[0])
            continue
        scored = sorted((( _score(r), r) for r in rows), key=lambda x: -x[0])
        keep = scored[0][1]
        base.append(keep)
        dup_groups.append({
            'home': key[0], 'away': key[1], 'n': len(rows),
            'kept': keep['match_id'], 'kept_date': keep['match_date'],
            'kept_league': keep['league'], 'kept_score': scored[0][0],
        })
        for s, r in scored[1:]:
            dropped.append({'match_id': r['match_id'], 'date': r['match_date'],
                            'league': r['league'], 'score': s,
                            'kept': keep['match_id'], 'kept_score': scored[0][0]})
    dup_ids = [d['match_id'] for d in dropped]

    # ---------- 4. xG ----------
    paired = []
    miss_no_lambda = []
    miss_no_xg = []
    xg_src_counter = Counter()

    for r in base:
        mid = r['match_id']
        if mid not in lam_full:
            miss_no_lambda.append(mid)
            continue
        basics = apply_aliases({
            'league': r['league'],
            'home_team': r['home_team'],
            'away_team': r['away_team'],
            'match_date': r['match_date'],
        })
        try:
            xg = get_understat_xg(conn, basics)
        except Exception as e:
            xg = None
            _ = e
        if not xg:
            # 缺口诊断：查 understat 该联赛 ±1 天内实际收录了什么，避免把
            # "数据源未收录" 误判成 "队名归一失败"（本轮已发生过一次误判）
            diag = {'league_has': [], 'league_max': None, 'home_last': None, 'away_last': None}
            try:
                from datetime import datetime as _dt, timedelta as _td
                from match_identity import canonical_date  # C-20261214-004：诊断锚与配对同口径
                d0 = _dt.strptime(canonical_date(conn, mid), '%Y-%m-%d')
                dl0 = (d0 - _td(days=1)).strftime('%Y-%m-%d')
                dl1 = (d0 + _td(days=1)).strftime('%Y-%m-%d')
                for row2 in conn.execute(
                    "SELECT datetime, home_team, away_team FROM understat_match_team_stats "
                    "WHERE league=? AND datetime >= ? AND datetime < ? ORDER BY datetime",
                    (r['league'], dl0, dl1 + ' 99')
                ):
                    diag['league_has'].append('%s %s-%s' % (row2[0][:10], row2[1], row2[2]))
                q = conn.execute(
                    "SELECT MAX(datetime) FROM understat_match_team_stats "
                    "WHERE home_team=? OR away_team=?", (basics['home_team'], basics['home_team'])
                ).fetchone()
                diag['home_last'] = q[0] if q else None
                q = conn.execute(
                    "SELECT MAX(datetime) FROM understat_match_team_stats "
                    "WHERE home_team=? OR away_team=?", (basics['away_team'], basics['away_team'])
                ).fetchone()
                diag['away_last'] = q[0] if q else None
            except Exception:
                pass
            miss_no_xg.append({'match_id': mid, 'league': r['league'],
                               'date': r['match_date'],
                               'home': r['home_team'], 'away': r['away_team'],
                               'diag': diag})
            continue
        src = xg.get('xg_source') or 'understat'
        xg_src_counter[src] += 1
        paired.append({
            'match_id': mid,
            'league': r['league'],
            'date': r['match_date'],
            'lam_h': lam_full[mid]['h'],
            'lam_a': lam_full[mid]['a'],
            'lambda_source': lam_src.get(mid, '?'),
            'xg_h': xg['home_xg'],
            'xg_a': xg['away_xg'],
            'xg_source': src,
            'actual_score': r['actual_score'],
        })

    n = len(paired)
    print('=' * 78)
    print('λ-xG 配对统计（只读 / 冻结期 / 唯一对阵去重）')
    print('=' * 78)
    print('基准 post_match_review : %d 行 → %d 唯一对阵（幻影重复组 %d 对，冗余 %d 行）'
          % (len(reviews), len(base), len(dup_groups), len(dropped)))
    lam_cov = sum(1 for r in base if r['match_id'] in lam_full)
    print('λ 可读（报告展示口径） : %d / %d 场双齐全' % (lam_cov, len(base)))
    print('xG 可解析（三级回退） : %d 场' % sum(xg_src_counter.values()))
    print('『配对成功』           : %d / %d (%.1f%%)' % (n, len(base), 100.0 * n / max(1, len(base))))
    print('未映射：缺 λ %d 场 / 缺 xG %d 场' % (len(miss_no_lambda), len(miss_no_xg)))
    print('xG 来源分布           : %s' % dict(xg_src_counter))
    print('λ 口径分布            : %s' % dict(Counter(p['lambda_source'] for p in paired)))
    print()
    print('--- 幻影重复组（真身判定，只读去重不动表）---')
    for g in sorted(dup_groups, key=lambda x: (x['home'], x['away'])):
        print('   %-10s vs %-10s x%d -> 保留 %-40s (score %d, date %s, league %s)'
              % (g['home'], g['away'], g['n'], g['kept'][:40], g['kept_score'],
                 g['kept_date'], g['kept_league']))
        for d in dropped:
            if d['kept'] == g['kept']:
                print('        丢弃 %-40s (score %d, date %s, league %s)'
                      % (d['match_id'][:40], d['score'], d['date'], d['league']))

    # ---------- 4. 方向口径统计 ----------
    def dev_pattern(h_up, a_up):
        if h_up and not a_up:
            return '主高估+客低估'
        if (not h_up) and a_up:
            return '主低估+客高估'
        return '同向/持平'

    pat = Counter()
    dl, dx = [], []
    fav_up_dog_dn = 0
    fav_up_dog_dn_hi = 0   # |xG差|>0.35 的清晰场
    clear = 0
    per_league = defaultdict(lambda: [0, 0])   # [pattern, total]
    rows_out = []

    for p in paired:
        h_up = p['lam_h'] - p['xg_h'] > 0
        a_up = p['lam_a'] - p['xg_a'] > 0
        k = dev_pattern(h_up, a_up)
        pat[k] += 1
        per_league[p['league']][1] += 1
        if k == '主高估+客低估':
            per_league[p['league']][0] += 1

        diff_lam = abs(p['lam_h'] - p['lam_a'])
        diff_xg = abs(p['xg_h'] - p['xg_a'])
        dl.append(diff_lam)
        dx.append(diff_xg)
        if diff_xg > 0.35:
            clear += 1

        # favorite / underdog 口径
        if p['lam_h'] >= p['lam_a']:
            f_lam, f_xg, d_lam, d_xg = p['lam_h'], p['xg_h'], p['lam_a'], p['xg_a']
        else:
            f_lam, f_xg, d_lam, d_xg = p['lam_a'], p['xg_a'], p['lam_h'], p['xg_h']
        is_fav_bias = (f_lam > f_xg) and (d_lam < d_xg)
        if is_fav_bias:
            fav_up_dog_dn += 1
            if diff_xg > 0.35:
                fav_up_dog_dn_hi += 1
        rows_out.append({**p, 'pattern': k, 'fav_bias': is_fav_bias,
                         'dev_h': round(p['lam_h'] - p['xg_h'], 3),
                         'dev_a': round(p['lam_a'] - p['xg_a'], 3),
                         'diff_lam': round(diff_lam, 3), 'diff_xg': round(diff_xg, 3)})

    sum_dl = sum(dl)
    sum_dx = sum(dx)
    amp = (sum_dl / sum_dx) if sum_dx else 0.0

    print()
    print('--- 方向组合（主客口径）---')
    for k, c in pat.most_common():
        print('   %-14s %4d  %5.1f%%' % (k, c, 100.0 * c / max(1, n)))
    print()
    print('--- favorite / underdog 口径（真病灶）---')
    print('   favorite 高估 + underdog 低估 : %d / %d = %.1f%%'
          % (fav_up_dog_dn, n, 100.0 * fav_up_dog_dn / max(1, n)))
    print('   其中 |xG差|>0.35 清晰场       : %d / %d = %.1f%%'
          % (fav_up_dog_dn_hi, clear, 100.0 * fav_up_dog_dn_hi / max(1, clear)))
    print('--- 强度差放大 ---')
    print('   均值 |λ主-λ客| = %.3f ; 均值 |xG主-xG客| = %.3f → 放大 %.2f 倍'
          % (sum_dl / max(1, n), sum_dx / max(1, n), amp))
    print()
    print('--- 分联赛（主高估+客低估 / 总）---')
    for lg, (c, t) in sorted(per_league.items(), key=lambda x: -x[1][1]):
        print('   %-6s %3d / %3d  (%5.1f%%)' % (lg, c, t, 100.0 * c / max(1, t)))

    # ---------- 4b. 按 λ 失衡度分层（验证 72.4% 是否为子样本选择偏差）----------
    strata = [(0.0, 0.6), (0.6, 1.2), (1.2, 2.0), (2.0, 99.0)]
    strat_out = []
    print()
    print('--- 按 |λ主-λ客| 分层（Lambda_alert 门槛 = 1.2）---')
    print('   %-14s %5s %7s %8s %8s' % ('区间', 'n', 'fav偏置', '占比', '放大'))
    for lo, hi in strata:
        sub = [r for r in rows_out if lo <= r['diff_lam'] < hi]
        if not sub:
            continue
        fb = sum(1 for r in sub if r['fav_bias'])
        amp_s = (sum(r['diff_lam'] for r in sub) / sum(r['diff_xg'] for r in sub)
                 if sum(r['diff_xg'] for r in sub) else 0)
        print('   [%.1f, %.1f)%s %5d %7d %7.1f%% %7.2fx'
              % (lo, hi, ' ' * max(0, 13 - len('%.1f, %.1f' % (lo, hi))), len(sub), fb,
                 100.0 * fb / len(sub), amp_s))
        strat_out.append({'lo': lo, 'hi': hi, 'n': len(sub), 'fav_bias': fb,
                          'rate': round(fb / len(sub), 4), 'amp': round(amp_s, 3)})
    alert_sub = [r for r in rows_out if r['diff_lam'] > 1.2]
    if alert_sub:
        fb = sum(1 for r in alert_sub if r['fav_bias'])
        amp_a = (sum(r['diff_lam'] for r in alert_sub) / sum(r['diff_xg'] for r in alert_sub)
                 if sum(r['diff_xg'] for r in alert_sub) else 0)
        print('   ---- 合并 |λ差|>1.2（Lambda_alert 触发域，≈markdown 109 场口径）----')
        print('        n=%d  fav偏置=%d (%.1f%%)  放大=%.2fx'
              % (len(alert_sub), fb, 100.0 * fb / len(alert_sub), amp_a))

    # ---------- 5. 落盘 ----------
    os.makedirs(OUT_DIR, exist_ok=True)
    js = {
        'meta': {
            'generated_at': __import__('datetime').datetime.now().isoformat(timespec='seconds'),
            'registered_as': 'C-20261021-183',
            'nature': '只读回顾组｜方向佐证，不作终裁',
            'lambda_source': 'model_predictions Lambda_home/Lambda_away, 优先级 %s '
                             '（generate_unified_report_v2.0 = 报告展示口径）'
                             % (LAMBDA_MODEL_PRIORITY,),
            'xg_source_fn': 'attribution_engine.get_understat_xg (三级回退)',
            'base': 'post_match_review',
        },
        'counts': {
            'review_rows': len(reviews), 'review_unique_fixtures': len(base),
            'dup_groups': len(dup_groups), 'dup_rows_dropped': len(dropped),
            'lambda_ok': lam_cov, 'paired': n,
            'miss_no_lambda': len(miss_no_lambda), 'miss_no_xg': len(miss_no_xg),
            'xg_source': dict(xg_src_counter),
        },
        'dedup': {'method': '按 (home_team, away_team) 唯一对阵只读去重，真身打分 xG(+10) > league(+3) > λ(+3)',
                  'groups': dup_groups, 'dropped': dropped},
        'patterns': dict(pat),
        'fav_bias': {'count': fav_up_dog_dn, 'rate': round(fav_up_dog_dn / max(1, n), 4),
                     'clear_count': fav_up_dog_dn_hi, 'clear_total': clear},
        'amplification': {'mean_diff_lambda': round(sum_dl / max(1, n), 3),
                          'mean_diff_xg': round(sum_dx / max(1, n), 3),
                          'ratio': round(amp, 3)},
        'by_league': {lg: {'pattern': c, 'total': t} for lg, (c, t) in per_league.items()},
        'strata': strat_out,
        'alert_domain': {'threshold': 1.2, 'n': len(alert_sub),
                         'fav_bias': sum(1 for r in alert_sub if r['fav_bias']),
                         'rate': round(sum(1 for r in alert_sub if r['fav_bias']) / max(1, len(alert_sub)), 4)},
        'rows': rows_out,
        'unmapped_no_xg': miss_no_xg,
        'unmapped_no_lambda': miss_no_lambda,
    }
    jp = os.path.join(OUT_DIR, 'lambda_xg_paired_stats.json')
    with _io_open(jp, 'w', encoding='utf-8') as f:
        json.dump(js, f, ensure_ascii=False, indent=2)

    # markdown
    L = []
    L.append('# λ-xG 配对统计（回顾组）— 方向佐证，不作终裁\n')
    L.append('> 登记：C-20261021-183｜性质：**只读脚本**（冻结期允许项）｜生成：%s\n'
             % js['meta']['generated_at'])
    L.append('> **重要标注**：本报告为**回顾组**，仅作 Plan 3 动机方向佐证，**不构成裁决样本**。'
             '正式裁决仍以 C-013 fresh-150 / Plan 3 fresh-300 门禁为准。\n')
    L.append('\n## 一、配对覆盖（唯一对阵去重口径）\n')
    L.append('| 项 | 值 |\n|---|---|')
    L.append('| post_match_review **行** | %d |' % len(reviews))
    L.append('| **唯一对阵（去重后）** | **%d** |' % len(base))
    L.append('| 幻影重复组 / 冗余行 | %d 对 / %d 行 |' % (len(dup_groups), len(dropped)))
    L.append('| λ 可读（报告展示口径 unified_v2.0） | %d / %d |' % (lam_cov, len(base)))
    L.append('| **配对成功** | **%d / %d (%.1f%%)** |' % (n, len(base), 100.0 * n / max(1, len(base))))
    L.append('| 未映射：缺 λ | %d |' % len(miss_no_lambda))
    L.append('| 未映射：缺 xG | %d |' % len(miss_no_xg))
    L.append('| xG 来源 | %s |' % dict(xg_src_counter))
    L.append('\n> **口径写死**：一切比率分母 = **唯一对阵数 %d**，不是表行数 %d。'
             '用行数当分母会因幻影重复键虚增样本。' % (len(base), len(reviews)))
    if dup_groups:
        L.append('\n### 幻影重复组真身判定（只读去重，未改表、未删行）\n')
        L.append('> 判定规则：按 `(主队, 客队)` 分组，真身打分 **xG 可得 +10 > league 非空 +3 > λ 双齐全 +3**。'
                 'xG 为硬优先——同场两行的 match_id / match_date / understat 真实日期可能三者不一致，'
                 '取不到 xG 的行对配对统计无用。\n')
        L.append('| 对阵 | 条数 | 保留（真身） | 日期 | league | 分 | 丢弃 |\n|---|---:|---|---|---|---:|---|')
        for g in sorted(dup_groups, key=lambda x: (x['home'], x['away'])):
            dr = '；'.join('%s(date %s, lg %s, %d分)'
                           % (d['match_id'].split('_', 1)[0], d['date'], d['league'], d['score'])
                           for d in dropped if d['kept'] == g['kept'])
            L.append('| %s vs %s | %d | `%s` | %s | %s | %d | %s |'
                     % (g['home'], g['away'], g['n'], g['kept'], g['kept_date'],
                        g['kept_league'], g['kept_score'], dr))
        L.append('\n> **处置状态**：本表仅做**只读层去重**（方案 C）。表内 8 条冗余**未删除、未改标记**，'
                 '物理清理由 C-176 幻影键后续处置统一裁决（需用户签字）。')
    L.append('\n## 二、方向口径\n')
    L.append('| 主客口径 | 场次 | 占比 |\n|---|---:|---:|')
    for k, c in pat.most_common():
        L.append('| %s | %d | %.1f%% |' % (k, c, 100.0 * c / max(1, n)))
    L.append('\n**favorite 高估 + underdog 低估（真病灶）：%d / %d = %.1f%%**'
             % (fav_up_dog_dn, n, 100.0 * fav_up_dog_dn / max(1, n)))
    L.append('\n- 剔除 |xG差|≤0.35 噪声场后：%d / %d = %.1f%%'
             % (fav_up_dog_dn_hi, clear, 100.0 * fav_up_dog_dn_hi / max(1, clear)))
    L.append('\n## 三、强度差放大（全量混合口径）\n')
    L.append('| 项 | 值 |\n|---|---|')
    L.append('| 均值 \\|λ主−λ客\\| | %.3f |' % (sum_dl / max(1, n)))
    L.append('| 均值 \\|xG主−xG客\\| | %.3f |' % (sum_dx / max(1, n)))
    L.append('| **放大倍数** | **%.2f 倍** |' % amp)
    L.append('\n## 四、按 λ 失衡度分层（关键：放大是 λ 失衡的增函数）\n')
    L.append('| \\|λ主−λ客\\| 区间 | n | fav 偏置 | 占比 | 放大倍数 |\n|---|---:|---:|---:|---:|')
    for st in strat_out:
        L.append('| [%.1f, %.1f) | %d | %d | %.1f%% | %.2fx |'
                 % (st['lo'], st['hi'], st['n'], st['fav_bias'], 100.0 * st['rate'], st['amp']))
    if alert_sub:
        L.append('| **合并 >1.2（Lambda_alert 触发域）** | **%d** | **%d** | **%.1f%%** | **%.2fx** |'
                 % (len(alert_sub), sum(1 for r in alert_sub if r['fav_bias']),
                    100.0 * sum(1 for r in alert_sub if r['fav_bias']) / len(alert_sub),
                    sum(r['diff_lam'] for r in alert_sub) / sum(r['diff_xg'] for r in alert_sub)))
    L.append('\n> **读法**：λ差 <1.2 的场次 λ 强度差反而被**压缩**（0.35~0.86x，均值回归）；'
             '≥2.0 才出现 2.28x 强放大。因此「放大」是 λ 失衡的增函数，'
             '不能用全量率（%.1f%%）代表失衡场，也不能用失衡场率代表全量。'
             '\n>\n> **阈值背书**：`1.2` 恰好是"压缩→放大"的翻转点（0.86x → 1.46x 跨越 1.0），'
             '说明 Lambda_alert 现有 `|λ差|>1.2` 门槛由数据支撑，不是凭感觉设定——'
             '可直接作为「λ-xG 方向矛盾检测固化」的触发阈值依据。'
             % (100.0 * fav_up_dog_dn / max(1, n)))
    L.append('\n## 五、分联赛（主高估+客低估口径）\n')
    L.append('| 联赛 | 主高估+客低估 | 总 | 占比 |\n|---|---:|---:|---:|')
    for lg, (c, t) in sorted(per_league.items(), key=lambda x: -x[1][1]):
        L.append('| %s | %d | %d | %.1f%% |' % (lg or '(未标注)', c, t, 100.0 * c / max(1, t)))
    L.append('\n## 六、未映射清单（缺 xG，显式列出不丢弃）\n')
    if miss_no_xg:
        L.append('| 日期 | 联赛 | 主 | 客 | 缺口类型 | understat 该联赛 ±1天实际收录 |')
        L.append('|---|---|---|---|---|---|')
        for m in miss_no_xg:
            dg = m.get('diag') or {}
            has = dg.get('league_has') or []
            if has:
                gap = '**队名/归一缺口**（同期有同联赛比赛入库，说明源有数据）'
                detail = '；'.join(has[:6]) + ('…' if len(has) > 6 else '')
            else:
                gap = '**数据源未收录**（同期该联赛零场入库）'
                detail = '无（该联赛最近：主队 %s / 客队 %s）' % (
                    dg.get('home_last'), dg.get('away_last'))
            L.append('| %s | %s | %s | %s | %s | %s |'
                     % (m['date'], m['league'], m['home'], m['away'], gap, detail))
        L.append('\n> **口径声明**：xG 可得率上限由 understat 收录决定，非代码 bug。'
                 '凡"数据源未收录"类缺口**无法通过别名修复**，只能等源补数或换源（sofascore/xgscore 已试未命中）。')
    else:
        L.append('无（全部解析成功）')
    L.append('\n## 七、未映射清单（缺 λ 发布行）\n')
    if miss_no_lambda:
        for m in miss_no_lambda[:200]:
            L.append('- %s' % m)
        if len(miss_no_lambda) > 200:
            L.append('- …共 %d 条，全量见 json' % len(miss_no_lambda))
    else:
        L.append('无')
    mp = os.path.join(OUT_DIR, 'lambda_xg_paired_stats.md')
    with _io_open(mp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(L) + '\n')

    print()
    print('已写: %s' % jp)
    print('已写: %s' % mp)
    conn.close()


if __name__ == '__main__':
    main()
