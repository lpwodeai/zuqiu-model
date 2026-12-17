param(
    # C-20261213-008：报告日期参数化——计划任务不传参时取当日（原行为不变）；
    # 手工回放/补跑可 -ReportDate 2026-12-13 指定，避免再改脚本正文。
    [string]$ReportDate = ""
)
$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

# C-20261026-226: boot/crash trace. 2026-10-25 + 10-26 20:00 runs both died ~6s in,
# leaving NO log file and NO heartbeat JSON (heartbeat is written at L45+, first log write at L49+),
# so the death cause had zero physical evidence. This block runs BEFORE anything else and writes
# to LOCAL TEMP (C: drive) on purpose: the repo lives on an external USB disk (F:, WD My Passport)
# which logged 9x EventID 11 controller errors today - if the crash cause is USB I/O, a crash log
# on F: would also be unwritable. Messages are ASCII-only so they stay readable even though this
# .ps1 is UTF-8 without BOM (PS5 would read CJK literals as ANSI/mojibake).
$crashTag = (Get-Date -Format "yyyyMMdd_HHmmss")
$crashFile = Join-Path $env:TEMP ("prematch_crash_" + $crashTag + ".log")
function Write-CrashTrace([string]$m) {
    try { Add-Content -LiteralPath $crashFile -Value ("[" + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] " + $m) -Encoding utf8 } catch {}
}
Write-CrashTrace ("BOOT pid=" + $PID + " psscriptroot=" + $PSScriptRoot + " cwd=" + (Get-Location) + " user=" + $env:USERNAME + " F_exists=" + (Test-Path -LiteralPath "F:\"))
try {
    Start-Transcript -Path (Join-Path $env:TEMP ("prematch_transcript_" + $crashTag + ".log")) -Force | Out-Null
} catch {
    Write-CrashTrace ("WARN Start-Transcript failed: " + $_.Exception.Message)
}
trap {
    $e = $_
    Write-CrashTrace ("FATAL " + $e.GetType().Name + ": " + $e)
    try { Write-CrashTrace ("FATAL at: " + $e.InvocationInfo.PositionMessage) } catch {}
    Write-CrashTrace ("FATAL LASTEXITCODE=" + $LASTEXITCODE + " crashlog=" + $crashFile)
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$logDir = Join-Path $root "logs"
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$logFile = Join-Path $logDir ("prematch_report_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".log")
$py = "C:\Python314\python.exe"
# 报告日期改为运行时取当日（修复原硬编码 "2026-08-30" 导致报告停更的问题）
# C-20261213-008：可用 -ReportDate 显式覆盖（手工回放），未传参保持取当日
if ([string]::IsNullOrWhiteSpace($ReportDate)) {
    $reportDate = (Get-Date).ToString("yyyy-MM-dd")
} else {
    $reportDate = $ReportDate
}

# C-20261024-207: 赛季由 SSOT 推导（8 月 1 日自动翻页），链上不再硬编码 "2026-2027"。
# 旧写法在 2027-08-01 后仍传 2026-2027 → 竞彩采集静默漏采新赛季。
$seasonLong = (& $py (Join-Path $root "scripts\season_scope.py") --print-long | Out-String).Trim()
if ($seasonLong -notmatch '^\d{4}-\d{4}$') {
    Write-CrashTrace ("FATAL season_scope --print-long raw=[" + $seasonLong + "]")
    & $py (Join-Path $root "scripts\season_scope.py") --print-long 2>&1 | Out-File -FilePath $crashFile -Append -Encoding utf8
    throw "season_scope --print-long 输出非法: '$seasonLong'（应形如 2026-2027）"
}
# 短格式（26/27）——SofaScore / understat / 500 采集接口用
$seasonShort = (& $py (Join-Path $root "scripts\season_scope.py") --print | Out-String).Trim()
if ($seasonShort -notmatch '^\d{2}/\d{2}$') {
    Write-CrashTrace ("FATAL season_scope --print raw=[" + $seasonShort + "]")
    & $py (Join-Path $root "scripts\season_scope.py") --print 2>&1 | Out-File -FilePath $crashFile -Append -Encoding utf8
    throw "season_scope --print 输出非法: '$seasonShort'（应形如 26/27）"
}

# 步骤执行追踪（C-20260926-100）：每步记录退出码，报告生成失败时 exit 1，任务结果可监控
$script:stepResults = @()

# C-20261017-126: 链心跳/结果状态文件（看门狗独立读取；无 BOM 写入，Python json 直读）
$statusDir = Join-Path $root "logs\chain_status"
if (-not (Test-Path -LiteralPath $statusDir)) { New-Item -ItemType Directory -Path $statusDir | Out-Null }
$statusFile = Join-Path $statusDir ("prematch_2030_" + $reportDate.Replace("-", "") + ".json")
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:chainStatus = [ordered]@{
    chain       = 'prematch_2030'
    chain_date  = $reportDate
    started_at  = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    finished_at = $null
    exit_code   = $null
    steps       = @()
}
function Write-ChainStatus {
    $json = ($script:chainStatus | ConvertTo-Json -Depth 6 -Compress)
    [System.IO.File]::WriteAllText($statusFile, $json, $utf8NoBom)
}
Write-ChainStatus   # 首行尽早落心跳：解析成功即存在（解析阶段死亡由看门狗 no_heartbeat 抓）

function Invoke-Step {
    param([string]$Name, [string[]]$Arguments)
    "`n[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] >>> $Name" | Out-File -FilePath $logFile -Append -Encoding utf8
    & $py -u @Arguments *>&1 | Out-File -FilePath $logFile -Append -Encoding utf8
    $code = $LASTEXITCODE
    $script:stepResults += [pscustomobject]@{ Step = $Name; ExitCode = $code }
    $script:chainStatus.steps += [pscustomobject]@{ step = $Name; exit_code = $code }
    Write-ChainStatus
    $mark = if ($code -eq 0) { '[OK]' } else { '[FAIL]' }
    "[$(Get-Date -Format 'HH:mm:ss')] $mark $Name (exit=$code)" | Out-File -FilePath $logFile -Append -Encoding utf8
}

# 0a-pre. C-20261026-226: SofaScore 采集依赖 CDP Edge (127.0.0.1:9222)。
# 此前链内没有任何探测/启动步骤：Edge 未开时采集器 attach 失败（ECONNREFUSED 9222）→ 回退直连 HTTP
# → Akamai 403 challenge → 0a/0a-1/0a-0 全体静默 FAIL（0a-0 非致命，静默性最强）。
# 本步只在 9222 未监听时拉起 start_edge_sofa.bat，并轮询等待就绪（最长约 100s；实测冷启动 Edge
# 到 CDP 可用约 75-85s，故留足余量）。
# 非致命：失败以 CDP-DOWN 记入 stepResults 与日志，不阻断整链（但与 0a-4 同属观察类）。
$cdpReady = $false
try {
    $tcp = New-Object System.Net.Sockets.TcpClient
    $iar = $tcp.BeginConnect('127.0.0.1', 9222, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne(800)) { $tcp.EndConnect($iar); $cdpReady = $true }
    $tcp.Close()
} catch { $cdpReady = $false }
if ($cdpReady) {
    "[$(Get-Date -Format 'HH:mm:ss')] [CDP] 9222 已监听，跳过启动" | Out-File -FilePath $logFile -Append -Encoding utf8
} else {
    $edgeBat = "f:\zuqiu\start_edge_sofa.bat"
    if (Test-Path -LiteralPath $edgeBat) {
        "[$(Get-Date -Format 'HH:mm:ss')] [CDP] 9222 未监听 → 启动 start_edge_sofa.bat" | Out-File -FilePath $logFile -Append -Encoding utf8
        try {
            Start-Process -FilePath $edgeBat -WorkingDirectory (Split-Path $edgeBat -Parent) | Out-Null
        } catch {
            "[CDP] 启动失败（已隔离）: $_" | Out-File -FilePath $logFile -Append -Encoding utf8
        }
        for ($i = 0; $i -lt 45; $i++) {
            Start-Sleep -Seconds 2
            try {
                $t2 = New-Object System.Net.Sockets.TcpClient
                $ia2 = $t2.BeginConnect('127.0.0.1', 9222, $null, $null)
                if ($ia2.AsyncWaitHandle.WaitOne(600)) { $t2.EndConnect($ia2); $cdpReady = $true; $t2.Close(); break }
                $t2.Close()
            } catch {}
        }
    } else {
        "[CDP] 未找到 $edgeBat，CDP 保持不可用" | Out-File -FilePath $logFile -Append -Encoding utf8
    }
}
$cdpCode = if ($cdpReady) { 0 } else { "CDP-DOWN" }
$script:stepResults += [pscustomobject]@{ Step = "0a-pre_CDP_Edge_Boot"; ExitCode = $cdpCode }
$script:chainStatus.steps += [pscustomobject]@{ step = "0a-pre_CDP_Edge_Boot"; exit_code = $cdpCode }
Write-ChainStatus
"[$(Get-Date -Format 'HH:mm:ss')] [CDP] ready=$cdpReady" | Out-File -FilePath $logFile -Append -Encoding utf8
Write-CrashTrace ("CDP ready=" + $cdpReady)

# 0a-pre. C-20261101-006（C-224 批 2 冻结豁免裁决）: 500.com 赛前补采（投注分析 touzhu + 百家欧指 ouzhi）
# 背景：本链自建立起没有 500 采集步骤，odds500_* 的 fetched_at 长期停在前一日
#（2026-11-01 实测 12 场全部停在 10-31 18:3x，落后约 25 小时），报告 §八/§九 用隔夜数据；
# 且 P1-11 共识 10 维特征（odds_consensus_features ⋈ odds500_ouzhi_summary）直进实时 WDL
# 特征向量——25h 陈旧 avg_live 本身就是特征语义缺陷。
# 豁免边界（C-20261101-006 写死）：forward-only、仅当前窗口（--days 2）、五大联赛、
# 不回填历史、不改写 odds500_match 赛程（赛程维护缺口另挂账批 2）。
# 位置：置于 0a SofaScore 长步（1.5~2.7h）之前，~20:05 执行，21:00/22:00 早场不漏采。
# 只采「未开赛且开球时间未过」的场次（已开球场次页面是赛中/封盘赔率，采进来污染赛前口径，
# 与 C-20261018-140 冻结纪律同向）。
# 非致命：不进 $fatalSteps 白名单，失败只记录不阻断整链。
# 记账：今晚本步首跑起 = 500-regime「日常期」epoch 起点（stale期/应急期分段见 change_log C-20261101-006）。
Invoke-Step -Name "0a-pre_500赛前补采" -Arguments @("scripts\collect_500_prematch.py", "--start-date", $reportDate, "--days", "2")

# 0a. 赛前数据补采：SofaScore 赛程注册 + 球队实力特征重算（500.com 由 0a-pre 独立补采，C-20261101-006）
# C-20260926-103: 用日期窗口自动选轮（--upcoming-window 3），替代写死的 --rounds 5；
# SofaScore 轮次号与自然日不严格对应（国际比赛日拆轮/延期比赛留在原轮）。
Invoke-Step -Name "0a_赛前数据补采" -Arguments @("collection\final_sofascore_collector.py", "--leagues", "all", "--season", $seasonShort, "--upcoming-window", "3")
# 0a-0. C-20261026-224: SofaScore 权威积分榜快照（五大联赛 26/27 赛季）
# 背景：collector/collect_sofascore_standings.py 2026-10-16 写入但**从未挂链**（C-20261016-120 遗漏），
# league_standings 表 2026-10-16 后零更新 → 赛前报告 §十四 排名/战意用的是 10 天前快照。
# 本步读取后报告侧 §十四 优先用权威快照、缺失才回退 matches 现算（generate_unified_report.load_sofa_standings）。
# **非致命**：fatalSteps 不含此步，失败 exit=0 不阻断整链（与 0a-4 understat 同风格）。
Invoke-Step -Name "0a-0_积分榜快照刷新" -Arguments @("collection\collect_sofascore_standings.py")
# 0a-1. 赛前官方首发/伤停采集（预测首发 XI + missingPlayers 刷新）
Invoke-Step -Name "0a-1_赛前官方首发伤停采集" -Arguments @("collection\prematch_sofascore_lineups.py", "--date", $reportDate, "--days-ahead", "2")
Invoke-Step -Name "0a-2_伤停同步入库" -Arguments @("scripts\player_injury_source.py", "--sync-sofascore")
# 0a-3. C-20261006-022 空档闸门：未来3天无注册赛程则跳过全量特征重算（历史耗时 1.5~2.7h；国际比赛日空档空转白烧 CPU/内存）
# C-20261104-003：窗口修正为 (今天, 今天+3] + localtime——原 [今天, 今天+3) 漏掉今天+3 的赛程（本轮 11-07 的 16 行被排除 → 误 SKIP）；
#                date('now') 是 UTC，凌晨跑链会整体偏一天，故显式 localtime。
$upcomingN = $null
try {
    $gatePy = @'
import os, sqlite3
c = sqlite3.connect(os.environ["ODDS_DB_GATE"])
print(c.execute("SELECT COUNT(*) FROM fbref_match_mapping WHERE substr(match_date,1,10)>date('now','localtime') AND substr(match_date,1,10)<=date('now','localtime','+3 days')").fetchone()[0])
'@
    $env:ODDS_DB_GATE = Join-Path $root "data\odds.db"
    $upcomingN = ($gatePy | & $py -u - 2>$null | Select-Object -Last 1)
} catch { $upcomingN = $null }
$featureSkipFlag = Join-Path $root "data\.skip_feature_rebuild"
# C-206: 0a-3 超时降级标记（exit=3 或 >240min 硬超时 → 复用昨日特征，报告步透传）
$degraded = $false
if (Test-Path -LiteralPath $featureSkipFlag) {
    "[$(Get-Date -Format 'HH:mm:ss')] [SKIP] 0a-3_赛前特征重算（人工跳过标记 data\.skip_feature_rebuild，C-20261011-033）" | Out-File -FilePath $logFile -Append -Encoding utf8
    $script:stepResults += [pscustomobject]@{ Step = "0a-3_赛前特征重算"; ExitCode = "SKIP-FLAG" }
    $script:chainStatus.steps += [pscustomobject]@{ step = "0a-3_赛前特征重算"; exit_code = "SKIP-FLAG" }
    Write-ChainStatus
}
elseif ("$upcomingN" -match '^\d+$' -and [int]"$upcomingN" -eq 0) {
    "[$(Get-Date -Format 'HH:mm:ss')] [SKIP] 0a-3_赛前特征重算（未来3天赛程=0 场，空档闸门 C-20261006-022）" | Out-File -FilePath $logFile -Append -Encoding utf8
    $script:stepResults += [pscustomobject]@{ Step = "0a-3_赛前特征重算"; ExitCode = "SKIP-0" }
    $script:chainStatus.steps += [pscustomobject]@{ step = "0a-3_赛前特征重算"; exit_code = "SKIP-0" }
    Write-ChainStatus
} else {
    "[$(Get-Date -Format 'HH:mm:ss')] 0a-3 闸门：未来3天赛程=$upcomingN 场（查询失败视为放行），执行重算" | Out-File -FilePath $logFile -Append -Encoding utf8
    # C-206: 0a-3 后台 Job + 240min 硬超时；特征脚本内部已带 PA 速率自检（<100行/分持续20min → exit 3）。
    # 超时或 exit=3 → $degraded=$true，复用昨日特征，报告步透传 DEGRADED_STALE_FEATURES。
    "`n[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] >>> 0a-3_赛前特征重算" | Out-File -FilePath $logFile -Append -Encoding utf8
    $featureScript = Join-Path $root "features\sofascore_pre_match_features.py"
    $featureJob = Start-Job -ScriptBlock {
        param($pyExe, $script, $log)
        & $pyExe -u $script --n-recent 5 *>&1 | Out-File -FilePath $log -Append -Encoding utf8
        return $LASTEXITCODE
    } -ArgumentList $py, $featureScript, $logFile
    $featureDone = Wait-Job -Job $featureJob -Timeout 14400
    if ($null -eq $featureDone) {
        Stop-Job -Job $featureJob | Out-Null
        $featCode = 3
        "[$(Get-Date -Format 'HH:mm:ss')] [TIMEOUT] 0a-3 超过 240min 硬上限，降级复用昨日特征" | Out-File -FilePath $logFile -Append -Encoding utf8
    } else {
        $featCode = Receive-Job -Job $featureJob
        if ($null -eq $featCode) { $featCode = 0 }
    }
    Remove-Job -Job $featureJob -Force
    if ($featCode -eq 3) { $degraded = $true }
    $script:stepResults += [pscustomobject]@{ Step = "0a-3_赛前特征重算"; ExitCode = $featCode }
    $script:chainStatus.steps += [pscustomobject]@{ step = "0a-3_赛前特征重算"; exit_code = $featCode }
    Write-ChainStatus
    $featMark = if ($featCode -eq 0) { '[OK]' } elseif ($featCode -eq 3) { '[DEGRADED]' } else { '[FAIL]' }
    "[$(Get-Date -Format 'HH:mm:ss')] $featMark 0a-3_赛前特征重算 (exit=$featCode)" | Out-File -FilePath $logFile -Append -Encoding utf8
}

# 0a-4. C-20261014-081: Understat xG 补采（--resume 增量，非阻塞：Invoke-Step 失败不中断整链）
# 背景：该采集器 2026-09-22 起断供三周（未挂链无人发现），赛后归因 xG 维度靠 xgscore 兜底降级；
# 与 M0-3 TG 断供同族（"既有数据源断供" bugfix 轨）。赛后 xG/射门/球员 xG 体系三层增量落库。
Invoke-Step -Name "0a-4_understat补采" -Arguments @("collection\final_understat_collector.py", "--leagues", "all", "--season", $seasonShort, "--resume")

# 0a-5. C-20261016: 竞彩赛程采集挂链（matches 表 + wdl_history 快照；赛程/赛果双接口按日期路由）
# 背景：该采集器此前未挂链，matches 表 2026-10-13 后断更，10-17 赛程靠手工补跑才入库；
# 与 0a-4 understat 断供同族（"既有数据源断供" bugfix 轨）。滚动窗口 today~today+3，
# 未来日期走 getMatchListV1 赛程接口（在售场次+即时赔率），历史日期走赛果接口。
$scheduleEnd = (Get-Date).AddDays(3).ToString("yyyy-MM-dd")
Invoke-Step -Name "0a-5_竞彩赛程采集" -Arguments @("scripts\sporttery_collector.py", "--season", $seasonLong, "--start-date", $reportDate, "--end-date", $scheduleEnd)

# 0a-6. C-20261018-137: 竞彩赛果回填（matches.actual_score 断根修复）
# 断根：0a-5 窗口 today~today+3 使 collector 路由 is_future=(end>=today) 恒真，
# 赛果接口在链上从未触发 → 已完赛场次 actual_score 永空 → 报告链兜底枚举误判未赛、
# 错目录件反复写回（C-136 根因之二）。本步窗口 today-3~yesterday 强制走赛果接口，
# 智能 UPSERT 只补非空字段 + 时序 INSERT OR IGNORE，幂等可重跑。
$resultsBegin = (Get-Date).AddDays(-3).ToString("yyyy-MM-dd")
$resultsEnd = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd")
Invoke-Step -Name "0a-6_竞彩赛果回填" -Arguments @("scripts\sporttery_collector.py", "--season", $seasonLong, "--start-date", $resultsBegin, "--end-date", $resultsEnd)

# 0a-7. C-20261018-137: 赛果传播——英文/别名/日期漂移键行（如 2026-10-19_Venezia_SSC Napoli）
# 赛果接口只命中 canonical 中文行，漂移行永空仍会被兜底枚举误判未赛；
# 按「队名双重归一 + 日期±3天」从已填赛果行复制，actual_handicap 用本行盘口重算。
Invoke-Step -Name "0a-7_赛果传播回填" -Arguments @("scripts\backfill_match_results_propagate.py", "--apply")

# 0a-8. C-20261213-004: 500 赛后技术统计自动回补（C-105 runbook 自动化）
# 根因：odds500_match.status 赛前写入后赛后未刷新，而采集器仅 status==5 才采 stat →
# 已完赛场次 odds500_stat 长期缺失、复盘技术统计表显示「未回补」。本步近3天滚动：
#   按(联赛,轮次)重枚举 getmatch 刷新 status/比分 → 对已完赛缺 stat 的场次补采 →
#   重生成受影响日期复盘（复盘「已存在即跳过」，不会因 stat 后到自动更新）。
# 非致命：失败只记录，不进 $fatalSteps；幂等可重跑。
Invoke-Step -Name "0a-8_500赛后统计回补" -Arguments @("scripts\recon_500_stat_recent.py", "--days", "3", "--season", $seasonShort)

# 0b. 回踩当日竞彩时序赔率（刷新未赛赔率快照；INSERT OR IGNORE，新增快照不覆盖旧值）
Invoke-Step -Name "0b_竞彩时序赔率回踩" -Arguments @("scripts\sporttery_live_collector.py", "--date", $reportDate)

# 0c. C-20260919-019: 重建 Elo 快照（归一化去重+别名英文键），防静态快照随比赛累积过期
# C-20261018-144: --cutoff 传报告日——快照按「报告日 as-of」构建（严格 match_date < 报告日），
# 杜绝 0a-6/0a-7 赛果回填后快照含比赛日及之后结果（C-143 Elo 泄漏根修，活漏止血）
Invoke-Step -Name "0c_Elo快照重建" -Arguments @("scripts\deploy_t005v2_final.py", "--elo-only", "--cutoff", $reportDate)

# 1. 生成预测报告（内置完整性门禁：竞彩WDL快照<2 会在汇总中标记「数据完整性告警」）
# C-206: 0a-3 降级时透传 --degraded-stale-features（水印 + method 标记 + 无特征场次跳过）
$reportArgs = @("scripts\generate_unified_report.py", "--date", $reportDate, "--days", "2")
if ($degraded) { $reportArgs += "--degraded-stale-features" }
Invoke-Step -Name "1_生成预测报告" -Arguments $reportArgs

# 2. 闭环校验：逐比赛日检查汇总是否含需回踩的缺失告警（缺漂移/无时序；「未开售WDL」为玩法缺位，不触发），明确提示运营
$hasAlert = $false
foreach ($d in @((Get-Date).ToString("yyyy-MM-dd"), (Get-Date).AddDays(1).ToString("yyyy-MM-dd"))) {
    $summary = Join-Path $root ("docs\prematch_reports\" + $d.Replace("-", "") + "\_summary.md")
    if ((Test-Path -LiteralPath $summary) -and (Select-String -LiteralPath $summary -Pattern "仅1条快照缺漂移|无竞彩WDL时序" -Quiet)) {
        $hasAlert = $true
    }
}
if ($hasAlert) {
    Write-Output "[告警] 汇总含竞彩WDL快照不足场次（缺漂移/无时序），需回踩补采（--no-skip-existing）。" | Out-File -FilePath $logFile -Append -Encoding utf8
}

# 2c. C-20261016-108: λ 队级滚动监控（E3 起算、双维度分路由；E3 n<10 静默积累、脚本异常 exit 0 不阻断）
Invoke-Step -Name "2c_lambda滚动监控" -Arguments @("scripts\lambda_rolling_monitor.py")

# 2d. C-20261016-111: 键错位回退计数器汇总（只读仪表；L3>0 时脚本自带警告文案，非阻断）
Invoke-Step -Name "2d_回退计数器汇总" -Arguments @("scripts\fallback_counter_summary.py")

# 2e. C-20261016-113: 窗口B(P2/P4)就绪检查（只读；满足 G1+G2 才亮灯提醒，永不自动执行迁移）
Invoke-Step -Name "2e_窗口B就绪检查" -Arguments @("scripts\window_b_readiness_check.py")

# 2f. C-20261028-232: 影子 jsonl 例行评估（只读消费者：SELECT jsonl+DB → 只写 reports/shadow_jsonl_eval_*；
# 消除"靠人记得跑"饥饿病——此前最近评估 10-19，jsonl 证据滞后 9 天无人消费）
Invoke-Step -Name "2f_影子jsonl评估" -Arguments @("scripts\shadow_jsonl_eval.py")

# 3. 步骤结果汇总 + 失败传播（C-20260926-100 / C-20261017-126）：
#    致命白名单任一步非 0（SKIP-* 视同成功）→ exit 1；观察类步骤（0a-4/0a-5/2c/2d/2e/2f）不传播
"`n===== 步骤执行结果 =====" | Out-File -FilePath $logFile -Append -Encoding utf8
($script:stepResults | Format-Table -AutoSize | Out-String) | Out-File -FilePath $logFile -Append -Encoding utf8
$fatalSteps = @(
    '0a_赛前数据补采', '0a-1_赛前官方首发伤停采集', '0a-2_伤停同步入库',
    '0a-3_赛前特征重算', '0b_竞彩时序赔率回踩', '0c_Elo快照重建', '1_生成预测报告'
)
$fatalFail = $script:stepResults | Where-Object {
    ($fatalSteps -contains $_.Step) -and ("$($_.ExitCode)" -ne '0') -and ("$($_.ExitCode)" -notmatch '^SKIP')
}
$finalCode = if ($fatalFail) { 1 } else { 0 }
if ($fatalFail) {
    foreach ($f in $fatalFail) {
        "[FAIL] 致命步骤失败: $($f.Step) (exit=$($f.ExitCode))，任务标记为失败" | Out-File -FilePath $logFile -Append -Encoding utf8
    }
}

# C-20261017-126: 收尾状态文件 + best-effort 告警（全隔离，告警器异常绝不影响链退出码）
$script:chainStatus.finished_at = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
$script:chainStatus.exit_code = $finalCode
Write-ChainStatus
try {
    & $py -u (Join-Path $root "scripts\chain_alert.py") inspect-chain --result $statusFile *>&1 |
        Out-File -FilePath $logFile -Append -Encoding utf8
} catch {
    "[告警器调用异常，已隔离] $_" | Out-File -FilePath $logFile -Append -Encoding utf8
}
Write-CrashTrace ("EXIT code=" + $finalCode + " steps=" + $script:stepResults.Count)
try { Stop-Transcript | Out-Null } catch {}
exit $finalCode