from __future__ import annotations

import base64
import copy
import importlib.util
import json
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "hermes_vault_fakes", Path(__file__).with_name("_vault_fakes.py")
)
FAKES = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(FAKES)
VAULT = FAKES.VAULT
FORMS = VAULT.forms

ENTRY = "Nextcloud/forms"
LOGIN = "agent-login"
FORMS_PASSWORD = "forms-password-placeholder"
POLL_TOKEN = "poll-token-placeholder"
ANSWER = "private-answer-placeholder"
FORM = 7
FORM_PATH = f"/{FORMS.FORMS_API}/{FORM}"
SHAPE = {
    "id": FORM,
    "hash": "form-hash",
    "ownerId": FAKES.USER,
    "isAnonymous": False,
    "access": {"permitAllUsers": False, "showToAllUsers": False},
    "shares": [{"shareType": 0, "shareWith": "respondent", "permissions": ["submit"]}],
}
SUBMISSION = {
    "id": 3,
    "formId": FORM,
    "userId": "respondent",
    "timestamp": 100,
    "answers": [
        {"id": 1, "questionId": 11, "text": "1A"},
        {"id": 2, "questionId": 12, "text": ANSWER},
    ],
}


class Cloud:
    def __init__(self) -> None:
        self.granted = False
        self.account = FAKES.USER
        self.login_base: str | None = None
        self.revoke_status = 200
        self.redirect = ""
        self.shape = copy.deepcopy(SHAPE)
        self.submissions = [copy.deepcopy(SUBMISSION)]
        self.count: int | None = None
        self.requests: list = []

    def listed(self) -> dict:
        count = len(self.submissions) if self.count is None else self.count
        return {"submissions": self.submissions, "filteredSubmissionsCount": count}


def _handler(base: type, cloud: Cloud) -> type:
    expected = (
        "Basic " + base64.b64encode(f"{LOGIN}:{FORMS_PASSWORD}".encode()).decode()
    )

    class Handler(base):
        def _json(self, data: object) -> None:
            self._reply(200, json.dumps(data).encode())

        def _dedicated(self) -> bool:
            cloud.requests.append((self.command, self.path))
            if self.headers.get("Authorization") == expected:
                return True
            self._reply(401)
            return False

        def do_GET(self) -> None:
            answers = {
                f"/{FORMS.USER_API}": lambda: {"id": cloud.account},
                FORM_PATH: lambda: cloud.shape,
                f"{FORM_PATH}/submissions": cloud.listed,
            }
            if self.path not in answers:
                super().do_GET()
            elif self._dedicated():
                if cloud.redirect:
                    self.send_response(302)
                    self.send_header("Location", cloud.redirect)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._json({"ocs": {"data": answers[self.path]()}})

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            cloud.requests.append((self.command, self.path))
            own = f"http://{self.headers['Host']}"
            if self.path == f"/{FORMS.FLOW_API}":
                self._json(
                    {
                        "login": f"{cloud.login_base or own}/login/v2/flow/public",
                        "poll": {
                            "endpoint": f"{own}/login/v2/poll",
                            "token": POLL_TOKEN,
                        },
                    }
                )
            elif cloud.granted and urllib.parse.parse_qs(body) == {
                "token": [POLL_TOKEN]
            }:
                self._json(
                    {"server": own, "loginName": LOGIN, "appPassword": FORMS_PASSWORD}
                )
            else:
                self._reply(404)

        def do_DELETE(self) -> None:
            if self._dedicated():
                self._reply(cloud.revoke_status)

    return Handler


class FormsCase(FAKES.VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.cloud = Cloud()
        self.server.RequestHandlerClass = _handler(
            self.server.RequestHandlerClass, self.cloud
        )
        FORMS.PENDING.clear()
        self.addCleanup(FORMS.PENDING.clear)
        self.vault().init()

    def env(self, exports: dict | None = None, importable: list | None = None) -> dict:
        return {**super().env(exports, importable), VAULT.FORMS_ENV: ENTRY}

    def call(self, action: str, **args: object) -> dict:
        return json.loads(
            VAULT.handle({"action": action, **args}, self.vault, self.env())
        )

    def sign_in(self) -> dict:
        self.call("forms_login_start")
        self.cloud.granted = True
        return self.call("forms_login_finish")

    def assert_nothing_leaked(self, *texts: str) -> None:
        log = FAKES.read(self.log)
        for secret in (FORMS_PASSWORD, POLL_TOKEN, FAKES.APP_PASSWORD, ANSWER):
            for text in (*texts, log):
                self.assertNotIn(secret, text)


class TestSignIn(FormsCase, unittest.TestCase):
    def test_a_granted_sign_in_is_stored_and_never_answered(self) -> None:
        started = self.call("forms_login_start")
        self.assertTrue(started["login_url"].endswith("/login/v2/flow/public"))
        waiting = self.call("forms_login_finish")
        self.assertEqual("waiting", waiting["result"])
        self.assertNotIn(ENTRY, self.stored())
        self.cloud.granted = True
        finished = self.call("forms_login_finish")
        self.assertEqual({"entry": ENTRY, "result": "stored"}, finished)
        self.assertEqual(
            (LOGIN, FORMS_PASSWORD),
            (self.stored()[ENTRY]["UserName"], self.stored()[ENTRY]["Password"]),
        )
        self.assert_nothing_leaked(
            json.dumps([started, waiting, finished]), repr(FORMS.PENDING)
        )

    def test_the_pending_token_stays_out_of_its_repr(self) -> None:
        self.call("forms_login_start")
        self.assertNotIn(POLL_TOKEN, repr(FORMS.PENDING))

    def test_the_grant_of_another_account_is_revoked(self) -> None:
        self.cloud.account = "somebody-else"
        answer = self.sign_in()
        self.assertIn("another account", answer["error"])
        self.assertIn(("DELETE", f"/{FORMS.REVOKE_API}"), self.cloud.requests)
        self.assertNotIn(ENTRY, self.stored())
        self.assert_nothing_leaked(json.dumps(answer))

    def test_a_password_that_cannot_be_stored_is_revoked(self) -> None:
        self.call("forms_login_start")
        self.cloud.granted = True
        self.store.etags = False
        answer = self.call("forms_login_finish")
        self.assertIn("ETag", answer["error"])
        self.assertIn(("DELETE", f"/{FORMS.REVOKE_API}"), self.cloud.requests)

    def test_a_failed_revocation_names_what_the_operator_must_revoke(self) -> None:
        self.cloud.account, self.cloud.revoke_status = "somebody-else", 500
        answer = self.sign_in()
        self.assertIn(FORMS.CLIENT, answer["error"])
        self.assert_nothing_leaked(json.dumps(answer))

    def test_an_existing_entry_is_never_replaced(self) -> None:
        self.sign_in()
        before = len(self.cloud.requests)
        self.assertIn("exists already", self.call("forms_login_start")["error"])
        self.assertEqual(before, len(self.cloud.requests))

    def test_a_sign_in_at_another_address_is_refused(self) -> None:
        self.cloud.login_base = "https://elsewhere.example"
        self.assertIn("another address", self.call("forms_login_start")["error"])
        self.assertEqual({}, FORMS.PENDING)

    def test_finishing_needs_a_pending_and_fresh_sign_in(self) -> None:
        self.assertIn("no sign-in", self.call("forms_login_finish")["error"])
        self.call("forms_login_start")
        with mock.patch.object(FORMS, "FLOW_SECONDS", -1):
            self.assertIn("expired", self.call("forms_login_finish")["error"])
        self.assertEqual({}, FORMS.PENDING)

    def test_a_new_sign_in_waits_for_the_operator(self) -> None:
        directive = VAULT.approval_gate(
            VAULT.TOOL_NAME,
            {"action": "forms_login_start"},
        )
        self.assertEqual("approve", directive["action"])
        for action in ("forms_login_finish", "form_fingerprint"):
            self.assertIsNone(VAULT.approval_gate(VAULT.TOOL_NAME, {"action": action}))


class TestFingerprint(FormsCase, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.sign_in()
        self.cloud.requests.clear()

    def digest(self) -> str:
        return self.call("form_fingerprint", form=FORM)["fingerprint"]

    def test_only_a_changed_answer_changes_it(self) -> None:
        first = self.digest()
        self.assertRegex(first, r"\A[0-9a-f]{64}\Z")
        [submission] = self.cloud.submissions
        submission["timestamp"] += 1
        submission["answers"].reverse()
        submission["answers"][0]["id"] = 99
        self.assertEqual(first, self.digest())
        submission["answers"][0]["text"] = "edited"
        self.assertNotEqual(first, self.digest())

    def test_a_form_without_submissions_has_a_fingerprint_of_its_own(self) -> None:
        first = self.digest()
        self.cloud.submissions = []
        self.assertNotEqual(first, self.digest())

    def test_it_reads_the_form_only_and_with_the_dedicated_password(self) -> None:
        self.digest()
        self.assertEqual(
            [("GET", FORM_PATH), ("GET", f"{FORM_PATH}/submissions")],
            self.cloud.requests,
        )

    def test_the_command_line_prints_the_fingerprint_and_nothing_else(self) -> None:
        self.assertEqual(
            (0, self.digest() + "\n", ""), self.main("form-fingerprint", str(FORM))
        )

    def test_a_refusal_ends_the_command_line_without_a_fingerprint(self) -> None:
        self.cloud.shape["ownerId"] = "somebody-else"
        code, out, err = self.main("form-fingerprint", str(FORM))
        self.assertEqual((1, ""), (code, out))
        self.assert_nothing_leaked(err)

    def test_a_form_that_is_not_private_is_refused_before_its_answers(self) -> None:
        share = SHAPE["shares"][0]
        for change in (
            {"ownerId": "somebody-else"},
            {"isAnonymous": True},
            {"access": {"permitAllUsers": True, "showToAllUsers": False}},
            {"shares": []},
            {"shares": [share, share]},
            {"shares": [{**share, "shareType": 3}]},
            {"shares": [{**share, "permissions": ["submit", "results"]}]},
            {"access": None},
        ):
            with self.subTest(change=change):
                self.cloud.shape = {**copy.deepcopy(SHAPE), **change}
                self.cloud.requests.clear()
                self.assertIn("error", self.call("form_fingerprint", form=FORM))
                self.assertEqual([("GET", FORM_PATH)], self.cloud.requests)

    def test_foreign_or_missing_submissions_are_refused(self) -> None:
        self.cloud.count = 2
        self.assertIn("incomplete", self.call("form_fingerprint", form=FORM)["error"])
        self.cloud.count = None
        self.cloud.submissions[0]["userId"] = "somebody-else"
        answer = self.call("form_fingerprint", form=FORM)
        self.assertIn("somebody else", answer["error"])
        self.assert_nothing_leaked(json.dumps(answer))

    def test_a_redirect_is_not_followed(self) -> None:
        self.cloud.redirect = f"{self.env()['HERMES_VAULT_URL']}elsewhere"
        answer = self.call("form_fingerprint", form=FORM)
        self.assertIn("HTTP 302", answer["error"])
        self.assertEqual([("GET", FORM_PATH)], self.cloud.requests)

    def test_an_id_that_is_no_form_id_sends_no_request(self) -> None:
        for form in (None, 0, -1, True, "7", "7/../8", 7.0):
            with self.subTest(form=form):
                self.assertIn("error", self.call("form_fingerprint", form=form))
        self.assertEqual([], self.cloud.requests)


class TestSwitchedOff(FAKES.VaultCase, unittest.TestCase):
    def test_without_a_configured_entry_every_forms_action_is_refused(self) -> None:
        self.vault().init()
        for action in VAULT.FORMS_ACTIONS:
            for env in (self.env(), {**self.env(), VAULT.FORMS_ENV: ""}):
                with self.subTest(action=action):
                    answer = json.loads(
                        VAULT.handle({"action": action, "form": FORM}, self.vault, env)
                    )
                    self.assertIn("forms_entry", answer["error"])


if __name__ == "__main__":
    unittest.main()
