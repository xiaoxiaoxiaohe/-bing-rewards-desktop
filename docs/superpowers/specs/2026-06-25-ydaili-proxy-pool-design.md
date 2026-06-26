# YiDaili Proxy Pool Design

## Goal

Add configurable dynamic proxy support to the Bing Rewards desktop app so each account run can obtain a fresh proxy from YiDaili and retry network/IP failures without asking the user to switch networks manually.

## Current State

The app is an Electron UI backed by a local FastAPI service and SQLite settings store. `TaskManager.start()` currently calls `NetworkGuard.check_account()` before queueing work. When the current public IP does not match the account expectation or the per-IP daily limit is reached, the task is marked `needs_network_switch` and the UI asks the user to switch networks manually.

Real automation runs through `SeleniumRewardsAutomation.run()`, which creates Chrome options through the upstream `bingZDH.py` module and then starts `undetected_chromedriver`. The proxy must be injected into Chrome, not only into Python `requests`.

## Design

Add a backend `proxy_provider.py` module with a `YiDailiProxyProvider`. It reads settings, calls the configured extraction API URL, logs or returns the raw response for diagnostics, and parses common YiDaili-style formats:

- JSON containing `ip`, `port`, optional `user` and `password`.
- JSON containing a list under common keys such as `data`, `result`, `list`, or `ips`.
- Plain text containing `ip:port`.
- Plain text containing `ip:port:user:pass`.

The parsed value becomes a `ProxyInfo` object that can produce a `requests` proxies dictionary and a Chrome proxy configuration.

Settings are extended with:

- `proxy_pool_enabled`
- `ydaili_api_url`
- `proxy_protocol`
- `proxy_max_retries`
- `proxy_log_raw_response`

The settings page exposes these fields. The API URL is stored locally in the existing SQLite settings table, consistent with existing account/password storage.

`NetworkGuard` changes from "block and tell the user to switch network" to "report whether a fresh proxy is required." `TaskManager` then acquires a proxy before queueing blocked accounts when proxy pool is enabled. If proxy acquisition fails, the task is still marked `needs_network_switch` with a message explaining the proxy failure.

`SeleniumRewardsAutomation.run()` accepts `settings["active_proxy"]` for the current task. It adds `--proxy-server=protocol://host:port` for proxies without authentication. For authenticated proxies, it creates a temporary Chrome extension containing `manifest.json` and `background.js` so Chrome can answer proxy authentication challenges without manual input.

Runtime retry is controlled. Network-like failures retry with a fresh YiDaili proxy up to `proxy_max_retries`. Account-attention failures such as CAPTCHA, password errors, account lock, or two-factor flows remain `needs_attention` and are not retried.

## Error Handling

The provider raises a clear `ProxyProviderError` for empty API URLs, HTTP errors, invalid payloads, or unparseable responses. Raw API responses are recorded in logs when `proxy_log_raw_response` is enabled.

If proxy acquisition fails during queueing, the task is marked `needs_network_switch` because it still cannot run with an acceptable network identity.

If a task fails due to proxy/network symptoms, the worker retries with a newly fetched proxy until the configured limit is reached. After the final failure, it records the normal task failure message.

## Testing

Add unit tests for:

- JSON and text proxy response parsing.
- Settings defaults and API persistence.
- `NetworkGuard` returning a proxy-required result instead of directly blocking when proxy pool is enabled.
- `TaskManager` acquiring a proxy and passing it to automation settings.

## Limitations

The app cannot guarantee a provider-issued proxy is healthy or accepted by Microsoft. The implementation provides bounded retry and records clear failures. It does not bypass CAPTCHA, account locks, password errors, or two-factor checks.

## Repository Note

This workspace directory is not a Git repository, so the design cannot be committed here.
