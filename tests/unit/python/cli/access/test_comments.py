from __future__ import annotations

import unittest

from ._inventory import EDGE_HOSTS, AccessInventory

COMMENTED = """\
# about the sources
ACCESS_SOURCES:
  # the parents
  parents: 198.51.100.4/32  # one line
  # the office
  office:
    # the floors
    - 203.0.113.0/24  # second floor

# about the classes
ACCESS_CLASSES:
  public: [any]  # everyone
  # the containers need it
  internal: [mesh, docker]
  # the admins
  administrator:
    - any
# about the rest
other: 1
"""


def anchors(text: str) -> dict[str, str]:
    """
    Args:
        text: a host_vars file.

    Returns:
        Every comment mapped to the first word of the line it belongs to: its
        own line, or the next line that is no comment.
    """
    found: dict[str, str] = {}
    waiting: list[str] = []
    for line in text.splitlines():
        code, mark, comment = line.partition("#")
        word = code.strip(" -").split(" ")[0]
        if word:
            found.update(dict.fromkeys(waiting, word))
            waiting = []
        if mark and word:
            found[comment.strip()] = word
        elif mark:
            waiting.append(comment.strip())
    return found


class TestCommentsSurvive(unittest.TestCase):
    def changed(self, *verbs: tuple[str, ...]) -> tuple[dict[str, str], dict]:
        """
        Args:
            verbs: the calls to run one after another.

        Returns:
            The comments of the first edge host's file and its parsed content.
        """
        inventory = AccessInventory()
        self.addCleanup(inventory.close)
        for host in EDGE_HOSTS:
            path = inventory.host_vars / f"{host}.yml"
            path.write_text(inventory.text(host) + COMMENTED, encoding="utf-8")
        for verb in verbs:
            code, _, err = inventory.run(*verb)
            self.assertEqual(code, 0, err)
        host = EDGE_HOSTS[0]
        return anchors(inventory.text(host)), inventory.document(host)

    def test_an_addition_moves_no_comment(self) -> None:
        for verb in (
            ("source", "add", "lab", "10.9.0.0/24"),
            ("class", "internal", "--add", "office"),
            ("class", "administrator", "--add", "office"),
            ("class", "ops", "--add", "office"),
        ):
            with self.subTest(verb=verb):
                comments, _ = self.changed(verb)
                self.assertEqual(comments, anchors(COMMENTED) | comments)
                self.assertEqual(comments["about the rest"], "other:")

    def test_a_removal_takes_only_the_comments_of_what_it_removes(self) -> None:
        gone = {"the office", "the floors", "second floor"}
        comments, document = self.changed(("source", "remove", "office"))
        self.assertEqual(set(anchors(COMMENTED)) - set(comments), gone)
        self.assertEqual(comments["about the classes"], "ACCESS_CLASSES:")
        self.assertEqual(document["ACCESS_SOURCES"], {"parents": "198.51.100.4/32"})
        comments, document = self.changed(("source", "remove", "parents"))
        self.assertNotIn("one line", comments)
        self.assertEqual(comments["the office"], "office:")
        self.assertEqual(document["ACCESS_SOURCES"], {"office": ["203.0.113.0/24"]})

    def test_the_last_source_leaves_the_comments_around_it(self) -> None:
        comments, document = self.changed(
            ("source", "remove", "office"), ("source", "remove", "parents")
        )
        self.assertNotIn("ACCESS_SOURCES", document)
        self.assertEqual(comments["about the classes"], "ACCESS_CLASSES:")

    def test_a_swapped_last_member_keeps_the_comment_below_it(self) -> None:
        comments, document = self.changed(
            ("class", "administrator", "--add", "office"),
            ("class", "administrator", "--remove", "any"),
        )
        self.assertEqual(comments, anchors(COMMENTED) | comments)
        self.assertEqual(document["ACCESS_CLASSES"]["administrator"], ["office"])


if __name__ == "__main__":
    unittest.main()
