# -*- coding: utf-8 -*-
"""报告目录完整性扫描（C-20261105-022b，只读）

背景
----
`docs/prematch_reports/20261017/英超_2026-10-17_曼城_vs_伊普斯维奇.md` 缺失而
`_build_log.json` 尚在（C-20261105-022）：报告生成时 md 先写、build_log 后写，
build_log 存在即证明 md 曾写出 → 属**生成后外部删除**（手工/同步/杀软族），
现有守卫没有任何一条能看见它，靠人肉眼发现。

判定
----
每个 `*_build_log.json` 必须存在同名 `.md`；缺失即「孤儿」（md 被删、build_log 遗留）。
反向（md 无 build_log）不判——早期历史报告本就没有 build_log，属正常。

只读：仅遍历目录 + stat，不写库、不改文件。退出码 0=无孤儿，1=有孤儿（供看门狗采集）。
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ROOT = BASE_DIR / "docs" / "prematch_reports"


def main() -> int:
    if not ROOT.exists():
        print("结论: 报告目录不存在（跳过）")
        return 0
    total, orphans = 0, []
    for j in ROOT.rglob("*_build_log.json"):
        total += 1
        if not j.with_name(j.name[: -len("_build_log.json")] + ".md").exists():
            orphans.append(j.relative_to(ROOT).as_posix())
    print(f"孤儿=N {len(orphans)} 扫描={total}")   # C-20261022-192：末行=主信号
    for p in orphans[:10]:
        print(f"  ⚠️ md 缺失: {p}")
    return 0 if not orphans else 1


if __name__ == "__main__":
    sys.exit(main())
