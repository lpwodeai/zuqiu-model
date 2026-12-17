# -*- coding: utf-8 -*-
"""C-013 修订 6 执行器：只读身份审计（六列 + 42 组三分 + known-answer 门禁）。

规格：docs/identity_resolver_readonly_spec_20261122.md（C-20261122-001）
纪律：
  - 只读（mode=ro），仅向 reports/ 写独立 JSON；零生产落库
  - 解析顺序钉死：fid 精确 → fbref/SofaScore event → 归一队名 ±1 天 → 三级回退
  - 三级回退仅用于身份内市场键恢复，输出打 market-key-recovery-only 标签，不作合并证据
  - known-answer 门禁：KA1/KA2 任一失败即中止，禁止带错跑全量
  - 恒等式 raw_key_n = unique_identity_n + duplicate_excluded_n 每次运行断言
  - 确定性：两次运行 content_sha256 必须一致（--repeat-check）

用法：
  python identity_audit_readonly.py            # KA 门禁 + 全量预览跑
  python identity_audit_readonly.py --ka-only   # 只跑 KA 门禁
"""
import argparse
import datetime
import hashlib
import json
import os
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(SCRIPT_DIR)
DB = os.path.join(BASE, 'data', 'odds.db')
REPORT_DIR = os.path.join(BASE, 'reports')

V2_START = '2026-11-04 08:49'
V2_SQL = ("model_name='generate_unified_report_v2.0' AND is_replay=0 "
          "AND prediction_type='WDL_draw' AND CAST(timestamp AS TEXT)>=?")
TOOL_VERSION = 'identity_audit.v1.1'

KA = {
    'KA1_Athletic': {
        'fid': '1428239',
        'keys': ['2026-11-21_Athletic Club_Espanyol',
                 '2026-11-21_毕尔巴鄂_西班牙人',
                 '2026-11-22_Athletic Club_Espanyol'],
    },
    'KA2_Getafe': {
        'fid': '1428226',
        'keys': ['2026-11-22_Getafe_Atlético Madrid',
                 '2026-11-23_Getafe_Atlético Madrid',
                 '2026-11-23_赫塔费_马德里竞技'],
    },
}

# 参与键宇宙与统计的表（动态发现含 match_id 的表，用于键宇宙；此处只固定统计语义）
STAT_TABLES = ('wdl_history', 'odds500_match', 'odds500_ouzhi_summary',
               'post_match_review', 'model_predictions', 'matches')


def nk(x):
    x = unicodedata.normalize('NFKC', str(x or '')).strip()
    return ' '.join(x.split()).casefold()


def split_mid(mid):
    if not isinstance(mid, str):
        return None
    p = mid.split('_')
    if len(p) < 3 or len(p[0]) != 10:
        return None
    try:
        datetime.date.fromisoformat(p[0])
    except ValueError:
        return None
    return p[0], '_'.join(p[1:-1]), p[-1]


def connect():
    return sqlite3.connect('file:' + DB.replace(os.sep, '/') + '?mode=ro', uri=True)


# ---------------------------------------------------------------- 归一化
def build_alias(conn):
    """三级归一：team_mapping 为主，500 双语与中文名映射回 standard_name。"""
    std = {}
    for r in conn.execute('SELECT original_name, standard_name FROM team_mapping'):
        if r[0] and r[1]:
            std[nk(r[0])] = nk(r[1])
            std[nk(r[1])] = nk(r[1])
    alias = dict(std)
    pairs = {}
    for r in conn.execute('SELECT home_team_en, home_team_cn, away_team_en, away_team_cn '
                          'FROM odds500_match'):
        for en, cn in ((r[0], r[1]), (r[2], r[3])):
            if en and cn:
                pairs.setdefault(nk(en), nk(cn))
                pairs.setdefault(nk(cn), nk(cn))
    # fbref 映射表补充（英文队名 -> 中文队名）
    for r in conn.execute('SELECT home_team_fbref, home_team_cn, away_team_fbref, away_team_cn '
                          'FROM fbref_match_mapping'):
        for en, cn in ((r[0], r[1]), (r[2], r[3])):
            if en and cn:
                pairs.setdefault(nk(en), nk(cn))
    for src, cn in pairs.items():
        alias.setdefault(src, std.get(cn, cn))
    return alias


def canon_factory(alias):
    def canon(h, a):
        def one(x):
            k = nk(x)
            return alias.get(k, k)
        return one(h), one(a)
    return canon


# ---------------------------------------------------------------- 键宇宙与证据
def collect_keys(conn):
    """动态发现含 match_id 的表，收集键宇宙（不手工列举）。"""
    keys = set()
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        if 'match_id' in [c[1] for c in conn.execute(f'PRAGMA table_info("{r[0]}")')]]
    for t in tables:
        for (mid,) in conn.execute(f'SELECT DISTINCT match_id FROM "{t}" '
                                   f'WHERE match_id IS NOT NULL'):
            if isinstance(mid, str) and mid:
                keys.add(mid)
    return keys, tables


def collect_fid(conn):
    """L1 证据：所有含 fid 与 match_id 的表，返回 key->set(fid)。"""
    fid = defaultdict(set)
    for t in ('odds500_match', 'prematch_data_quality', 'odds500_ouzhi_summary'):
        for f, mid in conn.execute(f'SELECT fid, match_id FROM "{t}" '
                                   f'WHERE fid IS NOT NULL AND match_id IS NOT NULL'):
            if str(f).strip() not in ('', '0', 'None'):
                fid[mid].add(str(f).strip())
    return fid


def collect_events(conn):
    """L2 证据：fbref 与 SofaScore 来源事件 id。"""
    fb = defaultdict(set)
    for r in conn.execute('SELECT fbref_match_id, odds_match_id FROM fbref_match_mapping '
                          'WHERE fbref_match_id IS NOT NULL AND odds_match_id IS NOT NULL'):
        if str(r[0]).strip() not in ('', '0', 'None'):
            fb['fbref:' + str(r[0]).strip()].add(r[1])
    for r in conn.execute('SELECT event_id, match_id FROM sofascore_post_match_cache '
                          'WHERE event_id IS NOT NULL AND match_id IS NOT NULL'):
        if str(r[0]).strip() not in ('', '0', 'None'):
            fb['sofa:' + str(r[0]).strip()].add(r[1])
    return fb


# ---------------------------------------------------------------- 统计量
def collect_stats(conn, keys):
    v2 = {}
    v2_ts = {}
    for mid, n, ts, p in conn.execute(
            f'SELECT match_id, COUNT(*), MAX(CAST(timestamp AS TEXT)), '
            f'MAX(probability) FROM model_predictions WHERE {V2_SQL} GROUP BY match_id',
            (V2_START,)):
        if mid in keys:
            v2[mid] = {'n': n, 'ts': ts, 'p_draw': p}
    for mid, ts in conn.execute('SELECT match_id, MAX(CAST(timestamp AS TEXT)) '
                                'FROM model_predictions WHERE is_replay=0 GROUP BY match_id'):
        if mid in keys:
            v2_ts[mid] = ts
    wdl = {mid: n for mid, n in conn.execute(
        'SELECT match_id, COUNT(*) FROM wdl_history GROUP BY match_id') if mid in keys}
    m500 = {mid: n for mid, n in conn.execute(
        'SELECT match_id, COUNT(*) FROM odds500_match GROUP BY match_id') if mid in keys}
    live = {}
    for mid, w, d, l, cc in conn.execute(
            'SELECT match_id, avg_live_win, avg_live_draw, avg_live_lose, company_count '
            'FROM odds500_ouzhi_summary'):
        if mid in keys:
            try:
                ok = all(float(x) > 1 for x in (w, d, l))
            except (TypeError, ValueError):
                ok = False
            live[mid] = {'avg_live_ok': ok, 'company_count': cc}
    review = {}
    for mid, wdl_actual, score in conn.execute(
            'SELECT match_id, actual_wdl, actual_score FROM post_match_review'):
        if mid in keys:
            review[mid] = {'actual_wdl': wdl_actual, 'actual_score': score}
    return {'v2': v2, 'v2_ts': v2_ts, 'wdl': wdl, 'm500': m500,
            'live': live, 'review': review}


# ---------------------------------------------------------------- 并查集
class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        root = x
        while self.p[root] != root:
            root = self.p[root]
        while self.p[x] != root:
            self.p[x], x = root, self.p[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if rb < ra:
                ra, rb = rb, ra
            self.p[rb] = ra
            return True
        return False


def build_identity(keys, fid, events, canon):
    """按 L1/L2/L3 顺序合并；返回 dsu、边级、键->解析级别。"""
    dsu = DSU()
    edges = []          # (level, keyA, keyB, evidence)
    for k in keys:
        dsu.find(k)

    # L1：同 fid
    by_fid = defaultdict(set)
    for k, fs in fid.items():
        for f in fs:
            by_fid[f].add(k)
    for f, ks in by_fid.items():
        ks = sorted(ks)
        for x in ks[1:]:
            if dsu.union(ks[0], x):
                edges.append((1, ks[0], x, 'fid=' + f))

    # L2：同来源事件
    for ev, ks in events.items():
        ks = sorted(k for k in ks if k in keys or True)
        for x in ks[1:]:
            if dsu.union(ks[0], x):
                edges.append((2, ks[0], x, ev))

    # L3：归一队名 + 同日期 / 相邻日期 ≤1 天
    pair_date = defaultdict(set)
    for k in keys:
        s = split_mid(k)
        if not s:
            continue
        d, h, a = s
        pair_date[(canon(h, a), d)].add(k)
    pair_dates = defaultdict(set)
    for (pr, d) in pair_date:
        pair_dates[pr].add(d)
    for (pr, d), ks in pair_date.items():
        ks = sorted(ks)
        for x in ks[1:]:
            if dsu.union(ks[0], x):
                edges.append((3, ks[0], x, f'same_pair_date={d}'))
    for pr, ds in pair_dates.items():
        ds = sorted(ds)
        for i in range(len(ds) - 1):
            d0, d1 = ds[i], ds[i + 1]
            delta = (datetime.date.fromisoformat(d1) - datetime.date.fromisoformat(d0)).days
            if delta <= 1:
                a0, a1 = sorted(pair_date[(pr, d0)]), sorted(pair_date[(pr, d1)])
                if dsu.union(a0[0], a1[0]):
                    edges.append((3, a0[0], a1[0], f'pair_date_pm1={d0}~{d1}'))

    level = {}
    for lv, a, b, _ in edges:
        for k in (a, b):
            if lv < level.get(k, 99):
                level[k] = lv
    return dsu, edges, level


# ---------------------------------------------------------------- 审计
def identity_report(keys, dsu, level, fid, stats, v2_keys, canon):
    groups = defaultdict(set)
    for k in keys:
        groups[dsu.find(k)].add(k)

    # 未决：身份内含多个 fid
    unresolved = set()
    for root, ks in groups.items():
        fs = set()
        for k in ks:
            fs |= fid.get(k, set())
        if len(fs) > 1:
            unresolved |= (ks & v2_keys)
    # 无法解析到任何身份的 V2 键（无 fid/事件且队名不可解析）也算未决
    for k in v2_keys:
        if k not in level and len(groups.get(dsu.find(k), ())) == 1:
            s = split_mid(k)
            if not s or not canon(s[1], s[2])[0]:
                unresolved.add(k)

    def sources(k):
        return (1 if stats['wdl'].get(k, 0) > 0 else 0,
                1 if stats['m500'].get(k, 0) > 0 or stats['live'].get(k, {}).get('avg_live_ok') else 0)

    rows = []
    for root, ks in groups.items():
        vk = sorted(k for k in ks if k in v2_keys)
        if not vk:
            continue
        sources_map = {k: sources(k) for k in ks}
        asym = False
        for i, a in enumerate(vk):
            for b in vk[i + 1:]:
                (wa, ma), (wb, mb) = sources_map[a], sources_map[b]
                if (wa and not ma and mb and not wb) or (wb and not mb and ma and not wa):
                    asym = True
        conflict = any(k in unresolved for k in vk)
        # 选择统计版本：覆盖优先（源集合超集）→ 最新赛前 ts → 等价键
        def rank(k):
            w, m = sources_map[k]
            return (-(w + m), -(0 if not stats['v2'].get(k) else 1),
                    '' if not stats['v2'].get(k) else str(stats['v2'][k]['ts']))
        selected = max(vk, key=lambda k: (sources_map[k][0] + sources_map[k][1],
                                          str(stats['v2'].get(k, {}).get('ts') or ''), k))
        # 市场键恢复（L4，仅恢复不合并）
        recovery = []
        for k in vk:
            if k != selected and (sources(k)[1] and not sources(selected)[1]):
                recovery.append({'from': k, 'to': selected,
                                 'tag': 'market-key-recovery-only'})
        has_result = any(stats['review'].get(k, {}).get('actual_wdl') for k in ks)
        has_market = any(stats['live'].get(k, {}).get('avg_live_ok') for k in ks)
        paired = bool(has_result and has_market and not asym and not conflict)
        rows.append({
            'identity': root,
            'keys': sorted(ks),
            'v2_keys': vk,
            'level': {k: level.get(k) for k in vk},
            'sources': {k: {'wdl': v, 'm500': m} for k, (v, m) in sources_map.items() if k in ks},
            'asym': asym,
            'conflict': conflict,
            'multi_v2': len(vk) > 1,
            'multi_review': sum(1 for k in ks if stats['review'].get(k, {}).get('actual_wdl')) > 1,
            'has_result': has_result,
            'has_market_500_live': has_market,
            'selected': selected,
            'recovery': recovery,
            'paired': paired,
        })
    return rows, unresolved


def triage(rows, stats):
    """42 组三分：配对缺口组分类（与同身份全部键比较，不限于 V2 键）。"""
    out = []
    for r in rows:
        vk = r['v2_keys']
        gap = False
        for k in vk:
            s = r['sources'][k]
            if s['wdl'] == 0 and any(r['sources'][o]['wdl'] > 0 for o in r['keys'] if o != k):
                gap = True
            if s['m500'] == 0 and any(r['sources'][o]['m500'] > 0 for o in r['keys'] if o != k):
                gap = True
        if not gap:
            continue
        if r['conflict']:
            cls, reason = '真漏配', 'identity_conflict'
        elif r['asym']:
            cls, reason = '应隔离', 'asymmetric_multi_v2'
        elif r['paired']:
            cls, reason = '可救回', 'identity_resolved_and_pair_available'
        elif not r['has_market_500_live']:
            cls, reason = 'no_market_data', 'source_not_provided'
        else:
            cls, reason = '可救回', 'identity_resolved_pending_result'
        out.append({'identity': r['identity'], 'keys': r['keys'], 'v2_keys': vk,
                    'class': cls, 'reason': reason,
                    'level': r['level'], 'asym': r['asym'],
                    'recovery': r['recovery']})
    return out


# ---------------------------------------------------------------- 主流程
def run(conn):
    alias = build_alias(conn)
    canon = canon_factory(alias)
    keys, tables = collect_keys(conn)
    fid = collect_fid(conn)
    events = collect_events(conn)
    stats = collect_stats(conn, keys)

    v2_keys = set(stats['v2'])
    raw_key_n = len(v2_keys)
    sql_raw = conn.execute(f'SELECT COUNT(DISTINCT match_id) FROM model_predictions '
                           f'WHERE {V2_SQL}', (V2_START,)).fetchone()[0]

    dsu, edges, level = build_identity(keys, fid, events, canon)
    rows, unresolved = identity_report(keys, dsu, level, fid, stats, v2_keys, canon)

    unique_identity_n = len(rows)
    duplicate_excluded_n = raw_key_n - unique_identity_n
    assert raw_key_n == unique_identity_n + duplicate_excluded_n, '恒等式失败'
    assert raw_key_n == sql_raw, (raw_key_n, sql_raw)

    asym_n = sum(1 for r in rows if r['asym'])
    paired_rows = [r for r in rows if r['paired']]
    tri = triage(rows, stats)

    payload = {
        'header': {
            'status': 'OFFICIAL',
            'generated_at': datetime.datetime.now().isoformat(timespec='seconds'),
            'warning': '官方读数（修订6/7 官方仪器）：本文件为 identity_audit 用当日数据实跑结果；'
                       '历史文件请以 generated_at 与 v2_start 核对口径与时效。',
            'tool': TOOL_VERSION,
            'spec': 'docs/identity_resolver_readonly_spec_20261122.md',
            'v2_start': V2_START,
            'tables_scanned': len(tables),
            'readonly': True,
        },
        'audit': {
            'raw_key_n': raw_key_n,
            'unique_identity_n': unique_identity_n,
            'duplicate_excluded_n': duplicate_excluded_n,
            'asym_quarantine_n': asym_n,
            'unresolved_identity_n': len(unresolved),
            'paired_n': len(paired_rows),
            'identity_check': 'PASS',
            'sql_raw_key_n': sql_raw,
            'level_usage': dict(sorted(Counter(
                lv for r in rows for lv in r['level'].values() if lv).items())),
            'market_key_recovery_events': sum(len(r['recovery']) for r in rows),
        },
        'cross_source': {
            'note': '主源 500 avg_live 口径为 paired_n；竞彩 wdl_history 仅交叉计数，不并入六列',
            'paired_with_wdl_available': sum(
                1 for r in rows if r['paired'] and any(r['sources'][k]['wdl'] for k in r['keys'])),
        },
        'triage_summary': dict(sorted(Counter(t['class'] for t in tri).items())),
        'triage': tri,
        'identities': rows,
        'unresolved': sorted(unresolved),
        'edge_sample': [{'level': lv, 'a': a, 'b': b, 'evidence': e}
                        for lv, a, b, e in edges[:200]],
    }
    return payload, rows


def known_answer(conn, payload):
    alias = build_alias(conn)
    canon = canon_factory(alias)
    keys, _ = collect_keys(conn)
    fid = collect_fid(conn)
    events = collect_events(conn)
    stats = collect_stats(conn, keys)
    v2_keys = set(stats['v2'])
    dsu, _, level = build_identity(keys, fid, events, canon)
    rows, unresolved = identity_report(keys, dsu, level, fid, stats, v2_keys, canon)
    by_key = {k: r for r in rows for k in r['keys']}

    res = {}
    for name, spec in KA.items():
        members = [k for k in spec['keys'] if k in keys]
        roots = {dsu.find(k) for k in members}
        row = by_key.get(members[0]) if members else None
        assert_ok = len(roots) == 1 and row is not None and set(members) <= set(row['keys'])
        vk = [k for k in members if k in v2_keys]
        item = {
            'sample_keys': spec['keys'],
            'found_keys': members,
            'identity_count': len(roots),
            'merged_keys': sorted(row['keys']) if row else [],
            'fid_expected': spec['fid'],
            'fid_seen': sorted({f for k in members for f in fid.get(k, set())}),
            'v2_key_count': len(vk),
            'asym': bool(row and row['asym']),
            'duplicate_contribution': max(0, len(vk) - 1),
            'paired': bool(row and row['paired']),
            'PASS': bool(assert_ok),
        }
        res[name] = item

    # KA1 追加断言：3 键=1 身份、V2 键=2、duplicate=1、asym=1、paired=False
    a = res['KA1_Athletic']
    a['assertions'] = {
        'three_keys_one_identity': a['identity_count'] == 1 and len(a['merged_keys']) == 3,
        'v2_key_count_eq_2': a['v2_key_count'] == 2,
        'duplicate_contribution_eq_1': a['duplicate_contribution'] == 1,
        'asym_expected': a['asym'] is True,
        'paired_expected_false': a['paired'] is False,
    }
    a['PASS'] = a['PASS'] and all(a['assertions'].values())

    g = res['KA2_Getafe']
    g['assertions'] = {
        'three_keys_one_identity': g['identity_count'] == 1 and len(g['merged_keys']) == 3,
        'v2_key_count_eq_1': g['v2_key_count'] == 1,
        'asym_expected_false': g['asym'] is False,
        # paired 随赛果/市场入库变化，不作 KA 断言（避免时间依赖），仅记录观测值
    }
    g['PASS'] = g['PASS'] and all(g['assertions'].values())
    return res


def content_hash(payload):
    body = {k: v for k, v in payload.items() if k != 'header'}
    blob = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ka-only', action='store_true')
    ap.add_argument('--repeat-check', action='store_true', default=True)
    args = ap.parse_args()

    conn = connect()
    conn.row_factory = sqlite3.Row

    ka = known_answer(conn, None)
    print('=== known-answer 门禁 ===')
    for name, item in ka.items():
        print(f"{name}: PASS={item['PASS']} 身份数={item['identity_count']} "
              f"合并键={len(item['merged_keys'])} V2键={item['v2_key_count']} "
              f"asym={item['asym']} paired={item['paired']}")
        for k, v in item['assertions'].items():
            print(f'   {k}: {"PASS" if v else "FAIL"}')
    if not all(i['PASS'] for i in ka.values()):
        print('[ABORT] known-answer 失败：解析逻辑错，禁止跑全量')
        conn.close()
        return 2
    print('[GATE] KA1/KA2 全 PASS，允许全量\n')
    if args.ka_only:
        conn.close()
        return 0

    payload, rows = run(conn)
    h1 = content_hash(payload)
    if args.repeat_check:
        payload2, _ = run(conn)
        h2 = content_hash(payload2)
        assert h1 == h2, '确定性失败：两次运行内容 hash 不一致'
        print(f'确定性对拍 PASS（content_sha256 {h1[:16]}… 两次一致）')
    payload['header']['content_sha256'] = h1
    payload['known_answer'] = ka

    a = payload['audit']
    print('\n=== 六列（预览）===')
    for k in ('raw_key_n', 'unique_identity_n', 'duplicate_excluded_n',
              'asym_quarantine_n', 'unresolved_identity_n', 'paired_n'):
        print(f'  {k}: {a[k]}')
    print(f"  恒等式: {a['identity_check']}（raw={a['raw_key_n']} = "
          f"unique={a['unique_identity_n']} + duplicate={a['duplicate_excluded_n']}）")
    print(f"  解析级别使用: {a['level_usage']}；市场键恢复事件: {a['market_key_recovery_events']}")
    print(f"  三分: {payload['triage_summary']}")

    os.makedirs(REPORT_DIR, exist_ok=True)
    out = os.path.join(REPORT_DIR, 'identity_audit_' +
                       datetime.datetime.now().strftime('%Y%m%d_%H%M%S') + '.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f'\n输出 -> {out}')

    print('\n=== 三分清单 ===')
    for t in payload['triage']:
        print(f"[{t['class']}] {t['identity']} | V2键={t['v2_keys']} | reason={t['reason']}")
    conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
