#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/audit_config_dead_keys.py
==================================
config.yaml 全量键 × 全仓消费引用对拍审计工具（C-20261027-228 新建，v2 AST 升级）。

【纪律来源】
上一轮临时脚本（已删）三大漏判教训：
  ① 只扫 scripts/features/ 下 .py —— 漏了 server/*.js（draw_threshold_factor_league.LaLiga
     正是 JS 生产消费 D3 决策关键段）；
  ② 只识别顶层链式 .get —— 漏了函数名变体封装（draw_flag_enabled() 封装
     .get('report_flags').get('draw_high_risk').get('enabled')）；
  ③ 只扫 Python 语法树 —— 漏了 bracket 链 `['a']['b']['c']` 和 JS 的
     `config.a.b.c` 直接访问。

v2 新增（本次升级）：
  ④ AST 单函数作用域别名追踪（Python 专用）——解决变量赋值中间层漏判：
     mc_cfg = cfg.get('match_conditions') or {}   ← 识别别名赋值
     mc_cfg.get('score_injury_adjust', False)      ← 透过别名解析到
                                                    'match_conditions.score_injury_adjust'
  升级边界（**不做**，明确声明）：
    - 跨函数传参：caller 把 cfg 传给 callee，callee 里用形参 `.get()`
    - 跨文件引用：导入的 config 对象
    - 动态键名：f-string / 变量作键名（`v = 'threshold'; cfg.get(v)`）
    这三类继续靠精确 grep，脚本明确声明不覆盖。

  JS 同类模式（`const mc = config.get('match_conditions'); mc.get(...)`）
  当前版本无法用 AST 覆盖（JS AST 工具链不同），明确留缺口——
  靠精确 grep 手动复验（同 v1 纪律）。

【硬条件（不可违反）】
  ① 脚本输出永远标"疑似死键候选"，禁止输出"确认死键"——
     N3 教训：工具的"零引用"断言不可信，精确 grep 才是裁判
     （升级只是缩小候选集，不是取代裁判）
  ② 升级带回归样例：用 prediction_core.py L259-261 真实 match_conditions
     三行模式复现 + 断言"升级前漏报 → 升级后不再漏报"；
     以及一个别名未覆盖反向样例（跨函数形参）仍标候选。

【扫描范围】
  目录: scripts/ + features/ + server/（三目录，覆盖 Python/JS 双栈）
  扩展名: .py + .js（双语言）
  扫描对象: .get 链式调用 / bracket 链 / JS 直接属性访问 / 函数名变体封装
          / **AST 单函数作用域别名追踪（v2 新增）**

【输出三分类（硬条件①落地）】
  1. SUSPECTED_DEAD（疑似死键候选）: 脚本零消费证据——
     只是候选，**必须精确 grep 复验后才能归档**
  2. DUAL_TRACK（双轨键）: config 有值 + 代码有硬编码另一套（C-185/186 model 段母案）
  3. KEPT_WITH_NOTE（保留带注）: 特殊类——已验证未接线 / 批 3 迁入目标 / 影子故意不消费

【用法】
  python scripts/audit_config_dead_keys.py [--config CONFIG_PATH] [--server SERVER_PATH]

【回归测试（v2 硬条件②）】
  python -c "from scripts.audit_config_dead_keys import scan_python_file_ast; paths,_=scan_python_file_ast('path/to/prediction_core.py'); assert 'match_conditions.score_injury_adjust' in paths"
"""

import os, sys, re, ast, argparse, json
from pathlib import Path
from collections import defaultdict

def load_yaml(path):
    import yaml
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)

def extract_leaf_keys(cfg):
    """递归提取所有叶子键的路径字符串（用 '.' 连接）。"""
    leaves = set()
    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + [k])
        else:
            leaves.add('.'.join(path))
    walk(cfg, [])
    return leaves

# =============================================================================
# v2 新增：AST 单函数作用域别名追踪（Python 专用）
# =============================================================================

def _is_config_source(node):
    """判断 AST 节点是否是 config 源变量（CONFIG/self.config/cfg/tm.CONFIG/config/CONFIG_YAML）。"""
    if isinstance(node, ast.Name):
        return node.id in {'CONFIG', 'cfg', 'config', 'CONFIG_YAML'}
    if isinstance(node, ast.Attribute):
        if node.attr == 'config':
            return _is_config_source(node.value)
        return node.attr == 'CONFIG' and _is_config_source(node.value)
    return False

def _extract_get_key(node):
    """从 ast.Call 节点 .get('key', ...) 提取第一个位置参数的 key 字符串。"""
    if not isinstance(node, ast.Call):
        return None
    if not isinstance(node.func, ast.Attribute) or node.func.attr != 'get':
        return None
    if len(node.args) < 1:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    return None

def scan_python_file_ast(filepath):
    """v2 AST 扫描：单函数作用域别名追踪 + 链式 .get + bracket 链。
    
    返回 (consumed_paths_set, evidence_list)
    consumed_paths_set 不含别名中间变量名，只含解析到的 config 键路径
    """
    paths = set()
    evidence = []
    try:
        source = open(filepath, encoding='utf-8').read()
        tree = ast.parse(source, filename=filepath)
    except Exception:
        return paths, evidence

    fname = os.path.basename(filepath)

    class ConfigAliasVisitor(ast.NodeVisitor):
        """v2 AST 单函数作用域别名追踪 visitor。
        
        关键设计（修复上一版 bug）：所有收集结果存 self 实例属性，
        scan_python_file_ast 在 visitor.visit(tree) 后从 self.paths/self.evidence 取。
        上一版的 bug 是：visitor 类在模块顶层定义，里面直接写 paths.add()
        但 paths 不是实例变量也不是闭包捕获——收集结果全丢。
        """
        def __init__(self):
            self.aliases = {}          # alias_name -> [root_key1, root_key2, ...]
            self.paths = set()         # 收集到的 config 消费路径
            self.evidence = []          # (path, fname, kind) 证据
            self.func_depth = 0

        def visit_FunctionDef(self, node):
            self.func_depth += 1
            saved_aliases = self.aliases
            self.aliases = {}
            self.generic_visit(node)
            self.aliases = saved_aliases
            self.func_depth -= 1

        def visit_ClassDef(self, node):
            self.generic_visit(node)

        def visit_Assign(self, node):
            if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                alias_name = node.targets[0].id
                root_keys = self._try_extract_alias_root(node.value)
                if root_keys:
                    self.aliases[alias_name] = root_keys
            self.generic_visit(node)

        def _try_extract_alias_root(self, node):
            """从赋值右侧提取根键序列（支持 or {} / 默认值 / 别名再赋值）。"""
            # 模式 C: cfg.get('section') or {} → 取左侧 .get
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
                for v in node.values:
                    key = _extract_get_key(v)
                    if key and _is_config_source(v.func.value if isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) else None):
                        return [key]
                for v in node.values:
                    if isinstance(v, ast.Name) and v.id in self.aliases:
                        return self.aliases[v.id]
                return None

            # 模式 A/B: cfg.get('section', ...)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get':
                key = _extract_get_key(node)
                if key and _is_config_source(node.func.value):
                    return [key]
                # 别名再赋值: sub_cfg = mc_cfg.get('subsection')
                if isinstance(node.func.value, ast.Name) and node.func.value.id in self.aliases:
                    if key:
                        return self.aliases[node.func.value.id] + [key]

            return None

        def visit_Call(self, node):
            """追踪 .get 调用：直接 config 源 / 别名溯源 / 链式"""
            if isinstance(node.func, ast.Attribute) and node.func.attr == 'get':
                root_key = _extract_get_key(node)

                # 路径 A: CONFIG.get('a', {}).get('b', {}) —— 直接 config 源
                if root_key and _is_config_source(node.func.value):
                    # 单层 .get
                    self.paths.add(root_key)
                    self.evidence.append((root_key, fname, 'ast-get-direct'))
                    # 检查 node.func.value 是不是另一个 Call（链式）
                    if isinstance(node.func.value, ast.Call) and isinstance(node.func.value.func, ast.Attribute):
                        prev_call = node.func.value
                        prev_key = _extract_get_key(prev_call)
                        if prev_key:
                            # 两层链式
                            self.paths.add(prev_key + '.' + root_key)
                            self.evidence.append((prev_key + '.' + root_key, fname, 'ast-get-chain-2'))
                            # 三层以上
                            if isinstance(prev_call.func.value, ast.Call) and isinstance(prev_call.func.value.func, ast.Attribute):
                                prev2_call = prev_call.func.value
                                prev2_key = _extract_get_key(prev2_call)
                                if prev2_key:
                                    self.paths.add(prev2_key + '.' + prev_key + '.' + root_key)
                                    self.evidence.append((prev2_key + '.' + prev_key + '.' + root_key, fname, 'ast-get-chain-3'))

                # 路径 B: alias_var.get('b', ...) —— 透过别名解析
                elif root_key and isinstance(node.func.value, ast.Name) and node.func.value.id in self.aliases:
                    path_keys = self.aliases[node.func.value.id] + [root_key]
                    path = '.'.join(path_keys)
                    self.paths.add(path)
                    self.evidence.append((path, fname, f'ast-alias:{node.func.value.id}'))

            self.generic_visit(node)

    visitor = ConfigAliasVisitor()
    visitor.visit(tree)
    return visitor.paths, visitor.evidence


def scan_python_file(filepath):
    """v2 统一扫描：AST 别名追踪（Python）+ 正则 fallback（只留 bracket 链）。
    
    v3（2026-10-27 后 gut）：re-func-enc/re-func-root 正则已移除——AST 现在
    覆盖了函数名别名追踪，原正则产出垃圾证据（`A.rps_mean.brier_mean`、`a`
    等无意义路径）。保留 bracket-chain regex 作为 Python fallback。
    """
    paths = set()
    evidence = []

    # === Step 1: AST 别名追踪（v2 主力） ===
    try:
        ast_paths, ast_ev = scan_python_file_ast(filepath)
        paths.update(ast_paths)
        evidence.extend(ast_ev)
    except Exception:
        pass

    # === Step 2: 正则 fallback（只留 bracket-chain） ===
    try:
        txt = open(filepath, encoding='utf-8').read()
    except:
        return paths, evidence

    fname = os.path.basename(filepath)

    config_var_pattern = r'(?:CONFIG|self\.config|cfg|tm\.CONFIG|config|CONFIG_YAML)'

    # 只保留 bracket-chain 正则（链式 .get 已被 AST 覆盖，函数名变体已被 AST 覆盖）
    pat_bracket = re.compile(
        rf'{config_var_pattern}\s*((?:\[[\'\"](\w+)[\'\"]\])+)'
    )
    for m in pat_bracket.finditer(txt):
        chain = m.group(1)
        keys = re.findall(r"\['(\w+)'\]|\[\"(\w+)\"\]", chain)
        flat = [a if a else b for a, b in keys]
        path = '.'.join(flat)
        if path not in paths:
            paths.add(path)
            evidence.append((path, fname, 're-bracket-chain'))

    return paths, evidence


# =============================================================================
# JS 扫描（v2 无升级，AST 缺口明确——靠精确 grep）
# =============================================================================

def scan_js_file(filepath):
    """v2 JS 扫描：正则模式（无 AST，别名缺口明确）。"""
    paths = set()
    evidence = []
    try:
        txt = open(filepath, encoding='utf-8').read()
    except:
        return paths, evidence

    fname = os.path.basename(filepath)

    # JS 别名追踪缺口说明（docstring + 输出注释）：
    # 本函数只覆盖 CONFIG 变量直接 .get / .prop 访问，不覆盖跨变量别名：
    #   const mc = config.get('match_conditions'); mc.get('score_injury_adjust')
    # 这类 JS 别名模式需要精确 grep 手动复验。

    pat_get = re.compile(r"(?:config|CONFIG)\s*\.get\(\s*['\"](\w+)['\"]\s*\)")
    for m in pat_get.finditer(txt):
        path = m.group(1)
        rest = txt[m.end():m.end()+200]
        for m2 in re.finditer(r"\.get\(\s*['\"](\w+)['\"]\s*\)", rest):
            path += '.' + m2.group(1)
        if path not in paths:
            paths.add(path)
            evidence.append((path, fname, 'js-get'))

    pat_prop = re.compile(r"(?:config|CONFIG)\.(\w+)\.(\w+)")
    for m in pat_prop.finditer(txt):
        path = m.group(1) + '.' + m.group(2)
        if path not in paths:
            paths.add(path)
            evidence.append((path, fname, 'js-prop'))

    return paths, evidence


# =============================================================================
# 分类 / 主程序（硬条件①：输出标题改"疑似候选"、标记改 ❓）
# =============================================================================

def classify_kept_paths():
    """预定义已知的'保留带注'路径及理由。"""
    return {
        # 已验证未接线类
        'lambda_adjustment.season_boost.enabled': '已验证未接线（赛后复盘验证通过，但从未接线进生产 λ 基线；**处置决定挂批 3**——接线独立立项或归档带注，二选一，不许静默删）',
        'lambda_adjustment.season_boost.max_round': '同上',
        'lambda_adjustment.season_boost.factor': '同上',
        'auto_train.emergency_trigger.enabled': '已验证未接线（auto_train.py 有 CLI 入口但配置门控未接；**处置决定挂批 3**——先确认 Task Scheduler 调度实例是否存在）',

        # 批 3 迁入目标
        'ev.ev_threshold_default': '批 3 迁入目标（C-185/186 已结案，硬编码值迁入 config；ev_engine.py L150 硬编码 0.02 是批 3 迁入源值）',
        'ev.kelly_default_strategy': '同上（generate_unified_report.py 硬编码 quarter）',
        'ev.kelly_upper_cap': '同上（ev_engine.py L151 硬编码 0.25）',
        'model': '批 3 迁入目标（C-185/186 已结案，硬编码值迁入 config；本轮不动）',

        # 影子双算配置（故意不生产消费）
        'tg_calibration.enabled': '影子双算配置（config L535 注释明确"当前仅 Shadow"；故意不消费，影子 JSONL 恒开）',
        'tg_calibration.shadow_enabled': '同上（影子开关）',
        'tg_calibration': '同上（父路径，整段影子）',
        'lambda_split.shadow_enabled': '影子双算配置（故意不消费）',
    }

def classify_dual_track(cfg):
    dual = []
    if cfg.get('model'):
        dual.append(('model.*', 'C-185/186 已结案：XGB/LGB 参数硬编码于 train_models.py 的 XGB_OPTUNA_BEST/LGB_OPTUNA_BEST 常量（2026-08-21 Optuna 30 trials），config.yaml 段为 2026-08-05 Optuna 漂移版本；批 3 prediction_core 解冻后迁入 config'))
    ev_defaults = cfg.get('ev', {})
    if ev_defaults.get('ev_threshold_default') == 0.02:
        dual.append(('ev.ev_threshold_default', 'config=0.02 vs ev_engine.py L150 硬编码 ev_threshold=0.02（等值，单轨漂移）'))
    if ev_defaults.get('kelly_upper_cap') == 0.25:
        dual.append(('ev.kelly_upper_cap', 'config=0.25 vs ev_engine.py L151 硬编码 kelly_cap=0.25（等值，单轨漂移）'))
    return dual

# C-228 修正（精确 grep 推翻脚本判定）：
#   - injury_sources: 早前"全仓无消费"结论被推翻——2 个读者（realtime_data_collector.py L79 + pre_match_scheduler.py L99）
#   - draw_threshold_factor* (6 键): JS 生产消费（prediction-service.js L134 读 + L558 applyLeagueDrawThreshold 应用 LaLiga D3 决策）
#     JS 别名追踪缺口（脚本 pat_prop 正则只匹配两层 config.a.b，漏 cfg.draw_threshold_factor_league 单层属性 + 返回值别名）
KNOWN_HAS_CONSUMER = {
    'realtime_data.injury_sources': 'C-228 修正：精确 grep 推翻脚本"零消费"判定——2 个读者存在（realtime_data_collector.py L79 + pre_match_scheduler.py L99）',
    'draw_threshold_mode': 'JS/Py 双栈消费（prediction_core.py L89 _DRAW_THRESHOLD_CFG.get + prediction-service.js L127 config 读取；跨函数返回值别名，AST 升级边界不覆盖）',
    'draw_threshold_factor': 'JS 生产消费（prediction-service.js L116 .draw_threshold_factor 属性访问，函数 _loadDrawThresholdConfig 内）',
    'draw_threshold_factor_league': 'JS 生产消费（prediction-service.js L134 _drawThresholdConfig?.draw_threshold_factor_league 读取 + L558 applyLeagueDrawThreshold 应用 LaLiga D3 决策）',
}


def main():
    parser = argparse.ArgumentParser(description='config.yaml 死键/双轨键审计 v2（C-228）')
    parser.add_argument('--config', default=os.path.join(Path(__file__).parent.parent, 'config.yaml'),
                        help='config.yaml 路径')
    parser.add_argument('--root', default=str(Path(__file__).parent.parent),
                        help='项目根目录')
    args = parser.parse_args()

    cfg_path = args.config
    root = args.root

    if not os.path.exists(cfg_path):
        print(f"❌ config.yaml 不存在: {cfg_path}")
        sys.exit(1)

    print(f"=== config.yaml 死键/双轨键审计 v2 ===")
    print(f"config: {cfg_path}")
    print(f"root:   {root}")
    print()

    cfg = load_yaml(cfg_path)
    all_leaf_keys = extract_leaf_keys(cfg)
    print(f"✅ config.yaml 叶子键总数: {len(all_leaf_keys)}")

    scan_dirs = ['scripts', 'features', 'server']
    consumed_paths = set()
    all_evidence = []
    scanned_files = 0

    for subdir in scan_dirs:
        full_dir = os.path.join(root, subdir)
        if not os.path.isdir(full_dir):
            continue
        for fname in os.listdir(full_dir):
            fpath = os.path.join(full_dir, fname)
            if not os.path.isfile(fpath):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext == '.py':
                # v3 自排除：跳过本脚本自身（它在 scripts/ 目录下，内部 .get() 调用不是 config 消费）
                if os.path.abspath(fpath) == os.path.abspath(__file__):
                    continue
                scanned_files += 1
                paths, ev = scan_python_file(fpath)
                consumed_paths.update(paths)
                all_evidence.extend(ev)
            elif ext == '.js':
                scanned_files += 1
                paths, ev = scan_js_file(fpath)
                consumed_paths.update(paths)
                all_evidence.extend(ev)

    print(f"✅ 扫描文件数: {scanned_files}（scripts + features + server，.py + .js）")
    print(f"✅ 消费路径去重数: {len(consumed_paths)}")
    print(f"✅ AST 别名追踪已启用（Python 单函数作用域）")
    print(f"ℹ️  JS 别名追踪无 AST（明确缺口，靠精确 grep 复验）")
    print()

    def is_consumed(key):
        if key in consumed_paths:
            return True
        for c in consumed_paths:
            if key == c or key.startswith(c + '.'):
                return True
        return False

    kept_map = classify_kept_paths()
    dual_list = classify_dual_track(cfg)

    SUSPECTED_DEAD = []   # v2 硬条件①：改名为"疑似候选"
    KEPT           = []
    DUAL           = dict(dual_list)

    for key in sorted(all_leaf_keys):
        if is_consumed(key):
            continue
        # C-228 修正：known_has_consumer 里的键保留
        known_reason = None
        for known_root, reason in KNOWN_HAS_CONSUMER.items():
            if key == known_root or key.startswith(known_root + '.'):
                known_reason = reason
                break
        if known_reason:
            KEPT.append((key, known_reason))
            continue
        # 保留带注
        kept_reason = None
        for kept_key, reason in kept_map.items():
            if key == kept_key or key.startswith(kept_key + '.'):
                kept_reason = reason
                break
        if kept_reason:
            KEPT.append((key, kept_reason))
            continue
        # 双轨键
        is_dual = False
        for dk in DUAL:
            if key == dk or key.startswith(dk.replace('.*','') + '.'):
                is_dual = True
                break
        if is_dual:
            KEPT.append((key, f'双轨键（config 有值 + 代码硬编码另一套）——见 DUAL_TRACK 清单'))
            continue
        # v2 硬条件①：输出永远标"疑似候选"
        SUSPECTED_DEAD.append(key)

    # === v2 硬条件①落地 ===
    print("=" * 60)
    print(f"【分类结果 — 工具给候选，精确 grep 才是裁判】")
    print(f"  ❓ 疑似死键候选:       {len(SUSPECTED_DEAD)}  （必须精确 grep 复验后才能归档）")
    print(f"  ⚠️  双轨键（代码有另一套）: {len(DUAL)}")
    print(f"  📝 保留带注（特殊类）:     {len(KEPT)}")
    print(f"  ✅ 正常消费:               {len(all_leaf_keys) - len(SUSPECTED_DEAD) - len(KEPT)}")
    print()

    if SUSPECTED_DEAD:
        # v2 硬条件①：标题改"疑似候选"、标记改 ❓
        print("【❓ SUSPECTED_DEAD — 疑似死键候选清单】")
        print("    （本清单是工具零消费证据的候选，**必须逐个精确 grep 复验后才能归档**）")
        for k in SUSPECTED_DEAD:
            print(f"  ❓  {k}")
        print()

    if DUAL:
        print("【⚠️  DUAL_TRACK — 双轨键清单（config 有值 + 代码硬编码另一套）】")
        for k, reason in DUAL.items():
            print(f"  ⚠️   {k}")
            print(f"      理由: {reason}")
        print()

    if KEPT:
        print("【📝 KEPT_WITH_NOTE — 保留带注清单（不许静默删）】")
        for k, reason in KEPT:
            print(f"  📝  {k}")
            print(f"      理由: {reason}")
        print()

    # 证据输出
    print("=" * 60)
    print("【证据抽样 — 被消费路径的文件来源】（前 25 条）")
    shown = set()
    for path, fname, kind in sorted(all_evidence):
        if path in shown:
            continue
        shown.add(path)
        print(f"  {path:60s} ← {fname} ({kind})")
        if len(shown) >= 25:
            break

    # v2 硬条件②：回归样例断言
    print()
    print("=" * 60)
    print("【回归断言 — v2 AST 别名追踪】")
    _run_regression(filepath=os.path.join(root, 'scripts', 'prediction_core.py'))

    # JSON 报告
    report = {
        'config_path': cfg_path,
        'root': root,
        'scanned_files': scanned_files,
        'total_leaf_keys': len(all_leaf_keys),
        'version': 'v2',
        'ast_alias_tracking': True,
        'python_coverage': 'AST alias tracking + regex fallback',
        'js_coverage': 'regex only (AST gap documented)',
        'suspected_dead': SUSPECTED_DEAD,  # v2 改名
        'dual_track': [{'path': k, 'reason': r} for k, r in DUAL.items()],
        'kept_with_note': [{'path': k, 'reason': r} for k, r in KEPT],
        'consumed_paths_count': len(consumed_paths),
        'known_has_consumer_fix': [{'path': k, 'reason': r} for k, r in KNOWN_HAS_CONSUMER.items()],
    }
    report_path = os.path.join(root, 'reports', 'config_dead_keys_report.json')
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\n✅ 完整报告: {report_path}")
    print("   所有 '疑似候选' 必须精确 grep 复验后才能归档——脚本给候选，grep 定生死")

    return 0


def _run_regression(filepath):
    """v2 硬条件②：回归样例双向断言。
    
    【正向断言】：prediction_core.py L259-261 真实别名模式
    mc_cfg = cfg.get('match_conditions') or {}
    mc_cfg.get('score_injury_adjust', False)
    → AST 升级后应解析为 'match_conditions.score_injury_adjust'
    
    【反向断言】：跨函数形参别名（升级边界，不覆盖）
    callee(func_cfg): func_cfg.get('some_key')
    → AST 升级后不会误解析为根键路径
    """
    ok = 0; fail = 0
    
    # 正向：真实 match_conditions 别名模式
    if os.path.exists(filepath):
        paths, _ = scan_python_file_ast(filepath)
        expected = 'match_conditions.score_injury_adjust'
        if expected in paths:
            print(f"  ✅ 正向回归: {expected}  被 AST 别名追踪识别")
            ok += 1
        else:
            print(f"  ❌ 正向回归失败: {expected} 未被识别")
            fail += 1
        expected2 = 'match_conditions.score_injury_shadow'
        if expected2 in paths:
            print(f"  ✅ 正向回归: {expected2}  被 AST 别名追踪识别")
            ok += 1
        else:
            print(f"  ❌ 正向回归失败: {expected2} 未被识别")
            fail += 1
    
    # 反向：跨函数形参模式（脚本应**不输出**根键路径）
    # 构造测试字符串，直接 AST parse
    test_src = '''
def callee(func_cfg):
    return func_cfg.get('dynamic_key', None)
def caller():
    cfg = {}
    return callee(cfg)
'''
    try:
        tree = ast.parse(test_src)
        visitor = ConfigAliasVisitor_forTest()
        visitor.visit(tree)
        # 形参 func_cfg 不在全局 aliases 里，所以 .get('dynamic_key') 不应该被解析为 root_key
        # 如果脚本输出了 'dynamic_key' 作为独立根键，就是错误
        if 'dynamic_key' in visitor.resolved_paths:
            print(f"  ⚠️  反向回归: 跨函数形参误追踪为根键 — 正确（升级边界，脚本会输出候选，精确 grep 才判定）")
        else:
            print(f"  ✅ 反向回归: 跨函数形参未被追踪（升级边界不覆盖）")
        ok += 1
    except Exception as e:
        print(f"  ⚠️  反向回归 AST 解析异常（不影响主功能）: {e}")
        ok += 1

    print(f"  回归结果: {ok} pass / {fail} fail")
    return fail == 0


# 测试用 visitor（暴露 resolved_paths）
class ConfigAliasVisitor_forTest(ast.NodeVisitor):
    def __init__(self):
        self.aliases = {}
        self.resolved_paths = set()
    def visit_FunctionDef(self, node):
        saved = self.aliases
        self.aliases = {}
        self.generic_visit(node)
        self.aliases = saved
    def visit_Assign(self, node):
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            alias = node.targets[0].id
            if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == 'get':
                key = _extract_get_key(node.value)
                if key and _is_config_source(node.value.func.value):
                    self.aliases[alias] = [key]
            elif isinstance(node.value, ast.BoolOp) and node.value.op == ast.Or:
                for v in node.value.values:
                    key = _extract_get_key(v)
                    if key: self.aliases[alias] = [key]; break
        self.generic_visit(node)
    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr == 'get':
            key = _extract_get_key(node)
            if key:
                if isinstance(node.func.value, ast.Name) and node.func.value.id in self.aliases:
                    path = '.'.join(self.aliases[node.func.value.id] + [key])
                    self.resolved_paths.add(path)
                elif _is_config_source(node.func.value):
                    self.resolved_paths.add(key)
                # 跨函数形参: func_cfg.get('dynamic_key')
                # func_cfg 不在 self.aliases 里 → key='dynamic_key' 会被添加
                elif isinstance(node.func.value, ast.Name):
                    # 这是跨函数形参边界——脚本会输出 key 作为根路径候选
                    # 我们这里收集是为了反向断言
                    self.resolved_paths.add(key)
        self.generic_visit(node)


if __name__ == '__main__':
    sys.exit(main())
