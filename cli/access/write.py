from __future__ import annotations

import contextlib
import dataclasses
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ansible import constants
from ansible.errors import AnsibleError
from ansible.inventory.manager import InventoryManager
from ansible.parsing.dataloader import DataLoader as VarsFileLoader
from ansible.vars.manager import VariableManager

from cli.administration.inventory.ruamel_io import (
    ensure_map,
    load_document,
    round_trip_yaml,
)
from utils.access.edge import (
    APPLICATIONS_KEY,
    CLASSES_KEY,
    SOURCES_KEY,
    access_settings,
)
from utils.access.routes import CLASS, PATHS, PORTS, ROUTES_KEY

from .model import AccessRefusedError, AccessState, default_classes


def load_inventory(inventories: list[Path]) -> tuple[InventoryManager, VariableManager]:
    """
    Args:
        inventories: the inventory sources; the first one's directory stands in
            for the playbook directory.

    Raises:
        AccessRefusedError: when Ansible cannot parse an inventory source.
    """
    loader = VarsFileLoader()
    if inventories:
        loader.set_basedir(str(inventories[0].parent))
    try:
        inventory = InventoryManager(
            loader=loader, sources=[str(path) for path in inventories]
        )
    except AnsibleError as error:
        raise AccessRefusedError(
            f"the inventory cannot be read: {error.message}"
        ) from error
    return inventory, VariableManager(loader=loader, inventory=inventory)


def host_vars_dirs(inventories: list[Path]) -> list[Path]:
    """
    Args:
        inventories: the inventory sources as absolute, unresolved paths.

    Returns:
        The host_vars directory Ansible reads per source: beside a file
        source's own link, never its target, with the directory itself resolved.
    """
    return [
        Path(os.path.realpath(path if path.is_dir() else path.parent)) / "host_vars"
        for path in inventories
    ]


def edge_hosts(
    loaded: tuple[InventoryManager, VariableManager], group: str
) -> list[str]:
    """
    Args:
        loaded: the result of ``load_inventory``.
        group: the group name.
    """
    return list(loaded[0].get_groups_dict().get(group, []))


def effective_vars(
    loaded: tuple[InventoryManager, VariableManager], hosts: list[str]
) -> dict[str, Mapping[str, Any]]:
    """
    Args:
        loaded: the result of ``load_inventory``.
        hosts: the edge hosts.

    Raises:
        AccessRefusedError: when a vars file cannot be read, for example a
            vault-encrypted one without its secret.
    """
    inventory, manager = loaded
    try:
        return {
            host: manager.get_vars(
                host=inventory.get_host(host), include_hostvars=False
            )
            for host in hosts
        }
    except AnsibleError as error:
        raise AccessRefusedError(
            "a vars file cannot be read without its secret, so the effective access "
            f"settings are unknown: {error.message}"
        ) from error


def read_state(
    host_vars_dir: Path,
    readable: list[Path],
    hosts: list[str],
    loaded: tuple[InventoryManager, VariableManager],
) -> AccessState:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        readable: the host_vars directory of every ``--inventory``.
        hosts: the edge hosts, in inventory order.
        loaded: the result of ``load_inventory``.

    Raises:
        AccessRefusedError: when a level the CLI does not write decides an access
            key, an owned key is not effective, Ansible reads any other host_vars
            entry of an edge host than its ``<host>.yml``, a source or class name
            reads as a boolean, the edge hosts declare different access settings,
            a host_vars file is a symlink, or an access key is no literal mapping.
    """
    try:
        return checked_state(host_vars_dir, readable, hosts, loaded)
    except AccessRefusedError:
        raise
    except (ValueError, TypeError, ReferenceError, AttributeError) as error:
        raise AccessRefusedError(
            f"the access settings of {', '.join(hosts)} are no literal YAML "
            f"mappings the CLI can rewrite ({type(error).__name__}: {error})"
        ) from error


def checked_state(
    host_vars_dir: Path,
    readable: list[Path],
    hosts: list[str],
    loaded: tuple[InventoryManager, VariableManager],
) -> AccessState:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        readable: the host_vars directory of every ``--inventory``.
        hosts: the edge hosts, in inventory order.
        loaded: the result of ``load_inventory``.

    Returns:
        The access state of ``read_state`` once every level agrees.

    Raises:
        AccessRefusedError: as ``read_state``.
    """
    refuse_symlinks(host_vars_dir, hosts)
    refuse_foreign_files(host_vars_dir, readable, hosts)
    documents = {host: load_document(host_vars_dir / f"{host}.yml") for host in hosts}
    owned = {host: access_settings(document) for host, document in documents.items()}
    resolved = effective_vars(loaded, hosts)
    refuse_untyped_names(hosts, resolved)
    refuse_foreign_levels(host_vars_dir, hosts, owned, resolved)
    refuse_divergence(hosts, owned)
    inherited = tuple(
        host
        for host in hosts
        if APPLICATIONS_KEY not in documents[host]
        and resolved[host].get(APPLICATIONS_KEY)
    )
    return dataclasses.replace(
        host_state(next(iter(documents.values()), {})),
        inherited_applications=inherited,
    )


def refuse_symlinks(host_vars_dir: Path, hosts: list[str]) -> None:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        hosts: the edge hosts.

    Raises:
        AccessRefusedError: when a host's host_vars file is a symlink.
    """
    linked = [host for host in hosts if (host_vars_dir / f"{host}.yml").is_symlink()]
    if linked:
        raise AccessRefusedError(
            f"the host_vars of {', '.join(linked)} are symlinks, which a write would "
            "replace by regular files; point --host-vars-dir at the directory they "
            "resolve to"
        )


def vars_candidates(host_vars_dir: Path, host: str) -> list[Path]:
    """
    Args:
        host_vars_dir: the host_vars directory.
        host: the host.

    Returns:
        The entries Ansible's host_vars lookup (``DataLoader.find_vars_files``)
        tries for the host, in its order.
    """
    base = str(host_vars_dir / host)
    return [
        Path(base + ext if "." in ext or not ext else f"{base}.{ext}")
        for ext in ("", *constants.YAML_FILENAME_EXTENSIONS)
    ]


def refuse_foreign_files(
    host_vars_dir: Path, readable: list[Path], hosts: list[str]
) -> None:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        readable: the host_vars directory of every ``--inventory``.
        hosts: the edge hosts.

    Raises:
        AccessRefusedError: when ``<host>.yml`` under ``host_vars_dir`` is not
            the only host_vars entry Ansible finds for an edge host.
    """
    for host in hosts:
        problem = foreign_file(host_vars_dir, readable, host)
        if problem:
            raise AccessRefusedError(f"{host}: {problem}")


def foreign_file(host_vars_dir: Path, readable: list[Path], host: str) -> str | None:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        readable: the host_vars directory of every ``--inventory``.
        host: the edge host.

    Returns:
        Why a write of the host's ``<host>.yml`` would miss what Ansible reads,
        or None when that file stands alone.
    """
    own = host_vars_dir / f"{host}.yml"
    candidates = vars_candidates(host_vars_dir, host)
    if own not in candidates:
        return (
            f"Ansible never reads {own}, the only host_vars file infinito access "
            "writes, because .yml is not among its YAML_FILENAME_EXTENSIONS "
            f"({', '.join(constants.YAML_FILENAME_EXTENSIONS)})"
        )
    present = [path for path in candidates if path.exists()]
    elsewhere = [
        path
        for directory in dict.fromkeys(readable)
        if directory != host_vars_dir
        for path in vars_candidates(directory, host)
        if path.exists()
    ]
    if elsewhere:
        return (
            "host_vars of the host lie under several --inventory directories ("
            f"{', '.join(map(str, [*present, *elsewhere]))}), which Ansible merges "
            f"by inventory order, so a write of {own} may never take effect; keep "
            f"them in {own} alone"
        )
    if present in ([], [own]):
        return None
    ignored = ", ".join(str(path) for path in present[1:])
    if present[0] == own:
        return (
            f"Ansible reads {own} and ignores {ignored}; delete {ignored} or "
            "reconcile it with the host's settings by hand, as copying it into "
            f"{own} would turn values Ansible never read live"
        )
    return (
        f"Ansible reads {present[0]}, not {own}, the only host_vars file infinito "
        f"access writes{f', and ignores {ignored}' if ignored else ''}; move the "
        f"variables of {present[0]} into {own} and remove {present[0]}"
    )


def untyped_scalar(value: Any) -> str | None:
    """
    Args:
        value: a source or class name, or a class member, as Ansible read it.

    Returns:
        What the unquoted YAML word became, or None for any other value.
    """
    if isinstance(value, bool):
        return (
            "an unquoted YAML 1.1 bool word (yes, no, on, off, true, false), "
            "which Ansible reads as a boolean"
        )
    if value is None:
        return "a YAML null (null or ~), which Ansible reads as None"
    return None


def refuse_untyped_names(
    hosts: list[str], resolved: Mapping[str, Mapping[str, Any]]
) -> None:
    """
    Args:
        hosts: the edge hosts.
        resolved: each host mapped to its variables as Ansible resolves them.

    Raises:
        AccessRefusedError: when Ansible reads a source or class name, or a class
            member, as a boolean or null instead of a string.
    """
    for host in hosts:
        sources, classes = (
            resolved[host].get(key) for key in (SOURCES_KEY, CLASSES_KEY)
        )
        sources = sources if isinstance(sources, Mapping) else {}
        classes = classes if isinstance(classes, Mapping) else {}
        members = [
            (f"{CLASSES_KEY}.{name}", member)
            for name, listed in classes.items()
            if isinstance(listed, list)
            for member in listed
        ]
        named = [
            *((f"{SOURCES_KEY}.{name}", name) for name in sources),
            *((f"{CLASSES_KEY}.{name}", name) for name in classes),
            *members,
        ]
        found = [
            f"{where} holds {untyped_scalar(value)}"
            for where, value in named
            if untyped_scalar(value)
        ]
        if found:
            raise AccessRefusedError(
                f"{host}: {'; '.join(found)}; no source or class may take such a "
                "name, so rename it"
            )


def refuse_foreign_levels(
    host_vars_dir: Path,
    hosts: list[str],
    owned: Mapping[str, Mapping[str, Any]],
    resolved: Mapping[str, Mapping[str, Any]],
) -> None:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        hosts: the edge hosts, in inventory order.
        owned: each host mapped to the access settings its host_vars file holds.
        resolved: each host mapped to its variables as Ansible resolves them.

    Raises:
        AccessRefusedError: when another inventory level decides an access key,
            or a key the host_vars file holds is missing from the effective
            variables.
    """
    effective = {host: access_settings(resolved[host]) for host in hosts}
    for host in hosts:
        for key in sorted(set(effective[host]) | set(owned[host])):
            if key not in effective[host]:
                raise AccessRefusedError(
                    f"{host}: {key} of {host_vars_dir / (host + '.yml')} is not in "
                    "the variables Ansible resolves for the host, so Ansible does "
                    "not read that file"
                )
            if effective[host][key] != owned[host].get(key):
                raise AccessRefusedError(
                    f"{host}: {key} is decided by an inventory level other than "
                    f"{host_vars_dir / (host + '.yml')}; move it there, the only "
                    "level infinito access writes"
                )


def refuse_divergence(hosts: list[str], owned: Mapping[str, Any]) -> None:
    """
    Args:
        hosts: the edge hosts.
        owned: each host mapped to the access settings its host_vars file holds.

    Raises:
        AccessRefusedError: when the edge hosts declare different access settings.
    """
    first = next(iter(owned.values()), {})
    if any(settings != first for settings in owned.values()):
        raise AccessRefusedError(
            f"the edge hosts {', '.join(hosts)} declare different access "
            "settings; align their host_vars first"
        )


def host_state(document: Any) -> AccessState:
    """
    Args:
        document: the parsed host_vars file.

    Returns:
        The access state the document declares, defaults filled in.

    Raises:
        AccessRefusedError: when an access key holds anything but a literal mapping.
    """
    refuse_non_literal(document)
    applications = document.get(APPLICATIONS_KEY) or {}
    sources = {
        str(name): [
            str(cidr) for cidr in ([value] if isinstance(value, str) else value)
        ]
        for name, value in (document.get(SOURCES_KEY) or {}).items()
    }
    classes = {
        str(name): [str(member) for member in members]
        for name, members in (document.get(CLASSES_KEY) or default_classes()).items()
    }
    return AccessState(
        sources=sources,
        classes=classes,
        routes=route_overrides(applications),
        ports=port_overrides(applications),
    )


def refuse_non_literal(document: Any) -> None:
    """
    Args:
        document: the parsed host_vars file.

    Raises:
        AccessRefusedError: when an access key holds anything but a literal mapping.
    """
    for key in (SOURCES_KEY, CLASSES_KEY):
        if document.get(key) and not isinstance(document[key], Mapping):
            raise AccessRefusedError(f"{key} is not a literal mapping")
    for role, config in (document.get(APPLICATIONS_KEY) or {}).items():
        routes = (config or {}).get(ROUTES_KEY) if isinstance(config, Mapping) else None
        if routes and not isinstance(routes, Mapping):
            raise AccessRefusedError(
                f"applications.{role}.{ROUTES_KEY} is not a literal mapping"
            )


def route_overrides(applications: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """
    Args:
        applications: the ``applications`` mapping of a host_vars file.

    Returns:
        Each role mapped to route name mapped to its class override.
    """
    routes: dict[str, dict[str, str]] = {}
    for role, config in applications.items():
        declared = (config or {}).get(ROUTES_KEY) or {}
        for name, route in (declared.get(PATHS) or {}).items():
            if isinstance(route, dict) and CLASS in route:
                routes.setdefault(str(role), {})[str(name)] = str(route[CLASS])
    return routes


def port_overrides(
    applications: Mapping[str, Any],
) -> dict[str, dict[str, dict[str, str]]]:
    """
    Args:
        applications: the ``applications`` mapping of a host_vars file.

    Returns:
        Each role mapped to service mapped to port key mapped to its class override.
    """
    ports: dict[str, dict[str, dict[str, str]]] = {}
    for role, config in applications.items():
        declared = (config or {}).get(ROUTES_KEY) or {}
        for service, keys in (declared.get(PORTS) or {}).items():
            for port_key, klass in (keys or {}).items():
                ports.setdefault(str(role), {}).setdefault(str(service), {})[
                    str(port_key)
                ] = str(klass)
    return ports


def apply_state(document: Any, before: AccessState, after: AccessState) -> bool:
    """
    Args:
        document: the parsed host_vars file, changed in place.
        before: the state read from the inventory.
        after: the state a verb produced.

    Returns:
        Whether the document changed.
    """
    changed = False
    if after.sources != before.sources:
        if after.sources:
            document[SOURCES_KEY] = {
                name: list(cidrs) for name, cidrs in after.sources.items()
            }
        else:
            document.pop(SOURCES_KEY, None)
        changed = True
    if after.classes != before.classes:
        document[CLASSES_KEY] = {
            name: list(members) for name, members in after.classes.items()
        }
        changed = True
    for role, overrides in after.routes.items():
        for name, klass in overrides.items():
            if before.routes.get(role, {}).get(name) == klass:
                continue
            paths = ensure_map(
                ensure_map(
                    ensure_map(ensure_map(document, APPLICATIONS_KEY), role), ROUTES_KEY
                ),
                PATHS,
            )
            ensure_map(paths, name)[CLASS] = klass
            changed = True
    return changed


def write_state(
    host_vars_dir: Path, hosts: list[str], before: AccessState, after: AccessState
) -> list[Path]:
    """
    Args:
        host_vars_dir: the directory holding one ``<host>.yml`` per host.
        hosts: the edge hosts.
        before: the state read from the inventory.
        after: the state a verb produced.

    Returns:
        The files written; a host whose value does not change is not written.

    Raises:
        AccessRefusedError: when a staging file, or a symlink in its place, is
            left beside any host's file; nothing is written then.
    """
    paths = [host_vars_dir / f"{host}.yml" for host in hosts]
    left = [str(staging(path)) for path in paths if os.path.lexists(staging(path))]
    if left:
        raise AccessRefusedError(
            f"{', '.join(left)} left from an earlier run; remove them and retry"
        )
    changed = []
    for path in paths:
        document = load_document(path)
        if apply_state(document, before, after):
            changed.append((path, document))
    for path, document in changed:
        replace_atomically(path, document)
    return [path for path, _ in changed]


def staging(path: Path) -> Path:
    """
    Args:
        path: the host_vars file.

    Returns:
        The staging file a write of ``path`` goes through.
    """
    return path.with_name(f".{path.name}.tmp")


def replace_atomically(path: Path, document: Any) -> None:
    """
    Args:
        path: the host_vars file.
        document: the document to write.

    Raises:
        AccessRefusedError: when a staging file of an earlier run is left
            beside the host_vars file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    status = path.stat() if path.exists() else None
    staged = staging(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        handle = os.open(staged, flags, 0o600 if status else 0o666)
    except FileExistsError as error:
        raise AccessRefusedError(
            f"{staged} is left from an earlier run; remove it and retry"
        ) from error
    created = os.fstat(handle).st_ino
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            if status:
                if os.geteuid() == 0:
                    os.fchown(stream.fileno(), status.st_uid, status.st_gid)
                os.fchmod(stream.fileno(), status.st_mode & 0o7777)
            round_trip_yaml().dump(document, stream)
            stream.flush()
            os.fsync(stream.fileno())
        staged.replace(path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            if staged.lstat().st_ino == created:
                staged.unlink()
        raise
