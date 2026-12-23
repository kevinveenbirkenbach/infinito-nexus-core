from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from plugins.filter.litellm import quota_plan
from plugins.filter.litellm.key_pool import litellm_key_watch_keys

from . import PROJECT_ROOT

SCRIPT_PATH = PROJECT_ROOT / "roles/svc-ai-litellm/files/python/script.py"
PROBE_PATH = SCRIPT_PATH.with_name("probe.py")
STATUS = {"alive": 200, "dead": 401, "unknown": None}
NOW = 1_800_000_000.0
TODAY = "2026-12-16"
HOUR = 3600
ALARM_PREFIX = "svc-ctl-alm-compose@"
QUOTAS = {
    "anthropic": [
        {"label": "ultra-1", "expires": "*-*-20"},
        {"label": "ultra-2", "expires": "*-*-05"},
        {"label": "old-credit", "expires": "2026-12-01"},
    ]
}


def load_script() -> object:
    with unittest.mock.patch.dict(sys.modules, {"quota_plan": quota_plan}):
        spec = importlib.util.spec_from_file_location("key_watch_script", SCRIPT_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def load_probe() -> object:
    spec = importlib.util.spec_from_file_location("key_watch_probe", PROBE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = load_script()
PROBE = load_probe()


class Host:
    """
    Args:
        verdicts: key variable -> what the provider thinks of the key in it.
        probe_exit: exit status of the container exec.

    ``held`` maps a key variable to the key the container holds in it; a
    variable it does not name holds a key of its own.
    """

    def __init__(self, verdicts, probe_exit=0):  # nocheck: clean.default-value -- stub
        self.verdicts = verdicts
        self.held: dict[str, str] = {}
        self.probe_exit = probe_exit
        self.probed: list[list[str]] = []
        self.alarms: list[str] = []

    def _probe(self, request):
        environ = {
            key["env"]: self.held.get(key["env"], f"first-{key['env']}")
            for key in request["keys"]
        }
        env_of = {value: env for env, value in environ.items()}
        asked: list[str] = []

        def fetch(_url, headers, _timeout):
            env = env_of[headers["x-api-key"]]
            asked.append(env)
            return STATUS[self.verdicts.get(env, "unknown")]

        answer = PROBE.probe(request, environ, fetch)
        self.probed.append(asked)
        return answer

    def run(self, argv, **kwargs):
        if argv[0] == "container":
            answer = self._probe(json.loads(kwargs["input"]))
            return subprocess.CompletedProcess(
                argv, self.probe_exit, json.dumps(answer), ""
            )
        if argv[0] == "systemd-escape":
            return subprocess.CompletedProcess(
                argv, 0, argv[1].replace(" ", "\\x20") + "\n", ""
            )
        if argv[:3] == ["systemctl", "start", "--no-block"]:
            self.alarms.append(argv[3])
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"unexpected command {argv[0]!r}")


class Watcher:
    def __init__(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        counts = {"anthropic": 3}
        self.settings = {
            "container": "litellm",
            "state_dir": self._dir.name,
            "stale_after": HOUR,
            "dead_probe_interval": HOUR,
            "timeout": 5,
            "alarm_unit_prefix": ALARM_PREFIX,
            "probes": {
                "anthropic": {
                    "url": "https://provider.invalid/v1/models",
                    "auth": "x-api-key",
                }
            },
            "quotas": QUOTAS,
            "key_counts": counts,
            "keys": litellm_key_watch_keys(counts, QUOTAS, ["anthropic"]),
            "rates": {"currency_usd": {"USD": 1.0}, "token_price_usd_per_mtok": {}},
            "chain": list(quota_plan.CATEGORIES),
        }

    def run(self, host, now=NOW, today=TODAY):  # nocheck: clean.default-value -- stub
        with contextlib.redirect_stdout(io.StringIO()):
            return MODULE.watch(self.settings, now, today, host.run)

    def state(self) -> dict:
        state = Path(self._dir.name) / "key_state.json"
        text = state.read_text(encoding="utf-8")  # nocheck: cache-read
        return json.loads(text)

    def close(self) -> None:
        self._dir.cleanup()


class TestKeyWatcher(unittest.TestCase):
    def setUp(self) -> None:
        self.watcher = Watcher()
        self.addCleanup(self.watcher.close)

    def test_a_dead_key_leaves_routing_with_one_notice_by_label(self) -> None:
        host = Host({"ANTHROPIC_API_KEY": "alive", "ANTHROPIC_API_KEY_2": "dead"})
        messages = self.watcher.run(host)
        self.assertEqual(len(messages), 1)
        self.assertIn("ultra-2", messages[0])
        self.assertEqual(len(host.alarms), 1)
        self.assertTrue(host.alarms[0].startswith(ALARM_PREFIX))
        keys = self.watcher.state()["keys"]
        self.assertFalse(keys["ANTHROPIC_API_KEY_2"]["routable"])
        self.assertTrue(keys["ANTHROPIC_API_KEY"]["routable"])
        self.assertEqual(self.watcher.run(host, now=NOW + 900), [])

    def test_a_dead_key_is_probed_rarely_and_comes_back_by_itself(self) -> None:
        host = Host({"ANTHROPIC_API_KEY": "alive", "ANTHROPIC_API_KEY_2": "dead"})
        self.watcher.run(host)
        host.verdicts["ANTHROPIC_API_KEY_2"] = "alive"
        self.watcher.run(host, now=NOW + 900)
        self.assertNotIn("ANTHROPIC_API_KEY_2", host.probed[-1])
        messages = self.watcher.run(host, now=NOW + HOUR)
        self.assertIn("ANTHROPIC_API_KEY_2", host.probed[-1])
        self.assertEqual(len(messages), 1)
        self.assertIn("ultra-2", messages[0])
        self.assertTrue(self.watcher.state()["keys"]["ANTHROPIC_API_KEY_2"]["routable"])

    def test_a_replaced_key_does_not_inherit_the_dead_state(self) -> None:
        for verdict in ("alive", "unknown"):
            with self.subTest(verdict=verdict):
                watcher = Watcher()
                self.addCleanup(watcher.close)
                host = Host({"ANTHROPIC_API_KEY_2": "dead"})
                watcher.run(host)
                host.held["ANTHROPIC_API_KEY_2"] = "replacement"
                host.verdicts["ANTHROPIC_API_KEY_2"] = verdict
                watcher.run(host, now=NOW + 900)
                self.assertIn("ANTHROPIC_API_KEY_2", host.probed[-1])
                entry = watcher.state()["keys"]["ANTHROPIC_API_KEY_2"]
                self.assertTrue(entry["routable"])

    def test_a_replacement_that_is_dead_as_well_is_reported_once(self) -> None:
        host = Host({"ANTHROPIC_API_KEY": "alive", "ANTHROPIC_API_KEY_2": "dead"})
        self.watcher.run(host)
        host.held["ANTHROPIC_API_KEY_2"] = "replacement"
        messages = self.watcher.run(host, now=NOW + 900)
        self.assertEqual(len(messages), 1)
        self.assertIn("ultra-2", messages[0])
        self.assertEqual(self.watcher.run(host, now=NOW + 1800), [])
        self.assertNotIn("ANTHROPIC_API_KEY_2", host.probed[-1])

    def test_an_inconclusive_probe_keeps_the_last_verdict(self) -> None:
        host = Host({"ANTHROPIC_API_KEY": "dead"})
        self.watcher.run(host)
        host.verdicts["ANTHROPIC_API_KEY"] = "unknown"
        self.assertEqual(self.watcher.run(host, now=NOW + HOUR), [])
        self.assertFalse(self.watcher.state()["keys"]["ANTHROPIC_API_KEY"]["alive"])

    def test_a_container_that_cannot_be_asked_changes_nothing(self) -> None:
        self.watcher.run(Host({"ANTHROPIC_API_KEY": "alive"}))
        broken = Host({"ANTHROPIC_API_KEY": "dead"}, probe_exit=1)
        self.assertEqual(self.watcher.run(broken, now=NOW + 900), [])
        self.assertTrue(self.watcher.state()["keys"]["ANTHROPIC_API_KEY"]["routable"])

    def test_an_expired_key_is_neither_probed_nor_routable(self) -> None:
        host = Host({})
        self.watcher.run(host)
        self.assertNotIn("ANTHROPIC_API_KEY_3", host.probed[0])
        self.assertFalse(
            self.watcher.state()["keys"]["ANTHROPIC_API_KEY_3"]["routable"]
        )

    def test_the_key_whose_cycle_ends_first_leads_and_the_lead_moves_daily(
        self,
    ) -> None:
        host = Host({})
        self.watcher.run(host, today="2026-12-16")
        first = self.watcher.state()["keys"]
        self.watcher.run(host, now=NOW + 86400, today="2026-12-21")
        second = self.watcher.state()["keys"]
        self.assertLess(
            first["ANTHROPIC_API_KEY"]["order"], first["ANTHROPIC_API_KEY_2"]["order"]
        )
        self.assertLess(
            second["ANTHROPIC_API_KEY_2"]["order"], second["ANTHROPIC_API_KEY"]["order"]
        )

    def test_the_state_declares_how_long_it_may_be_trusted(self) -> None:
        self.watcher.run(Host({}))
        state = self.watcher.state()
        self.assertEqual((state["generated"], state["stale_after"]), (NOW, HOUR))


if __name__ == "__main__":
    unittest.main()
