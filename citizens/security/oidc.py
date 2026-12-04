# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OpenID Connect authorization-code flow for standalone organizers.

The transaction cookie is signed, short-lived and HttpOnly. It carries the
state, nonce, PKCE verifier and a local return path; no tokens are stored in
it. PyJWT verifies the ID token against the provider's published JWK.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

import httpx
import jwt
from fastapi import Response
from jwt.exceptions import PyJWTError

from citizens.config import Settings, get_settings, valid_oidc_url

TRANSACTION_COOKIE = "citizens_oidc_transaction"
TRANSACTION_TTL_SECONDS = 600
HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
ALLOWED_ALGORITHMS = frozenset({
    "RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512",
})


class OIDCError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Transaction:
    state: str
    nonce: str
    verifier: str
    next_path: str
    issued_at: int


@dataclass(frozen=True)
class Metadata:
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _key() -> bytes:
    secret = get_settings().app_secret
    if not secret:
        raise OIDCError("missing_app_secret")
    return hashlib.sha256(b"citizens-oidc-transaction:" + secret.encode("utf-8")).digest()


def redirect_uri() -> str:
    return get_settings().citizens_public_url.rstrip("/") + "/api/v1/auth/oidc/callback"


def safe_next(value: str | None) -> str:
    if (
        not isinstance(value, str) or not value or len(value) > 500 or "\\" in value
        or any(ord(char) < 32 for char in value)
    ):
        return "/"
    try:
        parsed = urlparse(value)
    except ValueError:
        return "/"
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/") or parsed.path.startswith("//"):
        return "/"
    return value


def seal_transaction(transaction: Transaction) -> str:
    payload = json.dumps({
        "v": 1,
        "state": transaction.state,
        "nonce": transaction.nonce,
        "verifier": transaction.verifier,
        "next": transaction.next_path,
        "iat": transaction.issued_at,
    }, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(_key(), payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(signature)}"


def read_transaction(value: str | None, *, now: float | None = None) -> Transaction | None:
    if not value or len(value) > 4096 or "." not in value:
        return None
    try:
        payload_b64, signature_b64 = value.split(".", 1)
        payload = _unb64(payload_b64)
        expected = hmac.new(_key(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(signature_b64)):
            return None
        data = json.loads(payload)
    except (ValueError, TypeError, OIDCError):
        return None
    if not isinstance(data, dict) or data.get("v") != 1:
        return None
    if any(not isinstance(data.get(key), str) or not data[key] for key in ("state", "nonce", "verifier")):
        return None
    issued = data.get("iat")
    if not isinstance(issued, int) or isinstance(issued, bool):
        return None
    current = int(now if now is not None else time.time())
    if issued > current or current - issued > TRANSACTION_TTL_SECONDS:
        return None
    return Transaction(
        state=data["state"],
        nonce=data["nonce"],
        verifier=data["verifier"],
        next_path=safe_next(data.get("next")),
        issued_at=issued,
    )


def set_transaction_cookie(response: Response, value: str) -> None:
    response.set_cookie(
        TRANSACTION_COOKIE,
        value,
        max_age=TRANSACTION_TTL_SECONDS,
        httponly=True,
        secure=urlparse(get_settings().citizens_public_url).scheme == "https",
        samesite="lax",
        path="/api/v1/auth/oidc",
    )


def clear_transaction_cookie(response: Response) -> None:
    response.delete_cookie(
        TRANSACTION_COOKIE,
        path="/api/v1/auth/oidc",
        httponly=True,
        secure=urlparse(get_settings().citizens_public_url).scheme == "https",
        samesite="lax",
    )


def _json_get(url: str) -> dict:
    try:
        response = httpx.get(url, timeout=HTTP_TIMEOUT)
    except httpx.HTTPError:
        raise OIDCError("provider_unavailable") from None
    if response.status_code != 200:
        raise OIDCError("provider_unavailable")
    try:
        data = response.json()
    except ValueError:
        raise OIDCError("provider_unavailable") from None
    if not isinstance(data, dict):
        raise OIDCError("provider_unavailable")
    return data


def metadata(settings: Settings | None = None) -> Metadata:
    settings = settings or get_settings()
    if not settings.oidc_enabled():
        raise OIDCError("not_configured")
    explicit = (
        settings.citizens_oidc_authorization_endpoint.strip(),
        settings.citizens_oidc_token_endpoint.strip(),
        settings.citizens_oidc_jwks_uri.strip(),
    )
    if all(explicit):
        endpoints = explicit
    else:
        discovery_url = settings.citizens_oidc_discovery_url.strip()
        if not discovery_url:
            issuer = settings.citizens_oidc_issuer.strip().rstrip("/")
            discovery_url = issuer + "/.well-known/openid-configuration"
        document = _json_get(discovery_url)
        if document.get("issuer") != settings.citizens_oidc_issuer.strip():
            raise OIDCError("discovery_issuer_mismatch")
        endpoints = tuple(
            document.get(key, "").strip() if isinstance(document.get(key), str) else ""
            for key in ("authorization_endpoint", "token_endpoint", "jwks_uri")
        )
    if not all(valid_oidc_url(endpoint) for endpoint in endpoints):
        raise OIDCError("provider_metadata_invalid")
    return Metadata(*endpoints)


def begin(next_path: str | None = None) -> tuple[str, str]:
    settings = get_settings()
    provider = metadata(settings)
    transaction = Transaction(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(48),
        next_path=safe_next(next_path),
        issued_at=int(time.time()),
    )
    challenge = _b64(hashlib.sha256(transaction.verifier.encode("ascii")).digest())
    query = urlencode({
        "response_type": "code",
        "client_id": settings.citizens_oidc_client_id.strip(),
        "redirect_uri": redirect_uri(),
        "scope": " ".join(settings.citizens_oidc_scopes.split()),
        "state": transaction.state,
        "nonce": transaction.nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return f"{provider.authorization_endpoint}?{query}", seal_transaction(transaction)


def _exchange_code(code: str, transaction: Transaction, provider: Metadata) -> str:
    settings = get_settings()
    client_id = settings.citizens_oidc_client_id.strip()
    secret = settings.citizens_oidc_client_secret
    try:
        response = httpx.post(
            provider.token_endpoint,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri(),
                "client_id": client_id,
                "code_verifier": transaction.verifier,
            },
            auth=(client_id, secret) if secret else None,
            headers={"Accept": "application/json"},
            timeout=HTTP_TIMEOUT,
        )
    except httpx.HTTPError:
        raise OIDCError("token_exchange_unavailable") from None
    if response.status_code != 200:
        raise OIDCError("token_exchange_refused")
    try:
        data = response.json()
    except ValueError:
        raise OIDCError("token_response_invalid") from None
    if not isinstance(data, dict) or not isinstance(data.get("id_token"), str):
        raise OIDCError("token_response_invalid")
    if not isinstance(data.get("token_type"), str) or data["token_type"].lower() != "bearer":
        raise OIDCError("token_response_invalid")
    if not data["id_token"] or len(data["id_token"]) > 65536:
        raise OIDCError("token_response_invalid")
    return data["id_token"]


def _signing_key(id_token: str, jwks_uri: str):
    try:
        header = jwt.get_unverified_header(id_token)
    except PyJWTError:
        raise OIDCError("invalid_id_token") from None
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise OIDCError("invalid_id_token")
    document = _json_get(jwks_uri)
    keys = document.get("keys")
    if not isinstance(keys, list):
        raise OIDCError("invalid_jwks")
    matches = [
        key for key in keys
        if isinstance(key, dict) and key.get("kid") == kid and key.get("use", "sig") == "sig"
        and isinstance(key.get("key_ops", ["verify"]), list)
        and "verify" in key.get("key_ops", ["verify"])
    ]
    if len(matches) != 1:
        raise OIDCError("invalid_id_token")
    try:
        key = jwt.PyJWK(matches[0])
    except (PyJWTError, ValueError, TypeError):
        raise OIDCError("invalid_id_token") from None
    if key.algorithm_name not in ALLOWED_ALGORITHMS or header.get("alg") != key.algorithm_name:
        raise OIDCError("invalid_id_token")
    return key


def verify_id_token(id_token: str, nonce: str, provider: Metadata) -> Identity:
    settings = get_settings()
    issuer = settings.citizens_oidc_issuer.strip()
    client_id = settings.citizens_oidc_client_id.strip()
    key = _signing_key(id_token, provider.jwks_uri)
    try:
        claims = jwt.decode(
            id_token,
            key=key.key,
            algorithms=[key.algorithm_name],
            audience=client_id,
            issuer=issuer,
            leeway=30,
            options={
                "require": ["exp", "iat", "iss", "aud", "sub"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_aud": True,
                "verify_iss": True,
            },
        )
    except PyJWTError:
        raise OIDCError("invalid_id_token") from None
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 300:
        raise OIDCError("invalid_id_token")
    audiences = claims.get("aud") if isinstance(claims.get("aud"), list) else [claims.get("aud")]
    if "azp" in claims and claims["azp"] != client_id:
        raise OIDCError("invalid_id_token")
    if len(audiences) > 1 and claims.get("azp") != client_id:
        raise OIDCError("invalid_id_token")
    token_nonce = claims.get("nonce")
    if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, nonce):
        raise OIDCError("nonce_mismatch")
    return Identity(issuer=issuer, subject=subject)


def complete(code: str, state: str, transaction_cookie: str | None) -> tuple[Identity, str]:
    transaction = read_transaction(transaction_cookie)
    if transaction is None:
        raise OIDCError("transaction_missing")
    if not state or len(state) > 256 or not hmac.compare_digest(state, transaction.state):
        raise OIDCError("state_mismatch")
    if not code or len(code) > 4096:
        raise OIDCError("code_missing")
    provider = metadata()
    id_token = _exchange_code(code, transaction, provider)
    identity = verify_id_token(id_token, transaction.nonce, provider)
    return identity, transaction.next_path
