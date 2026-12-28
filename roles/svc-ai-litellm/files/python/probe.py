"""
Inputs:
    The request as JSON on standard input; the keys are read from the
    environment of the LiteLLM container.

Outputs:
    ``{variable: verdict}`` on standard output: the variable names and one of
    ``alive``, ``dead`` or ``unknown``, nothing else.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ALIVE = "alive"
DEAD = "dead"
UNKNOWN = "unknown"
DEAD_STATUSES = (401, 403)
CREDIT_STATUS = 400
CREDIT_REFUSAL = "credit balance is too low"
CREDIT_MESSAGES = [{"role": "user", "content": "."}]
ANTHROPIC_VERSION = "2023-06-01"


def headers(auth, key):
    """
    Args:
        auth: ``x-api-key`` (Anthropic) or ``bearer`` (OpenAI, OpenRouter).
        key: the key value.

    Returns:
        The request headers that present *key* the way the provider expects.

    Raises:
        ValueError: an unknown auth scheme.
    """
    if auth == "x-api-key":
        return {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
    if auth == "bearer":
        return {"Authorization": f"Bearer {key}"}
    raise ValueError(f"unknown probe auth {auth!r}")


def out_of_credit(status, body):
    """
    Args:
        status: the HTTP status the provider answered, or None.
        body: the parsed answer, or None.

    Returns:
        Whether the provider refused because the account has no credit left.
        Anthropic reports that as a 400 ``invalid_request_error``, the type of
        every malformed request, so only the message tells the two apart.
    """
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return (
        status == CREDIT_STATUS
        and isinstance(message, str)
        and CREDIT_REFUSAL in message.lower()
    )


def verdict(status, body):
    """
    Args:
        status: the HTTP status the provider answered, or None when no answer
            arrived.
        body: the parsed answer, or None.

    Returns:
        ``alive`` for a 2xx, ``dead`` for 401/403 and for an account without
        credit, ``unknown`` for anything else, so a rate limit, an outage or
        another 400 never flips a key.
    """
    if status is None:
        return UNKNOWN
    if 200 <= status < 300:
        return ALIVE
    if status in DEAD_STATUSES or out_of_credit(status, body):
        return DEAD
    return UNKNOWN


def first_model(body):
    """
    Args:
        body: the parsed model listing, or None.

    Returns:
        The id of the first listed model, or None without one.
    """
    try:
        return body["data"][0]["id"]
    except (KeyError, IndexError, TypeError):
        return None


def parsed(raw):
    """
    Args:
        raw: the bytes of an answer.

    Returns:
        The decoded JSON, or None when the answer is not JSON.
    """
    try:
        return json.loads(raw)
    except ValueError:
        return None


def open_answer(request, timeout):
    """
    Args:
        request: the prepared request.
        timeout: seconds before the request is abandoned.

    Returns:
        The provider's answer, whatever its status.
    """
    try:
        return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310  # nocheck: clean.tool-pragma -- ruff S310, the URL is the provider https origin from the role config  # fmt: skip
    except urllib.error.HTTPError as error:
        return error


def fetch_answer(url, request_headers, timeout, payload=None):
    """
    Args:
        url: the endpoint to ask.
        request_headers: headers carrying the key.
        timeout: seconds before the request is abandoned.
        payload: the JSON body to POST; None sends a GET.

    Returns:
        ``(status, body)``: the HTTP status and the parsed JSON answer, None
        for a body that is not JSON; both None when the provider could not be
        reached.
    """
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers = {**request_headers, "Content-Type": "application/json"}
    request = urllib.request.Request(url, data=data, headers=request_headers)  # noqa: S310  # nocheck: clean.tool-pragma -- ruff S310, the URL is the provider https origin from the role config  # fmt: skip
    try:
        with open_answer(request, timeout) as response:
            return response.status, parsed(response.read())
    except (http.client.HTTPException, OSError, ValueError):
        return None, None


def judge(spec, key, timeout, fetch):
    """
    Args:
        spec: the provider's probe, ``{url, auth}`` and optionally
            ``credit_url``.
        key: the key value.
        timeout: seconds before one request is abandoned.
        fetch: ``(url, headers, timeout, payload) -> (status, body)``.

    Returns:
        The verdict on the key. With a ``credit_url`` a key whose listing
        answers is alive only once that endpoint answers for a listed model.
    """
    request_headers = headers(spec["auth"], key)
    status, body = fetch(spec["url"], request_headers, timeout, None)
    listed = verdict(status, body)
    if listed != ALIVE or "credit_url" not in spec:
        return listed
    model = first_model(body)
    if model is None:
        return UNKNOWN
    payload = {"model": model, "messages": CREDIT_MESSAGES}
    return verdict(*fetch(spec["credit_url"], request_headers, timeout, payload))


def probe(request, environ, fetch=None):
    """
    Args:
        request: ``{timeout, probes: {provider: {url, auth, credit_url}},
            keys: [{env, provider}]}``; ``credit_url`` is optional.
        environ: where the key values are read from, by variable name.
        fetch: ``(url, headers, timeout, payload) -> (status, body)``; None
            asks the provider over HTTPS.

    Returns:
        ``{env: verdict}`` for every requested key; a variable that holds no
        value is ``unknown``, since the container may predate the key.
    """
    timeout = request["timeout"]
    fetch = fetch or fetch_answer

    def one(key):
        value = (environ.get(key["env"]) or "").strip()
        if not value:
            return key["env"], UNKNOWN
        spec = request["probes"][key["provider"]]
        return key["env"], judge(spec, value, timeout, fetch)

    keys = request["keys"]
    if not keys:
        return {}
    with ThreadPoolExecutor(max_workers=min(len(keys), 8)) as pool:
        return dict(pool.map(one, keys))


def main():
    """
    Returns:
        The process exit status.
    """
    print(json.dumps(probe(json.load(sys.stdin), os.environ), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
