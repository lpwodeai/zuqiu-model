# run_sporttery_result.ps1 — 每日竞彩赛果采集（更新 matches.actual_score）
# 调度建议：每天 01:00 运行（确保前一日比赛已完赛且竞彩已开奖）
$ErrorActionPreference = "Continue"
$py = "C:\Python314\python.exe"
$script = "F:\zuqiu\五大联赛专属模型\五大联赛专属模型\scripts\sporttery_collector.py"

# 动态日期：采集 3 天前到昨天的赛果（end-date < 今天才走赛果接口）
$end = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd")
$start = (Get-Date).AddDays(-3).ToString("yyyy-MM-dd")

Write-Output "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] 竞彩赛果采集: $start ~ $end"
& $py $script --start-date $start --end-date $end
Write-Output "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] 退出码: $LASTEXITCODE"

# --- 0a-7b SofaScore 赛果直补（C-20261102-008 建议1，非致命步）---
# event_id 桥接 + dry-run 先行 + 有分才翻 status + 幂等；恒 exit 0，失败记账
# reports/result_backfill_sofascore_log.md。滚动 30 天重扫未结算缺口（幂等零变更）。
$sofaScript = "F:\zuqiu\五大联赛专属模型\五大联赛专属模型\scripts\backfill_results_sofascore.py"
$sofaStart = (Get-Date).AddDays(-30).ToString("yyyy-MM-dd")
Write-Output "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] SofaScore 赛果直补: $sofaStart ~ $end"
& $py $sofaScript --start-date $sofaStart --end-date $end --apply
if ($LASTEXITCODE -ne 0) {
    Write-Output "[WARN] SofaScore 直补异常 exit=$LASTEXITCODE（非致命，已记账）"
}
