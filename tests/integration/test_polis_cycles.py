# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repeated Polis/Citizens cycles, legacy backfill and ownership checks."""

import json
import time
from copy import deepcopy
from pathlib import Path

from alembic import command
from alembic.config import Config

from citizens.db.models import (
    Assembly,
    Finding,
    PolisCycle,
    PolisResultSnapshot,
    Round,
    StatementSeed,
)
from citizens.db.session import session_scope, sqlite_url
from citizens.jobs.handlers import handle_pull_polis, handle_push_polis
from citizens.services import lifecycle, polis, polis_cycles
from citizens.services import seeds as seeds_svc
from tests.unit.test_polis_results import result_payload


class Store:
    def get_value(self, key):
        return {"polis_url": "https://polis.example", "polis_api_key": "secret"}.get(key, "")


class Response:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body)
        self.content = self.text.encode()
        self.headers = {}

    def json(self):
        return self._body


def _assembly(client):
    made = client.post("/api/v1/assemblies", json={
        "name": "Same assembly name", "default_table_count": 1,
        "rounds": [{"title": "R1", "question": "Q", "duration_minutes": 10}],
    }).json()
    return made


def _wait(client, assembly_id, predicate, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        listing = client.get(f"/api/v1/assemblies/{assembly_id}/polis/cycles").json()
        if predicate(listing):
            return listing
        time.sleep(0.1)
    raise AssertionError(f"timed out: {listing}")


def test_citizens_polis_citizens_cycles_keep_sends_results_and_frozen_reports_separate(
    database, monkeypatch
):
    conversations = {}
    pushes = []

    def post(url, headers=None, json=None, timeout=None):
        cycle_id = json["cycle_id"]
        created = cycle_id not in conversations
        conversation_id = conversations.setdefault(cycle_id, f"conv-{len(conversations) + 1}")
        pushes.append(json)
        return Response(200, {
            "conversation_id": conversation_id, "cycle_id": cycle_id, "created": created,
            "url": f"https://polis.example/{conversation_id}",
            "moderation_url": f"https://polis.example/m/{conversation_id}",
            "report_url": f"https://polis.example/report/{conversation_id}",
            "statements": {"added": len(json["statements"]), "skipped_duplicate": 0,
                           "failed": 0, "results": [
                               {"position": row["position"], "status": "success", "tid": 0}
                               for row in json["statements"]
                           ]},
        })

    def get(url, headers=None, timeout=None):
        conversation_id = url.rsplit("/", 1)[1]
        body = deepcopy(result_payload())
        body["conversation"]["id"] = conversation_id
        return Response(200, body)

    monkeypatch.setattr(polis.httpx, "post", post)
    monkeypatch.setattr(polis.httpx, "get", get)
    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())

    with session_scope() as session:
        assembly = Assembly(name="Same assembly name", created_by="tester")
        session.add(assembly)
        session.flush()
        round_ = Round(assembly_id=assembly.id, position=1, title="R1", question="Q")
        session.add(round_)
        session.flush()
        session.add(StatementSeed(
            assembly_id=assembly.id, text="Approved statement", source_text="Approved statement",
            status="APPROVED", position=1,
        ))
        session.add(Finding(
            assembly_id=assembly.id, round_id=round_.id, scope="table", type="proposal",
            title="Approved finding", summary="Allowed", status="APPROVED",
        ))
        session.add(Finding(
            assembly_id=assembly.id, round_id=round_.id, scope="table", type="proposal",
            title="Draft finding", summary="Never statement source", status="DRAFT",
        ))
        assembly_id = assembly.id

    with session_scope() as session:
        assembly = session.get(Assembly, assembly_id)
        first = polis_cycles.active(session, assembly, create=True)
        handle_push_polis(session, {"assembly_id": assembly_id, "cycle_id": first.id})
        first_id = first.id
        seed = session.query(StatementSeed).filter_by(assembly_id=assembly_id).one()
        assert seed.polis_cycle_id == first_id and seed.polis_conversation_id == "conv-1"
        assert [f.title for f in seeds_svc.source_findings(session, assembly)] == ["Approved finding"]
        handle_pull_polis(session, {"assembly_id": assembly_id, "cycle_id": first_id})
        first_snapshot = session.query(PolisResultSnapshot).filter_by(cycle_id=first_id).one()
        assert first.result_snapshot_id == first_snapshot.id
        # Same cycle retry reuses Polis conversation and deduplicates the result.
        handle_push_polis(session, {"assembly_id": assembly_id, "cycle_id": first_id})
        handle_pull_polis(session, {"assembly_id": assembly_id, "cycle_id": first_id})
        assert session.query(PolisResultSnapshot).filter_by(cycle_id=first_id).count() == 1
        frozen = lifecycle.snapshot_final_report(session, assembly)
        frozen_json = assembly.final_report_json
        assert frozen["polis_results"]["cycle_id"] == first_id

        second = polis_cycles.start_cycle(session, assembly)
        second_id = second.id
        handle_push_polis(session, {
            "assembly_id": assembly_id, "cycle_id": second_id, "start_only": True,
        })
        assert second.conversation_id == "conv-2" and second.origin == "CITIZENS"
        handle_pull_polis(session, {"assembly_id": assembly_id, "cycle_id": second_id})
        assert polis.results_state(session, assembly)["latest"]["snapshot"]["id"] == second.result_snapshot_id
        assert assembly.final_report_json == frozen_json
        pinned = polis.report_results(session, assembly, snapshot_id=first_snapshot.id)
        assert pinned["cycle_id"] == first_id

        polis_cycles.select_cycle(session, assembly, first_id)
        assert polis.results_state(session, assembly)["cycle_id"] == first_id
        assert assembly.polis_conversation_id == "conv-1"
    assert pushes[0]["cycle_id"] != pushes[-1]["cycle_id"]
    assert pushes[-1]["statements"] == []
    assert len({push["cycle_id"] for push in pushes}) == 2


def test_attach_wrong_owner_and_start_before_assembly(client, monkeypatch):
    monkeypatch.setattr("citizens.services.provider_config.polis_ready_cached", lambda: True)
    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())
    monkeypatch.setattr(polis.httpx, "get", lambda *a, **k: Response(404, {"error": "not found"}))
    assembly = _assembly(client)
    base = f"/api/v1/assemblies/{assembly['id']}/polis/cycles"

    attached = client.post(base + "/attach", json={"conversation_id": "other-owner"})
    assert attached.status_code == 202
    cycle_id = attached.json()["cycle"]["id"]
    listing = _wait(client, assembly["id"], lambda state: state["cycles"][0]["status"] == "FAILED")
    assert listing["cycles"][0]["origin"] == "POLIS"
    assert client.post(base + "/attach", json={"conversation_id": "other-owner"}).status_code == 202
    assert len(client.get(base).json()["cycles"]) == 1
    assert client.post(base + "/select", json={"cycle_id": cycle_id}).status_code == 200
    assert client.post(base + "/attach", json={"conversation_id": "bad/id"}).status_code == 409
    assert client.post(base + "/attach", headers={"X-Test-User": "other"}, json={
        "conversation_id": "another",
    }).status_code == 404

    def start_response(url, headers=None, json=None, timeout=None):
        return Response(200, {
            "conversation_id": "new-before-assembly", "cycle_id": json["cycle_id"], "created": True,
            "url": "https://polis.example/new-before-assembly", "moderation_url": None,
            "report_url": None, "statements": {"results": []},
        })

    monkeypatch.setattr(polis.httpx, "post", start_response)
    started = client.post(base + "/start")
    assert started.status_code == 202
    new_id = started.json()["cycle"]["id"]
    listing = _wait(
        client, assembly["id"],
        lambda state: any(c["id"] == new_id and c["status"] == "ACTIVE" for c in state["cycles"]),
    )
    assert len(listing["cycles"]) == 2
    assert listing["active_cycle_id"] == new_id


def test_briefing_preview_is_read_only_and_action_creates_one_draft_round(client, monkeypatch):
    assembly = _assembly(client)
    with session_scope() as session:
        row = session.get(Assembly, assembly["id"])
        cycle, created = polis_cycles.attach_cycle(session, row, "conv-1")
        assert created is True and cycle.origin == "POLIS"
        cycle.status = "ACTIVE"
        snapshot, _ = polis.store_result_snapshot(
            session, row, polis.validate_results(result_payload(), "conv-1", 200), cycle
        )
        polis_cycles.mark_pull_result(session, cycle, snapshot)
        cycle_id = cycle.id
        before = len(row.rounds)
    base = f"/api/v1/assemblies/{assembly['id']}/polis/cycles/{cycle_id}/briefing"
    preview = client.get(base)
    assert preview.status_code == 200
    assert "More cycle lanes." in preview.json()["question"]
    assert "What should the assembly carry forward" in preview.json()["question"]
    with session_scope() as session:
        assert len(session.get(Assembly, assembly["id"]).rounds) == before

    created = client.post(base)
    assert created.status_code == 201
    assert created.json()["round"]["status"] == "NOT_STARTED"
    assert created.json()["cycle"]["round_id"] == created.json()["round"]["id"]
    assert client.post(base).status_code == 409
    with session_scope() as session:
        assert len(session.get(Assembly, assembly["id"]).rounds) == before + 1

    # Polis → Citizens briefing → Polis: the later statement send remains on
    # the attached cycle, and only an approved seed is eligible.
    def send_back(url, headers=None, json=None, timeout=None):
        assert json["cycle_id"] == cycle_id
        assert [row["statement"] for row in json["statements"]] == ["Approved after briefing"]
        return Response(200, {
            "conversation_id": "conv-1", "cycle_id": cycle_id, "created": False,
            "url": "https://polis.example/conv-1", "moderation_url": None, "report_url": None,
            "statements": {"results": [{"position": 1, "status": "success", "tid": 7}]},
        })

    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())
    monkeypatch.setattr(polis.httpx, "post", send_back)
    with session_scope() as session:
        session.add(StatementSeed(
            assembly_id=assembly["id"], text="Approved after briefing",
            source_text="Approved after briefing", status="APPROVED", position=1,
        ))
        session.add(StatementSeed(
            assembly_id=assembly["id"], text="Draft never sent", source_text="Draft never sent",
            status="DRAFT", position=2,
        ))
    with session_scope() as session:
        handle_push_polis(session, {"assembly_id": assembly["id"], "cycle_id": cycle_id})
        sent = session.query(StatementSeed).filter_by(text="Approved after briefing").one()
        draft = session.query(StatementSeed).filter_by(text="Draft never sent").one()
        assert sent.polis_cycle_id == cycle_id and sent.polis_tid == 7
        assert draft.polis_cycle_id is None and draft.polis_tid is None


def test_migration_0046_backfills_legacy_cycle_and_links(database):
    with session_scope() as session:
        assembly = Assembly(
            name="Legacy", created_by="tester", polis_conversation_id="legacy-conv",
            polis_url="https://polis.example/legacy-conv",
            polis_moderation_url="https://polis.example/m/legacy-conv",
            polis_report_url="https://polis.example/report/r1",
        )
        session.add(assembly)
        session.flush()
        session.add(StatementSeed(
            assembly_id=assembly.id, text="Sent", source_text="Sent",
            polis_conversation_id="legacy-conv",
        ))
        legacy_result = deepcopy(result_payload())
        legacy_result["conversation"]["id"] = "legacy-conv"
        result = polis.validate_results(legacy_result, "legacy-conv", 200)
        polis.store_result_snapshot(session, assembly, result)
        assembly_id = assembly.id

    cfg = Config()
    cfg.set_main_option("script_location", str(Path("citizens/db/migrations").resolve()))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(database.app_persistent_storage / "citizens.db"))
    command.downgrade(cfg, "0045")
    command.upgrade(cfg, "head")

    with session_scope() as session:
        assembly = session.get(Assembly, assembly_id)
        cycle = session.query(PolisCycle).filter_by(assembly_id=assembly_id).one()
        assert cycle.conversation_id == "legacy-conv"
        assert cycle.origin == "CITIZENS" and cycle.direction == "BIDIRECTIONAL"
        assert cycle.polis_url == assembly.polis_url
        assert assembly.active_polis_cycle_id == cycle.id
        assert session.query(StatementSeed).one().polis_cycle_id == cycle.id
        snapshot = session.query(PolisResultSnapshot).one()
        assert snapshot.cycle_id == cycle.id and cycle.result_snapshot_id == snapshot.id
        assert polis.results_state(session, assembly)["latest"]["snapshot"]["id"] == snapshot.id

    command.downgrade(cfg, "0045")
    # The current ORM quite correctly cannot query columns that the downgraded
    # schema no longer has; inspect the legacy field through SQLite itself.
    import sqlite3

    with sqlite3.connect(database.app_persistent_storage / "citizens.db") as db:
        assert db.execute(
            "select polis_conversation_id from assemblies where id = ?", (assembly_id,)
        ).fetchone()[0] == "legacy-conv"
    command.upgrade(cfg, "head")
