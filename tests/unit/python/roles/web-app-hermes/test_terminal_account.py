from __future__ import annotations

import unittest
from pathlib import Path

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

from utils.cache.files import PROJECT_ROOT, read_text
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import ROLE_FILE_VARS_MAIN
from utils.templating.ansible import _trust_as_template

ROLE = PROJECT_ROOT / "roles/web-app-hermes"
TERMINAL_TASKS = ROLE / "tasks/utils/terminal"
USER = "hermes"
KEY = "ssh-ed25519 AAAAfixture hermes@web-app-hermes"
WRITERS = {
    "ansible.builtin.file": "path",
    "ansible.builtin.copy": "dest",
    "ansible.builtin.template": "dest",
}


def _templar(**variables: object) -> Templar:
    declared = DataLoader().load_from_file(
        str(ROLE / ROLE_FILE_VARS_MAIN), trusted_as_template=True
    )
    return Templar(
        loader=DataLoader(),
        variables={
            **declared,
            "DIR_SSHD_DROPINS": "/etc/example/sshd",
            "HERMES_TERMINAL": {
                "mode": "user",
                "user": USER,
                "local_dir": "/srv/hermes-local",
            },
            "HERMES_TERMINAL_AUTHORIZED_KEY": KEY,
            "HERMES_TERMINAL_PASSTHROUGH": [],
            **variables,
        },
    )


def _written(templar: Templar) -> dict[str, dict]:
    """
    Returns:
        The module arguments of every file the account tasks write, by its path.
    """
    written = {}
    for task in load_yaml_any(str(TERMINAL_TASKS / "account.yml")):
        for module, argument in WRITERS.items():
            if module in task and templar.evaluate_conditional(
                _trust_as_template(str(task.get("when", True)))
            ):
                arguments = task[module]
                path = templar.template(_trust_as_template(arguments[argument]))
                written[path] = arguments
    return written


def _match_block(templar: Templar) -> dict[str, list[str]]:
    source = next(
        arguments["src"]
        for arguments in _written(templar).values()
        if str(arguments.get("src", "")).startswith("terminal/")
    )
    text = templar.template(
        _trust_as_template(read_text(str(ROLE / "templates" / source)))
    )
    return {
        keyword: values
        for keyword, *values in (line.split() for line in text.splitlines() if line)
    }


def _admitted(accounts: dict[str, list[str]]) -> bool:
    """
    Args:
        accounts: the passwd rows of the instance by account name.

    Returns:
        Whether every assertion before the account is created holds.
    """
    templar = _templar(
        application_id="web-app-hermes", ansible_facts={"getent_passwd": accounts}
    )
    conditions = []
    for task in load_yaml_any(str(TERMINAL_TASKS / "account.yml")):
        if "ansible.builtin.user" in task:
            break
        conditions += task.get("ansible.builtin.assert", {}).get("that", [])
    return all(
        templar.evaluate_conditional(_trust_as_template(condition))
        for condition in conditions
    )


class TestAccountOwnership(unittest.TestCase):
    def _row(self, comment: str) -> list[str]:
        return ["x", "1001", "1001", comment, f"/home/{USER}", "/bin/bash"]

    def test_the_account_of_someone_else_is_not_taken_over(self) -> None:
        self.assertFalse(_admitted({USER: self._row("Someone else")}))

    def test_a_missing_account_and_the_own_one_are_admitted(self) -> None:
        own = self._row("Hermes terminal of web-app-hermes")
        for accounts in ({"root": self._row("root")}, {USER: own}):
            with self.subTest(accounts=accounts):
                self.assertTrue(_admitted(accounts))


class TestTerminalLogin(unittest.TestCase):
    def test_root_writes_nothing_into_the_home_of_the_account(self) -> None:
        templar = _templar()
        home = Path(templar.template(_trust_as_template("{{ HERMES_TERMINAL_HOME }}")))
        self.assertEqual(
            [], [path for path in _written(templar) if home in Path(path).parents]
        )

    def test_sshd_reads_exactly_the_key_file_the_role_writes(self) -> None:
        for passthrough in ([], ["GITHUB_TOKEN"]):
            with self.subTest(passthrough=passthrough):
                templar = _templar(HERMES_TERMINAL_PASSTHROUGH=passthrough)
                [key_file] = [
                    path
                    for path, arguments in _written(templar).items()
                    if KEY
                    in str(
                        templar.template(
                            _trust_as_template(arguments.get("content", ""))
                        )
                    )
                ]
                block = _match_block(templar)
                self.assertEqual(["User", USER], block["Match"])
                self.assertEqual([key_file], block["AuthorizedKeysFile"])
                self.assertEqual(passthrough, block.get("AcceptEnv", []))


if __name__ == "__main__":
    unittest.main()
