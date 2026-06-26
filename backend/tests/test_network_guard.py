import unittest
import time
import threading
from unittest.mock import patch

from app.db import Database
from app.importers import ImportedAccount
from app.automation import AutomationResult
from app.network_guard import NetworkGuard
from app.proxy_provider import ProxyProviderError, parse_proxy_payload
from app.repository import Repository
from app.task_manager import TaskManager
from helpers import workspace_file


class NetworkGuardTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(workspace_file("network_guard.sqlite3"))
        self.db.initialize()
        self.repo = Repository(self.db)

    def test_blocks_account_when_expected_ip_does_not_match_current_ip(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="ip-mismatch@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
                network_group="home",
                expected_ip="203.0.113.10",
            )
        )
        manager = TaskManager(
            self.repo,
            network_guard=NetworkGuard(self.repo, ip_resolver=lambda: "198.51.100.20"),
        )

        result = manager.start(account_ids=[account_id])
        account = self.repo.get_account(account_id)
        tasks = self.repo.list_tasks(status=None, limit=10)
        logs = self.repo.list_logs(account_id=account_id, limit=10)

        self.assertEqual(result["queued"], 0)
        self.assertEqual(result["blocked"], 1)
        self.assertEqual(account["status"], "needs_network_switch")
        self.assertIn("请切换网络", account["last_error"])
        self.assertEqual(tasks[0]["status"], "needs_network_switch")
        self.assertIn("当前 IP 198.51.100.20", logs[0]["message"])

    def test_blocks_when_daily_current_ip_limit_is_reached(self):
        first_id = self.repo.create_account(
            ImportedAccount(
                email="first@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
                network_group="home",
                expected_ip="198.51.100.20",
            )
        )
        second_id = self.repo.create_account(
            ImportedAccount(
                email="second@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
                network_group="home",
                expected_ip="198.51.100.20",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": True,
                "max_accounts_per_ip_daily": 1,
            }
        )
        manager = TaskManager(
            self.repo,
            network_guard=NetworkGuard(self.repo, ip_resolver=lambda: "198.51.100.20"),
        )

        first = manager.start(account_ids=[first_id])
        second = manager.start(account_ids=[second_id])
        account = self.repo.get_account(second_id)

        self.assertEqual(first["queued"], 1)
        self.assertEqual(second["queued"], 0)
        self.assertEqual(second["blocked"], 1)
        self.assertEqual(account["status"], "needs_network_switch")
        self.assertIn("同一 IP 今日已运行 1 个账号", account["last_error"])

    def test_guard_marks_proxy_required_when_proxy_pool_is_enabled(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="proxy-required@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
                network_group="home",
                expected_ip="203.0.113.10",
            )
        )
        self.repo.update_settings({"proxy_pool_enabled": True})
        guard = NetworkGuard(self.repo, ip_resolver=lambda: "198.51.100.20")

        result = guard.check_account(self.repo.get_account(account_id))

        self.assertFalse(result.allowed)
        self.assertTrue(result.requires_proxy)
        self.assertIn("当前 IP 198.51.100.20", result.reason)

    def test_task_manager_fetches_proxy_and_passes_active_proxy_to_automation(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="proxy-run@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
                network_group="home",
                expected_ip="203.0.113.10",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": True,
                "proxy_pool_enabled": True,
                "proxy_max_retries": 1,
            }
        )
        captured = {}

        class FakeProxyProvider:
            def acquire(self, log=None):
                return parse_proxy_payload("203.0.113.50:8000:user:pass")

        class FakeAutomation:
            def run(self, account, settings, log):
                captured["active_proxy"] = settings.get("active_proxy")
                return AutomationResult(
                    status="succeeded",
                    total_points=100,
                    today_points=50,
                    streak_days=1,
                    message="ok",
                )

        manager = TaskManager(
            self.repo,
            network_guard=NetworkGuard(self.repo, ip_resolver=lambda: "198.51.100.20"),
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: True,
        )

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            result = manager.start(account_ids=[account_id])
            manager._queue.join()

        account = self.repo.get_account(account_id)
        self.assertEqual(result["queued"], 1)
        self.assertEqual(result["blocked"], 0)
        self.assertEqual(captured["active_proxy"]["host"], "203.0.113.50")
        self.assertEqual(captured["active_proxy"]["username"], "user")
        self.assertEqual(account["status"], "completed")

    def test_task_manager_retries_network_failure_with_new_proxy(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="retry-proxy@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
                network_group="home",
                expected_ip="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "proxy_max_retries": 1,
            }
        )
        captured = {"attempts": 0, "active_proxies": []}

        class FakeProxyProvider:
            def __init__(self):
                self.values = [
                    "203.0.113.76:8000:first-user:first-pass",
                    "203.0.113.77:8100:retry-user:retry-pass",
                ]

            def acquire(self, log=None):
                return parse_proxy_payload(self.values.pop(0))

        class FakeAutomation:
            def run(self, account, settings, log):
                captured["attempts"] += 1
                captured["active_proxies"].append(settings.get("active_proxy"))
                if captured["attempts"] == 1:
                    return AutomationResult(
                        status="failed",
                        total_points=0,
                        today_points=0,
                        streak_days=0,
                        message="network timeout while loading rewards page",
                    )
                return AutomationResult(
                    status="succeeded",
                    total_points=200,
                    today_points=100,
                    streak_days=2,
                    message="ok after proxy retry",
                )

        manager = TaskManager(
            self.repo,
            network_guard=NetworkGuard(self.repo, ip_resolver=lambda: "198.51.100.20"),
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: True,
        )

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            result = manager.start(account_ids=[account_id])
            manager._queue.join()

        account = self.repo.get_account(account_id)
        tasks = self.repo.list_tasks(status=None, limit=5)
        self.assertEqual(result["queued"], 1)
        self.assertEqual(captured["attempts"], 2)
        self.assertEqual(captured["active_proxies"][0]["host"], "203.0.113.76")
        self.assertEqual(captured["active_proxies"][1]["host"], "203.0.113.77")
        self.assertEqual(account["status"], "completed")
        self.assertEqual(tasks[0]["status"], "succeeded")

    def test_retry_fetches_proxy_when_proxy_pool_is_enabled(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="retry-entry@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "proxy_max_retries": 1,
            }
        )
        failed_task_id = self.repo.create_task_run(account_id, status="failed")
        captured = {}

        class FakeProxyProvider:
            def acquire(self, log=None):
                return parse_proxy_payload("203.0.113.88:8200:retry-entry:pass")

        class FakeAutomation:
            def run(self, account, settings, log):
                captured["active_proxy"] = settings.get("active_proxy")
                return AutomationResult(
                    status="succeeded",
                    total_points=250,
                    today_points=120,
                    streak_days=2,
                    message="retry ok",
                )

        manager = TaskManager(
            self.repo,
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: True,
        )

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            result = manager.retry(failed_task_id)
            manager._queue.join()

        task = self.repo.get_task(result["task_id"])
        self.assertEqual(task["public_ip"], "203.0.113.88")
        self.assertEqual(captured["active_proxy"]["host"], "203.0.113.88")

    def test_task_manager_skips_proxy_that_fails_validation(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="proxy-validation@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "proxy_max_retries": 2,
            }
        )
        captured = {}

        class FakeProxyProvider:
            def __init__(self):
                self.values = [
                    "203.0.113.90:8300",
                    "203.0.113.91:8301",
                ]

            def acquire(self, log=None):
                return parse_proxy_payload(self.values.pop(0))

        class FakeAutomation:
            def run(self, account, settings, log):
                captured["active_proxy"] = settings.get("active_proxy")
                return AutomationResult(
                    status="succeeded",
                    total_points=260,
                    today_points=160,
                    streak_days=2,
                    message="validated proxy ok",
                )

        manager = TaskManager(
            self.repo,
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: proxy.host == "203.0.113.91",
        )

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            result = manager.start(account_ids=[account_id])
            manager._queue.join()

        task = self.repo.list_tasks(status=None, limit=5)[0]
        self.assertEqual(result["queued"], 1)
        self.assertEqual(task["public_ip"], "203.0.113.91")
        self.assertEqual(captured["active_proxy"]["host"], "203.0.113.91")

    def test_task_manager_falls_back_to_http_scheme_for_https_proxy_setting(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="proxy-scheme-fallback@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "proxy_protocol": "https",
                "proxy_max_retries": 0,
            }
        )
        captured = {}

        class FakeProxyProvider:
            def acquire(self, log=None):
                return parse_proxy_payload("203.0.113.94:8304", protocol="https")

        class FakeAutomation:
            def run(self, account, settings, log):
                captured["active_proxy"] = settings.get("active_proxy")
                return AutomationResult(
                    status="succeeded",
                    total_points=260,
                    today_points=160,
                    streak_days=2,
                    message="fallback proxy ok",
                )

        manager = TaskManager(
            self.repo,
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: proxy.protocol == "http",
        )

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            result = manager.start(account_ids=[account_id])
            manager._queue.join()

        task = self.repo.list_tasks(status=None, limit=5)[0]
        self.assertEqual(result["queued"], 1)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(captured["active_proxy"]["host"], "203.0.113.94")
        self.assertEqual(captured["active_proxy"]["protocol"], "http")

    def test_task_manager_reports_https_validation_failure_when_all_proxies_fail(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="proxy-all-invalid@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "proxy_max_retries": 1,
            }
        )

        class FakeProxyProvider:
            def __init__(self):
                self.values = [
                    "203.0.113.92:8302",
                    "203.0.113.93:8303",
                ]

            def acquire(self, log=None):
                return parse_proxy_payload(self.values.pop(0))

        manager = TaskManager(
            self.repo,
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: False,
        )

        result = manager.start(account_ids=[account_id])

        account = self.repo.get_account(account_id)
        task = self.repo.list_tasks(status=None, limit=5)[0]
        self.assertEqual(result["queued"], 0)
        self.assertEqual(result["blocked"], 1)
        self.assertEqual(account["status"], "needs_network_switch")
        self.assertIn("均无法访问 HTTPS", account["last_error"])
        self.assertIn("均无法访问 HTTPS", task["message"])

    def test_task_manager_reports_sanitized_provider_error_when_proxy_api_fails(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="proxy-provider-error@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "proxy_max_retries": 0,
            }
        )

        class FakeProxyProvider:
            def acquire(self, log=None):
                raise ProxyProviderError(
                    "Unable to parse proxy API response: "
                    "ERROR(-107): secret_token expired: owxkfevq0q0orfrpf06gg9rfog"
                )

        manager = TaskManager(
            self.repo,
            proxy_provider=FakeProxyProvider(),
            proxy_validator=lambda proxy, settings: True,
        )

        result = manager.start(account_ids=[account_id])

        account = self.repo.get_account(account_id)
        task = self.repo.list_tasks(status=None, limit=5)[0]
        self.assertEqual(result["queued"], 0)
        self.assertEqual(result["blocked"], 1)
        self.assertIn("ERROR(-107)", account["last_error"])
        self.assertIn("secret_token expired", task["message"])
        self.assertIn("<redacted>", task["message"])
        self.assertNotIn("owxkfevq0q0orfrpf06gg9rfog", account["last_error"])
        self.assertNotIn("owxkfevq0q0orfrpf06gg9rfog", task["message"])

    def test_task_manager_persists_live_automation_logs(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="live-log@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings({"network_guard_enabled": False, "proxy_pool_enabled": False})

        class FakeAutomation:
            def run(self, account, settings, log):
                log("INFO", "live login step")
                return AutomationResult(
                    status="succeeded",
                    total_points=300,
                    today_points=130,
                    streak_days=2,
                    message="done",
                )

        manager = TaskManager(self.repo)

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            manager.start(account_ids=[account_id])
            manager._queue.join()

        messages = [entry["message"] for entry in self.repo.list_logs(account_id=account_id, limit=10)]
        self.assertIn("live login step", messages)

    def test_task_manager_times_out_hanging_automation_and_continues_queue(self):
        first_id = self.repo.create_account(
            ImportedAccount(
                email="hang-one@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        second_id = self.repo.create_account(
            ImportedAccount(
                email="hang-two@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings(
            {
                "network_guard_enabled": False,
                "proxy_pool_enabled": False,
                "account_run_timeout_minutes": 0,
            }
        )
        calls = []

        class FakeAutomation:
            def run(self, account, settings, log):
                calls.append(account["email"])
                if account["email"] == "hang-one@example.com":
                    time.sleep(0.2)
                    return AutomationResult(
                        status="succeeded",
                        total_points=1,
                        today_points=1,
                        streak_days=1,
                        message="late",
                    )
                return AutomationResult(
                    status="succeeded",
                    total_points=200,
                    today_points=160,
                    streak_days=1,
                    message="second ok",
                )

        manager = TaskManager(self.repo)

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            manager.start(account_ids=[first_id, second_id])
            manager._queue.join()

        first = self.repo.get_account(first_id)
        second = self.repo.get_account(second_id)
        tasks = self.repo.list_tasks(status=None, limit=5)

        self.assertIn("hang-one@example.com", calls)
        self.assertIn("hang-two@example.com", calls)
        self.assertEqual(first["status"], "failed")
        self.assertEqual(second["status"], "completed")
        self.assertIn("超时", tasks[-1]["message"])

    def test_stop_prevents_late_automation_result_from_overwriting_stopped_task(self):
        account_id = self.repo.create_account(
            ImportedAccount(
                email="stop-late-result@example.com",
                password="secret",
                group_name="A",
                enabled=True,
                note="",
            )
        )
        self.repo.update_settings({"network_guard_enabled": False, "proxy_pool_enabled": False})
        started = threading.Event()
        release = threading.Event()

        class FakeAutomation:
            def run(self, account, settings, log):
                started.set()
                release.wait(timeout=2)
                return AutomationResult(
                    status="succeeded",
                    total_points=9999,
                    today_points=160,
                    streak_days=9,
                    message="late success",
                )

        manager = TaskManager(self.repo)

        with patch("app.task_manager.build_automation", return_value=FakeAutomation()):
            result = manager.start(account_ids=[account_id])
            self.assertEqual(result["queued"], 1)
            self.assertTrue(started.wait(timeout=2))
            stop_result = manager.stop()
            release.set()
            manager._queue.join()

        account = self.repo.get_account(account_id)
        task = self.repo.list_tasks(limit=5)[0]
        self.assertEqual(stop_result["stopped"], 1)
        self.assertEqual(task["status"], "stopped")
        self.assertEqual(account["status"], "idle")
        self.assertEqual(account["total_points"], 0)
        self.assertNotEqual(task["message"], "late success")


if __name__ == "__main__":
    unittest.main()
