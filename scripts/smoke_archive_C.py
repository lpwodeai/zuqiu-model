"""
冒烟测试：方案 C archive_stale_reports 三场景验证
安全策略：全程使用 tempfile.mkdtemp() 沙箱目录，绝不操作真实 docs/prematch_reports/

运行：python scripts/smoke_archive_C.py
"""
import sys
import json
import shutil
import tempfile
from pathlib import Path
from datetime import datetime

# 注入 scripts 目录
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import generate_unified_report as gur  # noqa: E402


def make_report(reports_root, date_str, league, home, away, kickoff, match_time="19:30"):
    """在沙箱目录中构造一份假报告 + build_log。
    reports_root = sandbox / "docs" / "prematch_reports"
    """
    d = reports_root / date_str
    d.mkdir(parents=True, exist_ok=True)
    fname = f"{league}_{date_str}_{home}_vs_{away}.md"
    (d / fname).write_text(f"# {home} vs {away}\n", encoding="utf-8")
    log = {
        "league": league,
        "home_team": home, "away_team": away,
        "match_date": date_str, "match_time": match_time,
        "kickoff": kickoff,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    (d / fname.replace(".md", "_build_log.json")).write_text(
        json.dumps(log, ensure_ascii=False), encoding="utf-8"
    )
    return d / fname


def run_smoke():
    # ── 沙箱：所有操作只在临时目录内 ──
    sandbox = Path(tempfile.mkdtemp(prefix="smoke_archive_"))
    print(f"[沙箱] {sandbox}")
    try:
        # 覆盖 generate_unified_report.BASE_DIR（只在本进程内生效）
        # archive_stale_reports 内部用 BASE_DIR / "docs" / "prematch_reports"
        original_base = gur.BASE_DIR
        gur.BASE_DIR = sandbox
        # archive_stale_reports 还会在 sandbox 下创建 docs/prematch_reports 结构
        (sandbox / "docs" / "prematch_reports").mkdir(parents=True, exist_ok=True)
        reports_root = sandbox / "docs" / "prematch_reports"
        try:
            results = []

            # ═══════════════════════════════════════════════════
            # 场景 1：500 status=1, match_date=10-25 → 落 20261025/，无旧报告可归档
            # ═══════════════════════════════════════════════════
            print("\n[场景1] 500 status=1, match_date=2026-10-25")
            m1 = {
                "league": "意甲",
                "home_team_cn": "拉齐奥", "away_team_cn": "帕尔马",
                "match_date": "2026-10-25", "match_time": "02:45",
                "_kickoff500": "2026-10-25 02:45",
            }
            archived1 = gur.archive_stale_reports(m1, "2026-10-25")
            ok1 = len(archived1) == 0
            print(f"  归档数={len(archived1)} (期望0) → {'✅' if ok1 else '❌'}")
            results.append(("场景1-无旧报告不归档", ok1))

            # ═══════════════════════════════════════════════════
            # 场景 2：500 status=5, EN 兜底 date=10-26
            #   → 落 20261026/ + 20261025/ 旧报告自动进 legacy_archive
            # ═══════════════════════════════════════════════════
            print("\n[场景2] EN 兜底 date=2026-10-26，旧报告在 20261025/")
            # 先在 20261025/ 放一份旧报告（kickoff 相同：02:45<12:00 → 10-26 02:45）
            make_report(reports_root, "20261025", "意甲", "拉齐奥", "帕尔马",
                        kickoff="2026-10-26 02:45", match_time="02:45")
            m2 = {
                "league": "意甲",
                "home_team_cn": "拉齐奥", "away_team_cn": "帕尔马",
                "match_date": "2026-10-26", "match_time": "02:45",
                "_kickoff500": "2026-10-26 02:45",
            }
            archived2 = gur.archive_stale_reports(m2, "2026-10-26")
            # 旧报告应被移到 legacy_archive/20261025/
            old_md = reports_root / "20261025" / "意甲_20261025_拉齐奥_vs_帕尔马.md"
            archived_md = reports_root / "legacy_archive" / "20261025" / "意甲_20261025_拉齐奥_vs_帕尔马.md"
            ok2 = (len(archived2) == 1
                   and not old_md.exists()
                   and archived_md.exists())
            print(f"  归档数={len(archived2)} (期望1)")
            print(f"  旧位置不存在: {not old_md.exists()}")
            print(f"  legacy_archive 存在: {archived_md.exists()} → {'✅' if ok2 else '❌'}")
            results.append(("场景2-旧报告归档到legacy_archive", ok2))

            # ═══════════════════════════════════════════════════
            # 场景 3：同队名相邻日但开球时间不同 → 不归档，两份并存
            # ═══════════════════════════════════════════════════
            print("\n[场景3] 同队相邻日，开球时间不同(19:30 vs 21:00) → 不归档")
            # 20261025 有一份 19:30 的报告
            make_report(reports_root, "20261025", "英超", "曼联", "伯恩茅斯",
                        kickoff="2026-10-25 19:30", match_time="19:30")
            # 新场次 20261026 21:00（开球时间不同，是另一场比赛）
            m3 = {
                "league": "英超",
                "home_team_cn": "曼联", "away_team_cn": "伯恩茅斯",
                "match_date": "2026-10-26", "match_time": "21:00",
                "_kickoff500": "2026-10-26 21:00",
            }
            archived3 = gur.archive_stale_reports(m3, "2026-10-26")
            old_md3 = reports_root / "20261025" / "英超_20261025_曼联_vs_伯恩茅斯.md"
            ok3 = (len(archived3) == 0 and old_md3.exists())
            print(f"  归档数={len(archived3)} (期望0)")
            print(f"  旧报告仍在 20261025/: {old_md3.exists()} → {'✅' if ok3 else '❌'}")
            results.append(("场景3-双赛不误并", ok3))

            # ═══════════════════════════════════════════════════
            # 汇总
            # ═══════════════════════════════════════════════════
            print("\n" + "=" * 50)
            passed = sum(1 for _, ok in results if ok)
            print(f"冒烟结果: {passed}/{len(results)} 通过")
            for name, ok in results:
                print(f"  {'✅' if ok else '❌'} {name}")
            return passed == len(results)
        finally:
            gur.BASE_DIR = original_base  # 恢复，避免影响其他进程
    finally:
        # ── 清理沙箱（只删临时目录，绝不碰真实目录）──
        shutil.rmtree(sandbox, ignore_errors=True)
        print(f"\n[沙箱已清理] {sandbox}")


if __name__ == "__main__":
    ok = run_smoke()
    sys.exit(0 if ok else 1)
