from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import dump_yaml

TERMINAL = PROJECT_ROOT / "roles/web-app-hermes/tasks/utils/terminal.yml"
USER = "hermes"
COMMENT = "Hermes terminal of web-app-hermes"


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is required")
class TestTerminalPlay(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="hermes-terminal-"))
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.sudoers = self.work / "sudoers.d"
        self.sudoers.mkdir()
        self.playbook = self.work / "playbook.yml"
        dump_yaml(
            self.playbook,
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "tasks": [{"ansible.builtin.include_tasks": str(TERMINAL)}],
                }
            ],
        )

    def _grant(self, user: str) -> Path:
        """
        Returns:
            The sudoers file an earlier deploy in mode ``root`` left for ``user``.
        """
        granted = self.sudoers / user
        granted.write_text(f"{user} ALL=(ALL) NOPASSWD: ALL\n", encoding="utf-8")
        return granted

    def _play(self, mode: str, **variables: object) -> subprocess.CompletedProcess:
        values = {
            "ansible_python_interpreter": sys.executable,
            "application_id": "web-app-hermes",
            "DIR_SYSTEM_SERVICE": str(self.work),
            "HERMES_TERMINAL_MODE": mode,
            "HERMES_TERMINAL_ENABLED": mode != "sandbox",
            "HERMES_TERMINAL_USER": USER,
            "HERMES_TERMINAL_COMMENT": COMMENT,
            "HERMES_TERMINAL_SUDOERS": str(self.sudoers / USER),
            "HERMES_TERMINAL_SUDO_LOG_TMPFILES": str(self.work / "tmpfiles.conf"),
            "HERMES_SNAPSHOT_ENABLED": False,
            "HERMES_SNAPSHOT_CERT_DIR": str(self.work / "no-certificate"),
            **variables,
        }
        return subprocess.run(
            [
                "ansible-playbook",
                "-i",
                "localhost,",
                str(self.playbook),
                "-e",
                json.dumps(values),
            ],
            cwd=PROJECT_ROOT,
            env={
                **os.environ,
                "ANSIBLE_CONFIG": str(PROJECT_ROOT / "ansible.cfg"),
                "ANSIBLE_LOCAL_TEMP": str(self.work / "ansible-local"),
                "ANSIBLE_REMOTE_TEMP": str(self.work / "ansible-remote"),
                "ANSIBLE_NOCOLOR": "1",
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def test_a_failing_snapshot_does_not_keep_the_root_rights(self) -> None:
        granted = self._grant(USER)
        result = self._play("user", HERMES_SNAPSHOT_ENABLED=True)
        self.assertIn("holds no client certificate", " ".join(result.stdout.split()))
        self.assertFalse(granted.exists())


if __name__ == "__main__":
    unittest.main()
