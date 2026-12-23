from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import CommentMark
from ruamel.yaml.tokens import CommentToken

if TYPE_CHECKING:
    from collections.abc import Mapping


def _behind(node: Any, key: Any) -> tuple[list[Any], int]:
    """
    Args:
        node: a round-trip mapping or list.
        key: the entry to look behind.

    Returns:
        The comment slots of the last line ``node[key]`` takes, and the slot
        that holds the rest of that line plus every comment line up to the next
        entry of the document.
    """
    value = node[key]
    while (
        isinstance(value, CommentedMap | CommentedSeq)
        and value
        and not value.fa.flow_style()
    ):
        node, key = value, _keys(value)[-1]
        value = node[key]
    slots = node.ca.items.setdefault(key, [None, None, None, None])
    return slots, 0 if isinstance(node, CommentedSeq) else 2


def _keys(node: Any) -> list[Any]:
    return list(range(len(node))) if isinstance(node, CommentedSeq) else list(node)


def take_following(node: Any, key: Any) -> str:
    """
    Args:
        node: a round-trip mapping or list.
        key: an entry of it.

    Returns:
        The comment lines between the entry and the next one, removed from the
        document; a comment on the entry's own last line stays.
    """
    slots, slot = _behind(node, key)
    if slots[slot] is None:
        return ""
    own, _, following = slots[slot].value.partition("\n")
    slots[slot].value = f"{own}\n"
    return following


def put_following(node: Any, key: Any, following: str) -> None:
    """
    Args:
        node: a round-trip mapping or list.
        key: an entry of it.
        following: the comment lines to write between the entry and the next.
    """
    if not following:
        return
    slots, slot = _behind(node, key)
    if slots[slot] is None:
        slots[slot] = CommentToken("\n", CommentMark(0))
    slots[slot].value += following


def drop(node: Any, key: Any) -> None:
    """
    Args:
        node: a round-trip mapping or list.
        key: the entry to delete. The comment lines right above it go with it;
            those above the next entry stay.
    """
    following = take_following(node, key)
    keys = _keys(node)
    position = keys.index(key)
    if position:
        above = take_following(node, keys[position - 1])
        kept, blank, _ = above.rpartition("\n\n")
        put_following(node, keys[position - 1], kept + blank + following)
    elif following and len(keys) > 1:
        slots = node.ca.items.setdefault(keys[1], [None, None, None, None])
        slots[1] = [CommentToken(following, CommentMark(0))]
    del node[key]


def set_members(node: CommentedMap, name: str, members: list[str]) -> None:
    """
    Args:
        node: a round-trip mapping of names to lists.
        name: the entry to change; it is created when absent.
        members: the list it must hold afterwards.
    """
    following = take_following(node, name) if name in node else ""
    held = node.get(name)
    if isinstance(held, CommentedSeq):
        for index in reversed(range(len(held))):
            if str(held[index]) not in members:
                drop(held, index)
        held.extend(members[len(held) :])
    if not isinstance(held, CommentedSeq) or [str(item) for item in held] != members:
        node[name] = CommentedSeq(members)
    put_following(node, name, following)


def set_lists(
    document: CommentedMap, key: str, wanted: Mapping[str, list[str]]
) -> None:
    """
    Args:
        document: the round-trip document, changed in place.
        key: its top-level key holding a mapping of names to lists.
        wanted: what the key must hold afterwards; empty drops the key.
    """
    if not wanted:
        if key in document:
            drop(document, key)
        return
    following = take_following(document, key) if key in document else ""
    if not isinstance(document.get(key), CommentedMap):
        document[key] = CommentedMap()
    section = document[key]
    for name in [name for name in section if str(name) not in wanted]:
        drop(section, name)
    for name, members in wanted.items():
        held = section.get(name)
        if members not in ([held], held):
            set_members(section, name, members)
    put_following(document, key, following)
