from __future__ import annotations

import unittest

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import ROLE_FILE_VARS_MAIN
from utils.templating.ansible import _trust_as_template

ROLE = PROJECT_ROOT / "roles" / "sys-service"
SCRIPTS = "/opt/scripts/systemctl"


def _removed(service_id: str) -> list[str]:
    """
    Args:
        service_id: the service whose script the role installs.

    Returns:
        The paths the file tasks of the role delete for it.
    """
    declared = DataLoader().load_from_file(
        str(ROLE / ROLE_FILE_VARS_MAIN), trusted_as_template=True
    )
    templar = Templar(
        loader=DataLoader(),
        variables={
            **declared,
            "DIR_SCRIPTS_SYSTEMCTL": SCRIPTS,
            "system_service_id": service_id,
        },
    )
    return [
        templar.template(_trust_as_template(task["ansible.builtin.file"]["path"]))
        for task in load_yaml_any(str(ROLE / "tasks" / "05_files.yml"))
        if task.get("ansible.builtin.file", {}).get("state") == "absent"
        and templar.evaluate_conditional(_trust_as_template(task["when"]))
    ]


class TestFormerScriptDir(unittest.TestCase):
    def test_a_renamed_control_role_loses_its_former_script(self) -> None:
        for service_id, former in (
            ("svc-ctl-cln-docker", f"{SCRIPTS}/sys-ctl-cln-docker"),
            ("svc-ctl-alm-telegram@", f"{SCRIPTS}/sys-ctl-alm-telegram@"),
        ):
            with self.subTest(service_id=service_id):
                self.assertEqual([former], _removed(service_id))

    def test_a_service_that_kept_its_name_loses_nothing(self) -> None:
        for service_id in ("sys-ctl-mtn-cert-deploy", "svc-bkp-volume-2-local"):
            with self.subTest(service_id=service_id):
                self.assertEqual([], _removed(service_id))


if __name__ == "__main__":
    unittest.main()
