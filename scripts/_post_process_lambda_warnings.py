"""
报告后处理 — 自动插回 λ-xG 方向矛盾告警
========================================
重跑 generate_unified_report.py 后，它会覆盖掉手动加的三处告警。
这个脚本读重跑后的报告，自动把告警插回去（从报告里提取实时 λ 值 + WDL 隐含赔率）。

用法：python scripts/_post_process_lambda_warnings.py
运行时机：generate_unified_report.py --force 之后立即跑
"""
import re, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
REPORT_DIR = BASE / "docs" / "prematch_reports" / "20261022"
report_path = REPORT_DIR / "西甲_2026-10-22_莱万特_vs_毕尔巴鄂.md"

if not report_path.exists():
    print(f"FAIL: report not found at {report_path}")
    sys.exit(1)

text = report_path.read_text(encoding="utf-8")

# ========== 1. 从报告提取实时数值 ==========

# λ 值 — "比分分布特征: λ主=X.XX λ客=X.XX"
lam_match = re.search(r'比分分布特征.*?λ主=([\d.]+)\s*λ客=([\d.]+)', text)
if not lam_match:
    print("FAIL: cannot find λ values in report")
    sys.exit(1)
lam_h = float(lam_match.group(1))
lam_a = float(lam_match.group(2))
lam_diff = abs(lam_a - lam_h)

# WDL 隐含概率 — 从市场 λ 对照行读（最鲁棒）
imp_match = re.search(r'市场去水 WDL（主 ([\d.]+)% / 平 ([\d.]+)% / 客 ([\d.]+)%）', text)
if imp_match:
    imp_h = float(imp_match.group(1))
    imp_d = float(imp_match.group(2))
    imp_a = float(imp_match.group(3))
else:
    # 兜底：从 §二 WDL 表格 "隐含概率" 列
    imp_match2 = re.search(r'\| 主胜 \|.*?\|\s*([\d.]+)%\s*\|.*?VALUE', text)
    imp_match3 = re.search(r'\| 客胜 \|.*?\|\s*([\d.]+)%\s*\|.*?OVERPRICED', text)
    imp_h = float(imp_match2.group(1)) if imp_match2 else 0
    imp_a = float(imp_match3.group(1)) if imp_match3 else 0
    imp_d = 0

# SofaScore 数据（C-20261021-184 动态化：全部从报告实时提取，不再写死）
# 提取不到时置 None 并显式告警——宁缺勿造（莱万特事件教训）
xg_match = re.search(r'近5场 xG \| (?:\*\*)?([\d.]+)(?:\*\*)? \| (?:\*\*)?([\d.]+)(?:\*\*)? \|', text)
ss_home = re.search(r'SofaScore 近5场评分 \| (?:\*\*)?([\d.]+)(?:\*\*)? \| (?:\*\*)?([\d.]+)(?:\*\*)? \|', text)
xg5_h = float(xg_match.group(1)) if xg_match else None   # 近5场 xG 主
xg5_a = float(xg_match.group(2)) if xg_match else None   # 近5场 xG 客
rat_h = float(ss_home.group(1)) if ss_home else None     # 近5场评分 主
rat_a = float(ss_home.group(2)) if ss_home else None     # 近5场评分 客

# 预计首发 xG — §十二
xi_match = re.search(r'\| 预计首发 xG \| ([\d.]+) \| ([\d.]+) \|', text)
xi_h = float(xi_match.group(1)) if xi_match else None    # 首发 xG 主
xi_a = float(xi_match.group(2)) if xi_match else None    # 首发 xG 客

# 官方校正·推算首发 — 客队确认缺阵人数与名单（§十二）
# 行样例: | 官方校正·推算首发 | 推算首发未含官方缺阵（1人） | A、B、C（3人确认缺阵，占官方名单50%） |
corr_match = re.search(r'\| 官方校正·推算首发 \|[^|]*\| ([^|]+?)（(\d+)人确认缺阵[^）]*）\s*\|', text)
if corr_match:
    out_names = corr_match.group(1).strip().rstrip('、')
    out_n = int(corr_match.group(2))
else:
    out_names, out_n = '', 0

# 子模型方向分裂 — §一 子模型表（排除 **Stacking 融合** 行）
sub_rows = re.findall(r'^\| ([^|*]+?) \s*\| [\d.]+% \| [\d.]+% \| [\d.]+% \| (主胜|客胜|平局) \|', text, flags=re.M)
home_models = [n.strip() for n, d in sub_rows if d == '主胜']
away_models = [n.strip() for n, d in sub_rows if d == '客胜']

missing = []
if xg5_h is None or xg5_a is None: missing.append('近5场xG')
if rat_h is None or rat_a is None: missing.append('近5场评分')
if xi_h is None or xi_a is None: missing.append('首发xG')
if missing:
    print(f"  ⚠️ 以下数值未能从报告提取（文案将以 'N/A' 呈现）: {', '.join(missing)}")

# 数值格式化助手：N/A 安全 + 大值加粗
def _f(v, bold_vs=None):
    if v is None:
        return 'N/A'
    s = f"{v:.2f}"
    if bold_vs is not None and v >= bold_vs:
        return f"**{s}**"
    return s

def _cmp_txt(a, b, hi, lo):
    if a is None or b is None:
        return 'N/A'
    if a > b:
        return hi
    if b > a:
        return lo
    return '持平'

xg5_dir   = _cmp_txt(xg5_h, xg5_a, '主队 > 客队', '客队 > 主队')
xg5_arrow = _cmp_txt(xg5_h, xg5_a, '→ 主队进球多', '→ 客队进球多')
rat_arrow = _cmp_txt(rat_h, rat_a, '→ 主队强', '→ 客队强')
xi_dir    = _cmp_txt(xi_h, xi_a, '主队 >> 客队', '客队 >> 主队')
xi_dir2   = _cmp_txt(xi_h, xi_a, '主队 > 客队', '客队 > 主队')

# 伤停短语
if out_n > 0 and out_names:
    out_short = f"客队 {out_n} 人确认缺阵（{out_names}）"
    out_src   = f"客队 {out_n} 人确认缺阵"
else:
    out_short = "客队无确认缺阵"
    out_src   = "客队无确认缺阵"

# 子模型分裂短语
if home_models and away_models:
    split_txt = f"子模型分裂（{'/'.join(away_models)} 客胜 vs 其余{len(home_models)}模型主胜）是上层表现"
    collective_txt = f"{len(home_models)} 个子模型（{'/'.join(home_models)}）集体主胜"
elif home_models:
    split_txt = "子模型方向见 §一"
    collective_txt = f"{len(home_models)} 个子模型（{'/'.join(home_models)}）集体主胜"
else:
    split_txt = "子模型方向见 §一"
    collective_txt = "多个子模型集体主胜（详见 §一）"

print(f"提取值: λ_h={lam_h} λ_a={lam_a} diff={lam_diff:.3f}")
print(f"       WDL 隐含: H={imp_h}% D={imp_d}% A={imp_a}%")
print(f"       评分: {rat_h} vs {rat_a} | 近5场xG: {xg5_h} vs {xg5_a} | 首发xG: {xi_h} vs {xi_a}")
print(f"       客队确认缺阵: {out_n} 人 {out_names or ''}")
print(f"       子模型: 主胜={home_models} 客胜={away_models}")

# ========== 2. 生成告警文本 ==========

import datetime
now_str = datetime.datetime.now().strftime("%H:%M")
direction = "客队 >> 主队" if lam_a > lam_h else "主队 >> 客队"
ratio = lam_a / lam_h if lam_h > 0 else float('inf')

# 新 §四 告警（数值/伤停/子模型全部动态，C-20261021-184）
new_lambda_warning = f"""> ⚠️ **λ 主客差「方向矛盾」告警**（C-182 自动标注，{now_str} 重跑版）:
> - **λ 失衡**：λ主客差={lam_diff:.3f} > 1.2（{direction}，客队进球期望约为主队 {ratio:.1f}×）
> - **方向矛盾**：三条独立数据链指向相反方向：
>   | 链 | 主队进球期望 | 客队进球期望 | 方向 | 来源 |
>   |---|:---:|:---:|:---:|---|
>   | λ (赔率反推, {now_str} 尾盘) | {lam_h:.2f} | **{lam_a:.2f}** | {direction} | 市场 WDL 隐含（客 {imp_a:.1f}% > 主 {imp_h:.1f}%） |
>   | 近5场 xG | {_f(xg5_h, xg5_a)} | {_f(xg5_a, xg5_h)} | {xg5_dir} | SofaScore 赛前 |
>   | 预计首发 xG | {_f(xi_h, xi_a)} | {_f(xi_a, xi_h)} | {xi_dir} | SofaScore 首发推算（{out_src}） |
> - **根因**：λ 由纯赔率反推 → 市场押客胜（隐含毕尔巴鄂客场强）；但数据特征侧 SofaScore 评分主队 {_f(rat_h)} vs 客队 {_f(rat_a)} + {out_short} → {collective_txt}。{split_txt}。
> - **C-182 病灶3 降级不影响此告警**：IPF v3 实证模型没有在市场分歧基础上额外引入偏置（比值 0.79）——但市场自身的"押客胜 vs 数据侧主队强"分歧仍然是真实比赛不确定性。
> - 赛后建议：拿真实 xG 复核 λ 链路，确认客队赔率是否过度反映历史声望而非实际阵容。"""

# 新 §十 表格方向列（数值动态 + 方向箭头按实际值计算）
new_team_table = f"""| 指标 | 主队 | 客队 | 方向 |
|------|:----:|:----:|:----:|
| SofaScore 近5场评分 | {_f(rat_h, rat_a)} | {_f(rat_a, rat_h)} | {rat_arrow} |
| 近5场 xG | {_f(xg5_h, xg5_a)} | {_f(xg5_a, xg5_h)} | {xg5_arrow} |
| λ (进球期望) | {lam_h:.2f} | **{lam_a:.2f}** | → ← {direction}（与上两行**方向相反**，根因见 §四 λ 方向矛盾告警） |"""

# 新 §十六 风险标签第1条（数值动态）
new_risk_1 = f"""1. ⚠️ λ 进球期望与 SofaScore xG **方向矛盾**（C-182 自动标注，{now_str} 版）：λ主={lam_h:.2f} λ客={lam_a:.2f}（{direction}）但近5场 xG 主 {_f(xg5_h)} 客 {_f(xg5_a)} + 首发 xG 主 {_f(xi_h)} 客 {_f(xi_a)}（{xi_dir2}），三条数据链指向相反方向。根因=纯赔率反推 vs 数据特征侧分裂；{split_txt}。详见 §四 λ 方向矛盾告警。"""

# ========== 3. 替换三处 ==========

# 替换1: §四 — 替换 generate 产生的默认告警
old_lambda_pattern = r'> ⚠️ \*\*λ 主客差值告警\*\*:.*?赛后建议：.*?合理。'
text_new = re.sub(old_lambda_pattern, new_lambda_warning, text, flags=re.DOTALL)
if text_new == text:
    print("  ⚠️ §四 默认告警未找到（可能已被手动修改），尝试精确匹配")
    # 兜底：找 "λ 主客差值告警" 那一行开始到 "合理。" 结束
    idx_start = text.find('> ⚠️ **λ 主客差值告警**')
    idx_end = text.find('合理。', idx_start) + len('合理。')
    if idx_start > 0 and idx_end > idx_start:
        text_new = text[:idx_start] + new_lambda_warning + text[idx_end:]
        print("  ✅ §四 兜底替换成功")
    else:
        print("  ❌ §四 替换失败")
else:
    print("  ✅ §四 替换成功")
text = text_new

# 替换2: §十 — 替换默认表格（三列）为带方向列的四列表
old_team_pattern = r'\| 指标 \| 主队 \| 客队 \|\n\|[-\s|]+\|\n\| SofaScore 近5场评分.*?\|\n\| λ \(进球期望\).*\n'
text_new = re.sub(old_team_pattern, new_team_table + "\n", text, flags=re.DOTALL)
if text_new == text:
    # 兜底：精确匹配两行之间
    idx_lam_row = text.find('| λ (进球期望) |')
    idx_prev = text.rfind('| SofaScore 近5场评分', 0, idx_lam_row)
    idx_table_end = text.find('\n\n---', idx_lam_row)
    if idx_prev > 0 and idx_table_end > 0:
        # 找到从 "| 指标 | 主队 | 客队 |" 到 "| λ ..." 行结束
        idx_hdr = text.rfind('| 指标 | 主队 | 客队', 0, idx_prev)
        if idx_hdr > 0:
            # 从表头到表格结束（包括空行前）
            idx_after_last_row = text.find('\n', idx_lam_row) + 1
            text_new = text[:idx_hdr] + new_team_table + "\n" + text[idx_after_last_row:]
            print("  ✅ §十 兜底替换成功")
        else:
            print("  ❌ §十 表头未找到")
    else:
        print("  ❌ §十 替换失败")
else:
    print("  ✅ §十 替换成功")
text = text_new

# 替换3: §十六 — 替换风险标签第1条
old_risk_pattern = r'1\. ⚠️ λ 进球期望差值过大.*?复核 λ 链路[)）]'
text_new = re.sub(old_risk_pattern, new_risk_1, text)
if text_new == text:
    print("  ❌ §十六 替换失败")
else:
    print("  ✅ §十六 替换成功")
text = text_new

# ========== 4. 写回 ==========
report_path.write_text(text, encoding="utf-8")
print(f"\n✅ 后处理完成 → {report_path}")
print(f"   λ差={lam_diff:.3f}, WDL隐含主={imp_h:.1f}% 客={imp_a:.1f}%")
