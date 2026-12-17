<#
.SYNOPSIS
  21:00 自动触发器 — 4 步链：竞彩赔率采集 → 500.com 亚盘 → 重跑报告 → 插回 C-182 告警
.DESCRIPTION
  到 20:55 自动执行，全链路零人工干预
  日志输出到 reports/2100_refresh_log.txt
#>

$ErrorActionPreference = "Continue"
$CWD = "F:\zuqiu\五大联赛专属模型\五大联赛专属模型"
$LOG = "$CWD\reports\2100_refresh_log.txt"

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

Write-Log "=== 21:00 自动触发器启动 ==="
Write-Log "当前时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"

# ---- Step 0: Sleep 到 20:55 ----
$now = Get-Date
$target = Get-Date "$($now.ToString('yyyy-MM-dd')) 20:55:00"
if ($now -ge $target) {
    Write-Log "⚠️ 已过 20:55，立即执行"
} else {
    $diff = ($target - $now).TotalSeconds
    Write-Log "⏳ Sleep $([math]::Round($diff))s 到 20:55"
    Start-Sleep -Seconds $diff
}

Write-Log "✅ 到达 20:55，开始执行"
Set-Location $CWD

# ---- Step 1: 竞彩尾盘赔率 ----
Write-Log "[1/4] 竞彩尾盘赔率 (sporttery_live_collector.py)"
& python scripts/sporttery_live_collector.py --leagues 西甲 2>&1 | Tee-Object -FilePath "$CWD\reports\_c1_out.txt"
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 2: 500.com 亚盘/欧赔（cookie 已验证可用） ----
Write-Log "[2/4] 500.com 亚盘/欧赔 (final_500_collector.py)"
& python collection/final_500_collector.py --season $seasonShort --league 西甲 --refresh-odds --limit 10 --no-skip-existing 2>&1 | Tee-Object -FilePath "$CWD\reports\_c500_out.txt"
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 3: 重跑报告 ----
Write-Log "[3/4] 重跑报告 (generate_unified_report.py)"
& python scripts/generate_unified_report.py --date 2026-10-22 --league 西甲 --force 2>&1 | Tee-Object -FilePath "$CWD\reports\_report_out.txt"
$report_ok = ($LASTEXITCODE -eq 0)
Write-Log "  exit=$LASTEXITCODE"

# ---- Step 4: 后处理 — 自动插回 C-182 λ-xG 方向矛盾告警 ----
Write-Log "[4/4] 后处理：C-182 λ-xG 告警插回"
$post_out = & python scripts/_post_process_lambda_warnings.py 2>&1
Write-Log "  $post_out"

Write-Log "=== 全部完成 (report_ok=$report_ok) ==="
