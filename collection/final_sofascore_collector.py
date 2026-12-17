"""
SofaScore 五大联赛批量数据采集器（最终生产版本）
================================================
功能：
  从 SofaScore 公共 JSON API 采集 2025-2026 赛季五大联赛（英超/西甲/意甲/德甲/法甲）
  的比赛阵容、球员详细统计、事件流（进球/红黄牌/换人）。

数据源：
  Base URL : https://www.sofascore.com/api/v1（C-20260930-004：旧 api.sofascore.com 子域已 403）
  反爬机制 : Cloudflare（cf_clearance，主域同源）；curl_cffi impersonate="edge" + data/cookies_sofascore.json
  五大联赛 uniqueTournament IDs（已验证）:
    - 英超 Premier League : 17
    - 西甲 La Liga        : 8
    - 意甲 Serie A        : 23
    - 德甲 Bundesliga     : 35
    - 法甲 Ligue 1        : 34
  25/26 赛季 season IDs（已验证）:
    - 英超 : 76986   西甲 : 77559   意甲 : 76457   德甲 : 77333   法甲 : 77356

API 端点（每场比赛调用 4 个）:
  GET /event/{event_id}                       -> 赛事基础信息（球队/比分/球场/时间戳）
  GET /event/{event_id}/statistics            -> 球队级统计（控球率/xG/射门/跑动距离等 46 项）
  GET /event/{event_id}/lineups               -> 阵容+单场球员统计（首发/替补/阵型/位置/号码/37~45 项球员指标）
  GET /event/{event_id}/incidents             -> 事件流（进球/红黄牌/换人，含是否因伤换人）

写入数据库：
  {项目根目录}/data/odds.db
  复用现有 fbref schema 的 4 张表，通过 stats_source='sofascore' 区分数据来源：
    - fbref_match_mapping  : 存 sofascore event_id ↔ odds.db match_id 映射
    - match_lineups        : 单场每球员一行（首发/替补/阵型/换人时间）
    - match_player_stats   : 单场每球员一行（37~45 项单场指标 + stats_json 全量）
    - fbref_players        : 球员注册表（fbref_player_id 字段存 sofascore player id）

使用方法：
  # 全量采集五大联赛 25/26 赛季
  python final_sofascore_collector.py --leagues all --season 25/26

  # 仅采集英超前 5 轮（试跑）
  python final_sofascore_collector.py --leagues 英超 --season 25/26 --rounds 1-5 --limit 5

  # 断点续传（跳过已采集比赛）
  python final_sofascore_collector.py --leagues all --season 25/26 --resume

  # 仅采集不写库（验证数据可拉取）
  python final_sofascore_collector.py --leagues 西甲 --season 25/26 --dry-run --limit 3

输出：
  - logs/sofascore_collector.log                 详细日志（Rotating 5MB×3，C-091）
  - logs/sofascore_progress_{season}.json         断点续传进度文件
  - logs/sofascore_collector_summary_*.json       运行汇总报告（保留最近 10 个）
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sqlite3
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ============================================================
# 路径与目录配置
# ============================================================

# 项目根目录（collection 的上一级，即 五大联赛专属模型/五大联赛专属模型）
MODEL_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MODEL_PROJECT_ROOT / "scripts"))
from season_scope import current_season  # noqa: E402  赛季 SSOT（C-20261024-207）
DB_PATH = MODEL_PROJECT_ROOT / "data" / "odds.db"
LOG_DIR = MODEL_PROJECT_ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
# C-20260923-062: SofaScore Akamai IP 级封锁后，改用 Edge 浏览器取 cookie 方案（同 500.com 流程）
# data/cookies_sofascore.json 由用户手动从 Edge 浏览器导出（访问 sofascore.com 解决 JS challenge 后的 _abck/bm_sz 等）
COOKIE_FILE = MODEL_PROJECT_ROOT / "data" / "cookies_sofascore.json"
# 原始 JSON 落盘目录（用于排查数据缺失/解析错误，按联赛分目录）
RAW_JSON_DIR = MODEL_PROJECT_ROOT / "data" / "sofascore_raw"
RAW_JSON_DIR.mkdir(parents=True, exist_ok=True)

# ============================================================
# 五大联赛 + 赛季配置（API verified 2026-08-09）
# ============================================================

LEAGUES_CONFIG: Dict[str, Dict[str, Any]] = {
    "英超": {
        "cn_name": "英超",
        "uniqueTournamentId": 17,
        "seasons": {
            "26/27": 96668,
            "25/26": 76986,
            "24/25": 61627,
            "23/24": 52186,
            "22/23": 41886,
            "21/22": 37036,
            "20/21": 29415,
            "19/20": 23776,
            "18/19": 17359,
            "17/18": 13380,
            "16/17": 11733,
        },
        "league_abbr": "EPL",
    },
    "西甲": {
        "cn_name": "西甲",
        "uniqueTournamentId": 8,
        "seasons": {
            "26/27": 97268,
            "25/26": 77559,
            "24/25": 61643,
            "23/24": 52376,
            "22/23": 42409,
            "21/22": 37223,
            "20/21": 32501,
            "19/20": 24127,
            "18/19": 18020,
            "17/18": 13662,
            "16/17": 11906,
        },
        "league_abbr": "LaLiga",
    },
    "意甲": {
        "cn_name": "意甲",
        "uniqueTournamentId": 23,
        "seasons": {
            "26/27": 95836,
            "25/26": 76457,
            "24/25": 63515,
            "23/24": 52760,
            "22/23": 42415,
            "21/22": 37475,
            "20/21": 32523,
            "19/20": 24644,
            "18/19": 17932,
            "17/18": 13768,
            "16/17": 11966,
        },
        "league_abbr": "SerieA",
    },
    "德甲": {
        "cn_name": "德甲",
        "uniqueTournamentId": 35,
        "seasons": {
            "26/27": 97464,
            "25/26": 77333,
            "24/25": 63516,
            "23/24": 52608,
            "22/23": 42268,
            "21/22": 37166,
            "20/21": 28210,
            "19/20": 23538,
            "18/19": 17597,
            "17/18": 13477,
            "16/17": 11818,
        },
        "league_abbr": "Bundesliga",
    },
    "法甲": {
        "cn_name": "法甲",
        "uniqueTournamentId": 34,
        "seasons": {
            "26/27": 96127,
            "25/26": 77356,
            "24/25": 61736,
            "23/24": 52571,
            "22/23": 42273,
            "21/22": 37167,
            "20/21": 28222,
            "19/20": 23872,
            "18/19": 17279,
            "17/18": 13384,
            "16/17": 11648,
        },
        "league_abbr": "Ligue1",
    },
}

# C-20260930-004: api.sofascore.com 子域已被 Cloudflare 拦截（403 Forbidden），
# SofaScore 现将 API 部署于主域路径 https://www.sofascore.com/api/v1（SSR 同源）。
API_BASE = "https://www.sofascore.com/api/v1"
REQUEST_TIMEOUT = 15
MAX_RETRIES = 2
RETRY_BACKOFF = 0.8  # 指数退避基数（秒）
REQUEST_DELAY = 0.5  # 单线程请求间隔（秒，用户多 IP 不怕封禁，激进提速）
CONCURRENT_WORKERS = 4  # 场内接口并发数（4 接口并行，提速 4 倍）
CHALLENGE_COOLDOWN_SECONDS = 1800  # 触发 403 challenge 后建议冷却时长（秒，30分钟）
BUSY_TIMEOUT_MS = 30000  # SQLite 写锁等待超时（毫秒，两爬虫双开时持锁的 HTTP I/O 可达 10s+）
CONNECT_TIMEOUT = 30  # sqlite3.connect timeout 参数（秒，Python 层等待锁的兜底）


class SofaScoreChallengeError(RuntimeError):
    """Akamai 403 challenge 反爬封禁异常。

    当 SofaScoreClient 检测到 403 challenge 时抛出，由上层采集循环捕获后
    立即中止整轮采集，避免继续写入空壳数据或污染断点续传进度。
    """


# 时区：SofaScore 时间戳为 UTC，转换为东八区写入数据库
CN_TZ = timezone(timedelta(hours=8))


# ============================================================
# 日志配置（双输出：控制台 + 文件，详细分级）
# ============================================================

# 日志/汇总历史产物保留策略（C-20260926-091 风险M）
LEGACY_COLLECTOR_LOG_KEEP = 3    # 旧时间戳 sofascore_collector_TS.log 保留最近 N 个
COLLECTOR_SUMMARY_KEEP = 10      # sofascore_collector_summary_TS.json 保留最近 N 个

def purge_old_collector_artifacts(logger: Optional[logging.Logger] = None) -> Dict[str, int]:
    """清理采集器历史产物：旧时间戳 .log 与 summary JSON。

    - 旧时间戳日志 ``sofascore_collector_YYYYMMDD_HHMMSS.log`` 保留最近 3 个；
    - summary JSON 保留最近 10 个；
    - 轮转文件 ``sofascore_collector.log(.N)`` 与 ``sofascore_progress_*.json``
      不匹配清理模式，不受影响（resume 依赖 progress 文件）。
    全程 try/except 隔离，清理失败只告警，绝不阻断采集。
    """
    removed = {"legacy_logs": 0, "summaries": 0}

    def _purge(pattern: str, keep: int, key: str) -> None:
        try:
            files = sorted(
                LOG_DIR.glob(pattern),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for p in files[keep:]:
                p.unlink()
                removed[key] += 1
        except Exception as e:
            if logger is not None:
                logger.warning(f"历史产物清理失败({pattern}, 已忽略): {e}")

    _purge("sofascore_collector_*.log", LEGACY_COLLECTOR_LOG_KEEP, "legacy_logs")
    _purge("sofascore_collector_summary_*.json", COLLECTOR_SUMMARY_KEEP, "summaries")
    return removed


def setup_logging(season_tag: str) -> logging.Logger:
    """配置日志：控制台 INFO 级别 + 文件 DEBUG 级别。

    C-20260926-091（风险M）：原方案每次运行生成
    ``sofascore_collector_YYYYMMDD_HHMMSS.log``（累积 527 个/56.5MB 无清理），
    现改为固定文件 ``logs/sofascore_collector.log`` +
    ``RotatingFileHandler(maxBytes=5MB, backupCount=3)``，磁盘上限约 20MB。
    启动时顺带清理历史时间戳日志与旧 summary。
    """
    logger = logging.getLogger("sofascore")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()

    # 文件 handler：DEBUG 级别，按大小轮转（当前文件 + 3 备份 ≈ 20MB 上限）
    log_file = LOG_DIR / "sofascore_collector.log"
    fh = logging.handlers.RotatingFileHandler(
        str(log_file),
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(threadName)-12s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))

    # 控制台 handler：INFO 级别，输出关键进度
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    ))

    logger.addHandler(fh)
    logger.addHandler(ch)

    # 清理历史产物（全隔离，失败不影响采集）
    purged = purge_old_collector_artifacts(logger)

    logger.info("=" * 70)
    logger.info(f"SofaScore 五大联赛采集器启动 | season={season_tag}")
    logger.info(f"日志文件: {log_file}（Rotating 5MB×3）")
    logger.info(f"数据库  : {DB_PATH}")
    logger.info(f"原始JSON: {RAW_JSON_DIR}")
    if any(purged.values()):
        logger.info(
            f"历史产物清理: 旧时间戳日志 {purged['legacy_logs']} 个 / "
            f"旧summary {purged['summaries']} 个"
        )
    logger.info("=" * 70)
    return logger


# ============================================================
# HTTP 客户端（curl_cffi + Akamai TLS 绕过 + 重试）
# ============================================================

# 延迟导入 curl_cffi，避免未安装时启动失败
try:
    from curl_cffi import requests as cffi_requests
    _HAS_CURL_CFFI = True
except ImportError:
    cffi_requests = None
    _HAS_CURL_CFFI = False

# Fallback: 用标准 requests（不能绕 Akamai，仅 --dry-run 时可勉强用于已开放端点）
try:
    import requests as std_requests
    _HAS_STD_REQUESTS = True
except ImportError:
    std_requests = None
    _HAS_STD_REQUESTS = False

# 可选后端：Playwright（真实 Chromium）。curl_cffi 被 Akamai 403 challenge 时自动切换。
# C-20260926: 实测本轮风控纯靠客户端全套指纹（TLS/HTTP2/导航头），
# 且 Akamai 未下发任何 cookie——真实 Chromium 页面导航 200，curl_cffi 与 APIRequestContext 均 403。
try:
    import playwright.sync_api  # noqa: F401
    _HAS_PLAYWRIGHT = True
except Exception:
    _HAS_PLAYWRIGHT = False


class _PwJsonResponse:
    """把 Playwright 页面响应适配为 curl_cffi/requests 响应接口。

    仅暴露采集器实际使用的成员：status_code / content / text / json()。
    """

    def __init__(self, status_code: int, content: bytes):
        self.status_code = status_code
        self.content = content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


class SofaScoreClient:
    """SofaScore API 客户端：封装 curl_cffi 会话 + 重试 + 限速。

    每个端点失败会重试 MAX_RETRIES 次，使用指数退避。
    所有请求都会被 logger 记录（URL / 状态码 / 耗时 / 响应大小）。
    """

    def __init__(self, logger: logging.Logger, cookies: Optional[str] = None):
        if not _HAS_CURL_CFFI:
            logger.warning("⚠️ curl_cffi 未安装！Akamai 反爬将无法绕过，可能导致 403。"
                           "请执行: pip install curl_cffi")
        self.logger = logger
        # C-20260923-062: 改用 impersonate="edge"（与用户 Edge 浏览器一致，cookie 与 UA 绑定）；
        # 旧 chrome 指纹已被 Akamai IP 级封锁（7 天持续 403 challenge），需配合 Edge 浏览器导出的 cookie 使用
        self.session = cffi_requests.Session(impersonate="edge") if _HAS_CURL_CFFI else None
        self._last_request_ts = 0.0
        self.challenge_detected = False  # Akamai 403 challenge 触发标记
        self._load_cookies(cookies)
        # Playwright(Chromium) 后端状态：curl_cffi 首次 403 challenge 后惰性切换
        self._pw = None
        self._pw_browser = None
        self._pw_context = None
        self._pw_page = None
        self._pw_active = False   # Chromium 后端是否已就绪并作为主通道
        self._pw_tried = False    # 是否已尝试启动（失败后不反复尝试）

    def _load_cookies(self, path: Optional[str]) -> None:
        """C-20260923-062: 从 JSON 文件加载 Edge 浏览器导出的 cookie（绕过 Akamai IP 级封锁）。

        path 为空时用默认 data/cookies_sofascore.json；不存在则跳过（回退无 cookie 场景）。
        支持两种格式：
          A) {"name": "value", ...}  —— 含可选 __user_agent 覆盖 UA
          B) [{"name":..,"value":..,"domain":..,"path":..}, ...] —— 逐条设置
        关键 cookie: _abck / bm_sz / bm_sv（Akamai JS challenge 解决后由浏览器写入）
        """
        if not path:
            path = str(COOKIE_FILE)
        if not path or not Path(path).exists():
            self.logger.info(f"[Cookie] 未发现 cookie 文件（{COOKIE_FILE.name}），"
                             f"以无 cookie 模式运行（可能触发 403 challenge）")
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as e:
            self.logger.warning(f"[Cookie] 文件解析失败，已忽略: {e}")
            return
        domains = (".sofascore.com", "api.sofascore.com", "www.sofascore.com")
        count = 0
        if isinstance(data, dict):
            ua_override = data.get("__user_agent")
            if ua_override and self.session is not None:
                self.session.headers["User-Agent"] = ua_override
            for name, value in data.items():
                if name == "__user_agent":
                    continue
                for d in domains:
                    if self.session is not None:
                        self.session.cookies.set(name, value, domain=d, path="/")
                count += 1
        elif isinstance(data, list):
            for c in data:
                if self.session is not None:
                    self.session.cookies.set(
                        c.get("name"), c.get("value"),
                        domain=c.get("domain", ".sofascore.com"),
                        path=c.get("path", "/"),
                    )
                count += 1
        self.logger.info(f"[Cookie] 已加载 {count} 条 cookie（UA override={'Y' if isinstance(data, dict) and data.get('__user_agent') else 'N'}）")

    def _respect_rate_limit(self) -> None:
        """简单限速：确保两次请求间隔 >= REQUEST_DELAY 秒。"""
        elapsed = time.time() - self._last_request_ts
        if elapsed < REQUEST_DELAY:
            time.sleep(REQUEST_DELAY - elapsed)
        self._last_request_ts = time.time()

    # ---------------- Playwright(Chromium) 后备后端 ----------------

    def _send(self, url: str):
        """发送 GET，返回响应对象（curl_cffi / requests 原生响应）。

        curl_cffi 首次命中 Akamai 403 challenge 时自动启动 Playwright
        并重发同一请求；Playwright 不可用或启动失败时返回原 403 响应，
        由 get() 按既有逻辑处理。
        """
        if self._pw_active:
            return self._pw_send(url)
        if self.session is not None:
            resp = self.session.get(url, timeout=REQUEST_TIMEOUT)
        elif _HAS_STD_REQUESTS:
            resp = std_requests.get(url, timeout=REQUEST_TIMEOUT,
                                    headers={"User-Agent": "Mozilla/5.0"})
        else:
            return None
        # C-20261013-063 v3: 任何 403（challenge/Forbidden/jwt过期）都尝试切 CDP 通道
        if resp.status_code == 403 and not self._pw_tried:
            self.challenge_detected = True
            if self._start_playwright():
                self.logger.warning("➡️ curl_cffi 403，已切换 CDP(用户Edge) 后端重发")
                return self._pw_send(url)
        return resp

    def _start_playwright(self) -> bool:
        """C-20261013-063 v3（终版）: attach 用户手动启动的 Edge（CDP 9222 端口）。

        根因链：api.sofascore.com 子域硬封（403 Forbidden，疑地域级）；
        www 同域 API 为 Akamai challenge 级，仅真实浏览器可解（页内传感器执行后 fetch 放行）；
        Playwright launch（自动化拉起）会被 Cloudflare 判 Verification failed（--enable-automation 痕迹）；
        唯一可行：用户手动启动 Edge（--remote-debugging-port=9222 --user-data-dir=独立目录，
        见 f:\\zuqiu\\start_edge_sofa.bat），本方法 connect_over_cdp attach。
        """
        if self._pw_active:
            return True
        if self._pw_tried:
            return False
        self._pw_tried = True
        if not _HAS_PLAYWRIGHT:
            self.logger.warning("[Playwright] 未安装，无法切换后端"
                                "（pip install playwright）")
            return False
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            # C-20261014-084: localhost → 127.0.0.1（本机 localhost 优先解析 IPv6 ::1，
            # 而 Edge CDP 只绑 127.0.0.1，connect_over_cdp 不回落导致 ECONNREFUSED）
            self._pw_browser = self._pw.chromium.connect_over_cdp("http://127.0.0.1:9222")
            self._pw_context = self._pw_browser.contexts[0]
            page = next((p for p in self._pw_context.pages
                         if "www.sofascore.com" in p.url and "captcha" not in p.url
                         and "/api/" not in p.url), None)
            if page is None:
                page = (self._pw_context.pages[0] if self._pw_context.pages
                        else self._pw_context.new_page())
                page.goto("https://www.sofascore.com/",
                          timeout=REQUEST_TIMEOUT * 1000,
                          wait_until="domcontentloaded")
            self._pw_page = page
            # 热身：给 Akamai 页内传感器执行时间（挑战由浏览器自动完成）
            try:
                self._pw_page.wait_for_timeout(3000)
            except Exception:
                pass
            self._pw_active = True
            self.logger.info("[CDP] 已 attach 用户 Edge（localhost:9222），同域 fetch 通道就绪")
            return True
        except Exception as e:
            self.logger.error(f"[CDP] attach 失败: {type(e).__name__}: {e} | "
                              f"请先双击运行 f:\\zuqiu\\start_edge_sofa.bat 启动采集专用 Edge")
            self._close_playwright()
            return False

    def _pw_send(self, url: str) -> Optional[_PwJsonResponse]:
        """在已 attach 的 Edge 页面内 fetch 同域 API（与 SofaScore 前端 XHR 行为一致）。

        url 为绝对地址（https://www.sofascore.com/api/v1/...），页内 fetch 用相对路径
        （同域，自动携带会话 cookie / Akamai _abck，无 CORS 问题）。
        """
        if not self._pw_active or self._pw_page is None:
            return None
        path = url.replace("https://www.sofascore.com", "")
        result = self._pw_page.evaluate(
            """async (p) => {
                const r = await fetch(p);
                return {status: r.status, body: await r.text()};
            }""", path)
        return _PwJsonResponse(result["status"], result["body"].encode("utf-8"))

    def _close_playwright(self) -> None:
        # C-20261013-063 v3: attach 模式下浏览器是用户手动启动的 Edge，
        # 只断开 CDP 连接（browser.close()），绝不能 close page/context（会关用户标签页）
        if self._pw_browser is not None:
            try:
                self._pw_browser.close()
            except Exception:
                pass
        elif self._pw_context is not None:
            try:
                self._pw_context.close()
            except Exception:
                pass
        self._pw_page = None
        self._pw_context = None
        self._pw_browser = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._pw_active = False

    # ----------------------------------------------------------------

    def get(self, endpoint: str, tag: str = "") -> Optional[Dict[str, Any]]:
        """GET 请求，返回 JSON dict。失败返回 None。

        Args:
            endpoint: API 路径（如 /event/14025013/lineups）
            tag: 日志标识（如 "lineups"），便于在日志中区分接口
        """
        url = f"{API_BASE}{endpoint}"
        log_prefix = f"[GET {tag}]" if tag else "[GET]"

        for attempt in range(1, MAX_RETRIES + 1):
            self._respect_rate_limit()
            t0 = time.time()
            try:
                resp = self._send(url)
                if resp is None:
                    self.logger.error(f"{log_prefix} 无可用 HTTP 客户端")
                    return None

                elapsed_ms = int((time.time() - t0) * 1000)
                size_kb = len(resp.content) / 1024

                if resp.status_code == 200:
                    self.logger.debug(
                        f"{log_prefix} OK 200 | {elapsed_ms}ms | {size_kb:.1f}KB | {endpoint}"
                    )
                    try:
                        return resp.json()
                    except Exception as je:
                        self.logger.error(
                            f"{log_prefix} JSON 解析失败 | {je} | endpoint={endpoint} | "
                            f"body前200字符: {resp.text[:200]}"
                        )
                        return None

                if resp.status_code == 404:
                    self.logger.warning(
                        f"{log_prefix} 404 Not Found | {endpoint} | 该数据可能不存在"
                    )
                    return None  # 404 不重试

                # 403 challenge：Akamai 反爬封禁，立即中止（不重试，越重试封得越久）
                if resp.status_code == 403:
                    body_lower = (resp.text or "")[:300].lower()
                    if any(kw in body_lower for kw in ("challenge", "akamai", "blocked", "denied")):
                        self.challenge_detected = True
                        self.logger.error(
                            f"{log_prefix} 403 CHALLENGE (Akamai 反爬封禁) | {endpoint} | "
                            f"立即中止不再重试 · body前200字符: {resp.text[:200]}"
                        )
                        return None

                # 4xx/5xx：记录并重试
                self.logger.warning(
                    f"{log_prefix} {resp.status_code} | attempt {attempt}/{MAX_RETRIES} | "
                    f"{endpoint} | body前200字符: {resp.text[:200]}"
                )
            except Exception as e:
                self.logger.warning(
                    f"{log_prefix} 异常 | attempt {attempt}/{MAX_RETRIES} | "
                    f"{endpoint} | {type(e).__name__}: {e}"
                )

            # 指数退避
            if attempt < MAX_RETRIES:
                backoff = RETRY_BACKOFF ** attempt
                self.logger.debug(f"{log_prefix} 等待 {backoff:.1f}s 后重试...")
                time.sleep(backoff)

        self.logger.error(f"{log_prefix} 全部 {MAX_RETRIES} 次重试失败 | {endpoint}")
        return None

    def close(self) -> None:
        if self.session is not None:
            try:
                self.session.close()
            except Exception:
                pass
        self._close_playwright()


# ============================================================
# 进度持久化（断点续传）
# ============================================================

@dataclass
class ProgressTracker:
    """断点续传进度跟踪器。

    进度文件路径：logs/sofascore_progress_{season_tag}.json
    结构：
      {"英超_25/26": ["14025013", "14082854"], "西甲_25/26": [...]}
    每个 key 是 {联赛}_{season}，value 是已完成的 event_id 列表。
    """
    season_tag: str
    progress_file: Path = field(init=False)
    completed: Dict[str, List[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.progress_file = LOG_DIR / f"sofascore_progress_{self.season_tag.replace('/', '_')}.json"
        self._load()

    def _load(self) -> None:
        if self.progress_file.exists():
            try:
                with open(self.progress_file, "r", encoding="utf-8") as f:
                    self.completed = json.load(f)
            except Exception:
                self.completed = {}

    def _save(self) -> None:
        try:
            with open(self.progress_file, "w", encoding="utf-8") as f:
                json.dump(self.completed, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logging.getLogger("sofascore").warning(f"进度文件保存失败: {e}")

    def is_done(self, league: str, event_id: str) -> bool:
        return event_id in self.completed.get(f"{league}_{self.season_tag}", [])

    def mark_done(self, league: str, event_id: str) -> None:
        key = f"{league}_{self.season_tag}"
        self.completed.setdefault(key, [])
        if event_id not in self.completed[key]:
            self.completed[key].append(event_id)
        self._save()


# ============================================================
# API 端点封装（每场比赛 4 个接口）
# ============================================================

def fetch_all_rounds(client: SofaScoreClient, league: str, season: str,
                     logger: logging.Logger) -> List[Dict[str, Any]]:
    """获取指定联赛+赛季的所有轮次信息。

    API: /unique-tournament/{tid}/season/{sid}/rounds
    返回示例: {"rounds": [{"round": 1, "name": "Round 1"}, ...]}
    """
    cfg = LEAGUES_CONFIG[league]
    tid = cfg["uniqueTournamentId"]
    sid = cfg["seasons"][season]
    endpoint = f"/unique-tournament/{tid}/season/{sid}/rounds"

    logger.info(f"[{league}] 获取赛季轮次列表 | tid={tid} sid={sid}")
    data = client.get(endpoint, tag="rounds")
    if not data or "rounds" not in data:
        logger.error(f"[{league}] 轮次列表为空！可能赛季未开始或 API 失败")
        return []
    rounds = data["rounds"]
    logger.info(f"[{league}] 共 {len(rounds)} 轮 | "
                f"首末轮: {rounds[0].get('round')} ~ {rounds[-1].get('round')}")
    return rounds


def fetch_round_events(client: SofaScoreClient, league: str, season: str,
                       round_num: int, logger: logging.Logger) -> List[Dict[str, Any]]:
    """获取指定轮次的所有比赛事件。

    API: /unique-tournament/{tid}/season/{sid}/events/round/{round_num}
    返回示例: {"events": [{"id": 14025013, "homeTeam": {...}, ...}, ...]}
    """
    cfg = LEAGUES_CONFIG[league]
    tid = cfg["uniqueTournamentId"]
    sid = cfg["seasons"][season]
    endpoint = f"/unique-tournament/{tid}/season/{sid}/events/round/{round_num}"

    data = client.get(endpoint, tag="round-events")
    if not data or "events" not in data:
        logger.warning(f"[{league} R{round_num}] 该轮比赛列表为空（可能尚未开始）")
        return []
    events = data["events"]
    logger.info(f"[{league} R{round_num}] 该轮 {len(events)} 场比赛")
    return events


def fetch_event_detail(client: SofaScoreClient, event_id: str,
                       logger: logging.Logger) -> Optional[Dict[str, Any]]:
    """获取单场比赛基础信息。

    C-20260923-062: /event/{id} 端点当前返回包裹结构 {"event": {...}}，
    旧版为裸 event dict；此处统一 unwrap，调用方直接拿 event dict。
    """
    data = client.get(f"/event/{event_id}", tag="event")
    if isinstance(data, dict) and isinstance(data.get("event"), dict):
        return data["event"]
    return data


def fetch_event_statistics(client: SofaScoreClient, event_id: str,
                           logger: logging.Logger) -> Optional[Dict[str, Any]]:
    """获取单场比赛球队级统计。"""
    return client.get(f"/event/{event_id}/statistics", tag="statistics")


def fetch_event_lineups(client: SofaScoreClient, event_id: str,
                        logger: logging.Logger) -> Optional[Dict[str, Any]]:
    """获取单场比赛阵容（含首发/替补/阵型/单场球员统计）。"""
    return client.get(f"/event/{event_id}/lineups", tag="lineups")


def fetch_event_incidents(client: SofaScoreClient, event_id: str,
                          logger: logging.Logger) -> Optional[Dict[str, Any]]:
    """获取单场比赛事件流（进球/红黄牌/换人）。"""
    return client.get(f"/event/{event_id}/incidents", tag="incidents")


# ============================================================
# 数据提取与转换（关键节点详细日志）
# ============================================================

def parse_event_basics(event: Dict[str, Any], league: str, season: str,
                       logger: logging.Logger) -> Dict[str, Any]:
    """从 /event 或 /events/round 返回的单个 event 中提取基础字段。

    输出字段：event_id, league, season, match_date(YYYY-MM-DD), match_time(HH:MM:SS),
              home_team, away_team, home_score, away_score, venue, status, round
    """
    event_id = str(event.get("id", ""))
    if not event_id:
        logger.error(f"[parse_event_basics] 缺少 event.id | data={event}")
        return {}

    home_team = event.get("homeTeam", {}).get("name", "") or ""
    away_team = event.get("awayTeam", {}).get("name", "") or ""
    if not home_team or not away_team:
        logger.warning(f"[event {event_id}] 球队名缺失: home='{home_team}' away='{away_team}'")

    ts = event.get("startTimestamp")
    if ts:
        dt_cn = datetime.fromtimestamp(ts, tz=CN_TZ)
        match_date = dt_cn.strftime("%Y-%m-%d")
        match_time = dt_cn.strftime("%H:%M:%S")
    else:
        match_date = ""
        match_time = ""
        logger.warning(f"[event {event_id}] 缺少 startTimestamp")

    home_score_obj = event.get("homeScore", {}) or {}
    away_score_obj = event.get("awayScore", {}) or {}
    home_score = home_score_obj.get("current")
    away_score = away_score_obj.get("current")

    venue = (event.get("venue") or {}).get("name", "") if event.get("venue") else ""
    status_obj = event.get("status") or {}
    status = status_obj.get("type", "")
    round_num = event.get("roundInfo", {}).get("round") if event.get("roundInfo") else None

    parsed = {
        "event_id": event_id,
        "league": league,
        "season": season,
        "match_date": match_date,
        "match_time": match_time,
        "home_team": home_team,
        "away_team": away_team,
        "home_score": home_score,
        "away_score": away_score,
        "venue": venue,
        "status": status,
        "round": round_num,
    }
    logger.debug(f"[event {event_id}] 基础信息: {home_team} {home_score}-{away_score} {away_team} "
                 f"| {match_date} {match_time} | R{round_num} | venue={venue} | status={status}")
    return parsed


def build_odds_match_id(match_date: str, home_team: str, away_team: str) -> str:
    """构建 odds.db 格式的 match_id: {date}_{home}_{away}（与 sporttery_collector 一致）。"""
    return f"{match_date}_{home_team}_{away_team}"


def parse_team_statistics(stats_data: Dict[str, Any], event_id: str,
                          logger: logging.Logger) -> Dict[str, Dict[str, Any]]:
    """解析球队级统计（ALL period）。

    返回结构: {"home": {key: value, ...}, "away": {key: value, ...}}
    其中 key 为 SofaScore 的 statisticsItem.key（如 ballPossession/expectedGoals/...）
    """
    home_stats: Dict[str, Any] = {}
    away_stats: Dict[str, Any] = {}

    if not stats_data or "statistics" not in stats_data:
        logger.warning(f"[event {event_id}] statistics 接口返回为空或缺少 statistics 字段")
        return {"home": home_stats, "away": away_stats}

    found_all_period = False
    for period in stats_data["statistics"]:
        if period.get("period") != "ALL":
            continue
        found_all_period = True
        for grp in period.get("groups", []):
            gname = grp.get("groupName", "")
            for item in grp.get("statisticsItems", []):
                key = item.get("key")
                if not key:
                    continue
                home_stats[key] = item.get("homeValue", item.get("home"))
                away_stats[key] = item.get("awayValue", item.get("away"))

    if not found_all_period:
        logger.warning(f"[event {event_id}] statistics 中未找到 ALL period 数据")

    logger.debug(f"[event {event_id}] 球队级统计: home={len(home_stats)}项, "
                 f"away={len(away_stats)}项")
    if not home_stats:
        logger.warning(f"[event {event_id}] 球队级统计为空，可能比赛未完成统计")
    return {"home": home_stats, "away": away_stats}


# 伤停原因代码映射
INJURY_REASON_MAP = {
    1: "伤病",
    2: "停赛",
    3: "转会",
    4: "其他",
}

# 伤停类型代码映射
INJURY_TYPE_MAP = {
    1: "Injury",        # 伤病
    2: "Suspended",     # 停赛
    3: "Transfer",      # 转会
    5: "Muscle Injury", # 肌肉伤病（常见于 reason=1 的详情）
}


def parse_missing_players(side_data: Dict[str, Any], event_id: str,
                          side: str, logger: logging.Logger) -> List[Dict[str, Any]]:
    """解析 SofaScore lineups 接口的 missingPlayers 字段（伤停球员）。

    独立封装，便于其他联赛采集时复用。

    参数:
        side_data : lineups 接口返回的 home/away 子对象
        event_id  : SofaScore event_id
        side      : "home" 或 "away"
        logger    : 日志实例

    返回:
        parsed_missing : 伤停球员列表，每元素为 dict，字段对齐 match_missing_players 表

    字段说明:
        - reason_code: SofaScore 原始 reason 值（1=伤病,2=停赛,3=转会）
        - reason     : 映射后的中文描述
        - expected_end_date: 去除时间部分的日期（YYYY-MM-DD）
        - market_value_eur : 球员市场价值（欧元）
        - missing_type    : 缺阵类型（missing/suspended 等）
    """
    raw_missing = side_data.get("missingPlayers", []) or []
    parsed_missing: List[Dict[str, Any]] = []

    for mp in raw_missing:
        player_obj = mp.get("player", {}) or {}
        player_id = player_obj.get("id")
        player_name = player_obj.get("name", "")

        # 跳过没有 ID 或姓名的条目
        if not player_id or not player_name:
            logger.debug(f"[event {event_id} {side}] 伤停条目缺少 player.id 或 name，跳过: {mp}")
            continue

        reason_code = mp.get("reason", 0)
        reason_desc = INJURY_REASON_MAP.get(reason_code, "未知")
        expected_end = mp.get("expectedEndDate", "")
        # 提取日期部分（去除时间）
        if expected_end:
            expected_end = expected_end.split("T")[0]

        parsed_missing.append({
            "player_id": str(player_id),
            "player_name": player_name,
            "player_short_name": player_obj.get("shortName", ""),
            "position": player_obj.get("position", ""),
            "jersey_number": player_obj.get("jerseyNumber"),
            "missing_type": mp.get("type", "missing"),
            "reason_code": reason_code,
            "reason": reason_desc,
            "description": mp.get("description", ""),
            "external_type": mp.get("externalType"),
            "expected_end_date": expected_end,
            "country": (player_obj.get("country") or {}).get("name", ""),
            "market_value_eur": (player_obj.get("proposedMarketValueRaw") or {}).get("value"),
            "height": player_obj.get("height"),
            "sofascore_slug": player_obj.get("slug", ""),
        })

    if parsed_missing:
        logger.info(f"[event {event_id} {side}] 发现 {len(parsed_missing)} 名伤停球员")
        for mp in parsed_missing:
            logger.info(f"    {mp['player_name']} (#{mp['jersey_number']}) - "
                       f"{mp['reason']}: {mp['description']} "
                       f"(预计复出: {mp['expected_end_date']})")

    return parsed_missing


def parse_lineups(lineups_data: Dict[str, Any], event_id: str,
                  logger: logging.Logger) -> Dict[str, Any]:
    """解析阵容数据。

    返回结构:
      {
        "confirmed": bool,
        "home": {
            "formation": "4-2-3-1",
            "players": [...],
            "missing_players": [  # 新增：伤停球员
                {
                    "player_id": ..., "player_name": ...,
                    "position": ..., "jersey_number": ...,
                    "missing_type": "missing",
                    "reason_code": 1, "reason": "伤病",
                    "description": "Muscle Injury",
                    "expected_end_date": "2026-09-03",
                    "country": "...", "market_value": ...
                }, ...
            ]
        },
        "away": {...}
      }
    """
    if not lineups_data:
        logger.warning(f"[event {event_id}] lineups 接口返回为空")
        return {"confirmed": False, "home": {"formation": "", "players": [], "missing_players": []},
                "away": {"formation": "", "players": [], "missing_players": []}}

    confirmed = bool(lineups_data.get("confirmed", False))
    if not confirmed:
        logger.info(f"[event {event_id}] 阵容未确认（confirmed=False），"
                    f"数据可能是预测阵容而非实际首发")

    result: Dict[str, Any] = {"confirmed": confirmed, "home": {}, "away": {}}

    for side in ("home", "away"):
        side_data = lineups_data.get(side, {}) or {}
        formation = side_data.get("formation", "")
        raw_players = side_data.get("players", []) or []

        # 解析伤停球员（调用独立函数，便于复用）
        parsed_missing = parse_missing_players(side_data, event_id, side, logger)

        parsed_players: List[Dict[str, Any]] = []
        starter_count = 0
        sub_count = 0
        players_with_stats = 0

        for p in raw_players:
            player_obj = p.get("player", {}) or {}
            player_id = player_obj.get("id")
            player_name = player_obj.get("name", "")
            if not player_id or not player_name:
                logger.debug(f"[event {event_id} {side}] 球员信息缺失，跳过: {p}")
                continue

            is_starter = not p.get("substitute", False)
            if is_starter:
                starter_count += 1
            else:
                sub_count += 1

            stats = p.get("statistics") or {}
            if stats:
                players_with_stats += 1

            parsed_players.append({
                "player_id": str(player_id),
                "player_name": player_name,
                "player_short_name": player_obj.get("shortName", ""),
                "position": p.get("position") or player_obj.get("position", ""),
                "shirt_number": p.get("shirtNumber") or p.get("jerseyNumber")
                                or player_obj.get("jerseyNumber"),
                "is_starter": is_starter,
                "captain": bool(p.get("captain", False)),
                "statistics": stats,
                # 球员基础信息（内联在 lineup 中）
                "height": player_obj.get("height"),
                "nationality": (player_obj.get("country") or {}).get("name", ""),
                "date_of_birth_ts": player_obj.get("dateOfBirthTimestamp"),
                "market_value_eur": (player_obj.get("proposedMarketValueRaw") or {}).get("value"),
                "sofascore_slug": player_obj.get("slug", ""),
            })

        result[side] = {
            "formation": formation,
            "players": parsed_players,
            "missing_players": parsed_missing,
        }
        logger.debug(f"[event {event_id} {side}] 阵型={formation} | "
                     f"球员={len(parsed_players)}(首发{starter_count}/替补{sub_count}) | "
                     f"带统计球员={players_with_stats} | "
                     f"伤停={len(parsed_missing)}")

    # 校验：标准比赛首发应为 11 人
    for side in ("home", "away"):
        starters = sum(1 for p in result[side]["players"] if p["is_starter"])
        if confirmed and starters != 11:
            logger.warning(f"[event {event_id} {side}] 阵容已确认但首发仅 {starters} 人"
                           f"（应为 11），数据可能不完整")

    return result


def parse_incidents(incidents_data: Dict[str, Any], event_id: str,
                    logger: logging.Logger) -> Dict[str, List[Dict[str, Any]]]:
    """解析事件流（进球/红黄牌/换人）。

    SofaScore 的 incidentType 字段值（已验证）:
      - "goal"           : 进球
      - "substitution"   : 换人（含 injury 字段标记是否因伤换人）
      - "card"           : 红黄牌（cardType/subType 区分黄/红/两黄变红）
      - "periodStart"/"matchEnd"/"periodEnd" : 阶段起止（不提取）

    返回结构:
      {
        "goals": [{time, side, player, assist1, xg, subType}, ...],
        "substitutions": [{time, side, player_in, player_out, injury}, ...],
        "cards": [{time, side, player, card_type}, ...]
      }
    """
    goals: List[Dict[str, Any]] = []
    substitutions: List[Dict[str, Any]] = []
    cards: List[Dict[str, Any]] = []

    if not incidents_data or "incidents" not in incidents_data:
        logger.warning(f"[event {event_id}] incidents 接口返回为空或缺少 incidents 字段")
        return {"goals": goals, "substitutions": substitutions, "cards": cards}

    raw_list = incidents_data["incidents"] or []
    logger.debug(f"[event {event_id}] incidents 原始事件数: {len(raw_list)}")

    for ev in raw_list:
        itype = ev.get("incidentType") or ev.get("type")
        if not itype:
            continue

        time_min = ev.get("time")
        added = ev.get("addedTime")
        time_str = f"{time_min}'" if not added else f"{time_min}+{added}'"
        is_home = ev.get("isHome")
        side = "home" if is_home else "away" if is_home is False else "unknown"

        if itype == "goal":
            scorer = (ev.get("player") or {}).get("name", "")
            assist1 = (ev.get("assist1") or {}).get("name", "") if ev.get("assist1") else ""
            goals.append({
                "time": time_str,
                "minute": time_min,
                "side": side,
                "player": scorer,
                "assist": assist1,
                "xg": ev.get("xg"),
                "sub_type": ev.get("incidentClass") or ev.get("subType"),
                "home_score": ev.get("homeScore"),
                "away_score": ev.get("awayScore"),
            })
        elif itype == "substitution":
            player_in = (ev.get("playerIn") or {}).get("name", "") if ev.get("playerIn") else ""
            player_out = (ev.get("playerOut") or {}).get("name", "") if ev.get("playerOut") else ""
            injury = bool(ev.get("injury", False))
            substitutions.append({
                "time": time_str,
                "minute": time_min,
                "side": side,
                "player_in": player_in,
                "player_out": player_out,
                "injury": injury,
                "incident_class": ev.get("incidentClass"),
            })
        elif itype == "card":
            player = (ev.get("player") or {}).get("name", "")
            cards.append({
                "time": time_str,
                "minute": time_min,
                "side": side,
                "player": player,
                "card_type": ev.get("incidentClass") or ev.get("cardType"),
                "reason": ev.get("reason", ""),
            })

    logger.debug(f"[event {event_id}] incidents 解析: 进球={len(goals)} "
                 f"换人={len(substitutions)} 红黄牌={len(cards)}")
    return {"goals": goals, "substitutions": substitutions, "cards": cards}


# ============================================================
# 赛后采集（模块 A2：复盘闭环数据基础）
# ============================================================

# SofaScore 已完赛 status：type 为 finished/ended，或 code==100（FT）
FINISHED_STATUS_TYPES = ("finished", "ended")


def collect_post_match(client: SofaScoreClient, event_id: str,
                       logger: logging.Logger) -> Optional[Dict[str, Any]]:
    """赛后数据采集（模块 A2 单场入口）。

    拉取并解析 4 个端点：
      - event detail   : 实际比分 / 半场比分 / 状态(须为已完赛) / 开赛时间
      - statistics     : 射门/射正/控球/xG/角球/红黄牌等球队级统计（parse_team_statistics）
      - lineups        : 实际首发/替补/阵型（供 A3 阵容异动归因对比 match_lineups 预计首发）
      - incidents      : 进球/红牌/换人时间线（供 A4 复盘报告关键事件时间线）

    返回 dict（不含联赛/规范队名，由调用方补充）；比赛未结束或 detail 关键字段缺失返回 None。
    """
    detail = fetch_event_detail(client, event_id, logger)
    if not detail:
        logger.warning(f"[event {event_id}] 赛后采集失败：event detail 接口无数据")
        return None

    # C-20260923-062: fetch_event_detail 已统一 unwrap，detail 即 event dict
    event = detail
    status_obj = event.get("status") or {}
    status_type = str(status_obj.get("type", "")).lower()
    status_code = status_obj.get("code")

    if status_type not in FINISHED_STATUS_TYPES and status_code != 100:
        logger.info(f"[event {event_id}] 比赛未结束（status={status_type}/{status_code}），跳过赛后采集")
        return None

    home_score = (event.get("homeScore") or {}).get("current")
    away_score = (event.get("awayScore") or {}).get("current")
    if home_score is None or away_score is None:
        logger.warning(f"[event {event_id}] 已完赛但缺少比分（home={home_score} away={away_score}），跳过")
        return None

    home_p1 = (event.get("homeScore") or {}).get("period1")
    away_p1 = (event.get("awayScore") or {}).get("period1")
    half_score = None
    if home_p1 is not None and away_p1 is not None:
        half_score = f"{home_p1}:{away_p1}"

    ts = event.get("startTimestamp")
    match_date = ""
    if ts:
        match_date = datetime.fromtimestamp(ts, tz=CN_TZ).strftime("%Y-%m-%d")

    stats_data = fetch_event_statistics(client, event_id, logger)
    lineups_data = fetch_event_lineups(client, event_id, logger)
    incidents_data = fetch_event_incidents(client, event_id, logger)

    result = {
        "event_id": event_id,
        "status_type": status_type,
        "status_code": status_code,
        "match_date": match_date,
        "home_team": (event.get("homeTeam") or {}).get("name", ""),
        "away_team": (event.get("awayTeam") or {}).get("name", ""),
        "home_score": home_score,
        "away_score": away_score,
        "score": f"{home_score}:{away_score}",
        "half_score": half_score,
        "stats": parse_team_statistics(stats_data or {}, event_id, logger),
        "lineups": parse_lineups(lineups_data or {}, event_id, logger),
        "incidents": parse_incidents(incidents_data or {}, event_id, logger),
    }
    logger.info(f"[event {event_id}] 赛后采集完成: {result['home_team']} {result['score']} "
                f"{result['away_team']} | 半场 {half_score} | "
                f"stats={len(result['stats'].get('home', {}))}项 lineups_confirmed={result['lineups'].get('confirmed')} "
                f"events={sum(len(v) for v in result['incidents'].values())}")
    return result


# ============================================================
# 数据库写入（事务 + 幂等 + 详细日志）
# ============================================================

def init_db_schema_if_needed(conn: sqlite3.Connection, logger: logging.Logger) -> None:
    """确保 odds.db 已创建 fbref 4 张表（如果不存在则创建）。

    复用 scripts/fbref_schema.py 的 DDL，避免依赖外部脚本。
    SofaScore 数据通过 stats_source='sofascore' 区分。
    """
    cursor = conn.cursor()
    ddl = [
        # fbref_match_mapping
        """CREATE TABLE IF NOT EXISTS fbref_match_mapping (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            odds_match_id TEXT NOT NULL,
            fbref_match_id TEXT NOT NULL,
            fbref_match_url TEXT NOT NULL,
            fbref_match_slug TEXT,
            league TEXT NOT NULL,
            season TEXT NOT NULL,
            match_date TEXT NOT NULL,
            home_team_fbref TEXT,
            away_team_fbref TEXT,
            home_team_cn TEXT,
            away_team_cn TEXT,
            fbref_week INTEGER,
            fbref_score TEXT,
            collected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(fbref_match_id),
            UNIQUE(odds_match_id, season)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_fbref_map_league_season ON fbref_match_mapping(league, season)",
        "CREATE INDEX IF NOT EXISTS idx_fbref_map_date ON fbref_match_mapping(match_date)",
        # match_lineups
        """CREATE TABLE IF NOT EXISTS match_lineups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            fbref_match_id TEXT,
            team TEXT NOT NULL,
            team_fbref TEXT,
            formation TEXT,
            player_name TEXT NOT NULL,
            player_name_cn TEXT,
            fbref_player_id TEXT,
            jersey_number INTEGER,
            position TEXT,
            is_starter INTEGER DEFAULT 1,
            sub_in_time TEXT,
            sub_out_time TEXT,
            sub_in_for TEXT,
            sub_out_for TEXT,
            sub_reason TEXT,
            minutes_played INTEGER,
            captain INTEGER DEFAULT 0,
            collected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(match_id, team, player_name)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_lineup_match ON match_lineups(match_id)",
        "CREATE INDEX IF NOT EXISTS idx_lineup_team ON match_lineups(team, match_id)",
        "CREATE INDEX IF NOT EXISTS idx_lineup_player ON match_lineups(fbref_player_id)",
        # match_player_stats
        """CREATE TABLE IF NOT EXISTS match_player_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            fbref_match_id TEXT,
            team TEXT NOT NULL,
            team_fbref TEXT,
            player_name TEXT NOT NULL,
            player_name_cn TEXT,
            fbref_player_id TEXT,
            jersey_number INTEGER,
            position TEXT,
            is_starter INTEGER DEFAULT 1,
            minutes_played INTEGER,
            goals INTEGER DEFAULT 0,
            assists INTEGER DEFAULT 0,
            penalties_made INTEGER DEFAULT 0,
            penalties_attempted INTEGER DEFAULT 0,
            shots INTEGER DEFAULT 0,
            shots_on_target INTEGER DEFAULT 0,
            yellow_cards INTEGER DEFAULT 0,
            red_cards INTEGER DEFAULT 0,
            fouls_committed INTEGER DEFAULT 0,
            fouls_drawn INTEGER DEFAULT 0,
            offsides INTEGER DEFAULT 0,
            crosses INTEGER DEFAULT 0,
            tackles_won INTEGER DEFAULT 0,
            interceptions INTEGER DEFAULT 0,
            own_goals INTEGER DEFAULT 0,
            passes_completed INTEGER,
            passes_attempted INTEGER,
            pass_completion_pct REAL,
            total_distance_passes REAL,
            progressive_distance_passes REAL,
            short_passes_completed INTEGER,
            short_passes_attempted INTEGER,
            medium_passes_completed INTEGER,
            medium_passes_attempted INTEGER,
            long_passes_completed INTEGER,
            long_passes_attempted INTEGER,
            key_passes INTEGER,
            passes_into_final_third INTEGER,
            passes_into_penalty_area INTEGER,
            crosses_into_penalty_area INTEGER,
            progressive_passes INTEGER,
            tackles INTEGER,
            tackles_won_def INTEGER,
            tackles_in_def_third INTEGER,
            tackles_in_mid_third INTEGER,
            tackles_in_att_third INTEGER,
            dribblers_tackled INTEGER,
            dribblers_challenged INTEGER,
            blocks INTEGER,
            blocked_shots INTEGER,
            blocked_passes INTEGER,
            clearances INTEGER,
            errors_leading_to_shot INTEGER,
            touches INTEGER,
            touches_def_pen_area INTEGER,
            touches_def_third INTEGER,
            touches_mid_third INTEGER,
            touches_att_third INTEGER,
            touches_att_pen_area INTEGER,
            dribbles_completed_pos INTEGER,
            dribbles_attempted_pos INTEGER,
            successful_dribble_pct REAL,
            players_beaten INTEGER,
            carries INTEGER,
            carry_distance REAL,
            progressive_carries INTEGER,
            carries_into_final_third INTEGER,
            carries_into_penalty_area INTEGER,
            miscontrols INTEGER,
            dispossessed INTEGER,
            passes_received INTEGER,
            progressive_passes_received INTEGER,
            corner_kicks INTEGER,
            penalties_won INTEGER,
            penalties_conceded INTEGER,
            ball_recoveries INTEGER,
            aerials_won INTEGER,
            aerials_lost INTEGER,
            aerial_win_pct REAL,
            gk_shots_on_target_against INTEGER,
            gk_goals_against INTEGER,
            gk_saves INTEGER,
            gk_save_pct REAL,
            gk_psa REAL,
            xg REAL,
            xg_npxg REAL,
            xa REAL,
            sca INTEGER,
            gca INTEGER,
            stats_json TEXT,
            stats_source TEXT DEFAULT 'fbref',
            collected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(match_id, team, player_name)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_pstats_match ON match_player_stats(match_id)",
        "CREATE INDEX IF NOT EXISTS idx_pstats_team ON match_player_stats(team, match_id)",
        "CREATE INDEX IF NOT EXISTS idx_pstats_player ON match_player_stats(fbref_player_id)",
        # match_missing_players (伤停球员)
        """CREATE TABLE IF NOT EXISTS match_missing_players (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT NOT NULL,
            fbref_match_id TEXT NOT NULL,
            team TEXT NOT NULL,
            player_name TEXT NOT NULL,
            player_short_name TEXT,
            fbref_player_id TEXT,
            jersey_number INTEGER,
            position TEXT,
            missing_type TEXT DEFAULT 'missing',
            reason_code INTEGER DEFAULT 0,
            reason TEXT DEFAULT '',
            description TEXT,
            external_type INTEGER,
            expected_end_date TEXT,
            country TEXT,
            market_value_eur REAL,
            height INTEGER,
            sofascore_slug TEXT,
            collected_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(match_id, team, fbref_player_id)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_missing_match ON match_missing_players(match_id)",
        "CREATE INDEX IF NOT EXISTS idx_missing_team ON match_missing_players(team, match_id)",
        "CREATE INDEX IF NOT EXISTS idx_missing_reason ON match_missing_players(reason)",
        "CREATE INDEX IF NOT EXISTS idx_missing_player ON match_missing_players(fbref_player_id)",
        # fbref_players
        """CREATE TABLE IF NOT EXISTS fbref_players (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fbref_player_id TEXT UNIQUE NOT NULL,
            fbref_player_url TEXT,
            player_name_en TEXT NOT NULL,
            player_name_cn TEXT,
            five_leagues_player_id INTEGER,
            primary_team_cn TEXT,
            primary_team_fbref TEXT,
            primary_position TEXT,
            nationality TEXT,
            first_seen_match TEXT,
            last_updated TEXT DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS idx_fbref_players_team ON fbref_players(primary_team_cn)",
        "CREATE INDEX IF NOT EXISTS idx_fbref_players_name ON fbref_players(player_name_en)",
        # 扩展列：SofaScore 特有指标（rating, expectedGoals, metersCovered* 等）
        "ALTER TABLE match_player_stats ADD COLUMN rating REAL",
        "ALTER TABLE match_player_stats ADD COLUMN expected_goals REAL",
        "ALTER TABLE match_player_stats ADD COLUMN expected_assists REAL",
        "ALTER TABLE match_player_stats ADD COLUMN total_shots INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN big_chances_created INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN big_chances_missed INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN accurate_long_balls INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_long_balls INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN accurate_crosses INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_crosses INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN successful_dribbles INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_dribbles INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_tackles INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN duels_won INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN duels_total INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN aerials_won_total INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN aerials_total INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN ball_recoveries_sofa INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN possession_lost INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_pass_sofa INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN accurate_pass_sofa INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN key_passes_sofa INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN touches_sofa INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN meters_covered_walking_km REAL",
        "ALTER TABLE match_player_stats ADD COLUMN meters_covered_jogging_km REAL",
        "ALTER TABLE match_player_stats ADD COLUMN meters_covered_running_km REAL",
        "ALTER TABLE match_player_stats ADD COLUMN meters_covered_high_speed_running_km REAL",
        "ALTER TABLE match_player_stats ADD COLUMN meters_covered_sprinting_km REAL",
        "ALTER TABLE match_player_stats ADD COLUMN total_ball_carries_distance REAL",
        "ALTER TABLE match_player_stats ADD COLUMN ball_carries_count INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_progression REAL",
        "ALTER TABLE match_player_stats ADD COLUMN goals_prevented REAL",
        "ALTER TABLE match_player_stats ADD COLUMN gk_saves_sofa INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN saved_shots_from_inside_box INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN good_high_claim INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN punches INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN keeper_save_value REAL",
        "ALTER TABLE match_player_stats ADD COLUMN accurate_keeper_sweeper INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN total_keeper_sweeper INTEGER",
        # --- 2026-08-22 新增: 6 分项补全 ---
        "ALTER TABLE match_player_stats ADD COLUMN ground_duels_won INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN ground_duels_lost INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN ground_duels_total INTEGER",
        "ALTER TABLE match_player_stats ADD COLUMN shots_on_target INTEGER",
    ]
    for stmt in ddl:
        try:
            cursor.execute(stmt)
        except sqlite3.OperationalError as oe:
            # ALTER TABLE ADD COLUMN 在列已存在时会报错，忽略即可
            if "duplicate column name" not in str(oe).lower():
                logger.warning(f"DDL 执行警告: {oe} | SQL: {stmt[:80]}...")
    conn.commit()
    logger.debug("odds.db schema 检查/初始化完成（4 张表 + SofaScore 扩展列）")


# SofaScore 球员统计 key -> match_player_stats 列名映射
# 仅映射能直接对应的字段，其他全部存入 stats_json
SOFA_TO_FBREF_FIELD_MAP = {
    "rating": "rating",
    "expectedGoals": "expected_goals",
    "expectedAssists": "expected_assists",
    "totalShots": "total_shots",
    "shotsOnTarget": "shots_on_target",
    "goals": "goals",
    "goalAssist": "assists",
    "bigChanceCreated": "big_chances_created",
    "bigChanceMissed": "big_chances_missed",
    "accurateLongBalls": "accurate_long_balls",
    "totalLongBalls": "total_long_balls",
    "accurateCross": "accurate_crosses",
    "totalCross": "total_crosses",
    "successfulDribbles": "successful_dribbles",
    "totalDribbles": "total_dribbles",
    "wonContest": "successful_dribbles",
    "totalContest": "total_dribbles",
    "totalTackle": "total_tackles",
    "tackles": "tackles",
    "interceptionWon": "interceptions",
    "duelWon": "duels_won",
    "duelTotal": "duels_total",
    "duelLost": "duels_lost_sofa",
    "aerialWon": "aerials_won_total",
    "aerialTotal": "aerials_total",
    "aerialLost": "aerials_lost_sofa",
    "ballRecovery": "ball_recoveries_sofa",
    "possessionLostCtrl": "possession_lost",
    "totalPass": "total_pass_sofa",
    "accuratePass": "accurate_pass_sofa",
    "keyPass": "key_passes_sofa",
    "touches": "touches_sofa",
    "totalClearance": "clearances",
    "minutesPlayed": "minutes_played",
    "metersCoveredWalkingKm": "meters_covered_walking_km",
    "metersCoveredJoggingKm": "meters_covered_jogging_km",
    "metersCoveredRunningKm": "meters_covered_running_km",
    "metersCoveredHighSpeedRunningKm": "meters_covered_high_speed_running_km",
    "metersCoveredSprintingKm": "meters_covered_sprinting_km",
    "totalBallCarriesDistance": "total_ball_carries_distance",
    "ballCarriesCount": "ball_carries_count",
    "totalProgression": "total_progression",
    "goalsPrevented": "goals_prevented",
    "saves": "gk_saves_sofa",
    "savedShotsFromInsideTheBox": "saved_shots_from_inside_box",
    "goodHighClaim": "good_high_claim",
    "punches": "punches",
    "keeperSaveValue": "keeper_save_value",
    "accurateKeeperSweeper": "accurate_keeper_sweeper",
    "totalKeeperSweeper": "total_keeper_sweeper",
    # --- 2026-08-22 新增: 6 分项补全 ---
    # 注意: ground_duels_won 不在此映射表中，由步骤 2b 计算得出 (duelWon - aerialWon)
}


def extract_player_stats_fields(stats: Dict[str, Any],
                                goal_count: int = 0, assist_count: int = 0,
                                yellow: int = 0, red: int = 0,
                                logger: logging.Logger = None,
                                context: str = "") -> Dict[str, Any]:
    """从 SofaScore 球员 statistics dict 提取结构化字段。

    独立封装，便于其他联赛采集时复用。

    参数:
        stats        : SofaScore lineups 接口中球员的 statistics dict
        goal_count   : 从 incidents 索引获取的进球数（优先于 stats.goals）
        assist_count : 从 incidents 索引获取的助攻数
        yellow       : 黄牌数
        red          : 红牌数
        logger       : 日志实例（传入则输出详细调试日志）
        context      : 日志上下文标识（如 "event_16363633_player_Xavi"）

    返回:
        dynamic_fields: 可直接用于 match_player_stats INSERT 的 dict，
                        key 为列名，value 为值。已包含：
                        - SOFA_TO_FBREF_FIELD_MAP 映射的所有字段
                        - 自动补算的 duels_total / aerials_total
                        - 强制覆盖的 goals / assists / yellow_cards / red_cards
    """
    dynamic_fields: Dict[str, Any] = {}

    # 0. 类型保护：stats 必须是 dict，否则直接返回空
    if not isinstance(stats, dict):
        print(f"[DEBUG extract_player_stats_fields] stats type={type(stats).__name__} value={stats!r} context={context}")
        if logger:
            ctx = f"[{context}] " if context else ""
            logger.debug(f"{ctx}stats 非 dict (type={type(stats).__name__})，跳过字段提取")
        return dynamic_fields

    # 1. 从映射表提取
    mapped_count = 0
    missed_keys = []
    for sofa_key, col_name in SOFA_TO_FBREF_FIELD_MAP.items():
        if sofa_key in stats:
            dynamic_fields[col_name] = stats[sofa_key]
            mapped_count += 1
        else:
            missed_keys.append(sofa_key)

    # 2. 补算 SofaScore 未直接提供的 total 字段（won+lost=total）
    dw = dynamic_fields.get("duels_won")
    dl = dynamic_fields.get("duels_lost_sofa")
    if dw is not None or dl is not None:
        dynamic_fields["duels_total"] = (dw or 0) + (dl or 0)

    aw = dynamic_fields.get("aerials_won_total")
    al = dynamic_fields.get("aerials_lost_sofa")
    if aw is not None or al is not None:
        dynamic_fields["aerials_total"] = (aw or 0) + (al or 0)

    # 2b. 补算地面对抗（SofaScore 无 groundDuelWon 字段，需由总对抗-空中对抗得出）
    # 注意：aerialWon/aerialLost 缺失时视为 0（球员没有空中对抗记录）
    if dw is not None:
        dynamic_fields["ground_duels_won"] = max(0, (dw or 0) - (aw or 0))
    if dl is not None:
        dynamic_fields["ground_duels_lost"] = max(0, (dl or 0) - (al or 0))
    if dw is not None or dl is not None:
        gdw = dynamic_fields.get("ground_duels_won", 0)
        gdl = dynamic_fields.get("ground_duels_lost", 0)
        dynamic_fields["ground_duels_total"] = (gdw or 0) + (gdl or 0)

    # 3. 强制覆盖：goals/assists/yellow/red 用 incidents 索引值
    dynamic_fields["goals"] = goal_count
    dynamic_fields["assists"] = assist_count
    dynamic_fields["yellow_cards"] = yellow
    dynamic_fields["red_cards"] = red

    # 4. 日志输出
    if logger:
        ctx = f"[{context}] " if context else ""
        try:
            logger.debug(
                f"{ctx}字段提取: stats输入{len(stats)}key → 映射{len(mapped_count)}列 "
                f"(mapped={mapped_count}, missed={len(missed_keys)}, "
                f"duels_total={dynamic_fields.get('duels_total')}, "
                f"aerials_total={dynamic_fields.get('aerials_total')}, "
                f"goals={goal_count}, assists={assist_count}, "
                f"yellow={yellow}, red={red})"
            )
            if missed_keys:
                critical_missed = [k for k in missed_keys
                                   if k in ('bigChanceCreated', 'bigChanceMissed',
                                            'shotsOnTarget', 'progressivePass',
                                            'passReceived', 'shotOffTarget')]
                if critical_missed:
                    logger.debug(f"{ctx} 关键缺失key: {critical_missed}")
        except Exception:
            pass  # 日志异常不影响主流程

    return dynamic_fields


def write_missing_players_to_db(cursor: sqlite3.Cursor, odds_match_id: str,
                                event_id: str, team_name: str,
                                missing_players: List[Dict[str, Any]],
                                logger: logging.Logger) -> int:
    """将伤停球员列表写入 match_missing_players 表（幂等）。

    独立封装，便于其他联赛采集时复用。

    参数:
        cursor          : 数据库游标（调用方管理事务）
        odds_match_id   : odds.db 的 match_id（如 2026-08-22_Arsenal_Coventry City）
        event_id        : SofaScore 的 event_id
        team_name       : 球队名（与 match_lineups 的 team 字段一致）
        missing_players : parse_missing_players() 返回的列表
        logger          : 日志实例

    返回:
        写入条数（INSERT OR REPLACE 的 rowcount 之和）

    说明:
        - 使用 INSERT OR REPLACE 实现幂等：可反复重跑刷新数据
        - 18 列全字段写入
        - 不调用 commit()：由调用方统一管理事务
    """
    written = 0
    for mp in missing_players:
        try:
            cursor.execute(
                """INSERT OR REPLACE INTO match_missing_players
                   (match_id, fbref_match_id, team, player_name, player_short_name,
                    fbref_player_id, jersey_number, position, missing_type,
                    reason_code, reason, description, external_type,
                    expected_end_date, country, market_value_eur, height,
                    sofascore_slug)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (odds_match_id, event_id, team_name,
                 mp.get("player_name", ""), mp.get("player_short_name", ""),
                 mp.get("player_id"), mp.get("jersey_number"),
                 mp.get("position", ""), mp.get("missing_type", "missing"),
                 mp.get("reason_code", 0), mp.get("reason", ""),
                 mp.get("description", ""), mp.get("external_type"),
                 mp.get("expected_end_date", ""), mp.get("country", ""),
                 mp.get("market_value_eur"), mp.get("height"),
                 mp.get("sofascore_slug", "")),
            )
            written += 1
        except sqlite3.OperationalError as oe:
            logger.warning(f"[event {event_id}] missing_players 写入失败: "
                           f"{mp.get('player_name', '')} | {oe}")
    return written


# ============================================================
# C-20261105-007：官方改期（未开赛）键身份重建 —— 引用迁移清单
# ============================================================
# 格式: (表名, 引用键列, 需同步的日期列或 None)
# 改期未开赛 → 键 = 新权威日，旧键的全部引用同步迁移（否则 match_id 前缀与
# match_date 列长期不一致，即 C-190 定义的脏键）。
_KEY_REFS: List[Tuple[str, str, Optional[str]]] = [
    ("matches", "match_id", "match_date"),
    ("matches_archive", "match_id", "match_date"),
    ("model_predictions", "match_id", None),
    ("features", "match_id", None),
    ("wdl_history", "match_id", None),
    ("score_history", "match_id", None),
    ("total_goals_history", "match_id", None),
    ("handicap_history", "match_id", None),
    ("odds_grid_snapshot", "match_id", None),
    ("prematch_data_quality", "match_id", "match_date"),
    ("post_match_review", "match_id", "match_date"),
    ("result_score_source", "match_id", None),
    ("error_cases", "match_id", "match_date"),
    ("ab_test_log", "match_id", None),
    ("understat_match_team_stats", "match_id", None),
    ("understat_player_xg", "match_id", None),
    ("understat_shots", "match_id", None),
    ("xgscore_match_stats", "match_id", "match_date"),
    ("sofascore_post_match_cache", "match_id", None),
    ("odds500_match", "match_id", "match_date"),
    ("odds500_betting", "match_id", None),
    ("odds500_ouzhi_summary", "match_id", None),
    ("odds500_ouzhi_company", "match_id", None),
    ("odds500_stat", "match_id", None),
    ("match_predicted_lineups", "match_id", None),
    ("match_mapping", "odds_match_id", "match_date"),
]

# 未开赛场次改期时「触场即失效」的赛前数据：阵容/单场统计/伤停名单只在原定开赛
# 窗口有效，改期后必须由本次采集重写，不能随键迁移（否则旧首发/旧伤停会挂在
# 新日期上，形成"键已归位、值仍是上一场"的隐性污染）。
_VOID_REFS: Tuple[Tuple[str, str], ...] = (
    ("match_lineups", "match_id"),
    ("match_player_stats", "match_id"),
    ("match_missing_players", "match_id"),
)


def _match_has_history(cursor: sqlite3.Cursor, match_id: str,
                       parsed_event: Dict[str, Any]) -> bool:
    """旧键场次是否已有赛果/弃赛历史（有 → 键是该场历史身份，不可迁移）。

    判据三项任一成立：
      1. 本次拉取到的 Sofa 事件带比分（已赛）；
      2. matches.actual_score 非空（含「无效场次」等弃赛标记）；
      3. 旧键下存在 minutes_played > 0 的球员统计（已实际开球）。
    """
    if parsed_event.get("home_score") is not None:
        return True
    row = cursor.execute(
        "SELECT actual_score FROM matches WHERE match_id=?", (match_id,)).fetchone()
    if row and str(row[0] or "").strip():
        return True
    played = cursor.execute(
        "SELECT COUNT(*) FROM match_player_stats "
        "WHERE match_id=? AND COALESCE(minutes_played, 0) > 0", (match_id,)).fetchone()[0]
    return played > 0


def _migrate_match_key(conn: sqlite3.Connection, old_mid: str, new_mid: str,
                       new_date: str) -> Tuple[int, int]:
    """未开赛场次改期：把旧键的全部引用迁到新键，并同步日期列。

    与 C-190 键手术同款纪律：新键已有同业务行 → 删旧保新（按表内 UNIQUE
    索引的业务列判定），再迁移剩余行，避免 UNIQUE 冲突与旧键残留。
    `_VOID_REFS`（阵容/单场统计/伤停）不迁移而是删除：它们是原定开赛窗口的
    临场数据，改期后由本次采集重写，迁移会把旧首发/旧伤停挂到新日期上。
    命令走调用方的连接，失败由 write_match_to_db 的统一 except 回滚。

    Returns:
        (moved, deleted): 迁移行数 / 清空的失效赛前行数
    """
    deleted = 0
    for table, key_col in _VOID_REFS:
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info("%s")' % table)}
        except sqlite3.OperationalError:
            continue
        if key_col in cols:
            deleted += conn.execute(
                'DELETE FROM "%s" WHERE "%s"=?' % (table, key_col), (old_mid,)
            ).rowcount or 0
    moved = 0
    for table, key_col, date_col in _KEY_REFS:
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info("%s")' % table)}
        except sqlite3.OperationalError:
            continue  # 表不在该库（精简库/历史库）
        if key_col not in cols:
            continue
        idx_rows = list(conn.execute('PRAGMA index_list("%s")' % table))
        for idx in idx_rows:
            if not idx[2]:  # 仅 UNIQUE 索引可能冲突
                continue
            icols = [r[2] for r in conn.execute("PRAGMA index_info('%s')" % idx[1])]
            if key_col not in icols:
                continue
            others = [c for c in icols if c != key_col]
            cond = "".join(
                ' AND n."%s"=o."%s"' % (c, c) for c in others
            )
            sql = (
                'DELETE FROM "%s" WHERE rowid IN ('
                'SELECT o.rowid FROM "%s" o WHERE o."%s"=? AND EXISTS ('
                'SELECT 1 FROM "%s" n WHERE n."%s"=?%s))'
                % (table, table, key_col, table, key_col, cond)
            )
            conn.execute(sql, (old_mid, new_mid))
        cur = conn.execute(
            'UPDATE "%s" SET "%s"=? WHERE "%s"=?' % (table, key_col, key_col),
            (new_mid, old_mid),
        )
        moved += cur.rowcount or 0
        if date_col and date_col in cols:
            conn.execute(
                'UPDATE "%s" SET "%s"=? WHERE "%s"=?' % (table, date_col, key_col),
                (new_date, new_mid),
            )
    return moved, deleted


def write_match_to_db(conn: sqlite3.Connection, parsed_event: Dict[str, Any],
                      team_stats: Dict[str, Dict[str, Any]],
                      lineups: Dict[str, Any],
                      incidents: Dict[str, List[Dict[str, Any]]],
                      logger: logging.Logger) -> Dict[str, int]:
    """将单场比赛全部数据写入 odds.db（事务 + 幂等）。

    写入 5 张表：
      1. fbref_match_mapping   : event_id ↔ odds_match_id 映射
      2. match_lineups         : 每球员一行（首发/替补/阵型/换人时间）
      3. match_player_stats    : 每球员一行（37~45 项单场指标 + stats_json 全量）
      4. match_missing_players : 伤停球员（伤病/停赛/转会缺阵）
      5. fbref_players         : 球员注册（首次见到时 upsert）

    返回写入统计: {"mapping": N, "lineups": N, "player_stats": N,
                  "missing_players": N, "players": N}
    """
    counts = {"mapping": 0, "lineups": 0, "player_stats": 0,
              "missing_players": 0, "players": 0}
    event_id = parsed_event["event_id"]
    odds_match_id = build_odds_match_id(
        parsed_event["match_date"],
        parsed_event["home_team"],
        parsed_event["away_team"],
    )
    league = parsed_event["league"]
    season = parsed_event["season"]

    cursor = conn.cursor()
    try:
        # ---------- 1. fbref_match_mapping ----------
        # 注意: UNIQUE(odds_match_id, season) 与 UNIQUE(fbref_match_id) 双约束
        # 使用 INSERT OR IGNORE 实现幂等
        fbref_score = (f"{parsed_event['home_score']}:{parsed_event['away_score']}"
                       if parsed_event["home_score"] is not None else "")
        cursor.execute(
            """INSERT OR IGNORE INTO fbref_match_mapping
               (odds_match_id, fbref_match_id, fbref_match_url, fbref_match_slug,
                league, season, match_date, home_team_fbref, away_team_fbref,
                home_team_cn, away_team_cn, fbref_week, fbref_score)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (odds_match_id, event_id,
             f"https://www.sofascore.com/api/v1/event/{event_id}",
             f"sofascore-event-{event_id}",
             league, season, parsed_event["match_date"],
             parsed_event["home_team"], parsed_event["away_team"],
             parsed_event["home_team"], parsed_event["away_team"],
             parsed_event["round"], fbref_score),
        )
        counts["mapping"] = cursor.rowcount if cursor.rowcount > 0 else 0
        logger.debug(f"[event {event_id}] 写入 fbref_match_mapping: rowcount={counts['mapping']}")

        # 官方改期对账（C-20261013-062 修订版 C-20261105-007）：INSERT OR IGNORE
        # 不更新既有行，赛程改点后 mapping.match_date 永久陈旧（案例：埃尔切 vs 塞尔塔
        # 官方由周一 14:00 提前至周日 14:00，北京日 10-12→10-11，复盘 --date 扫漏场）。
        # 权威日期 = startTimestamp 的北京日（parse_event_basics 已统一 CN_TZ）。
        #
        # 旧策略「只改 match_date、保留旧键作历史标识」会让键前缀与 match_date 列
        # 永久不一致 → 每遇官方改期就再生一行脏键（C-190 手术期间 Rayo-Athletic
        # 当场再生即实锤）。新策略条件化：
        #   · 未开赛  → 键 = 新权威日，旧键引用整体迁移（同 C-190 键手术纪律）
        #   · 已赛/弃赛 → 键是该场历史身份，保留不动（不迁移、不改映射日期）
        cursor.execute(
            "SELECT match_date, odds_match_id FROM fbref_match_mapping "
            "WHERE fbref_match_id=?",
            (event_id,),
        )
        existing_map = cursor.fetchone()
        if existing_map and existing_map[0] != parsed_event["match_date"]:
            old_date, old_odds_mid = existing_map
            new_date = parsed_event["match_date"]
            vs = f"{parsed_event['home_team']} vs {parsed_event['away_team']}"
            if _match_has_history(cursor, old_odds_mid, parsed_event):
                # 已赛/弃赛：键是该场历史身份。后续阵容/统计写入必须沿用旧键，
                # 否则会按新日期建出一个 fbref 映射里不存在的孤儿键
                # （C-20261105-010 合成注入测试实锤）。
                odds_match_id = old_odds_mid
                logger.warning(
                    f"[event {event_id}] 官方改期（已赛/弃赛历史场次）: {old_date} -> "
                    f"{new_date} ({vs})；键 {old_odds_mid} 为历史身份，保留不动"
                )
            else:
                new_key = build_odds_match_id(
                    new_date, parsed_event["home_team"], parsed_event["away_team"])
                if new_key != old_odds_mid:
                    moved, voided = _migrate_match_key(
                        conn, old_odds_mid, new_key, new_date)
                    cursor.execute(
                        "UPDATE fbref_match_mapping SET odds_match_id=?, match_date=? "
                        "WHERE fbref_match_id=?",
                        (new_key, new_date, event_id),
                    )
                    logger.warning(
                        f"[event {event_id}] 官方改期（未开赛）: {old_date} -> {new_date} "
                        f"({vs})；键重建 {old_odds_mid} -> {new_key}，"
                        f"迁移引用 {moved} 行、清空失效赛前数据 {voided} 行"
                    )
                else:
                    cursor.execute(
                        "UPDATE fbref_match_mapping SET match_date=? WHERE fbref_match_id=?",
                        (new_date, event_id),
                    )
                    logger.warning(
                        f"[event {event_id}] 官方改期: {old_date} -> {new_date} ({vs})；"
                        f"键保持不变，映射日期已同步"
                    )

        # ---------- 2/3. match_lineups + match_player_stats ----------
        # 先按 incidents 的 substitutions 建索引: (side, player_name) -> (sub_in_time, sub_out_time, injury)
        sub_index: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for sub in incidents.get("substitutions", []):
            side = sub["side"]
            # 换入球员：sub_in_time
            if sub["player_in"]:
                key = (side, sub["player_in"])
                sub_index.setdefault(key, {}).update({
                    "sub_in_time": sub["time"],
                    "sub_reason": "injury" if sub["injury"] else sub.get("incident_class", ""),
                })
            # 换出球员：sub_out_time
            if sub["player_out"]:
                key = (side, sub["player_out"])
                sub_index.setdefault(key, {}).update({
                    "sub_out_time": sub["time"],
                    "sub_reason": "injury" if sub["injury"] else sub.get("incident_class", ""),
                })

        # 按 (side, player_name) 索引进球/红黄牌，便于反查填充
        goal_index: Dict[Tuple[str, str], int] = {}
        for g in incidents.get("goals", []):
            if g["player"]:
                key = (g["side"], g["player"])
                goal_index[key] = goal_index.get(key, 0) + 1

        card_index: Dict[Tuple[str, str], Tuple[int, int]] = {}
        for c in incidents.get("cards", []):
            if c["player"]:
                key = (c["side"], c["player"])
                y, r = card_index.get(key, (0, 0))
                ct = (c.get("card_type") or "").lower()
                if "yellow" in ct:
                    y += 1
                elif "red" in ct:
                    r += 1
                card_index[key] = (y, r)

        # C-20261105-027：未开赛不得写入出场数据（minutes>0 = 伪历史）
        # 根因：弃赛/改期事件（Sofa 复用同一 event）在重赛日期前仍返回旧赛季
        # 快照，写入侧按权威日建键 → 未来场次出现"已出场"。此处按北京日
        # 判定未来场次，跳过任何 minutes>0 的行；probable lineups（0 分钟）照常写。
        today_cn = datetime.now(CN_TZ).strftime("%Y-%m-%d")
        raw_date = parsed_event.get("match_date") or ""
        is_future_event = bool(raw_date) and raw_date > today_cn
        if is_future_event:
            logger.info(f"[event {event_id}] 未来场次 {raw_date} > {today_cn}：跳过 minutes>0 的出场数据")

        for side in ("home", "away"):
            side_data = lineups.get(side, {})
            formation = side_data.get("formation", "")
            players = side_data.get("players", [])
            team_name = parsed_event["home_team"] if side == "home" else parsed_event["away_team"]

            for p in players:
                player_name = p["player_name"]
                sofa_player_id = p["player_id"]
                shirt_num = p["shirt_number"]
                position = p["position"]
                is_starter = 1 if p["is_starter"] else 0
                captain_val = 1 if p.get("captain") else 0
                raw_stats = p["statistics"]
                stats = raw_stats if isinstance(raw_stats, dict) else {}
                minutes_played = stats.get("minutesPlayed")

                if is_future_event and isinstance(minutes_played, (int, float)) and minutes_played > 0:
                    logger.warning(
                        f"[event {event_id} {side}] 跳过伪历史：未来场次 {raw_date} "
                        f"{player_name} minutes={minutes_played}"
                    )
                    continue

                # 从 incidents 索引中查换人时间
                sub_info = sub_index.get((side, player_name), {})
                sub_in_time = sub_info.get("sub_in_time")
                sub_out_time = sub_info.get("sub_out_time")
                sub_reason = sub_info.get("sub_reason")

                # ---------- 2. match_lineups ----------
                try:
                    cursor.execute(
                        """INSERT OR REPLACE INTO match_lineups
                           (match_id, fbref_match_id, team, team_fbref, formation,
                            player_name, fbref_player_id, jersey_number, position,
                            is_starter, sub_in_time, sub_out_time, sub_in_for,
                            sub_out_for, sub_reason, minutes_played, captain)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (odds_match_id, event_id, team_name, team_name, formation,
                         player_name, sofa_player_id, shirt_num, position,
                         is_starter, sub_in_time, sub_out_time, None, None,
                         sub_reason, minutes_played, captain_val),
                    )
                    counts["lineups"] += 1
                except sqlite3.IntegrityError as ie:
                    logger.warning(f"[event {event_id} {side}] lineups 写入冲突: "
                                   f"{player_name} | {ie}")

                # ---------- 3. match_player_stats ----------
                # 从 incidents 索引补全 goals/yellow/red
                goals_count = goal_index.get((side, player_name), 0)
                yellow, red = card_index.get((side, player_name), (0, 0))
                # 优先用 incidents 的进球数（更准确），fallback 用 stats.goals
                if goals_count == 0:
                    goals_count = int(stats.get("goals", 0) or 0)
                assists_count = int(stats.get("goalAssist", 0) or 0)

                # 构造动态字段映射（调用独立函数，便于复用）
                dynamic_fields = extract_player_stats_fields(
                    stats, goals_count, assists_count, yellow, red,
                    logger=logger,
                    context=f"event_{event_id}_{side}_{player_name}",
                )

                # stats_json 存全量原始数据，便于后续排查
                stats_json_str = json.dumps(stats, ensure_ascii=False)

                # 构造 INSERT 语句（动态字段）
                all_cols = (["match_id", "fbref_match_id", "team", "team_fbref",
                             "player_name", "fbref_player_id", "jersey_number",
                             "position", "is_starter", "stats_json", "stats_source",
                             "quality_flag"]
                            + list(dynamic_fields.keys()))
                # P1-15: 数据质量标记，区分「未登场全0」与「真实0数据」
                mp = int(dynamic_fields.get("minutes_played") or 0)
                if mp > 0:
                    qflag = "played_minutes"
                elif is_starter:
                    qflag = "subbed_zero"  # 首发但 0 分钟（红牌/极早伤退）
                else:
                    qflag = "did_not_play"  # 未替补登场，全 0 是真实的"未参与"
                all_vals = ([odds_match_id, event_id, team_name, team_name,
                             player_name, sofa_player_id, shirt_num, position,
                             is_starter, stats_json_str, "sofascore", qflag]
                            + list(dynamic_fields.values()))
                placeholders = ",".join(["?"] * len(all_cols))
                col_list = ",".join(all_cols)

                try:
                    cursor.execute(
                        f"""INSERT OR REPLACE INTO match_player_stats ({col_list})
                            VALUES ({placeholders})""",
                        all_vals,
                    )
                    counts["player_stats"] += 1
                except sqlite3.OperationalError as oe:
                    logger.error(f"[event {event_id} {side}] player_stats 写入失败: "
                                 f"{player_name} | {oe}")

                # ---------- 4. fbref_players (upsert) ----------
                try:
                    cursor.execute(
                        """INSERT OR IGNORE INTO fbref_players
                           (fbref_player_id, fbref_player_url, player_name_en,
                            primary_team_cn, primary_team_fbref, primary_position,
                            nationality, first_seen_match)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (sofa_player_id,
                         f"https://www.sofascore.com/api/v1/player/{sofa_player_id}",
                         player_name, team_name, team_name, position,
                         p.get("nationality", ""),
                         odds_match_id),
                    )
                    if cursor.rowcount > 0:
                        counts["players"] += 1
                except sqlite3.IntegrityError:
                    pass  # 球员已注册，正常情况

            # ---------- 4. match_missing_players (伤停球员) ----------
            # 调用独立函数（便于其他联赛采集复用）
            missing_players = side_data.get("missing_players", []) or []
            counts["missing_players"] += write_missing_players_to_db(
                cursor, odds_match_id, event_id, team_name,
                missing_players, logger
            )

        conn.commit()
        logger.debug(f"[event {event_id}] DB 写入完成: lineups={counts['lineups']} "
                     f"player_stats={counts['player_stats']} "
                     f"missing_players={counts['missing_players']} "
                     f"players_new={counts['players']}")

    except Exception as e:
        conn.rollback()
        logger.error(f"[event {event_id}] DB 写入异常，已回滚: {type(e).__name__}: {e}")
        logger.error(traceback.format_exc())
    return counts


# ============================================================
# 原始 JSON 落盘（用于排查数据缺失/解析错误）
# ============================================================

def save_raw_json(event_id: str, league: str,
                  event_detail: Optional[Dict[str, Any]],
                  stats: Optional[Dict[str, Any]],
                  lineups: Optional[Dict[str, Any]],
                  incidents: Optional[Dict[str, Any]],
                  logger: logging.Logger) -> bool:
    """将单场比赛 4 个接口的原始 JSON 落盘。

    目录: data/sofascore_raw/{league}/{event_id}/
    文件: event.json, statistics.json, lineups.json, incidents.json

    返回: True 成功，False 失败（失败仅记日志，绝不抛出 —— 冷存储失败不应影响DB热写入）
    """
    # SAFETY: 原始 JSON 是二级冷存储，任何存储介质异常（WinError 433 设备不存在 /
    # 路径写保护 / 磁盘满等）都不能中断主采集流程。因此本函数使用最外层宽泛 catch。
    try:
        out_dir = RAW_JSON_DIR / league / event_id
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            # 路径写保护 / 磁盘脱机 / 文件夹权限 / WinError 433 等
            logger.warning(
                f"[event {event_id}] 原始JSON目录创建失败 (OSError {e.errno})，"
                f"已跳过冷存储保存，不影响DB热写入: {e}"
            )
            return False
        except Exception as e:
            logger.warning(
                f"[event {event_id}] 原始JSON目录创建异常，已跳过冷存储保存，不影响DB写入: "
                f"{type(e).__name__}: {e}"
            )
            return False

        for fname, data in [("event.json", event_detail),
                            ("statistics.json", stats),
                            ("lineups.json", lineups),
                            ("incidents.json", incidents)]:
            if data is not None:
                try:
                    with open(out_dir / fname, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                except Exception as e:
                    logger.debug(
                        f"[event {event_id}] 保存 {fname} 失败 (已忽略，不影响DB写入): {e}"
                    )
        return True
    except Exception as e:
        # 任何意外：兜底捕获，保证调用方不中断
        logger.warning(
            f"[event {event_id}] 原始JSON保存总流程异常（已忽略，不影响DB写入）: "
            f"{type(e).__name__}: {e}"
        )
        return False


# ============================================================
# 单场比赛完整采集流程
# ============================================================

def collect_single_event(client: SofaScoreClient, event: Dict[str, Any],
                         league: str, season: str, conn: sqlite3.Connection,
                         logger: logging.Logger, dry_run: bool = False) -> Dict[str, Any]:
    """采集单场比赛的完整数据（4 个接口 + 解析 + 写库）。

    返回采集结果摘要: {event_id, status, counts, errors}
    """
    event_id = str(event.get("id", ""))
    parsed = parse_event_basics(event, league, season, logger)
    if not event_id:
        return {"event_id": "", "status": "failed", "counts": {}, "errors": ["missing event.id"]}

    home_team = parsed["home_team"]
    away_team = parsed["away_team"]
    match_date = parsed["match_date"]
    logger.info(f"[event {event_id}] 开始采集 | {league} | {home_team} vs {away_team} | {match_date}")

    # 4 个接口并发拉取（同一场内并行，提升效率）
    results: Dict[str, Optional[Dict[str, Any]]] = {}
    if getattr(client, "_pw_active", False):
        # C-20261014-084: CDP 后端（Playwright sync API）绑定 attach 所在线程，
        # 线程池内 evaluate 会报 "Cannot switch to a different thread"——
        # CDP 已激活时改为主线程顺序拉取（反爬状态下稳定性优先于速度）。
        fetchers = {
            "detail": fetch_event_detail,
            "statistics": fetch_event_statistics,
            "lineups": fetch_event_lineups,
            "incidents": fetch_event_incidents,
        }
        for tag, fn in fetchers.items():
            try:
                results[tag] = fn(client, event_id, logger)
            except Exception as e:
                logger.error(f"[event {event_id}] 接口 {tag} 异常: {type(e).__name__}: {e}")
                results[tag] = None
    else:
        with ThreadPoolExecutor(max_workers=CONCURRENT_WORKERS, thread_name_prefix=f"evt{event_id}") as ex:
            futures = {
                ex.submit(fetch_event_detail, client, event_id, logger): "detail",
                ex.submit(fetch_event_statistics, client, event_id, logger): "statistics",
                ex.submit(fetch_event_lineups, client, event_id, logger): "lineups",
                ex.submit(fetch_event_incidents, client, event_id, logger): "incidents",
            }
            for fut in as_completed(futures):
                tag = futures[fut]
                try:
                    results[tag] = fut.result()
                except Exception as e:
                    logger.error(f"[event {event_id}] 接口 {tag} 异常: {type(e).__name__}: {e}")
                    results[tag] = None

    detail = results.get("detail")
    stats = results.get("statistics")
    lineups_data = results.get("lineups")
    incidents_data = results.get("incidents")

    # 接口成功率统计
    ok_count = sum(1 for v in results.values() if v is not None)
    logger.info(f"[event {event_id}] 4 接口拉取完成 | 成功 {ok_count}/4 | "
                f"detail={'Y' if detail else 'N'} "
                f"stats={'Y' if stats else 'N'} "
                f"lineups={'Y' if lineups_data else 'N'} "
                f"incidents={'Y' if incidents_data else 'N'}")

    # 403 challenge 检测：反爬封禁已触发，跳过写库并中止整轮采集
    # C-20261014-084：若 4 接口经 CDP 兜底已全部成功（ok_count==4），curl 层的
    # challenge 标记不代表数据缺失——放行写库（数据完整），但仍保留标记供批量
    # 轮外层决定是否冷却；仅当数据有缺口才中止。
    # 2026-10-31 修正：未开赛比赛的 /statistics 本就 404（赛前无统计可拉），此前把它计入
    # "缺口"，叠加 curl 层 403 标记后误判为反爬封禁 → 整轮中止（德甲 R9 只成功 1/9，
    # 勒沃库森/奥格斯堡/门兴/沙尔克/不来梅 5 场赛前报告全空）。改为只按赛前必需的核心
    # 接口（detail/lineups/incidents）是否齐备判定：核心缺失才算真封禁，stats 缺失不阻断。
    core_ok = (detail is not None and lineups_data is not None and incidents_data is not None)
    if getattr(client, "challenge_detected", False) and not core_ok:
        logger.error(f"[event {event_id}] 检测到 Akamai 403 challenge，跳过写库并中止本轮采集")
        raise SofaScoreChallengeError(
            f"event {event_id} 触发 403 challenge（建议冷却 {CHALLENGE_COOLDOWN_SECONDS}s 后 --resume）"
        )
    if getattr(client, "challenge_detected", False):
        logger.info(f"[event {event_id}] curl 403 但 CDP 兜底核心接口齐备，数据可用，放行写库（challenge 标记保留）")

    # 原始 JSON 落盘（冷存储：失败仅WARNING，不中断DB热写入，不抛异常）
    try:
        save_raw_json(event_id, league, detail, stats, lineups_data, incidents_data, logger)
    except Exception as e:
        logger.warning(
            f"[event {event_id}] 原始JSON保存失败（调用方兜底捕获，已忽略，不影响DB写入）: "
            f"{type(e).__name__}: {e}"
        )

    # 解析
    team_stats = parse_team_statistics(stats or {}, event_id, logger)
    lineups_parsed = parse_lineups(lineups_data or {}, event_id, logger)
    incidents_parsed = parse_incidents(incidents_data or {}, event_id, logger)

    # 数据完整性校验日志
    lineup_home_count = len(lineups_parsed.get("home", {}).get("players", []))
    lineup_away_count = len(lineups_parsed.get("away", {}).get("players", []))
    missing_home = len(lineups_parsed.get("home", {}).get("missing_players", []))
    missing_away = len(lineups_parsed.get("away", {}).get("missing_players", []))
    logger.info(f"[event {event_id}] 解析完成 | 阵容确认={lineups_parsed.get('confirmed')} | "
                f"home球员={lineup_home_count}(伤停{missing_home}) "
                f"away球员={lineup_away_count}(伤停{missing_away}) | "
                f"球队级统计 home={len(team_stats.get('home', {}))}项 | "
                f"事件: 进球{len(incidents_parsed['goals'])} "
                f"换人{len(incidents_parsed['substitutions'])} "
                f"红黄牌{len(incidents_parsed['cards'])}")

    counts: Dict[str, int] = {}
    errors: List[str] = []

    if ok_count < 4:
        missing = [tag for tag, v in results.items() if v is None]
        errors.append(f"接口失败: {','.join(missing)}")

    # 写库
    if not dry_run:
        try:
            counts = write_match_to_db(conn, parsed, team_stats, lineups_parsed,
                                       incidents_parsed, logger)
            logger.info(f"[event {event_id}] 写库完成 | "
                        f"lineups={counts.get('lineups', 0)} "
                        f"player_stats={counts.get('player_stats', 0)} "
                        f"missing={counts.get('missing_players', 0)} "
                        f"players_new={counts.get('players', 0)} "
                        f"mapping={'新增' if counts.get('mapping') else '已存在'}")
        except Exception as e:
            errors.append(f"DB 写入异常: {e}")
            logger.error(f"[event {event_id}] DB 写入异常: {e}")
    else:
        logger.info(f"[event {event_id}] --dry-run 模式，跳过写库")

    return {
        "event_id": event_id,
        "league": league,
        "match": f"{home_team} vs {away_team}",
        "date": match_date,
        "status": "ok" if not errors else "partial",
        "event_status": parsed.get("status", ""),
        "counts": counts,
        "errors": errors,
        "api_success": ok_count,
    }


# ============================================================
# 主流程：单联赛采集 + 全联赛调度
# ============================================================

def parse_rounds_range(rounds_arg: str) -> Optional[Tuple[int, int]]:
    """解析 --rounds 参数，如 '1-5' 返回 (1, 5)，'3' 返回 (3, 3)。"""
    if not rounds_arg:
        return None
    try:
        if "-" in rounds_arg:
            start, end = map(int, rounds_arg.split("-"))
            return start, end
        return int(rounds_arg), int(rounds_arg)
    except ValueError:
        return None


def collect_league(client: SofaScoreClient, league: str, season: str,
                   rounds_range: Optional[Tuple[int, int]],
                   limit: Optional[int], resume: bool, dry_run: bool,
                   progress: ProgressTracker, conn: sqlite3.Connection,
                   logger: logging.Logger,
                   upcoming_window: Optional[int] = None) -> List[Dict[str, Any]]:
    """采集单联赛所有轮次的所有比赛。"""
    logger.info("=" * 60)
    logger.info(f"开始采集联赛: {league} | season={season} | rounds={rounds_range} | "
                f"upcoming_window={upcoming_window} | "
                f"limit={limit} | resume={resume} | dry_run={dry_run}")
    logger.info("=" * 60)

    # 1. 获取所有轮次
    all_rounds = fetch_all_rounds(client, league, season, logger)
    if not all_rounds:
        logger.warning(f"[{league}] 无轮次数据，跳过")
        return []

    # 2. 过滤轮次
    if rounds_range:
        start, end = rounds_range
        all_rounds = [r for r in all_rounds if start <= r.get("round", 0) <= end]
        logger.info(f"[{league}] 过滤后保留轮次: {start}~{end}, 共 {len(all_rounds)} 轮")

    # C-20260926-103: 日期窗口选轮——SofaScore 轮次号与自然日不严格对应
    # （国际比赛日拆轮、延期比赛留在原轮），写死轮次号会导致赛程漏采。
    # 按每轮事件开赛时间戳保留与 [今天00:00, 今天+N天24:00] 重叠的轮；
    # 轮次按时间排序，遇到整轮晚于窗口即停止扫描后续轮。
    # C-20261201-004: 仅前瞻会导致赛前 3 天窗口外开赛的轮次永不入库
    # （fbref_match_mapping 缺失 → 复盘无法取 event_id → 事件时间线/技术统计为空）。
    # 窗口改为 [今天00:00 - LOOKBACK_DAYS, 今天00:00 + (upcoming_window+1) 天]，
    # 已完赛回看段用于补齐赛后 mapping。
    LOOKBACK_DAYS = 7
    win_start_ts = win_end_ts = None
    if upcoming_window:
        today0 = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        win_start_ts = (today0 - timedelta(days=LOOKBACK_DAYS)).timestamp()
        win_end_ts = (today0 + timedelta(days=upcoming_window + 1)).timestamp()
        logger.info(
            f"[{league}] 日期窗口选轮: 回看 {LOOKBACK_DAYS} 天 + 未来 {upcoming_window} 天"
            f"（{(today0 - timedelta(days=LOOKBACK_DAYS)):%Y-%m-%d} ~ "
            f"{(today0 + timedelta(days=upcoming_window)):%Y-%m-%d}）"
        )

    # 3. 拉取每轮的比赛列表（日期窗口模式下按开赛时间过滤）
    all_events: List[Dict[str, Any]] = []
    kept_rounds = 0
    for r in all_rounds:
        round_num = r.get("round")
        events = fetch_round_events(client, league, season, round_num, logger)
        if upcoming_window:
            if not events:
                continue  # 尚未发布赛程，不中断（个别轮空不代表后续轮空）
            ts_list = [e.get("startTimestamp", 0) for e in events]
            rmin, rmax = min(ts_list), max(ts_list)
            if rmax < win_start_ts:
                continue  # 整轮已结束
            if rmin > win_end_ts:
                logger.info(f"[{league}] R{round_num} 全部晚于窗口，停止扫描后续轮")
                break
            kept_rounds += 1
        all_events.extend(events)
    if upcoming_window:
        logger.info(f"[{league}] 日期窗口命中 {kept_rounds} 轮 / {len(all_events)} 场")

    total = len(all_events)
    logger.info(f"[{league}] 共扫描到 {total} 场比赛")

    if limit:
        all_events = all_events[:limit]
        logger.info(f"[{league}] --limit={limit} 截断，实际处理 {len(all_events)} 场")

    # 4. 断点续传过滤
    if resume:
        before = len(all_events)
        all_events = [e for e in all_events
                      if not progress.is_done(league, str(e.get("id", "")))]
        skipped = before - len(all_events)
        logger.info(f"[{league}] --resume 模式: 跳过已采集 {skipped} 场，剩余 {len(all_events)} 场")

    if not all_events:
        logger.info(f"[{league}] 无待采集比赛")
        return []

    # 5. 串行采集每场比赛（场内 4 接口并发，场间串行避免限流）
    results: List[Dict[str, Any]] = []
    success_count = 0
    fail_count = 0
    partial_count = 0

    for idx, event in enumerate(all_events, 1):
        event_id = str(event.get("id", ""))
        logger.info(f"[{league}] 进度 {idx}/{len(all_events)} ({idx*100//len(all_events)}%) | "
                    f"event_id={event_id}")
        try:
            r = collect_single_event(client, event, league, season, conn, logger, dry_run)
            results.append(r)
            if r["status"] == "ok":
                success_count += 1
            elif r["status"] == "partial":
                partial_count += 1
            else:
                fail_count += 1
            # 仅对已结束比赛标记进度；未结束比赛（notstarted/inprogress）不标记，
            # 下次运行自动重试，避免提前采集致数据永久缺失
            event_status = str(r.get("event_status", "")).lower()
            is_finished = event_status in ("finished", "ended")
            if not dry_run and is_finished:
                progress.mark_done(league, event_id)
            elif not dry_run:
                logger.info(f"[{league}] event {event_id} 未结束（status={event_status}），不标记进度，留待下次重试")
        except SofaScoreChallengeError as ce:
            logger.error(f"[{league}] Akamai 反爬封禁，立即中止整轮采集: {ce}")
            logger.error(f"[{league}] 当前场未写入进度，请冷却 {CHALLENGE_COOLDOWN_SECONDS}s 后 --resume 续传")
            progress._save()
            break
        except KeyboardInterrupt:
            logger.warning(f"[{league}] 用户中断 (Ctrl+C)，已保存进度，可 --resume 续传")
            progress._save()
            break
        except Exception as e:
            logger.error(f"[{league}] event {event_id} 采集异常: {type(e).__name__}: {e}")
            logger.error(traceback.format_exc())
            fail_count += 1
            results.append({"event_id": event_id, "league": league,
                            "status": "failed", "errors": [str(e)], "counts": {}})

    logger.info(f"[{league}] 联赛采集完成 | 总 {len(results)} 场 | "
                f"成功 {success_count} 部分 {partial_count} 失败 {fail_count}")
    return results


def run_main(leagues: List[str], season: str, rounds_range: Optional[Tuple[int, int]],
             limit: Optional[int], resume: bool, dry_run: bool,
             cookies: Optional[str] = None,
             upcoming_window: Optional[int] = None) -> None:
    """主入口。"""
    logger = setup_logging(season)
    progress = ProgressTracker(season)
    client = SofaScoreClient(logger, cookies=cookies)

    # DB 连接
    conn: Optional[sqlite3.Connection] = None
    if not dry_run:
        if not DB_PATH.exists():
            logger.error(f"数据库不存在: {DB_PATH} | 请先创建 odds.db")
            return
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=CONNECT_TIMEOUT)
        # 并发写入安全：WAL 模式 + 30 秒锁等待（另一爬虫持锁做 HTTP 时可等它释放再写）
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        init_db_schema_if_needed(conn, logger)
        logger.info(f"已连接数据库: {DB_PATH} | WAL ON | busy_timeout={BUSY_TIMEOUT_MS}ms | connect_timeout={CONNECT_TIMEOUT}s")
    else:
        logger.info("--dry-run 模式：不连接数据库，仅采集并落盘 JSON")

    # 汇总报告
    summary: Dict[str, Any] = {
        "run_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "season": season,
        "leagues": leagues,
        "rounds_range": list(rounds_range) if rounds_range else None,
        "upcoming_window": upcoming_window,
        "limit": limit,
        "resume": resume,
        "dry_run": dry_run,
        "league_results": {},
        "totals": {"events": 0, "ok": 0, "partial": 0, "failed": 0,
                   "lineups": 0, "player_stats": 0, "players_new": 0},
    }

    t_start = time.time()
    try:
        for league in leagues:
            if league not in LEAGUES_CONFIG:
                logger.error(f"未知联赛: {league}，跳过")
                continue
            if season not in LEAGUES_CONFIG[league]["seasons"]:
                logger.error(f"联赛 {league} 不支持赛季 {season}，跳过")
                continue

            league_results = collect_league(
                client, league, season, rounds_range, limit, resume, dry_run,
                progress, conn, logger, upcoming_window=upcoming_window,
            )
            summary["league_results"][league] = league_results
            for r in league_results:
                summary["totals"]["events"] += 1
                summary["totals"][r["status"]] = summary["totals"].get(r["status"], 0) + 1
                counts = r.get("counts", {}) or {}
                summary["totals"]["lineups"] += counts.get("lineups", 0)
                summary["totals"]["player_stats"] += counts.get("player_stats", 0)
                summary["totals"]["players_new"] += counts.get("players", 0)
    finally:
        client.close()
        if conn:
            conn.close()
        elapsed = int(time.time() - t_start)
        summary["elapsed_seconds"] = elapsed

        # 保存汇总报告
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        summary_file = LOG_DIR / f"sofascore_collector_summary_{ts}.json"
        try:
            with open(summary_file, "w", encoding="utf-8") as f:
                json.dump(summary, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"汇总报告保存失败: {e}")

        logger.info("=" * 70)
        logger.info("采集流程结束")
        logger.info(f"总耗时: {elapsed}s")
        logger.info(f"采集场次: {summary['totals']['events']} "
                    f"(成功 {summary['totals']['ok']} / "
                    f"部分 {summary['totals']['partial']} / "
                    f"失败 {summary['totals']['failed']})")
        if not dry_run:
            logger.info(f"写入 lineups: {summary['totals']['lineups']} 行")
            logger.info(f"写入 player_stats: {summary['totals']['player_stats']} 行")
            logger.info(f"新增球员注册: {summary['totals']['players_new']} 人")
        logger.info(f"汇总报告: {summary_file}")
        logger.info("=" * 70)


# ============================================================
# CLI 入口
# ============================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="SofaScore 五大联赛批量数据采集器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 全量采集五大联赛 25/26 赛季
  python final_sofascore_collector.py --leagues all --season 25/26

  # 仅采集英超前 5 轮（试跑）
  python final_sofascore_collector.py --leagues 英超 --season 25/26 --rounds 1-5 --limit 5

  # 断点续传
  python final_sofascore_collector.py --leagues all --season 25/26 --resume

  # 仅采集不写库（验证数据可拉取）
  python final_sofascore_collector.py --leagues 西甲 --season 25/26 --dry-run --limit 3

  # 日期窗口选轮（C-20260926-103）：自动采集未来 3 天涉及的全部轮次（轮次号无需手填）
  python final_sofascore_collector.py --leagues all --season 26/27 --upcoming-window 3
        """,
    )
    parser.add_argument("--leagues", type=str, default="all",
                        help="联赛列表，逗号分隔（英超,西甲,意甲,德甲,法甲）或 all")
    parser.add_argument("--season", type=str, default=None,
                        help="赛季（如 26/27, 25/26；默认=当前赛季自动推导，C-20261024-207）")
    parser.add_argument("--rounds", type=str, default=None,
                        help="轮次范围（如 1-5 或 3）；与 --upcoming-window 互斥")
    parser.add_argument("--upcoming-window", type=int, default=None, metavar="DAYS",
                        help="C-20260926-103: 按日期窗口自动选轮，"
                             "采集自今天起 DAYS 天内开赛比赛所属的全部轮次（如 3）；"
                             "与 --rounds 互斥")
    parser.add_argument("--limit", type=int, default=None,
                        help="每联赛最多采集场次（用于试跑）")
    parser.add_argument("--resume", action="store_true",
                        help="断点续传：跳过已采集比赛")
    parser.add_argument("--dry-run", action="store_true",
                        help="仅采集不写库，原始 JSON 仍会落盘")
    parser.add_argument("--post-match", metavar="EVENT_ID", default=None,
                        help="赛后采集调试：单场 event 拉取+解析（detail/statistics/lineups/incidents），不写库")
    parser.add_argument("--recollect", metavar="EVENT_IDS", default=None,
                        help="单场/多场重采写库（C-062）：逗号分隔 event_id 列表，"
                             "先 fetch_event_detail 取 event dict 再调 collect_single_event 写库（幂等 INSERT OR REPLACE）；"
                             "需配合 --leagues <单联赛> --season <赛季> 指定联赛与赛季")
    parser.add_argument("--cookies", type=str, default=None,
                        help="手动导出的 Cookie JSON 路径（默认 data/cookies_sofascore.json，"
                             "从 Edge 浏览器访问 sofascore.com 解决 Akamai challenge 后导出）")

    args = parser.parse_args()
    # C-20261024-207: 赛季不手传——默认取当前赛季（原默认 25/26 已过期，会静默采错赛季）
    args.season = args.season or current_season()

    # 单场/多场重采写库模式（C-20260923-062）：复用 collect_single_event，幂等覆盖
    if args.recollect:
        event_ids = [e.strip() for e in args.recollect.split(",") if e.strip()]
        league = args.leagues if args.leagues.lower() != "all" else ""
        season = args.season
        if not league or "," in league:
            print("❌ --recollect 需配合 --leagues <单联赛>（不可用 all 或多联赛逗号）")
            sys.exit(1)
        if league not in LEAGUES_CONFIG:
            print(f"❌ 未知联赛: {league}")
            sys.exit(1)
        if season not in LEAGUES_CONFIG[league]["seasons"]:
            print(f"❌ 联赛 {league} 不支持赛季 {season}")
            sys.exit(1)
        if not DB_PATH.exists():
            print(f"❌ 数据库不存在: {DB_PATH}")
            sys.exit(1)

        logger = setup_logging("recollect")
        logger.info(f"[--recollect] 目标 {len(event_ids)} 场 | {league} {season} | {event_ids}")
        client = SofaScoreClient(logger=logger, cookies=args.cookies)
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=CONNECT_TIMEOUT)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        init_db_schema_if_needed(conn, logger)
        totals = {"ok": 0, "partial": 0, "failed": 0, "player_stats": 0}
        try:
            for eid in event_ids:
                event = fetch_event_detail(client, eid, logger)
                if not event:
                    logger.error(f"[--recollect] event {eid} /event 接口拉取失败，跳过")
                    totals["failed"] += 1
                    continue
                result = collect_single_event(client, event, league, season, conn, logger, dry_run=False)
                counts = result.get("counts", {}) or {}
                totals[result["status"]] = totals.get(result["status"], 0) + 1
                totals["player_stats"] += counts.get("player_stats", 0)
                logger.info(f"[--recollect] event={eid} status={result['status']} "
                            f"player_stats={counts.get('player_stats', 0)} "
                            f"lineups={counts.get('lineups', 0)}")
        finally:
            client.close()
            conn.close()
        logger.info("=" * 60)
        logger.info(f"[--recollect] 完成 | ok={totals['ok']} partial={totals['partial']} "
                    f"failed={totals['failed']} | player_stats 写入={totals['player_stats']} 行")
        logger.info("=" * 60)
        return

    logger = setup_logging("post-match")

    # 赛后采集调试模式：单场拉取+解析，不写库（批量触发走 scripts/run_post_match_pipeline.py）
    if args.post_match:
        client = SofaScoreClient(logger=logger, cookies=args.cookies)
        try:
            data = collect_post_match(client, args.post_match, logger)
            if data is None:
                print(f"\n❌ event {args.post_match} 赛后采集失败（未结束或数据缺失），详见日志")
                sys.exit(1)
            print(f"\n✅ 赛后采集成功 event={args.post_match}")
            print(f"   比赛: {data['home_team']} {data['score']} {data['away_team']} (半场 {data['half_score']})")
            print(f"   日期: {data['match_date']} | 状态: {data['status_type']}/{data['status_code']}")
            stats = data["stats"]
            print(f"   球队统计: home={len(stats.get('home', {}))}项 away={len(stats.get('away', {}))}项")
            print(f"     射正: home={stats.get('home', {}).get('shotsOnTarget')} "
                  f"away={stats.get('away', {}).get('shotsOnTarget')}")
            print(f"     控球: home={stats.get('home', {}).get('ballPossession')} "
                  f"away={stats.get('away', {}).get('ballPossession')}")
            print(f"     xG:   home={stats.get('home', {}).get('expectedGoals')} "
                  f"away={stats.get('away', {}).get('expectedGoals')}")
            lineups = data["lineups"]
            print(f"   阵容: confirmed={lineups.get('confirmed')}")
            for side in ("home", "away"):
                sd = lineups.get(side, {})
                starters = sum(1 for p in sd.get("players", []) if p.get("is_starter"))
                print(f"     {side}: 阵型={sd.get('formation')} 首发={starters} 伤停={len(sd.get('missing_players', []))}")
            inc = data["incidents"]
            print(f"   事件: 进球={len(inc['goals'])} 换人={len(inc['substitutions'])} 红黄牌={len(inc['cards'])}")
        finally:
            client.close()
        return

    # 解析联赛
    if args.leagues.lower() == "all":
        leagues = list(LEAGUES_CONFIG.keys())
    else:
        leagues = [s.strip() for s in args.leagues.split(",") if s.strip()]

    # 解析轮次
    rounds_range = parse_rounds_range(args.rounds)

    # C-20260926-103: --rounds 与 --upcoming-window 互斥
    if rounds_range and args.upcoming_window:
        print("❌ --rounds 与 --upcoming-window 互斥，请只指定一种选轮方式")
        sys.exit(1)
    if args.upcoming_window is not None and args.upcoming_window < 1:
        print("❌ --upcoming-window 必须 >= 1（天）")
        sys.exit(1)

    # 校验 curl_cffi
    if not _HAS_CURL_CFFI:
        print("⚠️  警告: curl_cffi 未安装，无法绕过 Akamai 反爬，可能全部 403。")
        print("   建议先执行: pip install curl_cffi")
        resp = input("是否继续? (y/N): ").strip().lower()
        if resp != "y":
            sys.exit(0)

    run_main(leagues, args.season, rounds_range, args.limit, args.resume, args.dry_run,
             cookies=args.cookies, upcoming_window=args.upcoming_window)


if __name__ == "__main__":
    main()
