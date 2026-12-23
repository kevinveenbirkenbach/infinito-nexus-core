"""
Inputs:
    ``STATE_PATH``: the state file the host's key watcher writes into a
    mounted directory.

Outputs:
    The healthy deployments LiteLLM passes to ``async_filter_deployments``,
    minus the ones whose key is dead or expired, in the order the watcher
    ranked today. A deployment without ``model_info.key_env`` is left
    untouched, and a missing, unreadable or stale state file changes nothing.
    So does an entry written for another key than the one this container holds.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from litellm.integrations.custom_logger import CustomLogger

STATE_PATH = "/etc/litellm/key_state/key_state.json"


def read_state(path):
    """
    Args:
        path: the state file the key watcher writes.

    Returns:
        The parsed state, or None when the file is missing, unreadable or not
        a state at all.
    """
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or not isinstance(state.get("keys"), dict):
        return None
    return state


def fresh_keys(state, now):
    """
    Args:
        state: a state as ``read_state`` returns it, or None.
        now: the current epoch seconds.

    Returns:
        ``{key_env: entry}`` while the state is younger than its own
        ``stale_after``, else ``{}``: a watcher that stopped must not pin
        keys dead forever.
    """
    if state is None:
        return {}
    try:
        fresh = now - float(state["generated"]) <= float(state["stale_after"])
    except (KeyError, TypeError, ValueError):
        return {}
    return state["keys"] if fresh else {}


def own_keys(keys, environ):
    """
    Args:
        keys: ``{key_env: entry}`` as ``fresh_keys`` returns it.
        environ: where the gateway holds its keys, by variable name.

    Returns:
        The entries without those whose digest belongs to another key: a
        deploy replaced it since the watcher last ran, and the old verdict
        says nothing about the new one.
    """
    own = {}
    for env, entry in keys.items():
        seen = entry.get("digest")
        key = (environ.get(env) or "").strip()
        held = hashlib.sha256(key.encode("utf-8")).hexdigest()
        if not seen or not key or held.startswith(seen):
            own[env] = entry
    return own


def apply_state(deployments, keys):
    """
    Args:
        deployments: the healthy deployments LiteLLM is about to choose from.
        keys: ``{key_env: {routable, order}}`` as ``own_keys`` returns it.

    Returns:
        The deployments whose key is routable, each carrying the order of its
        key when the state ranks one; deployments of unwatched keys pass
        unchanged. A re-ranked deployment is a copy, so the router's own model
        list is never modified.
    """
    if not keys or not isinstance(deployments, list):
        return deployments
    kept = []
    for deployment in deployments:
        entry = keys.get((deployment.get("model_info") or {}).get("key_env"))
        if entry is None:
            kept.append(deployment)
        elif entry.get("routable"):
            kept.append(_ranked(deployment, entry.get("order")))
    return kept


def _ranked(deployment, order):
    params = deployment.get("litellm_params") or {}
    if order is None or params.get("order") == order:
        return deployment
    return {**deployment, "litellm_params": {**params, "order": order}}


class KeyStateFilter(CustomLogger):
    """
    Args:
        path: the state file to read.
        clock: returns the current epoch seconds.
    """

    def __init__(self, path, clock):
        super().__init__()
        self._path = path
        self._clock = clock
        self._stamp = None
        self._state = None

    def _current(self):
        try:
            stamp = Path(self._path).stat().st_mtime_ns
        except OSError:
            stamp = None
        if stamp != self._stamp:
            self._stamp = stamp
            self._state = None if stamp is None else read_state(self._path)
        return own_keys(fresh_keys(self._state, self._clock()), os.environ)

    async def async_filter_deployments(  # nocheck: clean.parameters -- signature fixed by LiteLLM's CustomLogger hook
        self,
        model,
        healthy_deployments,
        messages,
        request_kwargs=None,
        parent_otel_span=None,
    ):
        return apply_state(healthy_deployments, self._current())


instance = KeyStateFilter(STATE_PATH, time.time)
