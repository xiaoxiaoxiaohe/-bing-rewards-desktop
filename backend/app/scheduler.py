from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AccountPriority:
    account_id: int
    email: str
    enabled: bool
    total_points: int
    streak_days: int
    last_success_date: str | None
    failed_attempts_today: int


def rank_accounts_for_run(
    accounts: list[AccountPriority],
    today: str,
    required_streak_days: int,
    coupon_points: list[int],
) -> list[AccountPriority]:
    enabled_accounts = [account for account in accounts if account.enabled]
    return sorted(
        enabled_accounts,
        key=lambda account: _priority_key(
            account=account,
            today=today,
            required_streak_days=required_streak_days,
            coupon_points=coupon_points,
        ),
    )


def _priority_key(
    account: AccountPriority,
    today: str,
    required_streak_days: int,
    coupon_points: list[int],
) -> tuple[float, ...]:
    failed_attempts = account.failed_attempts_today
    needs_streak_continuation = (
        0 < account.streak_days < required_streak_days
        and account.last_success_date != today
    )
    ready_streak = account.streak_days >= required_streak_days
    not_run_today = account.last_success_date != today
    closeness = _coupon_closeness(account.total_points, coupon_points)
    return (
        failed_attempts,
        -float(needs_streak_continuation),
        -float(ready_streak),
        -float(not_run_today),
        -closeness,
        -float(account.total_points),
    )


def _coupon_closeness(total_points: int, coupon_points: list[int]) -> float:
    if not coupon_points:
        return 0.0
    return max(min(total_points / max(points, 1), 1.0) for points in coupon_points)

