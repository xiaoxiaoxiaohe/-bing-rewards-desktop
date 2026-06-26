from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote

import requests


class ProxyProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProxyInfo:
    host: str
    port: int
    protocol: str = "http"
    username: str = ""
    password: str = ""
    raw_response: str = ""

    def proxy_url(self, include_auth: bool = True) -> str:
        return self._proxy_url_for_protocol(self.protocol, include_auth=include_auth)

    def _proxy_url_for_protocol(self, protocol: str, include_auth: bool = True) -> str:
        auth = ""
        if include_auth and self.username:
            auth = f"{quote(self.username)}:{quote(self.password)}@"
        return f"{protocol}://{auth}{self.host}:{self.port}"

    def as_requests_proxies(self) -> dict[str, str]:
        protocol = "socks5h" if self.protocol == "socks5" else self.protocol
        url = self._proxy_url_for_protocol(protocol, include_auth=True)
        return {"http": url, "https": url}

    def as_dict(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "protocol": self.protocol,
            "username": self.username,
            "password": self.password,
            "url": self.proxy_url(include_auth=True),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "ProxyInfo | None":
        if not payload:
            return None
        return cls(
            host=str(payload.get("host") or ""),
            port=int(payload.get("port") or 0),
            protocol=str(payload.get("protocol") or "http"),
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
            raw_response=str(payload.get("raw_response") or ""),
        )


class YiDailiProxyProvider:
    def __init__(
        self,
        settings_loader: Callable[[], dict[str, Any]],
        requester: Callable[..., Any] | None = None,
    ):
        self.settings_loader = settings_loader
        self.requester = requester or requests.get

    def acquire(self, log: Callable[[str, str], None] | None = None) -> ProxyInfo:
        settings = self.settings_loader()
        url = str(settings.get("ydaili_api_url") or "").strip()
        if not url:
            raise ProxyProviderError("代理 API URL 为空，请先在设置中填写提取链接。")

        response = self.requester(url, timeout=10)
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        raw = str(getattr(response, "text", "") or "")
        if log and settings.get("proxy_log_raw_response", True):
            log("INFO", f"代理 API 原始返回: {_truncate(raw, 1000)}")

        proxy = parse_proxy_payload(raw, protocol=str(settings.get("proxy_protocol") or "http"))
        username = str(settings.get("proxy_auth_username") or "").strip()
        password = str(settings.get("proxy_auth_password") or "").strip()
        if username and not proxy.username:
            proxy = ProxyInfo(
                host=proxy.host,
                port=proxy.port,
                protocol=proxy.protocol,
                username=username,
                password=password,
                raw_response=proxy.raw_response,
            )
        return ProxyInfo(
            host=proxy.host,
            port=proxy.port,
            protocol=proxy.protocol,
            username=proxy.username,
            password=proxy.password,
            raw_response=raw,
        )


def parse_proxy_payload(raw: str, protocol: str = "http") -> ProxyInfo:
    raw = str(raw or "").strip()
    protocol = _normalize_protocol(protocol)
    if not raw:
        raise ProxyProviderError("代理 API 返回为空。")

    parsed_json = _try_json(raw)
    if parsed_json is not None:
        proxy = _parse_json_candidate(parsed_json, protocol, raw)
        if proxy:
            return proxy

    for line in raw.replace("\r", "\n").split("\n"):
        proxy = _parse_text_candidate(line.strip(), protocol, raw)
        if proxy:
            return proxy

    raise ProxyProviderError(f"无法解析代理 API 返回: {_truncate(raw, 200)}")


def _parse_json_candidate(value: Any, protocol: str, raw: str) -> ProxyInfo | None:
    if isinstance(value, str):
        return _parse_text_candidate(value, protocol, raw)

    if isinstance(value, list):
        for item in value:
            proxy = _parse_json_candidate(item, protocol, raw)
            if proxy:
                return proxy
        return None

    if not isinstance(value, dict):
        return None

    host = _first_present(value, ["ip", "host", "addr", "address"])
    port = _first_present(value, ["port"])
    username = _first_present(value, ["user", "username", "account", "login"]) or ""
    password = _first_present(value, ["pass", "pwd", "password"]) or ""
    if host and port:
        return _build_proxy(str(host), port, protocol, str(username), str(password), raw)

    for key in ("data", "result", "list", "ips", "proxy", "proxies"):
        if key in value:
            proxy = _parse_json_candidate(value[key], protocol, raw)
            if proxy:
                return proxy
    return None


def _parse_text_candidate(value: str, protocol: str, raw: str) -> ProxyInfo | None:
    value = value.strip().strip('"').strip("'")
    if not value:
        return None
    if "://" in value:
        value = value.split("://", 1)[1]
    parts = value.split(":")
    if len(parts) < 2:
        return None
    username = parts[2] if len(parts) >= 3 else ""
    password = ":".join(parts[3:]) if len(parts) >= 4 else ""
    return _build_proxy(parts[0], parts[1], protocol, username, password, raw)


def _build_proxy(
    host: str,
    port: Any,
    protocol: str,
    username: str,
    password: str,
    raw: str,
) -> ProxyInfo | None:
    host = host.strip()
    try:
        ipaddress.ip_address(host)
        port_int = int(port)
    except (TypeError, ValueError):
        return None
    if port_int <= 0 or port_int > 65535:
        return None
    return ProxyInfo(
        host=host,
        port=port_int,
        protocol=protocol,
        username=username.strip(),
        password=password.strip(),
        raw_response=raw,
    )


def _try_json(raw: str) -> Any | None:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _first_present(payload: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        if key in payload and payload[key] not in (None, ""):
            return payload[key]
    return None


def _normalize_protocol(value: str) -> str:
    lowered = str(value or "http").strip().lower()
    if lowered in {"https", "socks5"}:
        return lowered
    return "http"


def _truncate(value: str, limit: int) -> str:
    return value if len(value) <= limit else f"{value[:limit]}..."
