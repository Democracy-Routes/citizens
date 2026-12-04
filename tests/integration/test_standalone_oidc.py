# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later

import hashlib
import json
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from citizens.api.auth import LOGIN_IP_LIMITER, LOGIN_NAME_LIMITER
from citizens.config import get_settings
from citizens.db.models.accounts import AppUser
from citizens.db.session import session_scope
from citizens.main import create_app
from citizens.security import oidc
from citizens.security.sessions import CLIENT_HEADER, CLIENT_HEADER_VALUE, COOKIE_NAME
from citizens.services import accounts, provider_config, public_url

ISSUER = "https://idp.example.org"
CLIENT_ID = "citizens-client"
CLIENT_SECRET = "test-client-secret"
AUTHORIZATION_ENDPOINT = ISSUER + "/authorize"
TOKEN_ENDPOINT = ISSUER + "/token"
JWKS_URI = ISSUER + "/jwks"
SUBJECT = "organizer-123"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWK = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key()))
JWK.update({"kid": "organizer-key", "use": "sig", "alg": "RS256"})


class FakeProvider:
    def __init__(self):
        self.id_token = ""
        self.posts = []
        self.discovery = None
        self.probe = None

    def get(self, url, **kwargs):
        if self.probe:
            self.probe()
        if url == JWKS_URI:
            return httpx.Response(200, json={"keys": [JWK]})
        if self.discovery is not None and url == ISSUER + "/.well-known/openid-configuration":
            return httpx.Response(200, json=self.discovery)
        raise AssertionError(f"Unexpected provider GET {url}")

    def post(self, url, **kwargs):
        if self.probe:
            self.probe()
        assert url == TOKEN_ENDPOINT
        self.posts.append(kwargs)
        return httpx.Response(200, json={"token_type": "Bearer", "id_token": self.id_token})


@pytest.fixture(autouse=True)
def fresh_login_limiters(monkeypatch):
    # Every TestClient has the same peer address and usernames recur; keep the
    # real production limits without inheriting earlier tests' events.
    monkeypatch.setattr(LOGIN_IP_LIMITER, "_events", {})
    monkeypatch.setattr(LOGIN_NAME_LIMITER, "_events", {})


@pytest.fixture
def idp(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr(oidc.httpx, "get", provider.get)
    monkeypatch.setattr(oidc.httpx, "post", provider.post)
    return provider


@pytest.fixture
def oidc_env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ID", "citizens")
    monkeypatch.setenv("APP_VERSION", "0.0.0-test")
    monkeypatch.setenv("APP_SECRET", "test-secret")
    monkeypatch.setenv("NEXTCLOUD_URL", "")
    monkeypatch.setenv("CITIZENS_MODE", "standalone")
    monkeypatch.setenv("CITIZENS_PUBLIC_URL", "https://citizens.test")
    monkeypatch.setenv("CITIZENS_SMTP_URL", "")
    monkeypatch.setenv("CITIZENS_BOOTSTRAP_ADMIN_USER", "")
    monkeypatch.setenv("CITIZENS_BOOTSTRAP_ADMIN_PASSWORD", "")
    monkeypatch.setenv("APP_PERSISTENT_STORAGE", str(tmp_path / "storage"))
    monkeypatch.setenv("CITIZENS_DEV", "0")
    monkeypatch.setenv("CITIZENS_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("CITIZENS_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("CITIZENS_OIDC_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("CITIZENS_OIDC_DISCOVERY_URL", "")
    monkeypatch.setenv("CITIZENS_OIDC_AUTHORIZATION_ENDPOINT", AUTHORIZATION_ENDPOINT)
    monkeypatch.setenv("CITIZENS_OIDC_TOKEN_ENDPOINT", TOKEN_ENDPOINT)
    monkeypatch.setenv("CITIZENS_OIDC_JWKS_URI", JWKS_URI)
    monkeypatch.setenv("CITIZENS_OIDC_SCOPES", "openid profile")
    get_settings.cache_clear()
    provider_config.reset_default_store()
    provider_config.invalidate_snapshot()
    public_url.reset()
    yield get_settings()
    get_settings.cache_clear()
    provider_config.reset_default_store()
    provider_config.invalidate_snapshot()
    public_url.reset()


@pytest.fixture
def app(oidc_env):
    with TestClient(create_app(with_auth=True), base_url="https://testserver") as client:
        yield client


def mint_token(
    nonce: str,
    *,
    issuer: str = ISSUER,
    audience: str = CLIENT_ID,
    subject: str = SUBJECT,
    expired: bool = False,
    signing_key=None,
) -> str:
    now = int(time.time())
    claims = {
        "iss": issuer,
        "sub": subject,
        "aud": audience,
        "iat": now - 300 if expired else now,
        "exp": now - 120 if expired else now + 300,
        "nonce": nonce,
    }
    return jwt.encode(
        claims,
        signing_key or PRIVATE_KEY,
        algorithm="RS256",
        headers={"kid": "organizer-key"},
    )


def create_account(username="anna", *, linked=True, password="a-good-password") -> str:
    with session_scope() as session:
        user = accounts.create_user(session, username=username, password=password)
        if linked:
            accounts.link_oidc(session, user, ISSUER, SUBJECT)
        return user.id


def start_login(client: TestClient, next_path="/"):
    response = client.get(
        "/api/v1/auth/oidc/login?" + urlencode({"next": next_path}),
        follow_redirects=False,
    )
    assert response.status_code == 302, response.text
    transaction = oidc.read_transaction(client.cookies.get(oidc.TRANSACTION_COOKIE))
    assert transaction is not None
    return response, transaction


def callback(client: TestClient, provider: FakeProvider, transaction, **token_kwargs):
    provider.id_token = mint_token(transaction.nonce, **token_kwargs)
    return client.get(
        "/api/v1/auth/oidc/callback?" + urlencode({"code": "authorization-code", "state": transaction.state}),
        follow_redirects=False,
    )


def test_login_callback_pkce_session_and_local_return(app, idp, writer_slot_probe):
    idp.probe = writer_slot_probe
    user_id = create_account()
    started, transaction = start_login(app, "/organizer?view=home")
    authorization = parse_qs(urlsplit(started.headers["location"]).query)
    assert urlsplit(started.headers["location"]).netloc == "idp.example.org"
    assert authorization["response_type"] == ["code"]
    assert authorization["client_id"] == [CLIENT_ID]
    assert authorization["redirect_uri"] == ["https://citizens.test/api/v1/auth/oidc/callback"]
    assert authorization["state"] == [transaction.state]
    assert authorization["nonce"] == [transaction.nonce]
    assert authorization["code_challenge_method"] == ["S256"]
    expected_challenge = oidc._b64(hashlib.sha256(transaction.verifier.encode("ascii")).digest())
    assert authorization["code_challenge"] == [expected_challenge]

    completed = callback(app, idp, transaction)
    assert completed.status_code == 303, completed.text
    assert completed.headers["location"] == "/organizer?view=home"
    assert COOKIE_NAME in completed.cookies
    assert app.cookies.get(oidc.TRANSACTION_COOKIE) is None
    assert idp.posts[0]["data"]["code_verifier"] == transaction.verifier
    assert idp.posts[0]["data"]["redirect_uri"] == "https://citizens.test/api/v1/auth/oidc/callback"
    assert idp.posts[0]["auth"] == (CLIENT_ID, CLIENT_SECRET)
    me = app.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["id"] == user_id
    assert me.json()["oidc"] is True


def test_unknown_account_then_explicit_linking(app, idp):
    user_id = create_account(linked=False)
    _, transaction = start_login(app)
    refused = callback(app, idp, transaction)
    assert refused.status_code == 303
    assert refused.headers["location"] == "/?oidc_error=unknown-account"
    assert app.get("/api/v1/auth/me").status_code == 401

    with session_scope() as session:
        accounts.link_oidc(session, session.get(AppUser, user_id), ISSUER, SUBJECT)
        linked = session.scalar(select(AppUser).where(AppUser.id == user_id))
        assert (linked.oidc_issuer, linked.oidc_subject) == (ISSUER, SUBJECT)
    _, transaction = start_login(app)
    assert callback(app, idp, transaction).status_code == 303
    assert app.get("/api/v1/auth/me").json()["id"] == user_id


def test_one_identity_cannot_link_to_two_accounts(app):
    first = create_account("anna")
    second = create_account("bruno", linked=False)
    with session_scope() as session:
        with pytest.raises(accounts.AccountError, match="already linked"):
            accounts.link_oidc(session, session.get(AppUser, second), ISSUER, SUBJECT)
        assert session.get(AppUser, first).oidc_subject == SUBJECT


def test_state_mismatch_never_exchanges_the_code(app, idp):
    create_account()
    _, transaction = start_login(app)
    response = app.get(
        "/api/v1/auth/oidc/callback?code=authorization-code&state=wrong-state",
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/?oidc_error=failed"
    assert idp.posts == []
    assert app.get("/api/v1/auth/me").status_code == 401


def test_nonce_mismatch_is_refused(app, idp):
    create_account()
    _, transaction = start_login(app)
    idp.id_token = mint_token("different-nonce")
    response = app.get(
        "/api/v1/auth/oidc/callback?" + urlencode({"code": "authorization-code", "state": transaction.state}),
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/?oidc_error=failed"
    assert app.get("/api/v1/auth/me").status_code == 401


@pytest.mark.parametrize("token_kwargs", [
    {"issuer": "https://attacker.example"},
    {"audience": "another-client"},
    {"expired": True},
    {"signing_key": OTHER_KEY},
], ids=["issuer", "audience", "expiry", "signature"])
def test_invalid_id_tokens_are_refused(app, idp, token_kwargs):
    create_account()
    _, transaction = start_login(app)
    response = callback(app, idp, transaction, **token_kwargs)
    assert response.status_code == 303
    assert response.headers["location"] == "/?oidc_error=failed"
    assert app.get("/api/v1/auth/me").status_code == 401


def test_external_return_url_is_not_honored(app, idp):
    create_account()
    _, transaction = start_login(app, "https://attacker.example/steal")
    completed = callback(app, idp, transaction)
    assert completed.status_code == 303
    assert completed.headers["location"] == "/"


def test_oidc_logout_invalidates_the_session_and_password_still_works(app, idp):
    create_account()
    _, transaction = start_login(app)
    assert callback(app, idp, transaction).status_code == 303
    old_cookie = app.cookies.get(COOKIE_NAME)
    response = app.post("/api/v1/auth/logout", headers={CLIENT_HEADER: CLIENT_HEADER_VALUE})
    assert response.status_code == 204
    assert app.get("/api/v1/auth/me").status_code == 401
    app.cookies.clear()
    assert app.get("/api/v1/auth/me", cookies={COOKIE_NAME: old_cookie}).status_code == 401

    password = app.post(
        "/api/v1/auth/login",
        json={"username": "anna", "password": "a-good-password"},
        headers={CLIENT_HEADER: CLIENT_HEADER_VALUE},
    )
    assert password.status_code == 200, password.text
    assert app.get("/api/v1/auth/me").json()["username"] == "anna"


def test_discovery_can_supply_all_endpoints(app, idp, monkeypatch):
    for name in (
        "CITIZENS_OIDC_AUTHORIZATION_ENDPOINT",
        "CITIZENS_OIDC_TOKEN_ENDPOINT",
        "CITIZENS_OIDC_JWKS_URI",
    ):
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()
    idp.discovery = {
        "issuer": ISSUER,
        "authorization_endpoint": AUTHORIZATION_ENDPOINT,
        "token_endpoint": TOKEN_ENDPOINT,
        "jwks_uri": JWKS_URI,
    }
    started, _ = start_login(app)
    assert urlsplit(started.headers["location"]).path == "/authorize"
