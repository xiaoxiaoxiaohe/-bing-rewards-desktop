from __future__ import annotations

import queue
import re
import threading
from typing import Any

import requests

from .automation import AutomationResult, build_automation
from .network_guard import NetworkGuard
from .proxy_provider import ProxyInfo, YiDailiProxyProvider
from .repository import Repository


DEFAULT_PROXY_FAILURE_MESSAGE = (
    "Proxy acquisition failed. Check API URL, balance, IP whitelist, "
    "and response format."
)
DEFAULT_PROXY_VALIDATION_URLS = [
    "https://www.bing.com",
    "https://login.live.com",
    "https://rewards.bing.com",
]
DEFAULT_PROXY_IP_TEST_URL = "http://myip.ipip.net"
DEFAULT_PROXY_OPTIONAL_TEST_URLS = [
    "https://account.microsoft.com",
]


class TaskManager:
    def __init__(
        self,
        repository: Repository,
        network_guard: NetworkGuard | None = None,
        proxy_provider: Any | None = None,
        proxy_validator: Any | None = None,
    ):
        self.repository = repository
        self.network_guard = network_guard or NetworkGuard(repository)
        self.proxy_provider = proxy_provider or YiDailiProxyProvider(repository.get_settings)
        self.proxy_validator = proxy_validator or _validate_proxy_for_https
        self._queue: queue.Queue[int] = queue.Queue()
        self._lock = threading.Lock()
        self._workers: list[threading.Thread] = []
        self._paused = False
        self._task_proxies: dict[int, ProxyInfo] = {}
        self._proxy_failure_reasons: dict[int, str] = {}

    def start(self, account_ids: list[int] | None = None, limit: int | None = None) -> dict[str, Any]:
        settings = self.repository.get_settings()
        if account_ids is None:
            accounts = self.repository.ranked_enabled_accounts(limit=limit)
            account_ids = [int(account["id"]) for account in accounts]
        queued = 0
        blocked = 0
        for account_id in account_ids:
            account = self.repository.get_account(account_id)
            if not account["enabled"] or account["status"] in {"running", "needs_attention"}:
                continue
            if settings.get("proxy_pool_enabled", False):
                proxy = self._acquire_proxy_for_account(account_id)
                if proxy is None:
                    message = self._pop_proxy_failure_reason(account_id)
                    task_id = self.repository.create_task_run(
                        account_id,
                        status="needs_network_switch",
                        public_ip=None,
                        message=message,
                    )
                    self.repository.record_network_block(
                        task_id=task_id,
                        account_id=account_id,
                        message=message,
                        public_ip=None,
                    )
                    blocked += 1
                    continue
                task_id = self.repository.create_task_run(
                    account_id,
                    status="queued",
                    public_ip=proxy.host,
                    message=f"已通过代理池获取代理 {proxy.host}:{proxy.port}",
                )
                self._task_proxies[task_id] = proxy
                self._queue.put(task_id)
                queued += 1
                continue
            try:
                guard = self.network_guard.check_account(account)
            except Exception as exc:
                guard = self._guard_failure_result(str(exc), settings)
            if not guard.allowed:
                if guard.requires_proxy:
                    proxy = self._acquire_proxy_for_account(account_id)
                    if proxy is not None:
                        task_id = self.repository.create_task_run(
                            account_id,
                            status="queued",
                            public_ip=proxy.host,
                            message=f"已通过代理池获取代理 {proxy.host}:{proxy.port}",
                        )
                        self._task_proxies[task_id] = proxy
                        self._queue.put(task_id)
                        queued += 1
                        continue
                    guard = self._proxy_failure_result(
                        guard,
                        self._pop_proxy_failure_reason(account_id),
                    )
                task_id = self.repository.create_task_run(
                    account_id,
                    status="needs_network_switch",
                    public_ip=guard.current_ip,
                    message=guard.reason,
                )
                self.repository.record_network_block(
                    task_id=task_id,
                    account_id=account_id,
                    message=guard.reason,
                    public_ip=guard.current_ip,
                )
                blocked += 1
                continue
            task_id = self.repository.create_task_run(
                account_id,
                status="queued",
                public_ip=guard.current_ip,
            )
            self._queue.put(task_id)
            queued += 1
        self._paused = False
        concurrency = 1 if settings.get("automation_mode") == "selenium" else int(settings["concurrency"])
        self._ensure_workers(concurrency)
        return {"queued": queued, "blocked": blocked, "running": self.is_running()}

    def pause(self) -> dict[str, Any]:
        self._paused = True
        return {"paused": True, "running": self.is_running()}

    def stop(self) -> dict[str, Any]:
        self._paused = True
        drained = 0
        while True:
            try:
                task_id = self._queue.get_nowait()
            except queue.Empty:
                break
            self._task_proxies.pop(task_id, None)
            self._queue.task_done()
            drained += 1
        result = self.repository.stop_active_tasks("任务已停止")
        result["drained"] = drained
        result["running"] = self.is_running()
        return result

    def test_proxy(self) -> dict[str, Any]:
        settings = self.repository.get_settings()
        proxy = self.proxy_provider.acquire(
            log=lambda level, message: self.repository.add_log(None, None, level, message)
        )
        results: list[dict[str, Any]] = []
        for candidate in _proxy_connection_candidates(proxy):
            targets = _proxy_test_results(candidate, settings)
            result = {
                "ok": _required_targets_ok(targets),
                "proxy": _public_proxy_dict(candidate),
                "targets": targets,
            }
            results.append(result)
            if result["ok"]:
                return result
        if not results:
            return {"ok": False, "proxy": None, "targets": []}
        last = results[-1]
        if len(results) > 1:
            last["candidates"] = results
        return last

    def retry(self, task_id: int) -> dict[str, Any]:
        task = self.repository.get_task(task_id)
        account_id = int(task["account_id"])
        settings = self.repository.get_settings()
        active_proxy = None
        public_ip = None
        message = ""
        if settings.get("proxy_pool_enabled", False):
            active_proxy = self._acquire_proxy_for_account(account_id)
            if active_proxy is None:
                message = self._pop_proxy_failure_reason(account_id)
                new_task_id = self.repository.create_task_run(
                    account_id,
                    status="needs_network_switch",
                    public_ip=None,
                    message=message,
                )
                self.repository.record_network_block(
                    task_id=new_task_id,
                    account_id=account_id,
                    message=message,
                    public_ip=None,
                )
                return {"queued": 0, "task_id": new_task_id}
            public_ip = active_proxy.host
            message = f"已通过代理池获取代理 {active_proxy.host}:{active_proxy.port}"
        new_task_id = self.repository.create_task_run(
            account_id,
            status="queued",
            public_ip=public_ip,
            message=message,
        )
        if active_proxy is not None:
            self._task_proxies[new_task_id] = active_proxy
        self._queue.put(new_task_id)
        self._paused = False
        retry_settings = self.repository.get_settings()
        concurrency = 1 if retry_settings.get("automation_mode") == "selenium" else int(retry_settings["concurrency"])
        self._ensure_workers(concurrency)
        return {"queued": 1, "task_id": new_task_id}

    def is_running(self) -> bool:
        return any(worker.is_alive() for worker in self._workers)

    def _ensure_workers(self, concurrency: int) -> None:
        concurrency = min(max(concurrency, 1), 5)
        with self._lock:
            self._workers = [worker for worker in self._workers if worker.is_alive()]
            needed = concurrency - len(self._workers)
            for index in range(needed):
                worker = threading.Thread(
                    target=self._worker_loop,
                    name=f"rewards-worker-{index + 1}",
                    daemon=True,
                )
                self._workers.append(worker)
                worker.start()

    def _worker_loop(self) -> None:
        while not self._paused:
            try:
                task_id = self._queue.get(timeout=0.2)
            except queue.Empty:
                return
            try:
                self._run_task(task_id)
            finally:
                self._queue.task_done()

    def _run_task(self, task_id: int) -> None:
        task = self.repository.get_task(task_id)
        account_id = int(task["account_id"])
        account = self.repository.get_account(account_id)
        if not self.repository.mark_task_running(task_id):
            return
        settings = self.repository.get_settings()
        active_proxy = self._task_proxies.pop(task_id, None)
        if active_proxy is not None:
            settings["active_proxy"] = active_proxy.as_dict()
        automation = build_automation(settings["automation_mode"])

        def log(level: str, message: str) -> None:
            self.repository.add_log(account_id, task_id, level, message)

        result = self._run_automation_attempt(automation, account, settings, log)
        if self._task_is_stopped(task_id):
            return
        if result.status == "succeeded":
            self.repository.record_task_success(
                task_id=task_id,
                account_id=account_id,
                total_points=result.total_points,
                today_points=result.today_points,
                streak_days=result.streak_days,
                message=result.message,
                public_ip=active_proxy.host if active_proxy else task.get("public_ip"),
            )
            return

        max_retries = int(settings.get("proxy_max_retries", 0))
        retry_count = 0
        while retry_count < max_retries and self._should_retry_with_proxy(result, settings):
            retry_count += 1
            retry_proxy = self._acquire_proxy_for_account(account_id)
            if retry_proxy is None:
                log("WARN", self._pop_proxy_failure_reason(account_id))
                break
            retry_settings = self.repository.get_settings()
            retry_settings["active_proxy"] = retry_proxy.as_dict()
            retry_automation = build_automation(retry_settings["automation_mode"])
            result = self._run_automation_attempt(retry_automation, account, retry_settings, log)
            active_proxy = retry_proxy
            if self._task_is_stopped(task_id):
                return
            if result.status == "succeeded":
                self.repository.record_task_success(
                    task_id=task_id,
                    account_id=account_id,
                    total_points=result.total_points,
                    today_points=result.today_points,
                    streak_days=result.streak_days,
                    message=f"{result.message}（代理重试 {retry_count} 次后成功）",
                    public_ip=retry_proxy.host,
                )
                return
        self.repository.record_task_failure(
            task_id=task_id,
            account_id=account_id,
            status=result.status,
            message=result.message,
            screenshot_path=result.screenshot_path,
        )

    def _task_is_stopped(self, task_id: int) -> bool:
        try:
            return self.repository.get_task(task_id).get("status") == "stopped"
        except KeyError:
            return True

    def _run_automation_attempt(
        self,
        automation: Any,
        account: dict[str, Any],
        settings: dict[str, Any],
        log: Any,
    ) -> AutomationResult:
        timeout_minutes = int(settings.get("account_run_timeout_minutes", 10))
        timeout_seconds = timeout_minutes * 60 if timeout_minutes > 0 else 0.01
        result_queue: queue.Queue[AutomationResult] = queue.Queue(maxsize=1)

        def target() -> None:
            try:
                result_queue.put(automation.run(account, settings, log))
            except Exception as exc:
                result_queue.put(
                    AutomationResult(
                        status="failed",
                        total_points=int(account.get("total_points", 0)),
                        today_points=int(account.get("today_points", 0)),
                        streak_days=int(account.get("streak_days", 0)),
                        message=f"自动化运行异常: {exc}",
                    )
                )

        worker = threading.Thread(target=target, name="automation-attempt", daemon=True)
        worker.start()
        try:
            return result_queue.get(timeout=timeout_seconds)
        except queue.Empty:
            message = f"账号运行超过 {timeout_minutes} 分钟，已超时并继续下一个账号。"
            log("ERROR", message)
            return AutomationResult(
                status="failed",
                total_points=int(account.get("total_points", 0)),
                today_points=int(account.get("today_points", 0)),
                streak_days=int(account.get("streak_days", 0)),
                message=message,
            )

    def _should_retry_with_proxy(
        self,
        result: AutomationResult,
        settings: dict[str, Any],
    ) -> bool:
        if not settings.get("proxy_pool_enabled", False):
            return False
        if result.status == "needs_attention":
            return False
        if result.status == "needs_network_switch":
            return True
        message = str(result.message or "").lower()
        if "账号运行超过" in result.message:
            return False
        markers = [
            "network",
            "timeout",
            "timed out",
            "proxy",
            "connection",
            "err_",
            "net::",
            "ip",
            "load",
            "网络",
            "连接",
            "超时",
            "无法访问",
        ]
        return result.status == "failed" and any(marker in message for marker in markers)

    def _acquire_proxy_for_account(self, account_id: int) -> ProxyInfo | None:
        settings = self.repository.get_settings()
        attempts = max(int(settings.get("proxy_max_retries", 0)), 0) + 1
        self._proxy_failure_reasons.pop(account_id, None)
        provider_failures = 0
        validation_failures = 0
        last_failed_proxy = ""
        last_provider_error = ""
        for attempt in range(1, attempts + 1):
            try:
                proxy = self.proxy_provider.acquire(
                    log=lambda level, message: print(f"[{level}] account {account_id}: {message}")
                )
                for candidate in _proxy_connection_candidates(proxy):
                    if self.proxy_validator(candidate, settings):
                        if candidate.protocol != proxy.protocol:
                            print(
                                f"[INFO] account {account_id}: 代理 {proxy.host}:{proxy.port} "
                                "已自动改用 HTTP CONNECT 方式访问 HTTPS 站点"
                            )
                        return candidate
                validation_failures += 1
                last_failed_proxy = f"{proxy.host}:{proxy.port}"
                print(
                    f"[WARN] account {account_id}: 代理 {proxy.host}:{proxy.port} HTTPS 预检失败，尝试更换"
                )
            except Exception as exc:
                provider_failures += 1
                last_provider_error = _sanitize_proxy_provider_error(str(exc))
                exc = last_provider_error
                print(f"[WARN] account {account_id}: 代理获取失败: {exc}")
        if validation_failures:
            proxy_hint = f" 最后失败代理: {last_failed_proxy}。" if last_failed_proxy else ""
            self._proxy_failure_reasons[account_id] = (
                f"代理 API 返回了 {validation_failures} 个代理，但均无法访问 HTTPS；"
                f"请确认套餐支持 HTTPS/CONNECT 或检查白名单。{proxy_hint}"
            )
        elif provider_failures:
            self._proxy_failure_reasons[account_id] = _proxy_provider_failure_message(last_provider_error)
        else:
            self._proxy_failure_reasons[account_id] = DEFAULT_PROXY_FAILURE_MESSAGE
        return None

    def _pop_proxy_failure_reason(self, account_id: int) -> str:
        return self._proxy_failure_reasons.pop(account_id, DEFAULT_PROXY_FAILURE_MESSAGE)

    def _guard_failure_result(self, message: str, settings: dict[str, Any]) -> Any:
        from .network_guard import NetworkGuardResult

        proxy_enabled = bool(settings.get("proxy_pool_enabled", False))
        return NetworkGuardResult(
            allowed=False,
            current_ip=None,
            reason=f"检测当前 IP 失败: {message}。{'将尝试代理池自动换 IP。' if proxy_enabled else '请切换网络后再运行。'}",
            requires_proxy=proxy_enabled,
        )

    def _proxy_failure_result(self, guard: Any, proxy_failure_reason: str) -> Any:
        from .network_guard import NetworkGuardResult

        return NetworkGuardResult(
            allowed=False,
            current_ip=guard.current_ip,
            reason=f"{guard.reason} {proxy_failure_reason}",
            requires_proxy=False,
        )


def _validate_proxy_for_https(proxy: ProxyInfo, settings: dict[str, Any]) -> bool:
    for url in _proxy_validation_urls(settings):
        try:
            response = requests.get(url, proxies=proxy.as_requests_proxies(), timeout=12)
            response.raise_for_status()
        except Exception:
            return False
    return True


def _proxy_test_results(proxy: ProxyInfo, settings: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for url, required in _proxy_test_urls(settings):
        try:
            response = requests.get(url, proxies=proxy.as_requests_proxies(), timeout=12)
            status_code = int(response.status_code)
            ok = 200 <= status_code < 400
            error = "" if ok else f"HTTP {status_code}"
        except Exception as exc:
            status_code = None
            ok = False
            error = str(exc)
        results.append(
            {
                "url": url,
                "ok": ok,
                "status_code": status_code,
                "error": error,
                "required": required,
            }
        )
    return results


def _proxy_test_urls(settings: dict[str, Any]) -> list[tuple[str, bool]]:
    urls = [(DEFAULT_PROXY_IP_TEST_URL, False)]
    urls.extend((url, True) for url in _proxy_validation_urls(settings))
    urls.extend((url, False) for url in DEFAULT_PROXY_OPTIONAL_TEST_URLS)
    return urls


def _required_targets_ok(targets: list[dict[str, Any]]) -> bool:
    required = [target for target in targets if target.get("required", True)]
    if not required:
        return all(target["ok"] for target in targets)
    return all(target["ok"] for target in required)


def _public_proxy_dict(proxy: ProxyInfo) -> dict[str, Any]:
    return {
        "host": proxy.host,
        "port": proxy.port,
        "protocol": proxy.protocol,
        "auth": "configured" if proxy.username else "none",
        "url": proxy.proxy_url(include_auth=False),
    }


def _proxy_validation_urls(settings: dict[str, Any]) -> list[str]:
    configured = str(settings.get("proxy_validation_url") or "").strip()
    if configured:
        return [configured]
    return DEFAULT_PROXY_VALIDATION_URLS


def _proxy_connection_candidates(proxy: ProxyInfo) -> list[ProxyInfo]:
    candidates = [proxy]
    if proxy.protocol == "https":
        candidates.append(
            ProxyInfo(
                host=proxy.host,
                port=proxy.port,
                protocol="http",
                username=proxy.username,
                password=proxy.password,
                raw_response=proxy.raw_response,
            )
        )
    return candidates


def _proxy_provider_failure_message(error: str) -> str:
    sanitized = _sanitize_proxy_provider_error(error)
    if not sanitized:
        return DEFAULT_PROXY_FAILURE_MESSAGE
    return f"{DEFAULT_PROXY_FAILURE_MESSAGE} Provider error: {sanitized}"


def _sanitize_proxy_provider_error(error: str) -> str:
    message = str(error or "").strip()
    if not message:
        return ""
    message = re.sub(
        r"(?i)(secret_token\s+expired:\s*)[A-Za-z0-9._~+\-/=]+",
        r"\1<redacted>",
        message,
    )
    message = re.sub(
        r"(?i)((?:secret|secret_id|signature|token|key|password|pwd)=)[^&\s]+",
        r"\1<redacted>",
        message,
    )
    message = re.sub(
        r"(?i)(://)([^:@/\s]+):([^@/\s]+)@",
        r"\1<redacted>:<redacted>@",
        message,
    )
    return message
