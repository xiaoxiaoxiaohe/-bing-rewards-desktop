import unittest
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import automation
from app.automation import _points_reached_target, _safe_int
from app.proxy_provider import parse_proxy_payload
from helpers import workspace_file


class FakeLogger:
    def __init__(self):
        self.handlers = []

    def addHandler(self, handler):
        self.handlers.append(handler)


class FakeUpstream:
    def __init__(self):
        self.BING_URL = "https://www.bing.com"
        self.REWARDS_URL = "https://rewards.bing.com/"
        self.HEADLESS = True
        self.SLEEP_BETWEEN_SEARCH = (10, 30)
        self.logger = FakeLogger()

    def create_chrome_options(self):
        return FakeChromeOptions()

    def get_bing_hotwords(self):
        return ["weather"]

    def login_bing(self, driver, email, password, index, group_name):
        return None

    def sign_in_rewards(self, driver, index, email, group_name):
        return None

    def click_reward_tasks(self, driver, index, email, group_name):
        return None

    def get_bing_points(self, driver):
        return 260, 160

    def logout_bing(self, driver):
        return None


class FakeChromeOptions:
    def __init__(self):
        self.arguments = []
        self.experimental_options = {}

    def add_argument(self, value):
        self.arguments.append(value)

    def add_experimental_option(self, name, value):
        self.experimental_options[name] = value


class FakeDriver:
    def __init__(self):
        self.commands = []

    def execute_cdp_cmd(self, command, params):
        self.commands.append((command, params))


class FakeSearchBox:
    def __init__(self, driver):
        self.driver = driver
        self.value = ""

    def clear(self):
        self.value = ""

    def send_keys(self, value):
        self.value = value

    def submit(self):
        self.driver.submitted_queries.append(self.value)


class FakeSearchDriver(FakeDriver):
    def __init__(self):
        super().__init__()
        self.visited_urls = []
        self.submitted_queries = []

    def get(self, url):
        self.visited_urls.append(url)


class FakeSearchWait:
    def __init__(self, driver, timeout):
        self.driver = driver
        self.timeout = timeout

    def until(self, condition):
        return FakeSearchBox(self.driver)


class FakeSearchEC:
    @staticmethod
    def visibility_of_element_located(locator):
        return locator


class FakeSearchBy:
    NAME = "name"


class FakeSearchUpstream:
    BING_URL = "https://cn.bing.com/"
    WebDriverWait = FakeSearchWait
    EC = FakeSearchEC
    By = FakeSearchBy

    def __init__(self, point_values):
        self.point_values = list(point_values)
        self.points_calls = 0

    def get_bing_points(self, driver):
        self.points_calls += 1
        if self.point_values:
            return self.point_values.pop(0)
        return 999, 999


class AutomationHelperTests(unittest.TestCase):
    def test_configure_upstream_defaults_to_china_market_urls(self):
        upstream = FakeUpstream()

        automation._configure_upstream_module(
            upstream,
            {"headless": False, "search_delay_min": 5, "search_delay_max": 15},
            lambda level, message: None,
        )

        self.assertIn("cn.bing.com", upstream.BING_URL)
        self.assertIn("mkt=zh-CN", upstream.BING_URL)
        self.assertIn("setlang=zh-CN", upstream.REWARDS_URL)
        self.assertIn("cc=CN", upstream.REWARDS_URL)

    def test_browser_locale_options_default_to_china(self):
        options = FakeChromeOptions()

        automation._apply_browser_locale_to_options(options)

        self.assertIn("--lang=zh-CN", options.arguments)
        self.assertIn("--accept-lang=zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7", options.arguments)
        self.assertEqual(
            options.experimental_options["prefs"]["intl.accept_languages"],
            "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        )

    def test_driver_locale_defaults_to_china(self):
        driver = FakeDriver()

        automation._apply_driver_locale(driver, lambda level, message: None)

        self.assertIn(("Emulation.setLocaleOverride", {"locale": "zh-CN"}), driver.commands)
        self.assertIn(("Emulation.setTimezoneOverride", {"timezoneId": "Asia/Shanghai"}), driver.commands)

    def test_authenticated_proxy_extension_is_not_created_inside_chrome_profile(self):
        captured = {}

        def fake_chrome(**kwargs):
            captured["options"] = kwargs["options"]
            return FakeDriver()

        def fake_apply_proxy(options, proxy, extension_root=None):
            captured["extension_root"] = extension_root
            options.add_argument("--load-extension=F:/safe/proxy_extension")
            return Path("F:/safe/proxy_extension")

        fake_uc = SimpleNamespace(Chrome=fake_chrome)
        proxy = parse_proxy_payload("198.51.100.10:8080:kdl-user:kdl-pass")
        runtime_root = workspace_file("runtime_root")
        settings = {
            "headless": False,
            "search_delay_min": 5,
            "search_delay_max": 15,
            "daily_points_target": 160,
            "account_run_timeout_minutes": 10,
            "active_proxy": proxy.as_dict(),
        }
        account = {
            "email": "proxy-profile@example.com",
            "password": "secret",
            "group_name": "default",
            "total_points": 100,
            "today_points": 0,
            "streak_days": 1,
        }

        with patch.dict(os.environ, {"BING_REWARDS_DESKTOP_RUNTIME_DIR": str(runtime_root)}):
            with patch.dict(sys.modules, {"undetected_chromedriver": fake_uc}):
                with patch("app.automation._load_upstream_module", return_value=FakeUpstream()):
                    with patch("app.automation._apply_proxy_to_chrome_options", side_effect=fake_apply_proxy):
                        result = automation.SeleniumRewardsAutomation().run(
                            account,
                            settings,
                            lambda level, message: None,
                        )

        user_data_arg = next(
            arg for arg in captured["options"].arguments if arg.startswith("--user-data-dir=")
        )
        chrome_profile_dir = Path(user_data_arg.split("=", 1)[1])
        self.assertEqual(result.status, "succeeded")
        self.assertIn(runtime_root / "chrome_profiles", chrome_profile_dir.parents)
        self.assertIsNotNone(captured["extension_root"])
        self.assertEqual(Path(captured["extension_root"]), runtime_root / "proxy_extensions")
        self.assertNotEqual(Path(captured["extension_root"]), chrome_profile_dir)

    def test_search_checks_points_after_each_eight_search_batch(self):
        upstream = FakeSearchUpstream([
            (100, 0),
            (140, 40),
            (260, 160),
        ])
        driver = FakeSearchDriver()
        settings = {
            "daily_points_target": 160,
            "search_delay_min": 1,
            "search_delay_max": 1,
        }
        words = [f"word-{index}" for index in range(20)]

        with patch("app.automation.time.sleep", return_value=None):
            total, today = automation.SeleniumRewardsAutomation()._search_until_daily_target(
                upstream=upstream,
                driver=driver,
                email="batch@example.com",
                search_words=words,
                group_name="default",
                settings=settings,
                log=lambda level, message: None,
            )

        self.assertEqual((total, today), (260, 160))
        self.assertEqual(len(driver.submitted_queries), 16)
        self.assertEqual(upstream.points_calls, 3)

    def test_search_stops_after_one_extra_batch_when_target_still_not_reached(self):
        upstream = FakeSearchUpstream([
            (100, 0),
            (140, 40),
            (180, 80),
            (220, 120),
            (250, 150),
            (255, 155),
        ])
        driver = FakeSearchDriver()
        settings = {
            "daily_points_target": 160,
            "search_delay_min": 1,
            "search_delay_max": 1,
        }
        words = [f"word-{index}" for index in range(60)]

        with patch("app.automation.time.sleep", return_value=None):
            total, today = automation.SeleniumRewardsAutomation()._search_until_daily_target(
                upstream=upstream,
                driver=driver,
                email="batch@example.com",
                search_words=words,
                group_name="default",
                settings=settings,
                log=lambda level, message: None,
            )

        self.assertEqual((total, today), (255, 155))
        self.assertEqual(len(driver.submitted_queries), 40)
        self.assertEqual(upstream.points_calls, 6)

    def test_points_reached_target_accepts_numeric_strings(self):
        self.assertTrue(_points_reached_target("160", 160))
        self.assertTrue(_points_reached_target("200", 160))
        self.assertFalse(_points_reached_target("159", 160))

    def test_points_reached_target_rejects_missing_values(self):
        self.assertFalse(_points_reached_target("未找到今日积分", 160))
        self.assertFalse(_points_reached_target(None, 160))

    def test_safe_int_extracts_points_from_localized_text(self):
        self.assertEqual(_safe_int("50 积分", 0), 50)
        self.assertEqual(_safe_int("1,234", 0), 1234)
        self.assertEqual(_safe_int("未找到今日积分", 7), 7)


if __name__ == "__main__":
    unittest.main()
