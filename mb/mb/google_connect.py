"""``mb connect google --oauth``: the one-time Google sign-in for a business repo.

Read-only Search Console and GA4. A person runs this, never an agent: it opens
a browser (or, with ``--paste``, reads the redirect URL from a real terminal),
receives the authorization code on ``http://127.0.0.1:<port>``, exchanges it
with PKCE and stores the grant. Its last step checks the grant with one
read-only call per granted product, as ``mb connect test google`` does
(``mb/google_probe.py``). ``read_minted_token`` (end of this module) is the
read side: it mints a short-lived access token from the grant for
``read_token``.

Storage (one credential-store item per slot, refs from ``_secret_ref``):

1. ``oauth_grant``: JSON ``client_id``, ``client_secret`` (when the client has
   one), ``refresh_token`` and ``refresh_token_expires_in`` (when returned).
2. ``access_token``: the token from the exchange, as a placeholder that keeps
   ``stored``, ``list`` and ``identity`` working. It is never refreshed.
3. The repo metadata (``.mb/connect.yaml``, and the user-scope file for a
   user-scope entry): refs, ``search_console_site``, ``ga4_property_id``,
   ``oauth_grants``. Readers only follow refs the metadata records, so on a
   first connect nothing is visible until this last write lands.

Every failure carries fixed text; no code, verifier, client secret or token
reaches an exception message, stdout, stderr, JSON or ``repr``.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.parse
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from mb import connect as connect_mod
from mb import google_oauth as go
from mb.credential_lock import (
    CredentialBusyError,
)
from mb.durable import atomic_write_text

PROVIDER_ID = "google"
GRANT_SLOT = connect_mod.GOOGLE_OAUTH_GRANT_SLOT
TOKEN_SLOT = "access_token"
METADATA_SITE = "search_console_site"
METADATA_PROPERTY = "ga4_property_id"
METADATA_GRANTS = connect_mod.GOOGLE_OAUTH_GRANTS_METADATA

# Matched with `fullmatch`: `$` alone would accept a trailing newline.
_HOST_LABEL_RE = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")
_PROPERTY_RE = re.compile(r"[0-9]{1,20}")

token_sender: go.Sender | None = None


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    client_secret: str = field(default="", repr=False)


# --- Inputs ------------------------------------------------------------------


def _valid_host(host: str) -> bool:
    labels = host.split(".")
    return len(labels) >= 2 and all(_HOST_LABEL_RE.fullmatch(label) for label in labels)


def normalize_search_console_site(value: str) -> str:
    """``sc-domain:<host>``, or a URL-prefix property ``http(s)://<host>/...`` ending in ``/``."""

    site = value.strip()
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in site):
        site = ""  # no whitespace or control character anywhere; refused below
    if site.startswith("sc-domain:"):
        host = site.removeprefix("sc-domain:").lower()
        if _valid_host(host):
            return f"sc-domain:{host}"
    else:
        parsed = urllib.parse.urlsplit(site)
        if (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and _valid_host(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and "?" not in site
            and "#" not in site
            and parsed.path.startswith("/")
            and site.endswith("/")
        ):
            return site
    connect_mod._refuse(
        "search_console_site_format",
        "search_console_site must be a Search Console property: sc-domain:example.com, or a "
        "URL prefix such as https://www.example.com/ (ending in /). Nothing was stored.",
    )


def normalize_ga4_property_id(value: str) -> str:
    """A numeric GA4 property id; ``properties/123`` becomes ``123``."""

    prop = value.strip().removeprefix("properties/")
    if not _PROPERTY_RE.fullmatch(prop):
        connect_mod._refuse(
            "ga4_property_id_format",
            "ga4_property_id must be the numeric GA4 property id (for example 123456789 or "
            "properties/123456789), not a measurement id (G-...). Nothing was stored.",
        )
    return prop


def normalize_oauth_metadata(given: dict[str, str]) -> dict[str, str]:
    """``given`` with the site and property ids in their checked form (refuses bad ones).

    An empty value (``--metadata search_console_site=``) is kept empty: it
    asks for that key to be removed (see ``merge_oauth_metadata``).
    """

    normalized = dict(given)
    if normalized.get(METADATA_SITE):
        normalized[METADATA_SITE] = normalize_search_console_site(normalized[METADATA_SITE])
    if normalized.get(METADATA_PROPERTY):
        normalized[METADATA_PROPERTY] = normalize_ga4_property_id(normalized[METADATA_PROPERTY])
    return normalized


def merge_oauth_metadata(existing: Any, given: dict[str, str]) -> dict[str, str]:
    """The recorded metadata updated with ``given``: keys given are set, keys
    given with an empty value are removed, every other recorded key is kept."""

    return connect_mod.merge_recorded_metadata(existing, normalize_oauth_metadata(given))


# --- Existing connection -----------------------------------------------------


def _slot(entry: dict[str, Any], name: str) -> dict[str, str]:
    raw_secrets = entry.get("secrets")
    secrets = raw_secrets if isinstance(raw_secrets, dict) else {}
    raw = secrets.get(name)
    if not isinstance(raw, dict) or not raw.get("ref"):
        return {}
    return {"ref": str(raw["ref"]), "backend": str(raw.get("backend") or "local-file")}


def _grant_object(value: str) -> dict[str, Any] | None:
    """The stored grant's JSON object, or None when it is not one.

    A hostile, deeply nested value makes the parser raise ``RecursionError``;
    it reads as unreadable, like any other value that is not a JSON object.
    """

    try:
        raw = json.loads(value)
    except (ValueError, RecursionError):
        return None
    return raw if isinstance(raw, dict) else None


def client_from_grant(value: str) -> OAuthClient | None:
    """The OAuth client in a stored grant's JSON, or None when it cannot be used.

    ``--reauth`` without a client file needs this. ``grant_repair_command``
    builds on it, so status, ``--reauth`` and the mint path judge a grant alike.
    """

    raw = _grant_object(value)
    if raw is None:
        return None
    client_id = raw.get("client_id")
    # A client with no secret is stored with the key omitted; `null` and `""`
    # read the same. Any other non-string value is a damaged grant.
    client_secret = raw.get("client_secret")
    if client_secret is None:
        client_secret = ""
    if not isinstance(client_id, str) or not client_id or not isinstance(client_secret, str):
        return None
    return OAuthClient(client_id=client_id, client_secret=client_secret)


# --- The sign-in -------------------------------------------------------------


# --- Storage and its honest failure messages ---------------------------------


# --- Read-time minting (`mb connect token` / `exec` / `read_token`) ------------

STATE_REAUTH_REQUIRED = go.STATE_REAUTH_REQUIRED
REAUTH_COMMAND = go.REPAIRS[go.STATE_REAUTH_REQUIRED]
# A grant that cannot be read has no client to reuse, so --reauth needs the file.
REAUTH_WITH_CLIENT_COMMAND = f"{REAUTH_COMMAND} --client-file <Desktop client JSON>"
# Reuse a minted token until this many seconds before Google says it expires.
MINT_EXPIRY_MARGIN_SECONDS = 60
# Used when Google's answer carries no usable ``expires_in``.
MINT_DEFAULT_LIFETIME_SECONDS = 3600

_EXPIRES_ON_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True)
class _Mint:
    """One token-endpoint outcome, kept for the rest of this ``mb`` process."""

    ok: bool
    token: str = field(default="", repr=False)
    expires_at: float = 0.0
    state: str = ""
    rule: str = ""
    error: str = ""
    repair_command: str = ""


# Keyed by the grant's (backend, ref). One token call per grant per process:
# a success is reused until it nears expiry, a failure is not retried.
_minted: dict[tuple[str, str], _Mint] = {}
# Test seam for the clock behind the reuse window.
monotonic: Callable[[], float] = time.monotonic


def forget_minted() -> None:
    """Drop every minted token held by this process."""

    _minted.clear()


def _read_result(
    *,
    ok: bool,
    source: str,
    state: str,
    error: str = "",
    repair_command: str = "",
    rule: str = "",
    backend_state: str = "",
    token: str = "",
) -> dict[str, Any]:
    """The ``read_token`` result shape, with ``field`` always ``access_token``."""

    return {
        "ok": ok,
        "provider": PROVIDER_ID,
        "field": TOKEN_SLOT,
        "source": source,
        "token": token,
        "state": state,
        "backend_state": backend_state,
        "error": error,
        "repair_command": repair_command,
        "rule": rule,
    }


@dataclass(frozen=True)
class _Grant:
    """The stored grant, read once per mint. No field shows in ``repr``, so a
    traceback that prints locals (rich ``show_locals``) never shows it."""

    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)


def _grant_fields(value: str) -> _Grant | None:
    """The client id, client secret and refresh token from the stored grant JSON.

    The client is read by ``client_from_grant``, the rule ``--reauth`` uses;
    minting also needs the refresh token.
    """

    client = client_from_grant(value)
    if client is None:
        return None
    raw = _grant_object(value) or {}
    refresh_token = raw.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        return None
    return _Grant(client.client_id, client.client_secret, refresh_token)


def grant_repair_command(value: str | None) -> str:
    """The one rule for a stored grant: ``""`` when it can mint an access token.

    Otherwise it names the sign-in that replaces it: bare ``--reauth`` when the
    grant still holds its OAuth client (``--reauth`` reads it from there), and
    ``--reauth --client-file ...`` when the grant is gone (``None``) or its
    client cannot be read. Status, ``mb connect test``, ``token`` and ``exec``
    all name what this returns.
    """

    if value is None or client_from_grant(value) is None:
        return REAUTH_WITH_CLIENT_COMMAND
    if _grant_fields(value) is None:
        return REAUTH_COMMAND
    return ""


def _lifetime(tokens: go.TokenResponse) -> float:
    value = tokens.get("expires_in")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return MINT_DEFAULT_LIFETIME_SECONDS
    return float(value)


# OAuth refusals of the refresh grant other than `invalid_grant`, by the
# `error` code: (rule, fixed text). Anything else gets the generic pair.
_TOKEN_REFUSALS: dict[str, tuple[str, str]] = {
    "invalid_client": (
        "oauth_client_rejected",
        "Google refused the OAuth client recorded in the sign-in (deleted, or its secret "
        "changed); sign in again with the current client file",
    ),
    "unauthorized_client": (
        "oauth_client_unauthorized",
        "Google says the OAuth client recorded in the sign-in may not use this grant "
        "(unauthorized_client); check that it is a Desktop app client, then sign in again "
        "with it",
    ),
    "invalid_scope": (
        "oauth_scope_rejected",
        "Google refused the read-only scopes recorded in the sign-in (invalid_scope); sign in "
        "again with the current client file",
    ),
}
# Any other refusal (`invalid_request` or a code mb does not know) is not about
# the grant or the client, so it is not recorded and names no new sign-in.
_TOKEN_REFUSAL_OTHER = (
    "token_request_rejected",
    "Google's token endpoint refused the refresh request; nothing about the sign-in is "
    "known to be wrong. No access token was minted; try again later",
)


def _mint(grant: _Grant) -> _Mint:
    try:
        tokens = go.refresh_access_token(
            client_id=grant.client_id,
            client_secret=grant.client_secret or None,
            refresh_token=grant.refresh_token,
            sender=token_sender,
        )
    except go.GoogleOAuthError as exc:
        if exc.state == STATE_REAUTH_REQUIRED:
            return _Mint(
                ok=False,
                state=STATE_REAUTH_REQUIRED,
                rule=STATE_REAUTH_REQUIRED,
                error=(
                    "the Google sign-in has expired or was revoked (reauth_required); a person "
                    "must sign in again"
                ),
                repair_command=REAUTH_COMMAND,
            )
        if exc.state == go.STATE_INVALID:
            # Matched against fixed codes only; the code Google sent is never shown.
            code = str(exc.upstream.get("error_code") or "")
            if code not in _TOKEN_REFUSALS:
                rule, error = _TOKEN_REFUSAL_OTHER
                return _Mint(ok=False, state=go.STATE_UNVALIDATED, rule=rule, error=error)
            rule, error = _TOKEN_REFUSALS[code]
            return _Mint(
                ok=False,
                state=go.STATE_INVALID,
                rule=rule,
                error=error,
                repair_command=REAUTH_WITH_CLIENT_COMMAND,
            )
        # Unreachable, a server error or an unreadable answer: nothing about
        # the sign-in is known to be wrong, so nothing is recorded.
        return _Mint(
            ok=False,
            state=go.STATE_UNVALIDATED,
            rule=exc.rule,
            error=f"{exc} No access token was minted; try again later",
        )
    except (OSError, ValueError, http.client.HTTPException):
        # A transport that raised instead of answering. Its text is never shown.
        return _Mint(
            ok=False,
            state=go.STATE_UNVALIDATED,
            rule="token_unreachable",
            error=(
                "Google's token endpoint could not be reached. No access token was minted; "
                "try again later"
            ),
        )
    access_token = tokens.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        return _Mint(
            ok=False,
            state=go.STATE_UNVALIDATED,
            rule="token_response_malformed",
            error="Google's token endpoint returned an unreadable response; try again later",
        )
    reuse_for = max(0.0, _lifetime(tokens) - MINT_EXPIRY_MARGIN_SECONDS)
    return _Mint(ok=True, token=access_token, expires_at=monotonic() + reuse_for)


def _record_read_state(target: Path, grant_ref: str, *, reauth_required: bool) -> tuple[str, str]:
    """Record (or clear) ``reauth_required`` so status shows it without calling Google.

    Best effort, and only when it changes: a read never fails because the
    metadata could not be written. Only the entry still holding ``grant_ref``
    is touched. When the user-scope file cannot be written (a full disk, an I/O
    error, a read-only file) or cannot be read (unreadable or invalid YAML), the
    repo metadata is put back as it was and this returns ``(reason, note)``: the
    rule (``user_scope_read_only`` or ``user_scope_write_failed``) and a
    sanitized note saying the state was not recorded (and, if that put-back
    also fails, that ``.mb/connect.yaml`` still shows the check); otherwise
    ``("", "")``.
    """

    reason = ""
    note = ""
    with (
        suppress(OSError, ValueError, CredentialBusyError),
        connect_mod._save_lock(target, create=False),
    ):
        config = connect_mod._read_config(target)
        repo_id = connect_mod._bound_repo_id(target, config)
        repo_entry = config["providers"].get(PROVIDER_ID)
        entry = (
            repo_entry
            if isinstance(repo_entry, dict)
            else connect_mod._user_scope_provider_entry(repo_id, PROVIDER_ID)
        )
        if not isinstance(entry, dict) or _slot(entry, GRANT_SLOT).get("ref") != grant_ref:
            return "", ""
        raw_previous = entry.get("validation")
        previous: dict[str, Any] = raw_previous if isinstance(raw_previous, dict) else {}
        recorded = previous.get("state") == STATE_REAUTH_REQUIRED
        if recorded == reauth_required:
            return "", ""
        validation: dict[str, Any] = {
            "state": STATE_REAUTH_REQUIRED if reauth_required else "unvalidated",
            "checked_at": connect_mod._now(),
            "provider_verified": False,
            "verified_at": connect_mod._verified_at(previous),
            "summary": "",
            "safe_to_share": True,
        }
        if reauth_required:
            validation["summary"] = (
                "Google refused the stored sign-in (expired or revoked); a person must sign in "
                "again."
            )
            validation["repair"] = f"Run `{REAUTH_COMMAND}` in a terminal (a person, not an agent)."
            validation["repair_command"] = REAUTH_COMMAND
            validation["rule"] = STATE_REAUTH_REQUIRED
        entry["validation"] = validation
        config_path = connect_mod._checked_config_path(target)
        previous_config: bytes | None = None
        if isinstance(repo_entry, dict) and not connect_mod.config_tracked_by_git(target):
            # A tracked .mb/connect.yaml is left as it is; the read itself
            # still reports reauth_required with its repair.
            previous_config = config_path.read_bytes() if config_path.exists() else None
            connect_mod._write_config(target, config)
        if entry.get("scope") == "user" or not isinstance(repo_entry, dict):
            try:
                stored = connect_mod._read_user_scope()["repos"].get(repo_id)
                identity = stored.get("repo_identity") if isinstance(stored, dict) else None
                connect_mod._write_user_scope_provider(
                    repo_id,
                    repo_identity=identity
                    if isinstance(identity, dict)
                    else config.get("repo_identity") or {},
                    provider_id=PROVIDER_ID,
                    entry=entry,
                )
            except (
                OSError,
                connect_mod.UserScopeReadOnlyError,
                connect_mod.ConfigCorruptError,
            ) as exc:
                # All or nothing: the repo metadata goes back as it was.
                reason = (
                    "user_scope_read_only"
                    if isinstance(exc, connect_mod.UserScopeReadOnlyError)
                    else "user_scope_write_failed"
                )
                note = connect_mod._user_scope_not_recorded_detail(exc)
                if previous_config is not None:
                    try:
                        atomic_write_text(config_path, previous_config.decode("utf-8"))
                    except OSError:
                        note += (
                            "; .mb/connect.yaml could not be put back either, so it "
                            "still shows this check"
                        )
    return reason, note


def read_minted_token(entry: dict[str, Any], *, source: str, target: Path) -> dict[str, Any]:
    """``read_token`` for an OAuth-mode ``google`` entry: mint an access token in memory.

    The grant is read once from the credential store and sent only to Google's
    token endpoint. The refresh token and client secret never leave this
    function; only the short-lived access token is returned. Nothing minted is
    written back to the store.
    """

    try:
        connect_mod._check_repo_entry_refs(
            connect_mod.normalize_provider(PROVIDER_ID), entry, target
        )
    except connect_mod.ConnectRefusal as exc:
        return _read_result(
            ok=False,
            source=source,
            state=exc.rule,
            backend_state=exc.rule,
            error=str(exc),
            repair_command=connect_mod._reconnect_command(
                connect_mod.normalize_provider(PROVIDER_ID), entry, grant_readable=False
            ),
        )
    grant = _slot(entry, GRANT_SLOT)
    backend, ref = grant["backend"], grant["ref"]
    probe = connect_mod._probe_secret_ref(backend, ref)
    if not probe.backend_ok:
        detail = connect_mod._backend_repair(probe.reason)
        error = detail["summary"]
        if probe.reason == "keychain_prompt_pending":
            error = "Google credential: keychain prompt pending"
        return _read_result(
            ok=False,
            source=source,
            state=connect_mod.BACKEND_FAILURE_STATE,
            backend_state=probe.reason,
            error=error,
            repair_command=detail["repair_command"],
        )
    if not probe.present:
        return _read_result(
            ok=False,
            source=source,
            state="missing_secret",
            backend_state="ready",
            rule="oauth_grant_missing",
            error="the Google sign-in grant is missing from the secret store",
            repair_command=REAUTH_WITH_CLIENT_COMMAND,
        )
    fields = _grant_fields(probe.value)
    if fields is None:
        return _read_result(
            ok=False,
            source=source,
            state=go.STATE_INVALID,
            backend_state="ready",
            rule="oauth_grant_malformed",
            error=(
                "the stored Google sign-in grant is unreadable or incomplete; a person must "
                "sign in again"
            ),
            repair_command=grant_repair_command(probe.value),
        )
    key = (backend, ref)
    mint = _minted.get(key)
    reason = ""
    note = ""
    if mint is None or (mint.ok and monotonic() >= mint.expires_at):
        mint = _mint(fields)
        _minted[key] = mint
        if mint.ok or mint.state == STATE_REAUTH_REQUIRED:
            reason, note = _record_read_state(target, ref, reauth_required=not mint.ok)
    if not mint.ok:
        result = _read_result(
            ok=False,
            source=source,
            state=mint.state,
            backend_state="ready",
            rule=mint.rule,
            error=mint.error,
            repair_command=mint.repair_command,
        )
    else:
        result = _read_result(
            ok=True, source=source, state="ready", backend_state="ready", token=mint.token
        )
    if note:
        # Only present when the write-back failed; the read itself is unchanged.
        result["not_recorded_note"] = note
        result["not_recorded_reason"] = reason
    return result


# The grant a secret manager can supply instead of the mb connect store.
ENV_CLIENT_ID = "MB_GOOGLE_CLIENT_ID"
ENV_CLIENT_SECRET = "MB_GOOGLE_CLIENT_SECRET"
ENV_REFRESH_TOKEN = "MB_GOOGLE_REFRESH_TOKEN"
ENV_GRANT_VARS = (ENV_CLIENT_ID, ENV_CLIENT_SECRET, ENV_REFRESH_TOKEN)
# The cache key holds no secret: one env grant per process.
_ENV_KEY = ("env", PROVIDER_ID)


def env_grant_missing() -> list[str]:
    """Names (never values) of the grant variables that are unset or empty.

    All three names means no env grant; an empty list means a complete one;
    anything between is a partial grant the caller refuses.
    """

    return [name for name in ENV_GRANT_VARS if not os.environ.get(name, "").strip()]


# Mint refusals on the env path, by rule: the vault texts name `mb connect`,
# which does not touch the environment, so these name the secret manager.
_ENV_REFUSAL_TEXT: dict[str, str] = {
    STATE_REAUTH_REQUIRED: (
        "Google says the refresh token in MB_GOOGLE_REFRESH_TOKEN has expired or was revoked "
        "(reauth_required); replace the MB_GOOGLE_* values in your secret manager with a "
        "fresh sign-in"
    ),
    "oauth_client_rejected": (
        "Google refused the OAuth client in MB_GOOGLE_CLIENT_ID and MB_GOOGLE_CLIENT_SECRET "
        "(deleted, or its secret changed); replace the MB_GOOGLE_* values in your secret manager"
    ),
    "oauth_client_unauthorized": (
        "Google says the OAuth client in MB_GOOGLE_CLIENT_ID may not use this grant "
        "(unauthorized_client); check that it is a Desktop app client, then replace the "
        "MB_GOOGLE_* values in your secret manager"
    ),
    "oauth_scope_rejected": (
        "Google refused the read-only scopes of the grant in MB_GOOGLE_REFRESH_TOKEN "
        "(invalid_scope); replace the MB_GOOGLE_* values in your secret manager"
    ),
}


def read_env_minted_token(*, source: str) -> dict[str, Any]:
    """``read_minted_token`` for a grant held in the environment.

    The three values are read once, sent only to the token endpoint through
    ``_mint`` and dropped; only the access token is cached. Nothing is read
    from or written to the credential store or ``.mb/connect.yaml``.
    """

    mint = _minted.get(_ENV_KEY)
    if mint is None or (mint.ok and monotonic() >= mint.expires_at):
        mint = _mint(
            _Grant(
                os.environ[ENV_CLIENT_ID].strip(),
                os.environ[ENV_CLIENT_SECRET].strip(),
                os.environ[ENV_REFRESH_TOKEN].strip(),
            )
        )
        if not mint.ok and mint.rule in _ENV_REFUSAL_TEXT:
            mint = replace(mint, error=_ENV_REFUSAL_TEXT[mint.rule], repair_command="")
        _minted[_ENV_KEY] = mint
    if not mint.ok:
        return _read_result(
            ok=False,
            source=source,
            state=mint.state,
            backend_state="ready",
            rule=mint.rule,
            error=mint.error,
            # The sign-in commands rewrite the mb connect store, not the
            # environment, so none is offered here.
            repair_command="",
        )
    return _read_result(
        ok=True, source=source, state="ready", backend_state="ready", token=mint.token
    )


def refresh_token_expires_on(entry: dict[str, Any]) -> str:
    """The coarse date (UTC) the recorded sign-in says its refresh token expires, or ""."""

    raw = entry.get("oauth")
    value = raw.get("refresh_token_expires_on") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and _EXPIRES_ON_RE.fullmatch(value) else ""
