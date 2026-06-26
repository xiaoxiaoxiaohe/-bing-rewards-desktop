import json
import unittest

from app.proxy_provider import ProxyProviderError, YiDailiProxyProvider, parse_proxy_payload
from app.automation import _apply_proxy_to_chrome_options
from helpers import workspace_file


class FakeChromeOptions:
    def __init__(self):
        self.arguments = []

    def add_argument(self, value):
        self.arguments.append(value)


class ProxyProviderTests(unittest.TestCase):
    def test_parses_plain_ip_port_proxy(self):
        proxy = parse_proxy_payload("198.51.100.10:8080", protocol="http")

        self.assertEqual(proxy.host, "198.51.100.10")
        self.assertEqual(proxy.port, 8080)
        self.assertEqual(proxy.as_requests_proxies(), {
            "http": "http://198.51.100.10:8080",
            "https": "http://198.51.100.10:8080",
        })

    def test_parses_plain_authenticated_proxy(self):
        proxy = parse_proxy_payload("198.51.100.10:8080:user1:pass1", protocol="http")

        self.assertEqual(proxy.username, "user1")
        self.assertEqual(proxy.password, "pass1")
        self.assertEqual(proxy.as_requests_proxies()["http"], "http://user1:pass1@198.51.100.10:8080")

    def test_provider_applies_configured_auth_to_getdps_ip_port_response(self):
        class FakeResponse:
            text = "198.51.100.10:8080"

            def raise_for_status(self):
                return None

        provider = YiDailiProxyProvider(
            settings_loader=lambda: {
                "ydaili_api_url": "https://dps.kdlapi.com/api/getdps/?secret_id=redacted",
                "proxy_protocol": "http",
                "proxy_auth_username": "kdl-user",
                "proxy_auth_password": "kdl-pass",
                "proxy_log_raw_response": False,
            },
            requester=lambda *args, **kwargs: FakeResponse(),
        )

        proxy = provider.acquire()

        self.assertEqual(proxy.host, "198.51.100.10")
        self.assertEqual(proxy.username, "kdl-user")
        self.assertEqual(proxy.password, "kdl-pass")
        self.assertEqual(
            proxy.as_requests_proxies()["http"],
            "http://kdl-user:kdl-pass@198.51.100.10:8080",
        )

    def test_parses_json_object_proxy(self):
        raw = json.dumps({
            "code": 0,
            "data": {
                "ip": "203.0.113.22",
                "port": "9000",
                "username": "api-user",
                "password": "api-pass",
            },
        })

        proxy = parse_proxy_payload(raw, protocol="https")

        self.assertEqual(proxy.host, "203.0.113.22")
        self.assertEqual(proxy.port, 9000)
        self.assertEqual(proxy.protocol, "https")
        self.assertEqual(proxy.username, "api-user")
        self.assertEqual(proxy.password, "api-pass")

    def test_parses_socks5_proxy_and_uses_remote_dns_for_requests(self):
        proxy = parse_proxy_payload("198.51.100.20:1080", protocol="socks5")

        self.assertEqual(proxy.protocol, "socks5")
        self.assertEqual(proxy.proxy_url(), "socks5://198.51.100.20:1080")
        self.assertEqual(proxy.as_requests_proxies(), {
            "http": "socks5h://198.51.100.20:1080",
            "https": "socks5h://198.51.100.20:1080",
        })

    def test_parses_json_list_text_proxy(self):
        raw = json.dumps({"data": ["203.0.113.30:9100:list-user:list-pass"]})

        proxy = parse_proxy_payload(raw, protocol="http")

        self.assertEqual(proxy.host, "203.0.113.30")
        self.assertEqual(proxy.port, 9100)
        self.assertEqual(proxy.username, "list-user")
        self.assertEqual(proxy.password, "list-pass")

    def test_rejects_unparseable_payload(self):
        with self.assertRaises(ProxyProviderError):
            parse_proxy_payload("not an ip response", protocol="http")

    def test_adds_plain_proxy_argument_to_chrome_options(self):
        proxy = parse_proxy_payload("198.51.100.10:8080", protocol="http")
        options = FakeChromeOptions()

        _apply_proxy_to_chrome_options(options, proxy)

        self.assertIn("--proxy-server=http://198.51.100.10:8080", options.arguments)

    def test_adds_socks5_proxy_argument_to_chrome_options(self):
        proxy = parse_proxy_payload("198.51.100.20:1080", protocol="socks5")
        options = FakeChromeOptions()

        _apply_proxy_to_chrome_options(options, proxy)

        self.assertIn("--proxy-server=socks5://198.51.100.20:1080", options.arguments)

    def test_adds_authenticated_proxy_extension_to_chrome_options(self):
        proxy = parse_proxy_payload("198.51.100.10:8080:user1:pass1", protocol="http")
        options = FakeChromeOptions()

        extension_root = workspace_file("proxy_extension_root")
        extension_root.mkdir(parents=True, exist_ok=True)

        extension_path = _apply_proxy_to_chrome_options(
            options,
            proxy,
            extension_root=extension_root,
        )

        self.assertIsNotNone(extension_path)
        self.assertTrue((extension_path / "manifest.json").exists())
        self.assertTrue((extension_path / "background.js").exists())
        self.assertIn(f"--load-extension={extension_path}", options.arguments)


if __name__ == "__main__":
    unittest.main()
