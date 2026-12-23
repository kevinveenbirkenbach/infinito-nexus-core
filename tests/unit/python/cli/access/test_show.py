from __future__ import annotations

import unittest

from ._inventory import EDGE_HOSTS, AccessInventory

HOME_ADMIN = """\
ACCESS_CLASSES:
  public: [any]
  internal: [mesh, docker]
  administrator: [lan]
"""


class TestShowVerb(unittest.TestCase):
    def setUp(self) -> None:
        self.inventory = AccessInventory()
        self.addCleanup(self.inventory.close)

    def test_show_prints_the_effective_cidrs_and_routes(self) -> None:
        self.inventory.run("source", "add", "office", "10.200.0.0/24")
        self.inventory.run("class", "administrator", "--add", "office")
        self.inventory.run("class", "administrator", "--remove", "any")
        self.inventory.run("route", "web-app-keycloak", "master_realm", "internal")
        before = self.inventory.snapshot()
        code, out, _ = self.inventory.run("show", "--role", "web-app-keycloak")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        administrator = next(
            line for line in lines if line.startswith("class administrator:")
        )
        self.assertIn("10.200.0.0/24", administrator)
        self.assertNotIn("0.0.0.0/0", administrator)
        self.assertIn("route web-app-keycloak admin: ^~ /admin -> administrator", lines)
        self.assertIn(
            "route web-app-keycloak master_realm: ^~ /realms/master/ -> internal", lines
        )
        self.assertFalse(
            [line for line in lines if line.startswith("route web-app-litellm")]
        )
        self.assertEqual(before, self.inventory.snapshot())

    def shown_with(self, variables: str) -> tuple[int, dict[str, str], str]:
        """
        Args:
            variables: the content of ``group_vars/all.yml``.

        Returns:
            The exit code, each class mapped to what ``show`` prints for it, and
            the error output.
        """
        inventory = AccessInventory()
        self.addCleanup(inventory.close)
        for host in EDGE_HOSTS:
            path = inventory.host_vars / f"{host}.yml"
            path.write_text(inventory.text(host) + HOME_ADMIN, encoding="utf-8")
        group_vars = inventory.root / "group_vars"
        group_vars.mkdir()
        (group_vars / "all.yml").write_text(variables, encoding="utf-8")
        code, out, err = inventory.run("show")
        classes = {}
        for line in out.splitlines():
            if line.startswith("class "):
                name, _, ranges = line.removeprefix("class ").partition(": ")
                classes[name] = ranges.partition(" -> ")[2]
        return code, classes, err

    def test_show_follows_the_ranges_the_inventory_sets(self) -> None:
        for variables, klass, shown in (
            (
                "NETWORK_MESH_POOL: 10.77.0.0/16\n",
                "internal",
                "10.77.0.0/16, 10.208.0.0/24",
            ),
            (
                "WIREGUARD_SUBNET_POOL: 10.78.0.0/16\nNETWORK_MESH_POOL: 10.77.0.0/16\n",
                "internal",
                "10.78.0.0/16, 10.208.0.0/24",
            ),
            (
                (
                    "WIREGUARD_SUBNET_POOLS: [10.79.0.0/16, 10.80.0.0/16]\n"
                    "WIREGUARD_SUBNET_POOL: 10.78.0.0/16\n"
                ),
                "internal",
                "10.79.0.0/16, 10.80.0.0/16, 10.208.0.0/24",
            ),
            (
                "NETWORK_PRIVATE_CIDRS: {home: 192.168.7.0/24}\n",
                "administrator",
                "192.168.7.0/24",
            ),
            (
                "NETWORK_DOCKER_ADDRESS_POOLS: [{base: 10.64.0.0/12, size: 24}]\n",
                "internal",
                "10.100.0.0/16, 10.64.0.0/24",
            ),
        ):
            with self.subTest(variables=variables):
                code, classes, err = self.shown_with(variables)
                self.assertEqual(code, 0, err)
                self.assertEqual(classes[klass].partition(" (+")[0], shown)

    def test_show_names_a_range_only_a_deploy_knows(self) -> None:
        code, classes, _ = self.shown_with('NETWORK_MESH_POOL: "{{ home_mesh }}"\n')
        self.assertEqual(code, 0)
        self.assertTrue(
            classes["internal"].endswith("(+ mesh, docker read at deploy)"), classes
        )
        self.assertNotIn("10.100.0.0/16", classes["internal"])

    def test_show_refuses_a_range_with_host_bits(self) -> None:
        code, classes, err = self.shown_with("NETWORK_MESH_POOL: 10.77.0.1/16\n")
        self.assertEqual((code, classes), (1, {}))
        self.assertIn("NETWORK_MESH_POOL", err)

    def test_show_writes_nothing(self) -> None:
        before = self.inventory.snapshot()
        self.inventory.run("show")
        self.assertEqual(self.inventory.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
