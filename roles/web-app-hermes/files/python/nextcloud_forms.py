from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

CLIENT = "Hermes Forms watch"
FLOW_API = "index.php/login/v2"
FLOW_SECONDS = 1200
USER_API = "ocs/v2.php/cloud/user"
REVOKE_API = "ocs/v2.php/core/apppassword"
FORMS_API = "ocs/v2.php/apps/forms/api/v3/forms"
USER_SHARE = 0
TIMEOUT = 20
MAX_BYTES = 5_000_000
ORPHAN = (
    f"revoke the app password '{CLIENT}' in the Nextcloud security settings if it "
    "is listed there"
)


class FormsError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Exception: urllib sends Authorization along to the target of a redirect, another host included."""

    def redirect_request(self, *_: object) -> None:
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


@dataclass(frozen=True)
class SignIn:
    endpoint: str
    token: str = field(repr=False)
    started: float


PENDING: dict[str, SignIn] = {}


def _send(
    method: str,
    url: str,
    account: tuple[str, str] | None = None,
    form: dict | None = None,
) -> tuple[int, object]:
    body = None if form is None else urllib.parse.urlencode(form).encode()
    request = urllib.request.Request(url, data=body, method=method)  # noqa: S310 - the URL is below the configured Nextcloud, never agent input
    request.add_header("User-Agent", CLIENT)
    request.add_header("Accept", "application/json")
    request.add_header("OCS-APIRequest", "true")
    if account is not None:
        token = base64.b64encode(":".join(account).encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
    try:
        with OPENER.open(request, timeout=TIMEOUT) as response:
            status, raw = response.status, response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        return error.code, None
    except (OSError, http.client.HTTPException) as error:
        raise FormsError(f"Nextcloud is unreachable: {type(error).__name__}") from None
    if len(raw) > MAX_BYTES:
        raise FormsError(f"Nextcloud answered more than {MAX_BYTES} bytes")
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, None


def _ocs(url: str, account: tuple[str, str], what: str) -> dict:
    status, answer = _send("GET", url, account)
    if status != 200:
        raise FormsError(f"{what} answered HTTP {status}")
    try:
        data = answer["ocs"]["data"]
    except (KeyError, TypeError):
        data = None
    if not isinstance(data, dict):
        raise FormsError(f"{what} answered no OCS data")
    return data


def _base(vault: object) -> str:
    return vault.settings.url.rstrip("/")


def start(vault: object, entry: str) -> str:
    """Args:
        vault: the KeePass vault (credential_store.Vault).
        entry: the entry the new app password will be stored in.

    Returns:
        The address where the agent's account grants the app password. The
        token that fetches the password stays in this process.

    Raises:
        FormsError: the entry exists already, or Nextcloud offers no sign-in
            below its configured address.
    """
    if entry in vault.list():
        raise FormsError(
            f"{entry} exists already; revoke its app password in Nextcloud and "
            "delete the entry before a new sign-in"
        )
    base = _base(vault)
    status, answer = _send("POST", f"{base}/{FLOW_API}", form={})
    try:
        login = str(answer["login"])
        endpoint = str(answer["poll"]["endpoint"])
        token = str(answer["poll"]["token"])
    except (KeyError, TypeError):
        raise FormsError(f"the sign-in answered HTTP {status}") from None
    if not (login.startswith(f"{base}/") and endpoint.startswith(f"{base}/")):
        raise FormsError("the sign-in leads to another address than the vault's")
    PENDING["flow"] = SignIn(endpoint, token, time.monotonic())
    return login


def _require_owner(base: str, account: tuple[str, str], user: str) -> None:
    if _ocs(f"{base}/{USER_API}", account, "the account check").get("id") != user:
        raise FormsError("another account than the vault's granted the sign-in")


def _revoke(base: str, account: tuple[str, str]) -> None:
    try:
        status, _ = _send("DELETE", f"{base}/{REVOKE_API}", account)
    except FormsError:
        status = None
    if status != 200:
        raise FormsError(f"the new app password was not stored; {ORPHAN}")


def finish(vault: object, entry: str) -> str:
    """Args:
        vault: the KeePass vault.
        entry: the entry that receives the login name and the app password.

    Returns:
        ``stored``, or ``waiting`` while nobody has granted the sign-in.

    Raises:
        FormsError: no sign-in is pending, it expired, or another account
            granted it; an app password that is not stored is revoked.
    """
    flow = PENDING.get("flow")
    if flow is None:
        raise FormsError("no sign-in is pending; start one with forms_login_start")
    if time.monotonic() - flow.started > FLOW_SECONDS:
        PENDING.clear()
        raise FormsError(f"the sign-in expired; {ORPHAN}")
    status, answer = _send("POST", flow.endpoint, form={"token": flow.token})
    if status == 404:
        return "waiting"
    if status != 200:
        raise FormsError(f"the sign-in answered HTTP {status}")
    PENDING.clear()
    try:
        account = str(answer["loginName"]), str(answer["appPassword"])
    except (KeyError, TypeError):
        raise FormsError(f"the sign-in answered no app password; {ORPHAN}") from None
    base = _base(vault)
    try:
        _require_owner(base, account, vault.settings.user)
        vault.set_secrets("forms-login", {entry: account[1]}, username=account[0])
    except Exception:
        _revoke(base, account)
        raise
    return "stored"


def _respondent(shape: dict, form: int, owner: str) -> str:
    access = shape["access"]
    shares = shape["shares"]
    if shape["id"] != form or shape["ownerId"] != owner:
        raise FormsError(f"form {form} does not belong to the vault's account")
    if access["permitAllUsers"] or access["showToAllUsers"] or shape["isAnonymous"]:
        raise FormsError(f"form {form} is open to all accounts or anonymous")
    if (
        len(shares) != 1
        or shares[0]["shareType"] != USER_SHARE
        or shares[0]["permissions"] != ["submit"]
    ):
        raise FormsError(f"form {form} needs exactly one submit-only user share")
    return shares[0]["shareWith"]


def _rows(listed: dict, form: int, respondent: str) -> list:
    submissions = listed["submissions"]
    ids = {entry["id"] for entry in submissions}
    if len(ids) != listed["filteredSubmissionsCount"]:
        raise FormsError(f"the submissions of form {form} are incomplete")
    if any(
        entry["formId"] != form or entry["userId"] != respondent
        for entry in submissions
    ):
        raise FormsError(f"form {form} holds a submission of somebody else")
    return sorted(
        [
            entry["id"],
            sorted(
                [answer["questionId"], str(answer["text"])]
                for answer in entry["answers"]
            ),
        ]
        for entry in submissions
    )


def fingerprint(vault: object, entry: str, form: object) -> str:
    """Args:
        vault: the KeePass vault.
        entry: the entry that holds the Forms app password.
        form: the id of a private form of the vault's account.

    Returns:
        An HMAC of the answers, keyed with the app password, so short answers
        cannot be guessed from it. It changes with an answer or the password.

    Raises:
        FormsError: the id is no form id, Nextcloud refuses, or the form is
            not shared with exactly one respondent; no error holds an answer.
    """
    if isinstance(form, bool) or not isinstance(form, int) or form < 1:
        raise FormsError("form must be the positive id of a form")
    lines = vault._read(
        "show", "-s", "-a", "UserName", "-a", "Password", entry
    ).splitlines()
    if len(lines) != 2 or not all(lines):
        raise FormsError(f"{entry} holds no login name and app password")
    account = lines[0], lines[1]
    url = f"{_base(vault)}/{FORMS_API}/{form}"
    shape = _ocs(url, account, f"form {form}")
    try:
        respondent = _respondent(shape, form, vault.settings.user)
        listed = _ocs(f"{url}/submissions", account, f"the submissions of form {form}")
        message = json.dumps([shape["hash"], _rows(listed, form, respondent)])
    except (AttributeError, KeyError, TypeError):
        raise FormsError(f"form {form} has an unexpected structure") from None
    return hmac.new(account[1].encode(), message.encode(), hashlib.sha256).hexdigest()
