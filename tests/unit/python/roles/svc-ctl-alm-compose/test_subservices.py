from __future__ import annotations

import unittest

from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import ROLE_FILE_VARS_MAIN

ROLE_VARS = PROJECT_ROOT / "roles" / "svc-ctl-alm-compose" / ROLE_FILE_VARS_MAIN
MAIL = "svc-ctl-alm-email"
TELEGRAM = "svc-ctl-alm-telegram"
CREDENTIALS = {"TELEGRAM_BOT_TOKEN": "fixture", "TELEGRAM_CHAT_ID": "4242"}


def _alarms(required: set[str], **variables: str) -> list[str]:
    env = NativeEnvironment(undefined=StrictUndefined)
    env.globals["lookup"] = lambda _plugin, role: {"required": role in required}
    expression = load_yaml_any(str(ROLE_VARS))["SYSTEMCTL_ALARM_COMPOSER_SUBSERVICES"]
    return env.from_string(expression.strip()).render(**variables)


class TestAlarmSubservices(unittest.TestCase):
    def test_an_alarm_the_host_does_not_run_is_not_started(self) -> None:
        self.assertEqual([], _alarms(set(), **CREDENTIALS))
        self.assertEqual([TELEGRAM], _alarms({TELEGRAM}, **CREDENTIALS))

    def test_telegram_needs_its_credentials(self) -> None:
        self.assertEqual([MAIL], _alarms({MAIL, TELEGRAM}))
        self.assertEqual([MAIL, TELEGRAM], _alarms({MAIL, TELEGRAM}, **CREDENTIALS))


if __name__ == "__main__":
    unittest.main()
