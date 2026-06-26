# Unattended Batch Run Design

## Goal

Run all enabled accounts once per day without manual watching. Each account should use a fresh proxy, stop after the configured daily points target is reached, close Chrome, and continue with the next account.

## Behavior

- Default daily points target is `160`.
- Default per-account timeout is `10` minutes.
- Batch execution is sequential by default. Concurrency should be `1` for real Selenium.
- Each account gets a fresh YiDaili proxy when proxy pool is enabled.
- If the account reaches `today_points >= daily_points_target`, the task succeeds immediately and Chrome closes.
- If the account times out, Chrome closes, the task fails with a timeout message, and the next account continues.
- Account attention conditions such as CAPTCHA, password errors, lock, or two-factor prompts are marked `needs_attention` and do not block the batch.
- Existing task recovery marks interrupted `queued` or `running` tasks as failed on restart.

## Implementation Notes

Settings gain:

- `daily_points_target`, default `160`
- `account_run_timeout_minutes`, default `10`

`TaskManager` enforces the timeout around each automation attempt so worker threads do not block the queue forever. `SeleniumRewardsAutomation` switches from calling upstream `search_for_points()` as one long opaque operation to a bounded local loop that searches one word at a time and checks `get_bing_points()` after each search. It exits when the target is reached.

## Repository Note

This workspace is not a Git repository, so this spec cannot be committed here.
