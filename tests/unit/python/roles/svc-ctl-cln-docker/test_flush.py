from __future__ import annotations

import unittest

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import ROLE_FILE_VARS_MAIN
from utils.templating.ansible import _trust_as_template

ROLE = PROJECT_ROOT / "roles" / "svc-ctl-cln-docker"
CONTROL_GROUPS = ["svc-ctl-alm-compose", "svc-ctl-cln-docker"]


def _prunes_at_once(group_names: list[str], cleanup: bool) -> bool:
    role_vars = DataLoader().load_from_file(
        str(ROLE / ROLE_FILE_VARS_MAIN), trusted_as_template=True
    )
    task = next(
        task
        for task in load_yaml_any(str(ROLE / "tasks" / "00_core.yml"))
        if "system_service_suppress_flush" in task.get("vars", {})
    )
    templar = Templar(
        loader=DataLoader(),
        variables={**role_vars, "group_names": group_names, "CLEANUP": cleanup},
    )
    return bool(
        templar.template(
            _trust_as_template(task["vars"]["system_service_force_flush_instant"])
        )
    )


class TestInstantPrune(unittest.TestCase):
    def test_control_groups_alone_leave_the_prune_to_the_cleanup_switch(self) -> None:
        for cleanup in (False, True):
            with self.subTest(cleanup=cleanup):
                self.assertEqual(
                    cleanup,
                    _prunes_at_once(["web-app-gitea", *CONTROL_GROUPS], cleanup),
                )

    def test_a_host_with_another_service_role_prunes_at_once(self) -> None:
        self.assertTrue(_prunes_at_once(["svc-db-postgres", *CONTROL_GROUPS], False))


if __name__ == "__main__":
    unittest.main()
