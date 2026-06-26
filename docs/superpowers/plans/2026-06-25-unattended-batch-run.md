# Unattended Batch Run Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add unattended batch execution that runs enabled accounts once, stops each account at the configured daily points target, and prevents stuck Chrome sessions from blocking the queue.

**Architecture:** Add typed settings in the existing settings table, enforce task timeout in `TaskManager`, and add a target-aware Selenium search loop in `automation.py`. Keep UI changes limited to new settings form fields using the existing settings save/load mechanism.

**Tech Stack:** Python 3, FastAPI, SQLite, unittest, Selenium/undetected-chromedriver, Electron HTML/JS.

---

### Task 1: Settings

**Files:**
- Modify: `backend/app/db.py`
- Modify: `backend/app/repository.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_api.py`

- [ ] Add failing assertions for `daily_points_target=160` and `account_run_timeout_minutes=10`.
- [ ] Implement defaults and typed parsing/clamping.
- [ ] Run API tests.

### Task 2: Timeout

**Files:**
- Modify: `backend/app/task_manager.py`
- Test: `backend/tests/test_network_guard.py`

- [ ] Add failing test proving a hanging automation attempt times out and records failure.
- [ ] Implement per-task timeout wrapper.
- [ ] Run task manager tests.

### Task 3: Target-Aware Selenium

**Files:**
- Modify: `backend/app/automation.py`
- Test: `backend/tests/test_proxy_provider.py`

- [ ] Add focused unit tests around new helper logic where possible.
- [ ] Implement search loop that checks `today_points` after each search and exits at target.
- [ ] Keep Chrome cleanup in `finally`.

### Task 4: UI

**Files:**
- Modify: `desktop/index.html`

- [ ] Add settings fields for daily target and timeout.
- [ ] Rely on existing `renderer.js` generic form handling.

### Task 5: Verification

- [ ] Run `npm run test:backend`.
- [ ] Report any external Selenium limitations separately from unit-test evidence.
