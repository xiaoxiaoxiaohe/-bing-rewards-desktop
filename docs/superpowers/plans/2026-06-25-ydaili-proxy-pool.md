# YiDaili Proxy Pool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add YiDaili dynamic proxy API configuration, proxy parsing, Chrome proxy injection, and bounded automatic retry for network/IP failures.

**Architecture:** Keep proxy API concerns in a focused backend provider module, keep network policy in `NetworkGuard`, and let `TaskManager` bind one active proxy to each task attempt. UI changes only add settings fields backed by the existing `/api/settings` endpoint.

**Tech Stack:** Python 3, FastAPI, SQLite, unittest, requests, Selenium/undetected-chromedriver, Electron renderer HTML/CSS/JS.

---

### Task 1: Proxy Provider

**Files:**
- Create: `backend/app/proxy_provider.py`
- Test: `backend/tests/test_proxy_provider.py`

- [ ] Write failing tests for JSON, text, and authenticated proxy parsing.
- [ ] Run `cd backend; python -m unittest tests.test_proxy_provider` and verify import/function failures.
- [ ] Implement `ProxyInfo`, `ProxyProviderError`, `parse_proxy_payload()`, and `YiDailiProxyProvider`.
- [ ] Run `cd backend; python -m unittest tests.test_proxy_provider` and verify pass.

### Task 2: Settings

**Files:**
- Modify: `backend/app/db.py`
- Modify: `backend/app/repository.py`
- Test: `backend/tests/test_api.py`

- [ ] Add failing assertions that `/api/settings` returns and persists proxy settings.
- [ ] Run `cd backend; python -m unittest tests.test_api` and verify proxy setting assertions fail.
- [ ] Add default settings and typed repository parsing for proxy fields.
- [ ] Run `cd backend; python -m unittest tests.test_api` and verify pass.

### Task 3: Network Guard And Task Proxy Flow

**Files:**
- Modify: `backend/app/network_guard.py`
- Modify: `backend/app/task_manager.py`
- Test: `backend/tests/test_network_guard.py`

- [ ] Add failing tests for proxy-required network guard result and task execution with active proxy.
- [ ] Run `cd backend; python -m unittest tests.test_network_guard` and verify failure.
- [ ] Extend guard result with `requires_proxy`; inject a provider into `TaskManager`; fetch proxy before queueing and during bounded retry.
- [ ] Run `cd backend; python -m unittest tests.test_network_guard` and verify pass.

### Task 4: Selenium Chrome Proxy Injection

**Files:**
- Modify: `backend/app/automation.py`
- Test: `backend/tests/test_proxy_provider.py`

- [ ] Add failing tests for unauthenticated Chrome argument generation and authenticated extension generation.
- [ ] Run `cd backend; python -m unittest tests.test_proxy_provider` and verify failure.
- [ ] Add helper functions that apply proxy settings to Chrome options.
- [ ] Run `cd backend; python -m unittest tests.test_proxy_provider` and verify pass.

### Task 5: UI Settings

**Files:**
- Modify: `desktop/index.html`
- Modify: `desktop/renderer.js`
- Modify: `desktop/styles.css`

- [ ] Add settings form controls named exactly like backend proxy settings.
- [ ] Reuse existing `loadSettings()` and `saveSettings()` behavior.
- [ ] Add a small status/description block for raw response logging and retry count.

### Task 6: Full Verification

**Files:**
- Existing backend and desktop files.

- [ ] Run `npm run test:backend`.
- [ ] Fix any failing tests.
- [ ] Start the backend/UI only if needed for manual inspection.

## Self-Review

The plan covers provider parsing, settings, queue-time proxy acquisition, runtime retry, Chrome proxy injection, and UI configuration. It avoids placeholder steps and uses exact file paths. The workspace is not a Git repository, so commit steps are intentionally omitted.
