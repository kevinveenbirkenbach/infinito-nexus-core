from __future__ import annotations

import unittest
from pathlib import PurePosixPath

from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from plugins.lookup.volume import LookupModule
from utils.cache.files import PROJECT_ROOT
from utils.cache.yaml import load_yaml_any
from utils.roles.mapping import ROLE_FILE_VARS_MAIN

ROLE = "web-app-hermes"


def _path(name: str) -> PurePosixPath:
    """
    Args:
        name: a path variable of the role that only volumes and HERMES_HOME feed.

    Returns:
        The path inside the container.
    """
    role_vars = load_yaml_any(str(PROJECT_ROOT / "roles" / ROLE / ROLE_FILE_VARS_MAIN))
    environment = NativeEnvironment(undefined=StrictUndefined)
    environment.filters["path_join"] = lambda parts: str(PurePosixPath(*parts))
    environment.globals["lookup"] = lambda _plugin, *terms: LookupModule().run(
        list(terms)
    )[0]
    known = {"application_id": ROLE}
    if name != "HERMES_HOME":
        known["HERMES_HOME"] = str(_path("HERMES_HOME"))
    return PurePosixPath(environment.from_string(role_vars[name]).render(**known))


class TestCharterPlacement(unittest.TestCase):
    def test_the_start_hook_runs_git_outside_the_volume_the_agent_owns(self) -> None:
        clone, home = _path("HERMES_CHARTER_CLONE"), _path("HERMES_HOME")
        self.assertFalse(clone.is_relative_to(home), f"{clone} lies in {home}")

    def test_the_last_good_charter_outlives_the_container(self) -> None:
        clone = _path("HERMES_CHARTER_CLONE")
        volumes = LookupModule().run([ROLE])[0].values()
        self.assertTrue(
            [
                entry
                for entry in volumes
                if entry["type"] == "volume"
                and any(
                    clone.is_relative_to(mount["target"]) for mount in entry["mounts"]
                )
            ]
        )


if __name__ == "__main__":
    unittest.main()
