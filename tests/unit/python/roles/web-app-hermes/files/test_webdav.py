from __future__ import annotations

import importlib.util
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "hermes_vault_fakes", Path(__file__).with_name("_vault_fakes.py")
)
FAKES = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(FAKES)
STORE = FAKES.STORE
MASTER = FAKES.MASTER


class TestParentFolders(FAKES.VaultCase, unittest.TestCase):
    def test_init_creates_every_missing_parent_folder_outermost_first(self) -> None:
        self.store.path = "/Agents/walle/agent.kdbx"
        root = f"/{STORE.DAV_ROOT}/{FAKES.USER}"
        self.assertEqual("created", self.vault().init())
        self.assertEqual(
            [f"{root}/Agents/", f"{root}/Agents/walle/"], self.store.mkcols
        )

    def test_init_accepts_parent_folders_that_already_exist(self) -> None:
        self.store.path = "/Agents/walle/agent.kdbx"
        root = f"/{STORE.DAV_ROOT}/{FAKES.USER}"
        self.store.folders = {f"{root}/Agents/", f"{root}/Agents/walle/"}
        self.assertEqual("created", self.vault().init())

    def test_init_fails_when_the_server_refuses_a_parent_folder(self) -> None:
        self.store.mkcol_refusal = 403
        with self.assertRaises(STORE.VaultError):
            self.vault().init()
        self.assertIsNone(self.store.body)


class _Recorder(BaseHTTPRequestHandler):
    location = ""
    seen: list[str]

    def do_GET(self) -> None:
        self.seen.append(self.path)
        self.send_response(302 if self.location else 200)
        if self.location:
            self.send_header("Location", self.location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_: object) -> None:
        pass


class TestRedirect(unittest.TestCase):
    def _serve(self, location: str = "") -> tuple[str, list[str]]:
        """
        Args:
            location: where the server redirects to; empty for a plain answer.

        Returns:
            The base URL of the server and the paths it was asked for.
        """
        seen: list[str] = []
        handler = type("Handler", (_Recorder,), {"location": location, "seen": seen})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}", seen

    def test_the_credentials_never_follow_a_redirect_to_another_server(self) -> None:
        other, received = self._serve()
        cloud, _ = self._serve(location=f"{other}/agent.kdbx")
        client = STORE.WebDav(f"{cloud}/agent.kdbx", [], "agent", "placeholder")
        with self.assertRaises(STORE.VaultError):
            client.get()
        self.assertEqual([], received)


class TestConcurrency(FAKES.VaultCase, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vault().init()
        self.vault().add("Mail/agent", username="agent")

    def test_a_concurrent_edit_is_merged_instead_of_lost(self) -> None:
        def operator_edit(store: FAKES.Store) -> None:
            database = self.tmp / "operator.kdbx"
            database.write_bytes(store.body)
            FAKES.fake_keepass(
                [
                    "keepassxc-cli",
                    "edit",
                    "-u",
                    "operator-edit",
                    str(database),
                    "Mail/agent",
                ],
                MASTER + "\n",
            )
            store.body, store.version = FAKES.current_bytes(database), store.version + 1

        self.store.interleave = operator_edit
        self.vault().add("Git/agent", username="agent")
        self.assertEqual("operator-edit", self.stored()["Mail/agent"]["UserName"])
        self.assertIn("Git/agent", self.stored())
        self.assertEqual("merged", self.log_lines()[-1]["outcome"])

    def test_a_server_without_etags_fails_loudly_instead_of_overwriting(self) -> None:
        before, puts = self.store.body, self.store.puts
        self.store.etags = False
        with self.assertRaises(STORE.VaultError):
            self.vault().add("Git/agent")
        self.assertEqual((before, puts), (self.store.body, self.store.puts))
