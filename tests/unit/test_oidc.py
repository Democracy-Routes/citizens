# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later

import httpx
import pytest

from citizens.config import get_settings
from citizens.security import oidc

ISSUER = "https://idp.example.org"
ENDPOINTS = {
    "CITIZENS_OIDC_AUTHORIZATION_ENDPOINT": "https://idp.example.org/authorize",
    "CITIZENS_OIDC_TOKEN_ENDPOINT": "https://idp.example.org/token",
    "CITIZENS_OIDC_JWKS_URI": "https://idp.example.org/jwks",
}
@pytest.fixture
def oidc_env(monkeypatch):
    monkeypatch.setenv("CITIZENS_MODE", "standalone")
    monkeypatch.setenv("APP_SECRET", "unit-secret")
    monkeypatch.setenv("CITIZENS_PUBLIC_URL", "https://citizens.example.org")
    monkeypatch.setenv("CITIZENS_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("CITIZENS_OIDC_CLIENT_ID", "citizens-client")
    monkeypatch.setenv("CITIZENS_OIDC_CLIENT_SECRET", "")
    monkeypatch.setenv("CITIZENS_OIDC_DISCOVERY_URL", "")
    monkeypatch.setenv("CITIZENS_OIDC_SCOPES", "openid")
    for name, value in ENDPOINTS.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def test_explicit_configuration_is_valid(oidc_env):
    assert oidc_env.oidc_problems() == []
    assert oidc_env.oidc_enabled()
    assert oidc.metadata().authorization_endpoint == ENDPOINTS["CITIZENS_OIDC_AUTHORIZATION_ENDPOINT"]


@pytest.mark.parametrize("name", ("CITIZENS_OIDC_ISSUER", "CITIZENS_OIDC_CLIENT_ID"))
def test_required_configuration(oidc_env, monkeypatch, name):
    monkeypatch.setenv(name, "")
    get_settings.cache_clear()
    assert name in get_settings().oidc_problems()[0]
    assert not get_settings().oidc_enabled()


def test_explicit_endpoints_are_all_or_none(oidc_env, monkeypatch):
    monkeypatch.setenv("CITIZENS_OIDC_JWKS_URI", "")
    get_settings.cache_clear()
    assert any("must be set together" in problem for problem in get_settings().oidc_problems())
    assert not get_settings().oidc_enabled()


def test_remote_plain_http_and_missing_openid_scope_are_refused(oidc_env, monkeypatch):
    monkeypatch.setenv("CITIZENS_OIDC_ISSUER", "http://idp.example.org")
    monkeypatch.setenv("CITIZENS_OIDC_SCOPES", "profile email")
    get_settings.cache_clear()
    problems = get_settings().oidc_problems()
    assert any("HTTPS URL" in problem for problem in problems)
    assert any("must include openid" in problem for problem in problems)


def test_nextcloud_ignores_oidc_environment(oidc_env, monkeypatch):
    monkeypatch.setenv("CITIZENS_MODE", "nextcloud")
    get_settings.cache_clear()
    assert get_settings().oidc_problems() == []
    assert not get_settings().oidc_enabled()


def test_discovery_validates_the_issuer(oidc_env, monkeypatch):
    for name in ENDPOINTS:
        monkeypatch.setenv(name, "")
    get_settings.cache_clear()
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={
            "issuer": ISSUER,
            "authorization_endpoint": ENDPOINTS["CITIZENS_OIDC_AUTHORIZATION_ENDPOINT"],
            "token_endpoint": ENDPOINTS["CITIZENS_OIDC_TOKEN_ENDPOINT"],
            "jwks_uri": ENDPOINTS["CITIZENS_OIDC_JWKS_URI"],
        })

    monkeypatch.setattr(oidc.httpx, "get", get)
    assert oidc.metadata().jwks_uri == ENDPOINTS["CITIZENS_OIDC_JWKS_URI"]
    assert calls == [ISSUER + "/.well-known/openid-configuration"]

    monkeypatch.setattr(oidc.httpx, "get", lambda *args, **kwargs: httpx.Response(200, json={
        "issuer": "https://attacker.example",
        "authorization_endpoint": ENDPOINTS["CITIZENS_OIDC_AUTHORIZATION_ENDPOINT"],
        "token_endpoint": ENDPOINTS["CITIZENS_OIDC_TOKEN_ENDPOINT"],
        "jwks_uri": ENDPOINTS["CITIZENS_OIDC_JWKS_URI"],
    }))
    with pytest.raises(oidc.OIDCError, match="discovery_issuer_mismatch"):
        oidc.metadata()


def _transaction() -> oidc.Transaction:
    return oidc.Transaction(
        state="state-value",
        nonce="nonce-value",
        verifier="verifier-value",
        next_path="/organizer?view=home",
        issued_at=1_000_000,
    )


def test_transaction_signature_and_expiry(oidc_env):
    sealed = oidc.seal_transaction(_transaction())
    assert oidc.read_transaction(sealed, now=1_000_010) == _transaction()
    assert oidc.read_transaction(sealed, now=1_000_000 + oidc.TRANSACTION_TTL_SECONDS + 1) is None
    assert oidc.read_transaction(sealed, now=999_999) is None
    assert oidc.read_transaction(sealed[:-1] + ("A" if sealed[-1] != "A" else "B")) is None
    assert oidc.read_transaction(None) is None


@pytest.mark.parametrize("target", [
    "https://attacker.example/steal",
    "//attacker.example/steal",
    "/\\attacker.example",
    "javascript:alert(1)",
    "relative/path",
])
def test_unsafe_return_paths_become_local_root(target):
    assert oidc.safe_next(target) == "/"


def test_local_return_path_is_preserved():
    assert oidc.safe_next("/organizer?view=home#details") == "/organizer?view=home#details"
