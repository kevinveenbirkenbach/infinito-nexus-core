from __future__ import annotations

import unittest

import jinja2
from jinja2.nativetypes import NativeEnvironment

from plugins.lookup.node_hosts import node_hosts
from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any

TASKS = PROJECT_ROOT / "roles/web-app-hermes/tasks/utils"
SECRETS = {
    "HERMES_TERMINAL_KEY_PATH_HOST": TASKS / "terminal/remove.yml",
    "HERMES_VAULT_BOOTSTRAP_PATH_HOST": TASKS / "mcp.yml",
}
NODES = ["manager-1", "worker-1"]


def _cleared_on(secret: str, groups: dict[str, list[str]]) -> list[str]:
    """
    Args:
        secret: the variable that holds the path of the secret file.
        groups: the inventory groups of the deploy.

    Returns:
        The hosts the role deletes that file on.
    """
    play = {"inventory_hostname": NODES[0], "groups": groups}
    environment = NativeEnvironment(undefined=jinja2.StrictUndefined)
    environment.globals["query"] = lambda _name: node_hosts(play)
    [task] = [
        task
        for task in load_yaml_any(str(SECRETS[secret]))
        if task.get("ansible.builtin.file", {}).get("path") == f"{{{{ {secret} }}}}"
    ]
    host = environment.from_string(task.get("delegate_to", "{{ inventory_hostname }}"))
    items = environment.from_string(task.get("loop", "{{ [inventory_hostname] }}"))
    return [host.render(**play, item=item) for item in items.render(**play)]


class TestSecretRemoval(unittest.TestCase):
    def test_a_secret_leaves_every_node_the_deploy_wrote_it_to(self) -> None:
        for secret in SECRETS:
            for groups, hosts in (
                ({"svc-swarm-node": NODES}, NODES),
                ({}, NODES[:1]),
            ):
                with self.subTest(secret=secret, groups=groups):
                    self.assertEqual(hosts, _cleared_on(secret, groups))


if __name__ == "__main__":
    unittest.main()
