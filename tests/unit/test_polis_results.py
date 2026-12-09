# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Aggregate Polis results: strict contract, safe fetch and versioned storage."""

import json
from copy import deepcopy

import httpx
import pytest
from sqlalchemy import func, select

from citizens.db.models import Assembly, PolisResultSnapshot
from citizens.db.session import session_scope
from citizens.services import polis


def result_payload():
    return {
        "schema": "citizens.polis-results/1",
        "conversation": {"id": "conv-1", "topic": "Transport"},
        "generated_at": "2026-12-03T10:00:00Z",
        "calculation": {"status": "ready", "math_tick": 12},
        "participation": {"participants": 12, "voters": 9, "voters_in_analysis": 3},
        "votes": {"total": 20, "agree": 12, "disagree": 5, "pass": 3},
        "statements": [
            {"tid": 3, "text": "More cycle lanes.", "agree": 8, "disagree": 1, "pass": 1,
             "group_informed_consensus": 0.82},
            {"tid": 4, "text": "Later buses.", "agree": 4, "disagree": 4, "pass": 2,
             "group_informed_consensus": 0.41},
        ],
        "groups": [
            {"id": 0, "size": 3, "statements": [
                {"tid": 3, "agree": 2, "disagree": 0, "pass": 0, "representative": None},
                {"tid": 4, "agree": 1, "disagree": 1, "pass": 1, "representative": {
                    "direction": "agree", "n_success": 1, "n_trials": 2,
                    "p_success": 0.5, "p_test": 0.03, "repness": 0.7,
                    "repness_test": 0.8, "best_agree": True,
                }},
            ]},
        ],
        "consensus": {
            "agree": [{"tid": 3, "text": "More cycle lanes.", "n_success": 8,
                       "n_trials": 10, "p_success": 0.8, "p_test": 0.01}],
            "disagree": [],
        },
    }


class FakeResponse:
    def __init__(self, status_code, body=None, text="", headers=None):
        self.status_code = status_code
        self._body = body
        self.text = text if body is None else json.dumps(body)
        self.content = self.text.encode()
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def test_validates_the_actual_versioned_contract():
    result = polis.validate_results(result_payload(), "conv-1", 200)
    content = polis._result_content(result)
    assert content["schema"] == "citizens.polis-results/1"
    assert content["votes"]["pass"] == 3
    assert "pass_" not in content["votes"]
    assert content["groups"][0]["statements"][1]["representative"]["direction"] == "agree"


@pytest.mark.parametrize("value", [2, 2.449489742783178, 1.6666666666666667, -1.25, None])
def test_p_test_accepts_the_finite_z_statistic_domain_and_null(value):
    body = result_payload()
    body["groups"][0]["statements"][1]["representative"]["p_test"] = value
    body["consensus"]["agree"][0]["p_test"] = value
    result = polis.validate_results(body, "conv-1", 200)
    assert result.groups[0].statements[1].representative.p_test == value
    assert result.consensus.agree[0].p_test == value


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_p_test_rejects_non_finite_values(value):
    body = result_payload()
    body["groups"][0]["statements"][1]["representative"]["p_test"] = value
    body["consensus"]["agree"][0]["p_test"] = value
    with pytest.raises(polis.PolisError) as caught:
        polis.validate_results(body, "conv-1", 200)
    assert caught.value.permanent is True


@pytest.mark.parametrize("value", [-0.01, 1.01])
def test_p_success_remains_a_probability(value):
    body = result_payload()
    body["groups"][0]["statements"][1]["representative"]["p_success"] = value
    body["consensus"]["agree"][0]["p_success"] = value
    with pytest.raises(polis.PolisError) as caught:
        polis.validate_results(body, "conv-1", 200)
    assert caught.value.permanent is True


@pytest.mark.parametrize("mutation", [
    lambda body: body.update(schema="citizens.polis-results/2"),
    lambda body: body.update(unexpected=True),
    lambda body: body["conversation"].update(id="somebody-else"),
    lambda body: body["votes"].update(total=999),
    lambda body: body["statements"][0].update(tid=4),
    lambda body: body["consensus"]["agree"][0].update(tid=99),
    lambda body: body["groups"][0]["statements"].pop(),
    lambda body: body["statements"][0].update(pid=101),
])
def test_invalid_or_non_aggregate_payloads_are_permanent(mutation):
    body = result_payload()
    mutation(body)
    with pytest.raises(polis.PolisError) as caught:
        polis.validate_results(body, "conv-1", 200)
    assert caught.value.permanent is True


def test_not_ready_is_accepted_only_with_202_and_empty_math():
    body = result_payload()
    body["generated_at"] = "2026-12-03T10:01:00Z"
    body["calculation"] = {"status": "not_ready", "math_tick": None}
    body["groups"] = []
    body["consensus"] = {"agree": [], "disagree": []}
    body["participation"]["voters_in_analysis"] = 0
    for statement in body["statements"]:
        statement["group_informed_consensus"] = None
    assert polis.validate_results(body, "conv-1", 202).calculation.status == "not_ready"
    with pytest.raises(polis.PolisError):
        polis.validate_results(body, "conv-1", 200)
    body["groups"] = result_payload()["groups"]
    with pytest.raises(polis.PolisError):
        polis.validate_results(body, "conv-1", 202)


def test_fetch_authenticates_escapes_the_id_and_classifies_errors(monkeypatch):
    seen = {}

    def fake_get(url, headers=None, timeout=None):
        seen["url"] = url
        seen["key"] = headers["Authorization"]
        return FakeResponse(200, result_payload())

    monkeypatch.setattr(polis.httpx, "get", fake_get)
    result = polis.fetch_results("https://polis.example/root/", "secret", "conv-1")
    assert result.conversation.topic == "Transport"
    assert seen == {
        "url": "https://polis.example/root/api/v3/citizens/results/conv-1",
        "key": "Bearer secret",
    }
    special = result_payload()
    special["conversation"]["id"] = "conv/1"

    def escaped(url, **kwargs):
        seen["url"] = url
        return FakeResponse(200, special)

    monkeypatch.setattr(polis.httpx, "get", escaped)
    polis.fetch_results("https://polis.example", "secret", "conv/1")
    assert seen["url"].endswith("/conv%2F1")

    monkeypatch.setattr(polis.httpx, "get", lambda *a, **k: FakeResponse(404, text="missing"))
    with pytest.raises(polis.PolisError) as caught:
        polis.fetch_results("https://polis.example", "secret", "conv-1")
    assert caught.value.permanent and caught.value.status == 404

    monkeypatch.setattr(
        polis.httpx, "get", lambda *a, **k: FakeResponse(429, text="wait", headers={"retry-after": "30"})
    )
    with pytest.raises(polis.PolisError) as caught:
        polis.fetch_results("https://polis.example", "secret", "conv-1")
    assert not caught.value.permanent and caught.value.retry_after == 30

    def unreachable(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(polis.httpx, "get", unreachable)
    with pytest.raises(polis.PolisError) as caught:
        polis.fetch_results("https://polis.example", "secret", "conv-1")
    assert not caught.value.permanent


@pytest.mark.parametrize("url", [
    "", "file:///tmp/results", "https://user:pass@polis.example", "https://polis.example/?next=/x",
])
def test_unsafe_or_invalid_instance_urls_never_reach_http(url, monkeypatch):
    called = False
    monkeypatch.setattr(polis.httpx, "get", lambda *a, **k: called)
    with pytest.raises(polis.PolisError) as caught:
        polis.fetch_results(url, "secret", "conv-1")
    assert caught.value.permanent
    assert called is False


def test_unchanged_results_reuse_a_snapshot_and_changed_results_create_one(database):
    with session_scope() as session:
        assembly = Assembly(name="Transport", created_by="tester", polis_conversation_id="conv-1")
        session.add(assembly)
        session.flush()
        first, created = polis.store_result_snapshot(
            session, assembly, polis.validate_results(result_payload(), "conv-1", 200)
        )
        assert created is True
        first_id = first.id

        same = deepcopy(result_payload())
        same["generated_at"] = "2026-12-03T11:00:00Z"
        repeated, created = polis.store_result_snapshot(
            session, assembly, polis.validate_results(same, "conv-1", 200)
        )
        assert created is False and repeated.id == first_id
        assert session.execute(select(func.count()).select_from(PolisResultSnapshot)).scalar_one() == 1

        changed_body = deepcopy(same)
        changed_body["votes"] = {"total": 21, "agree": 13, "disagree": 5, "pass": 3}
        changed_body["calculation"]["math_tick"] = 13
        changed, created = polis.store_result_snapshot(
            session, assembly, polis.validate_results(changed_body, "conv-1", 200)
        )
        assert created is True and changed.id != first_id
        assert session.execute(select(func.count()).select_from(PolisResultSnapshot)).scalar_one() == 2
        assert polis.latest_snapshot(session, assembly.id, ready_only=True).id == changed.id
        selected = polis.report_results(session, assembly, snapshot_id=first_id)
        assert selected["selected_snapshot_id"] == first_id
        assert selected["result"]["calculation"]["math_tick"] == 12
        assert len(selected["available_snapshots"]) == 2
        with pytest.raises(polis.SnapshotNotFound):
            polis.report_results(session, assembly, snapshot_id="not-this-assembly")


def test_pull_handler_commits_before_network(database, monkeypatch, writer_slot_probe):
    from citizens.jobs.handlers import handle_pull_polis

    with session_scope() as session:
        assembly = Assembly(name="Transport", created_by="tester", polis_conversation_id="conv-1")
        session.add(assembly)
        session.flush()
        assembly_id = assembly.id

    class Store:
        def get_value(self, key):
            return {
                "polis_url": "https://polis.example", "polis_api_key": "secret",
            }.get(key, "")

    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())

    def checked_fetch(base, key, conversation_id):
        writer_slot_probe()
        return polis.validate_results(result_payload(), conversation_id, 200)

    monkeypatch.setattr(polis, "fetch_results", checked_fetch)
    with session_scope() as session:
        handle_pull_polis(session, {"assembly_id": assembly_id})
    with session_scope() as session:
        assert session.execute(select(func.count()).select_from(PolisResultSnapshot)).scalar_one() == 1
