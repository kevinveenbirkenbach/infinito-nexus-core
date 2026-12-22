from __future__ import annotations

import unittest
from typing import Any

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import (
    ROLE_FILE_DEFAULTS_MAIN,
    ROLE_FILE_TASKS_MAIN,
)
from utils.templating.ansible import _trust_as_template

ROLE = PROJECT_ROOT / "roles" / "svc-ctl-alm-telegram"
TOKEN = "TELEGRAM_BOT_TOKEN"
CHAT = "TELEGRAM_CHAT_ID"


def _evaluate(condition: str, variables: dict[str, Any]) -> bool:
    templar = Templar(loader=DataLoader(), variables=variables)
    return templar.evaluate_conditional(_trust_as_template(condition))


def _outcome(**configured: Any) -> str:
    variables = {**load_yaml_any(str(ROLE / ROLE_FILE_DEFAULTS_MAIN)), **configured}
    include = load_yaml_any(str(ROLE / ROLE_FILE_TASKS_MAIN))[0]
    own_values = [text for text in include["when"] if "TELEGRAM" in text]
    if not all(_evaluate(condition, variables) for condition in own_values):
        return "skipped"
    checks = [
        condition
        for task in load_yaml_any(str(ROLE / "tasks" / "00_core.yml"))
        for condition in task.get("assert", {}).get("that", [])
    ]
    if all(_evaluate(condition, variables) for condition in checks):
        return "deployed"
    return "refused"


class TestTelegramCredentials(unittest.TestCase):
    def test_a_host_without_telegram_skips_the_role(self) -> None:
        self.assertEqual("skipped", _outcome())

    def test_a_half_configured_host_is_refused(self) -> None:
        self.assertEqual("refused", _outcome(**{TOKEN: "fixture"}))
        self.assertEqual("refused", _outcome(**{CHAT: "4242"}))

    def test_a_configured_host_gets_the_alarm(self) -> None:
        self.assertEqual("deployed", _outcome(**{TOKEN: "fixture", CHAT: "4242"}))
        self.assertEqual("deployed", _outcome(**{TOKEN: "fixture", CHAT: 4242}))


if __name__ == "__main__":
    unittest.main()
