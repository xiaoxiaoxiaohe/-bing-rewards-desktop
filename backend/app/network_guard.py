from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import requests

from .repository import Repository


@dataclass
class NetworkGuardResult:
    allowed: bool
    current_ip: str | None
    reason: str = ""
    requires_proxy: bool = False


class NetworkGuard:
    def __init__(
        self,
        repository: Repository,
        ip_resolver: Callable[[], str] | None = None,
    ):
        self.repository = repository
        self.ip_resolver = ip_resolver or self._resolve_public_ip

    def check_account(self, account: dict) -> NetworkGuardResult:
        settings = self.repository.get_settings()
        if not settings.get("network_guard_enabled", True):
            return NetworkGuardResult(allowed=True, current_ip=None)

        proxy_enabled = bool(settings.get("proxy_pool_enabled", False))
        current_ip = self.ip_resolver()
        expected_ip = str(account.get("expected_ip") or "").strip()
        if expected_ip and expected_ip != current_ip:
            return NetworkGuardResult(
                allowed=False,
                current_ip=current_ip,
                reason=(
                    f"当前 IP {current_ip} 与账号期望 IP {expected_ip} 不一致，"
                    f"{'将尝试代理池自动换 IP。' if proxy_enabled else '请切换网络后再运行。'}"
                ),
                requires_proxy=proxy_enabled,
            )

        limit = int(settings.get("max_accounts_per_ip_daily", 10))
        used = self.repository.count_tasks_for_ip_today(current_ip)
        if limit > 0 and used >= limit:
            return NetworkGuardResult(
                allowed=False,
                current_ip=current_ip,
                reason=(
                    f"同一 IP 今日已运行 {used} 个账号，达到上限 {limit}，"
                    f"{'将尝试代理池自动换 IP。' if proxy_enabled else '请切换网络后再继续。'}"
                ),
                requires_proxy=proxy_enabled,
            )
        return NetworkGuardResult(allowed=True, current_ip=current_ip)

    def _resolve_public_ip(self) -> str:
        settings = self.repository.get_settings()
        url = settings.get("public_ip_check_url") or "https://api.ipify.org?format=json"
        response = requests.get(url, timeout=8)
        response.raise_for_status()
        if "application/json" in response.headers.get("content-type", ""):
            payload = response.json()
            return str(payload.get("ip") or payload.get("origin") or "").strip()
        return response.text.strip()
