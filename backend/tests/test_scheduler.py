import unittest

from app.scheduler import AccountPriority, rank_accounts_for_run


class SchedulerTests(unittest.TestCase):
    def test_prioritizes_continuing_streak_and_near_coupon_accounts(self):
        accounts = [
            AccountPriority(
                account_id=1,
                email="cold@example.com",
                enabled=True,
                total_points=200,
                streak_days=0,
                last_success_date=None,
                failed_attempts_today=0,
            ),
            AccountPriority(
                account_id=2,
                email="near@example.com",
                enabled=True,
                total_points=3500,
                streak_days=5,
                last_success_date=None,
                failed_attempts_today=0,
            ),
            AccountPriority(
                account_id=3,
                email="streak@example.com",
                enabled=True,
                total_points=1200,
                streak_days=4,
                last_success_date="2026-06-24",
                failed_attempts_today=0,
            ),
            AccountPriority(
                account_id=4,
                email="disabled@example.com",
                enabled=False,
                total_points=5000,
                streak_days=5,
                last_success_date=None,
                failed_attempts_today=0,
            ),
        ]

        ranked = rank_accounts_for_run(
            accounts,
            today="2026-06-25",
            required_streak_days=5,
            coupon_points=[3600, 5400],
        )

        self.assertEqual([account.account_id for account in ranked], [3, 2, 1])

    def test_pushes_accounts_that_already_failed_today_lower(self):
        accounts = [
            AccountPriority(
                account_id=1,
                email="failed@example.com",
                enabled=True,
                total_points=3590,
                streak_days=5,
                last_success_date=None,
                failed_attempts_today=1,
            ),
            AccountPriority(
                account_id=2,
                email="clean@example.com",
                enabled=True,
                total_points=3400,
                streak_days=5,
                last_success_date=None,
                failed_attempts_today=0,
            ),
        ]

        ranked = rank_accounts_for_run(
            accounts,
            today="2026-06-25",
            required_streak_days=5,
            coupon_points=[3600],
        )

        self.assertEqual([account.account_id for account in ranked], [2, 1])


if __name__ == "__main__":
    unittest.main()
