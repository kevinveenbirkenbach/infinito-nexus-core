from __future__ import annotations

import ipaddress
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jinja2 import Environment, StrictUndefined, select_autoescape

from utils.cache.files import PROJECT_ROOT, read_text
from utils.cache.yaml import load_yaml_any
from utils.networks.wireguard_provider import plan
from utils.roles.mapping import ROLE_FILE_VARS_MAIN

ROLE = f"{PROJECT_ROOT}/roles/svc-net-wireguard"
TEMPLATE = f"{ROLE}/templates/provider.conf.j2"
DECLARED = load_yaml_any(f"{ROLE}/{ROLE_FILE_VARS_MAIN}")
TABLE = DECLARED["WIREGUARD_PROVIDER_TABLE"]
SUPPRESS = DECLARED["WIREGUARD_PROVIDER_SUPPRESS_PRIORITY"]
SCOPE = DECLARED["WIREGUARD_PROVIDER_SCOPE_PRIORITY"]
KEEPALIVE = DECLARED["WIREGUARD_PROVIDER_KEEPALIVE"]
PRIVATE = "C" * 43 + "="
PUBLIC = "D" * 43 + "="
PRESHARED = "E" * 43 + "="
PINNED = "198.51.100.40"

PROFILE = {
    "enabled": True,
    "address": "10.150.20.30/32",
    "public_key": PUBLIC,
    "endpoint": {"host": "vpn.example.org", "port": 1637},
    "allowed_ips": ["0.0.0.0/0"],
    "dns": ["10.128.0.1"],
    "scope": {
        "roles": ["web-app-agent"],
        "bridges": [{"name": "agentbr0", "subnet": "192.168.243.0/24"}],
    },
    "forwards": [],
    "lan_ports": [],
    "lan_egress": [],
    "mesh": [],
}


def render(
    preshared: str = "", source: str | None = None, profile: dict = PROFILE
) -> str:
    environment = Environment(
        trim_blocks=True,
        undefined=StrictUndefined,
        autoescape=select_autoescape(default_for_string=False),
    )
    return environment.from_string(source or read_text(TEMPLATE)).render(
        WIREGUARD_PROVIDER=profile,
        WIREGUARD_PROVIDER_PLAN=plan(
            profile,
            meshes={},
            role_subnets={"web-app-agent": "192.168.101.0/24"},
            local_v4=[],
        ),
        WIREGUARD_PROVIDER_PRIVATE_KEY=PRIVATE,
        WIREGUARD_PROVIDER_PRESHARED_KEY=preshared,
        WIREGUARD_PROVIDER_TABLE=TABLE,
        WIREGUARD_PROVIDER_SUPPRESS_PRIORITY=SUPPRESS,
        WIREGUARD_PROVIDER_SCOPE_PRIORITY=SCOPE,
        WIREGUARD_PROVIDER_KEEPALIVE=KEEPALIVE,
        wireguard_mtu=1360,
        wireguard_underlay={"vpn.example.org": PINNED},
    )


def sections(rendered: str) -> dict[str, list[tuple[str, str]]]:
    parsed: dict[str, list[tuple[str, str]]] = {}
    current = None
    for raw in rendered.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            parsed.setdefault(current, [])
        elif "=" in line and current is not None:
            key, value = line.split("=", 1)
            parsed[current].append((key.strip(), value.strip()))
    return parsed


def values(section: list[tuple[str, str]], key: str) -> list[str]:
    return [value for name, value in section if name == key]


def rule(command: str) -> tuple[str, dict[str, str]]:
    argv = shlex.split(command)
    if argv[:3] != ["ip", "-4", "rule"]:
        raise AssertionError(f"not an ip rule command: {command}")
    words = argv[4:]
    return argv[3], dict(zip(words[::2], words[1::2], strict=True))


FAKE_IP = f"""#!{sys.executable}
import json, sys
from pathlib import Path
state = Path(sys.argv[0]).with_name("rules.json")
rules = json.loads(state.read_text()) if state.exists() else []
verb, words = sys.argv[3], sys.argv[4:]
selector = dict(zip(words[::2], words[1::2]))
if verb == "add":
    if selector in rules:
        sys.exit("RTNETLINK answers: File exists")
    rules.append(selector)
else:
    match = next((r for r in rules if selector.items() <= r.items()), None)
    if match is None:
        sys.exit("RTNETLINK answers: No such file or directory")
    rules.remove(match)
state.write_text(json.dumps(rules))
"""


class Kernel:
    def __init__(self, root: str) -> None:
        self.bin = Path(root)
        fake = self.bin / "ip"
        fake.write_text(FAKE_IP)
        fake.chmod(0o755)

    def rules(self) -> list[dict[str, str]]:
        state = self.bin / "rules.json"
        if not state.exists():
            return []
        return json.loads(state.read_text())  # nocheck: cache-read stub state

    def hooks(self, rendered: str, *keys: str) -> list[str]:
        """
        Args:
            rendered: a rendered provider interface.
            keys: the wg-quick hooks to run, in order.

        Returns:
            Every hook command that exited non-zero, as wg-quick runs them.
        """
        interface = sections(rendered)["Interface"]
        env = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        return [
            f"{key} {command}"
            for key in keys
            for command in values(interface, key)
            if subprocess.run(
                ["bash", "-c", command], env=env, capture_output=True, check=False
            ).returncode
        ]


def ordering_findings(rendered: str, scope_v4: list[str]) -> list[str]:
    post_up = [
        rule(command) for command in values(sections(rendered)["Interface"], "PostUp")
    ]
    expected_suppress = {
        "priority": str(SUPPRESS),
        "lookup": "main",
        "suppress_prefixlength": "0",
    }
    if not post_up or post_up[0] != ("add", expected_suppress):
        return ["the first PostUp rule is not the suppress rule"]
    scope_rules = [
        {"priority": str(SCOPE), "from": subnet, "lookup": str(TABLE)}
        for subnet in scope_v4
    ]
    if [selector for _, selector in post_up[1:]] != scope_rules:
        return ["the scope rules do not follow the suppress rule one per subnet"]
    if not int(SUPPRESS) < int(SCOPE):
        return ["the suppress rule does not precede the scope rules in priority"]
    return []


class TestProviderRendering(unittest.TestCase):
    def setUp(self) -> None:
        self.rendered = render()
        self.parsed = sections(self.rendered)
        self.interface = self.parsed["Interface"]
        self.peer = self.parsed["Peer"]

    def test_the_provider_interface_routes_into_its_own_table_only(self) -> None:
        self.assertEqual([str(TABLE)], values(self.interface, "Table"))
        self.assertEqual(
            ipaddress.ip_interface(PROFILE["address"]),
            ipaddress.ip_interface(values(self.interface, "Address")[0]),
        )
        self.assertEqual([PRIVATE], values(self.interface, "PrivateKey"))
        self.assertEqual(["1360"], values(self.interface, "MTU"))
        for absent in ("DNS", "FwMark"):
            with self.subTest(key=absent):
                self.assertEqual([], values(self.interface, absent))
        self.assertEqual(["Interface", "Peer"], list(self.parsed))
        self.assertEqual([PUBLIC], values(self.peer, "PublicKey"))
        self.assertEqual(["0.0.0.0/0"], values(self.peer, "AllowedIPs"))

    def test_the_endpoint_is_the_pinned_ipv4_address(self) -> None:
        (endpoint,) = values(self.peer, "Endpoint")
        host, port = endpoint.rsplit(":", 1)
        self.assertEqual(4, ipaddress.ip_address(host).version)
        self.assertEqual((PINNED, PROFILE["endpoint"]["port"]), (host, int(port)))
        self.assertEqual([str(KEEPALIVE)], values(self.peer, "PersistentKeepalive"))

    def test_the_preshared_key_is_rendered_only_when_set(self) -> None:
        self.assertEqual([], values(self.peer, "PresharedKey"))
        self.assertEqual(
            [PRESHARED], values(sections(render(PRESHARED))["Peer"], "PresharedKey")
        )

    def test_scope_rules_follow_the_suppress_rule(self) -> None:
        scope_v4 = ["192.168.101.0/24", "192.168.243.0/24"]
        self.assertEqual([], ordering_findings(self.rendered, scope_v4))
        without = read_text(TEMPLATE).replace(
            "{% set _rules = [_suppress] %}", "{% set _rules = [] %}"
        )
        self.assertNotEqual(read_text(TEMPLATE), without)
        self.assertTrue(ordering_findings(render(source=without), scope_v4))

    def test_a_stop_removes_every_rule_the_start_added(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            kernel = Kernel(root)
            self.assertEqual([], kernel.hooks(self.rendered, "PreUp", "PostUp"))
            self.assertTrue(kernel.rules())
            self.assertEqual([], kernel.hooks(self.rendered, "PreDown"))
            self.assertEqual([], kernel.rules())

    def test_a_restart_after_an_unclean_stop_finds_no_stale_rule(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            kernel = Kernel(root)
            kernel.hooks(self.rendered, "PreUp", "PostUp")
            self.assertEqual([], kernel.hooks(self.rendered, "PreUp", "PostUp"))
            self.assertTrue(kernel.hooks(self.rendered, "PostUp"))

    def test_a_narrowed_scope_leaves_no_rule_of_the_old_scope(self) -> None:
        wider = {
            **PROFILE,
            "scope": {
                **PROFILE["scope"],
                "bridges": [
                    *PROFILE["scope"]["bridges"],
                    {"name": "oldbr0", "subnet": "192.168.244.0/24"},
                ],
            },
        }
        exact = read_text(TEMPLATE).replace(
            "{% for _priority in _priorities | reverse %}\n"
            "PreDown = while ip -4 rule del priority {{ _priority | int }}"
            " 2>/dev/null; do :; done\n",
            "{% for _rule in _rules | reverse %}\n"
            "PreDown = ip -4 rule del {{ _rule }}\n",
        )
        self.assertNotEqual(read_text(TEMPLATE), exact)
        for source, stale in ((None, False), (exact, True)):
            with self.subTest(exact=stale), tempfile.TemporaryDirectory() as root:
                kernel = Kernel(root)
                kernel.hooks(render(profile=wider), "PreUp", "PostUp")
                kernel.hooks(render(source=source), "PreDown")
                self.assertEqual(stale, bool(kernel.rules()))


if __name__ == "__main__":
    unittest.main()
