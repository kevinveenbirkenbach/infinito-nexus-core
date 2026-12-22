from __future__ import annotations

import unittest

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.templating.ansible import _trust_as_template

ROLE = PROJECT_ROOT / "roles" / "svc-ai-litellm"
PROVIDERS = {"openai": "", "anthropic": "placeholder"}


def _admitted(quotas: dict) -> bool:
    """
    Args:
        quotas: what the inventory sets as ``services.litellm.quotas``.

    Returns:
        Whether every check of the role on the quotas passes.
    """
    templar = Templar(
        loader=DataLoader(),
        variables={"LITELLM_QUOTAS": quotas, "LITELLM_PROVIDER_KEYS": PROVIDERS},
    )
    return all(
        templar.evaluate_conditional(_trust_as_template(condition))
        for task in load_yaml_any(str(ROLE / "tasks" / "00_core.yml"))
        for condition in task.get("ansible.builtin.assert", {}).get("that", [])
        if "LITELLM_QUOTAS" in condition
    )


class TestQuotaProviders(unittest.TestCase):
    def test_a_quota_of_a_known_provider_passes(self) -> None:
        self.assertTrue(_admitted({}))
        self.assertTrue(_admitted({"anthropic": [{"tokens": 1000}]}))

    def test_a_misspelt_provider_is_refused_instead_of_ignored(self) -> None:
        self.assertFalse(_admitted({"antropic": [{"tokens": 1000}]}))


if __name__ == "__main__":
    unittest.main()
