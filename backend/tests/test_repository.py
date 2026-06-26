import unittest
import sqlite3

from app.db import Database
from app.importers import ImportedAccount
from app.repository import Repository
from helpers import workspace_file


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(workspace_file("test.sqlite3"))
        self.db.initialize()
        self.repo = Repository(self.db)

    def tearDown(self):
        pass

    def test_upserts_accounts_and_keeps_unique_emails(self):
        result = self.repo.import_accounts(
            [
                ImportedAccount(
                    email="alpha@example.com",
                    password="p1",
                    group_name="A",
                    enabled=True,
                    note="first",
                ),
                ImportedAccount(
                    email="alpha@example.com",
                    password="p2",
                    group_name="B",
                    enabled=False,
                    note="updated",
                ),
            ]
        )

        accounts = self.repo.list_accounts(page=1, page_size=100)

        self.assertEqual(result.created, 1)
        self.assertEqual(result.updated, 1)
        self.assertEqual(accounts.total, 1)
        self.assertEqual(accounts.items[0]["password"], "p2")
        self.assertEqual(accounts.items[0]["group_name"], "B")
        self.assertFalse(accounts.items[0]["enabled"])

    def test_records_task_success_points_and_coupon_eligibility(self):
        import_result = self.repo.import_accounts(
            [
                ImportedAccount(
                    email="ready@example.com",
                    password="p1",
                    group_name="A",
                    enabled=True,
                    note="",
                )
            ]
        )
        account_id = import_result.account_ids[0]
        task_id = self.repo.create_task_run(account_id, status="queued")
        self.repo.mark_task_running(task_id)
        self.repo.record_task_success(
            task_id=task_id,
            account_id=account_id,
            total_points=3700,
            today_points=650,
            streak_days=5,
            message="done",
        )

        detail = self.repo.get_account(account_id)
        eligible = self.repo.list_coupon_ready_accounts()
        task = self.repo.list_tasks(status=None, limit=10)[0]

        self.assertEqual(detail["total_points"], 3700)
        self.assertEqual(detail["today_points"], 650)
        self.assertEqual(detail["streak_days"], 5)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(eligible[0]["email"], "ready@example.com")

    def test_records_needs_attention_without_infinite_retry(self):
        import_result = self.repo.import_accounts(
            [
                ImportedAccount(
                    email="verify@example.com",
                    password="p1",
                    group_name="A",
                    enabled=True,
                    note="",
                )
            ]
        )
        account_id = import_result.account_ids[0]
        task_id = self.repo.create_task_run(account_id, status="queued")
        self.repo.mark_task_running(task_id)
        self.repo.record_task_failure(
            task_id=task_id,
            account_id=account_id,
            status="needs_attention",
            message="二次验证 required",
        )

        account = self.repo.get_account(account_id)
        task = self.repo.list_tasks(status=None, limit=10)[0]

        self.assertEqual(account["status"], "needs_attention")
        self.assertEqual(account["failed_attempts_today"], 1)
        self.assertEqual(task["status"], "needs_attention")
        self.assertIn("二次验证", task["message"])

    def test_initializes_legacy_database_before_creating_new_indexes(self):
        legacy_path = workspace_file("legacy.sqlite3")
        with sqlite3.connect(legacy_path) as connection:
            connection.execute("PRAGMA journal_mode = MEMORY")
            connection.executescript(
                """
                CREATE TABLE accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL,
                    group_name TEXT NOT NULL DEFAULT 'default',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'idle',
                    total_points INTEGER NOT NULL DEFAULT 0,
                    today_points INTEGER NOT NULL DEFAULT 0,
                    streak_days INTEGER NOT NULL DEFAULT 0,
                    last_run_at TEXT,
                    last_success_date TEXT,
                    failed_attempts_today INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE task_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    task_type TEXT NOT NULL DEFAULT 'daily_pc',
                    status TEXT NOT NULL,
                    queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    started_at TEXT,
                    finished_at TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '',
                    screenshot_path TEXT,
                    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
                );
                """
            )

        Database(legacy_path).initialize()

        with sqlite3.connect(legacy_path) as connection:
            account_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(accounts)")
            }
            task_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(task_runs)")
            }
            indexes = {
                row[1] for row in connection.execute("PRAGMA index_list(accounts)")
            }

        self.assertIn("network_group", account_columns)
        self.assertIn("expected_ip", account_columns)
        self.assertIn("last_run_ip", account_columns)
        self.assertIn("public_ip", task_columns)
        self.assertIn("idx_accounts_network_group", indexes)

    def test_recovers_interrupted_running_tasks_on_startup(self):
        import_result = self.repo.import_accounts(
            [
                ImportedAccount(
                    email="interrupted@example.com",
                    password="p1",
                    group_name="A",
                    enabled=True,
                    note="",
                )
            ]
        )
        account_id = import_result.account_ids[0]
        task_id = self.repo.create_task_run(account_id, status="queued")
        self.repo.mark_task_running(task_id)

        self.repo.recover_interrupted_tasks()

        account = self.repo.get_account(account_id)
        task = self.repo.get_task(task_id)
        logs = self.repo.list_logs(account_id=account_id, limit=5)

        self.assertEqual(account["status"], "idle")
        self.assertEqual(task["status"], "failed")
        self.assertIn("应用重启", task["message"])
        self.assertIn("应用重启", logs[0]["message"])

    def test_clears_runtime_state_without_losing_account_points(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="cleanup@example.com",
                password="p1",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        task_id = self.repo.create_task_run(account_id, status="queued")
        self.repo.mark_task_running(task_id)
        self.repo.record_task_success(
            task_id=task_id,
            account_id=account_id,
            total_points=4100,
            today_points=160,
            streak_days=7,
            message="done",
        )
        failed_task_id = self.repo.create_task_run(account_id, status="queued")
        self.repo.mark_task_running(failed_task_id)
        self.repo.record_task_failure(
            task_id=failed_task_id,
            account_id=account_id,
            status="failed",
            message="old runtime error",
        )

        result = self.repo.clear_runtime_state()

        account = self.repo.get_account(account_id)
        self.assertGreaterEqual(result["task_runs"], 2)
        self.assertGreaterEqual(result["logs"], 2)
        self.assertGreaterEqual(result["point_snapshots"], 1)
        self.assertEqual(self.repo.list_tasks(limit=10), [])
        self.assertEqual(self.repo.list_logs(limit=10), [])
        self.assertEqual(self.repo.point_history(limit=10), [])
        self.assertEqual(account["status"], "idle")
        self.assertEqual(account["total_points"], 4100)
        self.assertEqual(account["today_points"], 160)
        self.assertEqual(account["streak_days"], 7)
        self.assertIsNone(account["last_error"])
        self.assertEqual(account["failed_attempts_today"], 0)

    def test_marks_active_tasks_stopped_and_resets_accounts(self):
        first_id = self.repo.create_account(
            ImportedAccount(
                email="stop-running@example.com",
                password="p1",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        second_id = self.repo.create_account(
            ImportedAccount(
                email="stop-queued@example.com",
                password="p1",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        running_task_id = self.repo.create_task_run(first_id, status="queued")
        self.repo.mark_task_running(running_task_id)
        queued_task_id = self.repo.create_task_run(second_id, status="queued")

        result = self.repo.stop_active_tasks("manual stop")

        running_task = self.repo.get_task(running_task_id)
        queued_task = self.repo.get_task(queued_task_id)
        first = self.repo.get_account(first_id)
        second = self.repo.get_account(second_id)
        self.assertEqual(result["stopped"], 2)
        self.assertEqual(running_task["status"], "stopped")
        self.assertEqual(queued_task["status"], "stopped")
        self.assertEqual(running_task["message"], "manual stop")
        self.assertEqual(queued_task["message"], "manual stop")
        self.assertEqual(first["status"], "idle")
        self.assertEqual(second["status"], "idle")


if __name__ == "__main__":
    unittest.main()
