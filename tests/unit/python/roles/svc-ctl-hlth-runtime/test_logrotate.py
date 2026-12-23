from __future__ import annotations

import unittest

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import ROLE_FILE_VARS_MAIN
from utils.templating.ansible import _trust_as_template

ROLE = PROJECT_ROOT / "roles" / "svc-ctl-hlth-runtime"
DROP_INS = "/etc/logrotate.d/"


def _drop_ins_after_the_deploy(before: set[str]) -> set[str]:
    """
    Args:
        before: the paths below ``DROP_INS`` that exist when the role starts.

    Returns:
        The paths left once every file and template task of the role ran.
    """
    role_vars = DataLoader().load_from_file(
        str(ROLE / ROLE_FILE_VARS_MAIN), trusted_as_template=True
    )
    templar = Templar(loader=DataLoader(), variables=role_vars)
    present = set(before)
    for task in load_yaml_any(str(ROLE / "tasks" / "00_core.yml")):
        file_args = task.get("ansible.builtin.file", {})
        template_args = task.get("ansible.builtin.template", {})
        target = file_args.get("path") or template_args.get("dest") or ""
        if "LOGROTATE" not in target:
            continue
        path = templar.template(_trust_as_template(target))
        if template_args:
            present.add(path)
        elif file_args["state"] == "absent":
            present.discard(path)
    return present


class TestLogrotateDropIn(unittest.TestCase):
    def test_a_host_deployed_before_the_rename_keeps_one_rule(self) -> None:
        fresh = _drop_ins_after_the_deploy(set())
        renamed = _drop_ins_after_the_deploy({f"{DROP_INS}sys-ctl-hlth-runtime"})
        self.assertEqual(1, len(fresh))
        self.assertEqual(fresh, renamed)

    def test_a_foreign_rule_stays(self) -> None:
        foreign = f"{DROP_INS}nginx"
        self.assertIn(foreign, _drop_ins_after_the_deploy({foreign}))


if __name__ == "__main__":
    unittest.main()
