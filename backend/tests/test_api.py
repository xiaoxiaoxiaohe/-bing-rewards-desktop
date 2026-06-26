import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.proxy_provider import ProxyProviderError, parse_proxy_payload
from helpers import workspace_file


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(
            create_app(database_path=workspace_file("api.sqlite3"))
        )

    def tearDown(self):
        pass

    def test_health_settings_account_and_queue_flow(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        create = self.client.post(
            "/api/accounts",
            json={
                "email": "api@example.com",
                "password": "secret",
                "group_name": "API",
                "enabled": True,
                "note": "created through api",
            },
        )
        self.assertEqual(create.status_code, 200)
        account_id = create.json()["id"]

        accounts = self.client.get("/api/accounts?page=1&page_size=100")
        self.assertEqual(accounts.json()["total"], 1)

        settings = self.client.patch(
            "/api/settings",
            json={
                "concurrency": 1,
                "network_guard_enabled": False,
                "proxy_pool_enabled": True,
                "ydaili_api_url": "http://www.ydaili.cn/ipagent/example/getIp?key=ABC&num=1",
                "proxy_protocol": "https",
                "proxy_auth_username": "kdl-user",
                "proxy_auth_password": "kdl-pass",
                "proxy_max_retries": 3,
                "proxy_log_raw_response": False,
            },
        )
        self.assertEqual(settings.status_code, 200)
        self.assertEqual(settings.json()["concurrency"], 1)
        self.assertTrue(settings.json()["proxy_pool_enabled"])
        self.assertEqual(
            settings.json()["ydaili_api_url"],
            "http://www.ydaili.cn/ipagent/example/getIp?key=ABC&num=1",
        )
        self.assertEqual(settings.json()["proxy_protocol"], "https")
        self.assertEqual(settings.json()["proxy_auth_username"], "kdl-user")
        self.assertEqual(settings.json()["proxy_auth_password"], "kdl-pass")
        self.assertEqual(settings.json()["proxy_max_retries"], 3)
        self.assertFalse(settings.json()["proxy_log_raw_response"])
        self.assertEqual(settings.json()["daily_points_target"], 160)
        self.assertEqual(settings.json()["account_run_timeout_minutes"], 10)

        socks_settings = self.client.patch(
            "/api/settings",
            json={"proxy_protocol": "socks5"},
        )
        self.assertEqual(socks_settings.status_code, 200)
        self.assertEqual(socks_settings.json()["proxy_protocol"], "socks5")

        timeout_settings = self.client.patch(
            "/api/settings",
            json={"daily_points_target": 180, "account_run_timeout_minutes": 12},
        )
        self.assertEqual(timeout_settings.status_code, 200)
        self.assertEqual(timeout_settings.json()["daily_points_target"], 180)
        self.assertEqual(timeout_settings.json()["account_run_timeout_minutes"], 12)

        empty_numeric_settings = self.client.patch(
            "/api/settings",
            json={
                "proxy_max_retries": "",
                "daily_points_target": "",
                "account_run_timeout_minutes": "",
            },
        )
        self.assertEqual(empty_numeric_settings.status_code, 200)
        self.assertEqual(empty_numeric_settings.json()["proxy_max_retries"], 2)
        self.assertEqual(empty_numeric_settings.json()["daily_points_target"], 160)
        self.assertEqual(empty_numeric_settings.json()["account_run_timeout_minutes"], 10)

        self.client.patch(
            "/api/settings",
            json={"network_guard_enabled": False, "proxy_pool_enabled": False},
        )

        start = self.client.post("/api/tasks/start", json={"account_ids": [account_id]})
        self.assertEqual(start.status_code, 200)
        self.assertEqual(start.json()["queued"], 1)

        stop = self.client.post("/api/tasks/stop")
        self.assertEqual(stop.status_code, 200)
        self.assertIn("stopped", stop.json())

        tasks = self.client.get("/api/tasks")
        self.assertEqual(tasks.status_code, 200)
        self.assertGreaterEqual(len(tasks.json()), 1)

        ready = self.client.get("/api/points/coupon-ready")
        self.assertEqual(ready.status_code, 200)
        self.assertIsInstance(ready.json(), list)

    def test_proxy_test_endpoint_reports_getdps_proxy_target_results(self):
        class FakeProxyProvider:
            def acquire(self, log=None):
                return parse_proxy_payload("198.51.100.10:8080:kdl-user:kdl-pass")

        self.client.app.state.task_manager.proxy_provider = FakeProxyProvider()

        with patch(
            "app.task_manager._proxy_test_results",
            return_value=[
                {
                    "url": "https://www.bing.com",
                    "ok": True,
                    "status_code": 200,
                    "error": "",
                }
            ],
        ):
            response = self.client.post("/api/proxy/test")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["proxy"]["host"], "198.51.100.10")
        self.assertEqual(payload["proxy"]["port"], 8080)
        self.assertEqual(payload["proxy"]["auth"], "configured")
        self.assertNotIn("password", payload["proxy"])
        self.assertEqual(payload["targets"][0]["url"], "https://www.bing.com")

    def test_proxy_test_endpoint_does_not_block_on_optional_account_site(self):
        class FakeProxyProvider:
            def acquire(self, log=None):
                return parse_proxy_payload("198.51.100.10:8080:kdl-user:kdl-pass")

        self.client.app.state.task_manager.proxy_provider = FakeProxyProvider()

        with patch(
            "app.task_manager._proxy_test_results",
            return_value=[
                {
                    "url": "http://myip.ipip.net",
                    "ok": True,
                    "status_code": 200,
                    "error": "",
                    "required": False,
                },
                {
                    "url": "https://www.bing.com",
                    "ok": True,
                    "status_code": 200,
                    "error": "",
                    "required": True,
                },
                {
                    "url": "https://login.live.com",
                    "ok": True,
                    "status_code": 200,
                    "error": "",
                    "required": True,
                },
                {
                    "url": "https://rewards.bing.com",
                    "ok": True,
                    "status_code": 200,
                    "error": "",
                    "required": True,
                },
                {
                    "url": "https://account.microsoft.com",
                    "ok": False,
                    "status_code": None,
                    "error": "Read timed out",
                    "required": False,
                },
            ],
        ):
            response = self.client.post("/api/proxy/test")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["targets"][-1]["required"])

    def test_proxy_test_endpoint_sanitizes_provider_errors(self):
        class FakeProxyProvider:
            def acquire(self, log=None):
                raise ProxyProviderError(
                    "Unable to parse proxy API response: "
                    "ERROR(-107): secret_token expired: owxkfevq0q0orfrpf06gg9rfog"
                )

        self.client.app.state.task_manager.proxy_provider = FakeProxyProvider()

        response = self.client.post("/api/proxy/test")

        self.assertEqual(response.status_code, 400)
        detail = response.json()["detail"]
        self.assertIn("ERROR(-107)", detail)
        self.assertIn("secret_token expired", detail)
        self.assertIn("<redacted>", detail)
        self.assertNotIn("owxkfevq0q0orfrpf06gg9rfog", detail)


if __name__ == "__main__":
    unittest.main()
