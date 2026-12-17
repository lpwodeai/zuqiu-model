<#
.SYNOPSIS
  01:00 临场刷新链 — 5 步：官方首发 → 竞彩尾盘 → 500 → 重跑报告 → 插回 C-182 告警
.DESCRIPTION
  由计划任务 Levante_0100_Refresh 于 2026-10-22 01:00 触发（开球 02:00 前 1 小时）。
  时间控制全部交给计划程序，脚本内不做 Sleep。
  日志输出到 reports/0100_refresh_log.txt
#>

$ErrorActionPreference = "Continue"
$CWD = "F:\zuqiu\五大联赛专属模型\五大联赛专属模型"
$LOG = "$CWD\reports\0100_refresh_log.txt"

# C-20261024-207: 赛季 SSOT 推导（8 月 1 日自动翻页），不再硬编码 "26/27"
$seasonShort = (& python "$CWD\scripts\season_scope.py" --print | Out-String).Trim()
if ($seasonShort -notmatch '^\d{2}/\d{2}$') { throw "season_scope --print 输出非法: '$seasonShort'" }

function Write-Log($msg) {
    $ts = Get-Date -Format "HH:mm:ss"
    "$ts $msg" | Out-File -FilePath $LOG -Append -Encoding UTF8
    Write-Host "$ts $msg"
}

# 清空旧日志
"" | Out-File -FilePath $LOG -Encoding UTF8

Write-Log "=== 01:00 临场刷新链启动 ==="
Write-Log "当前时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Set-Location $CWD

# 计划任务会话的 python stdout 默认 GBK，emoji/部分字符 print 即崩 → 强制 UTF-8 stdio（只影响 stdio，不改文件编码行为）
$env:PYTHONIOENCODING = "utf-8"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8   # 修 $post_out 捕获乱码（纯日志显示层）

# ---- Step 1: SofaScore 官方首发/伤停（开球前 1 小时官方确认窗口） ----
Write-Log "[1/5] SofaScore 官方首发 (collection/prematch_sofascore_lineups.py)"
& python collection/prematch_sofascore_lineups.py --date 2026-10-22 --leagues 西甲 2>&1 | Tee-Object -FilePath "$CWD\reports\_s1_lineups_0100.txt"
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 2: 竞彩临场尾盘赔率 ----
Write-Log "[2/5] 竞彩临场尾盘 (sporttery_live_collector.py)"
& python scripts/sporttery_live_collector.py --leagues 西甲 2>&1 | Tee-Object -FilePath "$CWD\reports\_s2_sporttery_0100.txt"
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 3: 500.com 亚盘/欧赔（赛季 26/27，C-185 已修参数；500 未重挂本场则自然跳过） ----
Write-Log "[3/5] 500.com 亚盘/欧赔 (final_500_collector.py)"
& python collection/final_500_collector.py --season $seasonShort --league 西甲 --refresh-odds --limit 10 --no-skip-existing 2>&1 | Tee-Object -FilePath "$CWD\reports\_s3_500_0100.txt"
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 4: 重跑报告 ----
Write-Log "[4/5] 重跑报告 (generate_unified_report.py)"
& python scripts/generate_unified_report.py --date 2026-10-22 --league 西甲 --force 2>&1 | Tee-Object -FilePath "$CWD\reports\_s4_report_0100.txt"
$report_ok = ($LASTEXITCODE -eq 0)
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 5: 后处理 — 自动插回 C-182 λ-xG 方向矛盾告警（C-184 动态化版） ----
Write-Log "[5/5] 后处理：C-182 λ-xG 告警插回（动态文案）"
$post_out = & python scripts/_post_process_lambda_warnings.py 2>&1
Write-Log "  $post_out"

Write-Log "=== 全部完成 (report_ok=$report_ok) ==="
