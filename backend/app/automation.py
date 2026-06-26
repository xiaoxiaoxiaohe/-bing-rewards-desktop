from __future__ import annotations

import random
import importlib.util
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .proxy_provider import ProxyInfo


DEFAULT_BING_MARKET = "zh-CN"
DEFAULT_BING_COUNTRY = "CN"
DEFAULT_BROWSER_LOCALE = "zh-CN"
DEFAULT_ACCEPT_LANGUAGES = "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7"
DEFAULT_TIMEZONE = "Asia/Shanghai"
CHINA_BING_URL = "https://cn.bing.com/?mkt=zh-CN&setlang=zh-CN&cc=CN&ensearch=0"
CHINA_REWARDS_URL = "https://rewards.bing.com/?mkt=zh-CN&setlang=zh-CN&cc=CN"
SEARCH_BATCH_SIZE = 8
MAX_SEARCH_BATCHES = 5


@dataclass
class AutomationResult:
    status: str
    total_points: int
    today_points: int
    streak_days: int
    message: str
    screenshot_path: str | None = None


LogCallback = Callable[[str, str], None]


class SimulatedRewardsAutomation:
    """Safe default executor for testing queue, logging, and UI behavior."""

    def run(
        self,
        account: dict[str, Any],
        settings: dict[str, Any],
        log: LogCallback,
    ) -> AutomationResult:
        log("INFO", "模拟模式：开始执行登录、签到、PC 搜索和积分读取")
        time.sleep(0.05)
        email = account["email"].lower()
        if "verify" in email or "captcha" in email:
            return AutomationResult(
                status="needs_attention",
                total_points=account.get("total_points", 0),
                today_points=account.get("today_points", 0),
                streak_days=account.get("streak_days", 0),
                message="检测到需要人工验证的账号标记",
            )
        gained = 600 + random.randint(0, 50)
        today_points = max(int(account.get("today_points", 0)), gained)
        total_points = int(account.get("total_points", 0)) + today_points
        streak_days = int(account.get("streak_days", 0)) + 1
        log("INFO", f"模拟模式：任务完成，今日积分 {today_points}")
        return AutomationResult(
            status="succeeded",
            total_points=total_points,
            today_points=today_points,
            streak_days=streak_days,
            message="模拟任务完成",
        )


class SeleniumRewardsAutomation:
    """Browser automation entrypoint.

    This class follows the upstream idealzhou1/bing-auto-rewards script by
    loading bingZDH.py and calling its core functions. The desktop app only
    wraps account selection, queueing, logs, and persistence around that flow.
    It intentionally does not automate coupon redemption or CAPTCHA handling.
    """

    def run(
        self,
        account: dict[str, Any],
        settings: dict[str, Any],
        log: LogCallback,
    ) -> AutomationResult:
        try:
            upstream = _load_upstream_module()
            import undetected_chromedriver as uc
        except Exception as exc:  # pragma: no cover - depends on local install
            return AutomationResult(
                status="failed",
                total_points=int(account.get("total_points", 0)),
                today_points=int(account.get("today_points", 0)),
                streak_days=int(account.get("streak_days", 0)),
                message=f"上游脚本或 Selenium 依赖不可用: {exc}",
            )

        _configure_upstream_module(upstream, settings, log)
        options = upstream.create_chrome_options()
        _apply_browser_locale_to_options(options)
        temp_dir = tempfile.mkdtemp(
            prefix="rewards_desktop_chrome_",
            dir=_chrome_profile_root(),
        )
        options.add_argument(f"--user-data-dir={temp_dir}")
        active_proxy = ProxyInfo.from_dict(settings.get("active_proxy"))
        if active_proxy is not None:
            _apply_proxy_to_chrome_options(options, active_proxy, extension_root=_proxy_extension_root())
            log("INFO", f"已为 Chrome 配置代理 {active_proxy.host}:{active_proxy.port}")
        chrome_major = str(settings.get("chrome_major_version") or "").strip()
        kwargs: dict[str, Any] = {"options": options}
        if chrome_major:
            kwargs["version_main"] = int(chrome_major)

        driver = None
        timeout_timer: threading.Timer | None = None
        try:  # pragma: no cover - real browser flow is integration-only
            group_name = str(account.get("group_name") or "default")
            email = account["email"]
            log("INFO", "正在启动 Chrome，并沿用上游 bingZDH.py 执行流程")
            driver = uc.Chrome(**kwargs)
            _apply_driver_locale(driver, log)
            timeout_timer = _start_driver_timeout_timer(
                driver,
                int(settings.get("account_run_timeout_minutes", 10)),
                log,
            )
            search_words = upstream.get_bing_hotwords()
            upstream.login_bing(driver, email, account["password"], 0, group_name)
            upstream.sign_in_rewards(driver, 0, email, group_name)
            upstream.click_reward_tasks(driver, 0, email, group_name)
            total_raw, today_raw = self._search_until_daily_target(
                upstream=upstream,
                driver=driver,
                email=email,
                search_words=search_words,
                group_name=group_name,
                settings=settings,
                log=log,
            )
            total_points = _safe_int(total_raw, int(account.get("total_points", 0)))
            today_points = _safe_int(today_raw, int(account.get("today_points", 0)))
            streak_days = int(account.get("streak_days", 0)) + 1
            target = int(settings.get("daily_points_target", 160))
            return AutomationResult(
                status="succeeded",
                total_points=total_points,
                today_points=today_points,
                streak_days=streak_days,
                message=f"今日积分 {today_points}/{target}，账号任务已结束",
            )
        except Exception as exc:
            screenshot = self._screenshot(driver, account["email"])
            status = "needs_attention" if _is_attention_error(str(exc)) else "failed"
            return AutomationResult(
                status=status,
                total_points=int(account.get("total_points", 0)),
                today_points=int(account.get("today_points", 0)),
                streak_days=int(account.get("streak_days", 0)),
                message=f"上游自动化流程异常: {exc}",
                screenshot_path=screenshot,
            )
        finally:
            if timeout_timer is not None:
                timeout_timer.cancel()
            if driver is not None:
                try:
                    upstream.logout_bing(driver)
                except Exception:
                    pass
                try:
                    driver.quit()
                except Exception:
                    pass

    def _screenshot(self, driver: Any, email: str) -> str | None:
        if driver is None:
            return None

    def _search_until_daily_target(
        self,
        upstream: Any,
        driver: Any,
        email: str,
        search_words: list[str],
        group_name: str,
        settings: dict[str, Any],
        log: LogCallback,
    ) -> tuple[Any, Any]:
        target = int(settings.get("daily_points_target", 160))
        min_delay = int(settings.get("search_delay_min", 10))
        max_delay = max(int(settings.get("search_delay_max", 30)), min_delay)
        return _batched_search_until_daily_target(
            upstream=upstream,
            driver=driver,
            email=email,
            search_words=search_words,
            settings=settings,
            log=log,
            target=target,
            min_delay=min_delay,
            max_delay=max_delay,
        )
        total_raw, today_raw = upstream.get_bing_points(driver)
        log("INFO", f"当前今日积分 {today_raw}/{target}")
        if _points_reached_target(today_raw, target):
            log("INFO", f"今日积分已达标 {today_raw}/{target}，关闭 Chrome 并切换账号")
            return total_raw, today_raw

        for index, word in enumerate(search_words, start=1):
            delay = random.randint(min_delay, max_delay)
            log("INFO", f"等待 {delay} 秒后进行第 {index} 次搜索")
            time.sleep(delay)
            driver.get(upstream.BING_URL)
            search_box = upstream.WebDriverWait(driver, 10).until(
                upstream.EC.visibility_of_element_located((upstream.By.NAME, "q"))
            )
            search_box.clear()
            search_box.send_keys(word)
            search_box.submit()
            log("INFO", f"账号 {email} 搜索：{word}")
            time.sleep(3)
            total_raw, today_raw = upstream.get_bing_points(driver)
            log("INFO", f"搜索后今日积分 {today_raw}/{target}")
            if _points_reached_target(today_raw, target):
                log("INFO", f"今日积分已达标 {today_raw}/{target}，关闭 Chrome 并切换账号")
                return total_raw, today_raw
            if index % 4 == 0:
                try:
                    current, total = upstream.get_pc_search_progress(driver)
                    log("INFO", f"电脑搜索进度 {current}/{total}")
                    if _points_reached_target(current, target):
                        return total_raw, current
                except Exception as exc:
                    log("WARN", f"读取电脑搜索进度失败: {exc}")

        log("WARN", f"搜索词已用完，今日积分仍未达到 {target}")
        return total_raw, today_raw
        try:
            safe = email.replace("@", "_").replace(".", "_")
            path = f"screenshot_{safe}_{int(time.time())}.png"
            driver.save_screenshot(path)
            return path
        except Exception:
            return None


def build_automation(mode: str) -> SimulatedRewardsAutomation | SeleniumRewardsAutomation:
    if mode == "selenium":
        return SeleniumRewardsAutomation()
    return SimulatedRewardsAutomation()


def _batched_search_until_daily_target(
    upstream: Any,
    driver: Any,
    email: str,
    search_words: list[str],
    settings: dict[str, Any],
    log: LogCallback,
    target: int,
    min_delay: int,
    max_delay: int,
) -> tuple[Any, Any]:
    total_raw, today_raw = upstream.get_bing_points(driver)
    log("INFO", f"Current today points {today_raw}/{target}")
    if _points_reached_target(today_raw, target):
        log("INFO", f"Daily target reached {today_raw}/{target}; closing Chrome and switching account")
        return total_raw, today_raw

    search_index = 0
    for batch_index in range(1, MAX_SEARCH_BATCHES + 1):
        batch_words = search_words[search_index: search_index + SEARCH_BATCH_SIZE]
        if not batch_words:
            break
        log(
            "INFO",
            f"Search batch {batch_index}/{MAX_SEARCH_BATCHES}: "
            f"{len(batch_words)} searches before points check",
        )
        for word in batch_words:
            search_index += 1
            delay = random.randint(min_delay, max_delay)
            log("INFO", f"Waiting {delay}s before search {search_index}")
            time.sleep(delay)
            driver.get(upstream.BING_URL)
            search_box = upstream.WebDriverWait(driver, 10).until(
                upstream.EC.visibility_of_element_located((upstream.By.NAME, "q"))
            )
            search_box.clear()
            search_box.send_keys(word)
            search_box.submit()
            log("INFO", f"Account {email} search: {word}")
            time.sleep(3)

        total_raw, today_raw = upstream.get_bing_points(driver)
        log("INFO", f"After batch {batch_index}, today points {today_raw}/{target}")
        if _points_reached_target(today_raw, target):
            log("INFO", f"Daily target reached {today_raw}/{target}; closing Chrome and switching account")
            return total_raw, today_raw

    log("WARN", f"Search batches ended at {today_raw}/{target}; switching to next account")
    return total_raw, today_raw


def _points_reached_target(value: Any, target: int) -> bool:
    return _safe_int(value, -1) >= int(target)


def _start_driver_timeout_timer(
    driver: Any,
    timeout_minutes: int,
    log: LogCallback,
) -> threading.Timer | None:
    if timeout_minutes <= 0:
        return None

    def close_driver() -> None:
        log("ERROR", f"账号运行超过 {timeout_minutes} 分钟，正在关闭 Chrome")
        try:
            driver.quit()
        except Exception:
            pass

    timer = threading.Timer(timeout_minutes * 60, close_driver)
    timer.daemon = True
    timer.start()
    return timer


def _apply_proxy_to_chrome_options(
    options: Any,
    proxy: ProxyInfo | None,
    extension_root: Path | None = None,
) -> Path | None:
    if proxy is None:
        return None
    if not proxy.username:
        options.add_argument(f"--proxy-server={proxy.proxy_url(include_auth=False)}")
        return None

    extension_path = _create_proxy_auth_extension(proxy, extension_root=extension_root)
    options.add_argument(f"--load-extension={extension_path}")
    return extension_path


def _create_proxy_auth_extension(
    proxy: ProxyInfo,
    extension_root: Path | None = None,
) -> Path:
    root = extension_root or Path(tempfile.mkdtemp(prefix="rewards_proxy_ext_"))
    extension_path = root / f"proxy_{proxy.host}_{proxy.port}_{int(time.time() * 1000)}"
    extension_path.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": "1.0.0",
        "manifest_version": 2,
        "name": "Rewards Proxy Auth",
        "permissions": [
            "proxy",
            "tabs",
            "unlimitedStorage",
            "storage",
            "<all_urls>",
            "webRequest",
            "webRequestBlocking",
        ],
        "background": {"scripts": ["background.js"]},
        "minimum_chrome_version": "22.0.0",
    }
    background = f"""
const config = {{
  mode: "fixed_servers",
  rules: {{
    singleProxy: {{
      scheme: {json.dumps(proxy.protocol)},
      host: {json.dumps(proxy.host)},
      port: {int(proxy.port)}
    }},
    bypassList: ["localhost", "127.0.0.1"]
  }}
}};

chrome.proxy.settings.set({{value: config, scope: "regular"}}, function() {{}});
chrome.webRequest.onAuthRequired.addListener(
  function(details) {{
    return {{
      authCredentials: {{
        username: {json.dumps(proxy.username)},
        password: {json.dumps(proxy.password)}
      }}
    }};
  }},
  {{urls: ["<all_urls>"]}},
  ["blocking"]
);
""".strip()
    (extension_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (extension_path / "background.js").write_text(background, encoding="utf-8")
    return extension_path


def _proxy_extension_root() -> Path:
    root = _runtime_root() / "proxy_extensions"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _chrome_profile_root() -> Path:
    root = _runtime_root() / "chrome_profiles"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _runtime_root() -> Path:
    configured = str(os.environ.get("BING_REWARDS_DESKTOP_RUNTIME_DIR") or "").strip()
    if configured:
        return Path(configured)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "BingRewardsDesktop" / "runtime"
    return Path(tempfile.gettempdir()) / "BingRewardsDesktop" / "runtime"


class _ForwardLogHandler(logging.Handler):
    def __init__(self, callback: LogCallback):
        super().__init__()
        self.callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        self.callback(record.levelname, record.getMessage())


def _load_upstream_module() -> Any:
    root = Path(__file__).resolve().parents[2]
    script_path = root / "upstream" / "bingZDH.py"
    if not script_path.exists():
        raise FileNotFoundError(f"未找到上游脚本: {script_path}")
    module_name = "upstream_bingZDH_runtime"
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载上游脚本: {script_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _configure_upstream_module(upstream: Any, settings: dict[str, Any], log: LogCallback) -> None:
    upstream.HEADLESS = bool(settings.get("headless", True))
    upstream.SLEEP_BETWEEN_SEARCH = (
        int(settings.get("search_delay_min", 10)),
        int(settings.get("search_delay_max", 30)),
    )
    upstream.BING_URL = CHINA_BING_URL
    upstream.REWARDS_URL = CHINA_REWARDS_URL
    upstream.logger.addHandler(_ForwardLogHandler(log))


def _apply_browser_locale_to_options(options: Any) -> None:
    options.add_argument(f"--lang={DEFAULT_BROWSER_LOCALE}")
    options.add_argument(f"--accept-lang={DEFAULT_ACCEPT_LANGUAGES}")
    if hasattr(options, "add_experimental_option"):
        options.add_experimental_option(
            "prefs",
            {"intl.accept_languages": DEFAULT_ACCEPT_LANGUAGES},
        )


def _apply_driver_locale(driver: Any, log: LogCallback) -> None:
    try:
        driver.execute_cdp_cmd(
            "Emulation.setLocaleOverride",
            {"locale": DEFAULT_BROWSER_LOCALE},
        )
        driver.execute_cdp_cmd(
            "Emulation.setTimezoneOverride",
            {"timezoneId": DEFAULT_TIMEZONE},
        )
    except Exception as exc:
        log("WARN", f"设置 Chrome 中国区域/时区失败: {exc}")


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        match = re.search(r"\d[\d,]*", str(value or ""))
        if not match:
            return default
        try:
            return int(match.group(0).replace(",", ""))
        except ValueError:
            return default



def _is_attention_error(message: str) -> bool:
    lowered = message.lower()
    markers = [
        "验证码",
        "验证",
        "二次",
        "通行密钥",
        "passkey",
        "locked",
        "lock",
        "密码错误",
        "account",
        "temporarily",
    ]
    return any(marker in lowered or marker in message for marker in markers)
