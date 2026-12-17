@echo off
chcp 65001 >nul
cd /d "%~dp0.."

set RC=0

rem Small DBs: five_leagues.db + anomaly_samples.db (local F:, keep 14 days)
python scripts\backup_db.py
if errorlevel 1 (
    echo [ERROR] Small DB backup failed at %date% %time%
    set RC=1
) else (
    echo [OK] Small DB backup completed at %date% %time%
)

rem Main DB: odds.db -> E:\zuqiu_backups\daily (cross physical disk), keep 7 days
rem C-20261109-010: restore daily odds.db snapshot (stopped for 7 weeks after C-20260918-030)
python scripts\backup_db.py --db odds --dst "E:\zuqiu_backups\daily" --keep 7
if errorlevel 1 (
    echo [ERROR] odds.db backup failed at %date% %time%
    set RC=1
) else (
    echo [OK] odds.db backup completed at %date% %time%
)

rem Propagate failure to Task Scheduler (LastTaskResult != 0) so it is visible and retried
exit /b %RC%
