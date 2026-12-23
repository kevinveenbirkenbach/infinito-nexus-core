from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from utils.access.edge import CLASSES_KEY, DEFAULTS_FILE
from utils.cache.yaml import load_yaml_any

EDGE_GROUP = "svc-prx-openresty"
MESH_KEYS = ("WIREGUARD_SUBNET_POOLS", "WIREGUARD_SUBNET_POOL", "NETWORK_MESH_POOL")
LAN_KEY = "NETWORK_PRIVATE_CIDRS"
DOCKER_KEY = "NETWORK_DOCKER_ADDRESS_POOLS"
NETWORK_KEYS = (*MESH_KEYS, LAN_KEY, DOCKER_KEY)


class AccessRefusedError(ValueError):
    pass


@dataclass
class AccessState:
    """
    Args:
        sources: ``ACCESS_SOURCES``, a name mapped to its CIDRs.
        classes: ``ACCESS_CLASSES``, a class mapped to its source names.
        routes: role mapped to route name mapped to its class override.
        ports: role mapped to service mapped to port key mapped to its class
            override.
        inherited_applications: the edge hosts whose ``applications`` another
            inventory level decides while their host_vars hold none.
        networks: the network variables of the edge host that the inventory sets.
    """

    sources: dict[str, list[str]] = field(default_factory=dict)
    classes: dict[str, list[str]] = field(default_factory=dict)
    routes: dict[str, dict[str, str]] = field(default_factory=dict)
    ports: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)
    inherited_applications: tuple[str, ...] = ()
    networks: dict[str, Any] = field(default_factory=dict)

    def copy(self) -> AccessState:
        return copy.deepcopy(self)


def default_classes() -> dict[str, list[str]]:
    return {
        name: list(members)
        for name, members in load_yaml_any(str(DEFAULTS_FILE))[CLASSES_KEY].items()
    }
