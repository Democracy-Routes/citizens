# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organizer refresh action, snapshot selection and explicit republication."""

import re
from copy import deepcopy
from pathlib import Path

from alembic import command
from alembic.config import Config

from citizens.db.models import Assembly, PolisResultSnapshot
from citizens.db.session import session_scope, sqlite_url
from citizens.services import lifecycle, polis
from tests.unit.test_polis_results import result_payload


def _assembly(client):
    created = client.post(
        "/api/v1/assemblies",
        json={"name": "TEST Polis results", "default_table_count": 1,
              "rounds": [{"title": "R1", "question": "Q", "duration_minutes": 10}]},
    )
    assert created.status_code == 201
    return created.json()


def _conversation(assembly_id):
    with session_scope() as session:
        assembly = session.get(Assembly, assembly_id)
        assembly.polis_conversation_id = "conv-1"


def _store_snapshot(assembly_id, body):
    with session_scope() as session:
        assembly = session.get(Assembly, assembly_id)
        from citizens.services import polis_cycles as cycles_svc

        cycle = cycles_svc.active(session, assembly)
        snapshot, _ = polis.store_result_snapshot(
            session, assembly, polis.validate_results(body, "conv-1", 200), cycle
        )
        return snapshot.id


def test_refresh_is_queued_once_exposes_state_and_stays_owner_only(client, monkeypatch):
    assembly = _assembly(client)
    url = f"/api/v1/assemblies/{assembly['id']}/seeds"
    monkeypatch.setattr("citizens.services.provider_config.polis_ready_cached", lambda: False)
    assert client.post(f"{url}/results/refresh").status_code == 409
    monkeypatch.setattr("citizens.services.provider_config.polis_ready_cached", lambda: True)
    assert client.post(f"{url}/results/refresh").status_code == 409

    _conversation(assembly["id"])
    from threading import Event

    gate = Event()

    class Store:
        def get_value(self, key):
            return {"polis_url": "https://polis.example", "polis_api_key": "secret"}.get(key, "")

    def slow_fetch(base, key, conversation_id):
        gate.wait(2)
        return polis.validate_results(result_payload(), conversation_id, 200)

    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())
    monkeypatch.setattr(polis, "fetch_results", slow_fetch)
    queued = client.post(f"{url}/results/refresh").json()
    assert queued["queued"] is True and queued["cycle_id"]
    assert client.post(f"{url}/results/refresh").json() == {"queued": False}
    gate.set()
    listing = client.get(url).json()
    assert listing["polis"]["results"]["latest"] is None
    assert listing["polis"]["results"]["job"]["state"] in ("QUEUED", "RUNNING", "RETRY", "FAILED")

    snapshot_id = _store_snapshot(assembly["id"], result_payload())
    latest = client.get(url).json()["polis"]["results"]["latest"]
    assert latest["snapshot"]["id"] == snapshot_id
    assert latest["result"]["participation"]["voters"] == 9
    assert client.post(
        f"{url}/results/refresh", headers={"X-Test-User": "someone-else"}
    ).status_code == 404


def test_selected_snapshot_reaches_reports_without_mutating_the_frozen_version(client):
    assembly = _assembly(client)
    _conversation(assembly["id"])
    first_id = _store_snapshot(assembly["id"], result_payload())
    assert client.post(f"/api/v1/assemblies/{assembly['id']}/close").status_code == 200

    with session_scope() as session:
        frozen = lifecycle.frozen_report(session.get(Assembly, assembly["id"]))
        assert frozen["polis_results"]["selected_snapshot_id"] == first_id
        original_json = session.get(Assembly, assembly["id"]).final_report_json

    changed = deepcopy(result_payload())
    changed["generated_at"] = "2026-12-03T12:00:00Z"
    changed["calculation"]["math_tick"] = 99
    changed["votes"] = {"total": 21, "agree": 13, "disagree": 5, "pass": 3}
    second_id = _store_snapshot(assembly["id"], changed)
    with session_scope() as session:
        # A pull creates a selectable version, never a new frozen/public report.
        assert session.get(Assembly, assembly["id"]).final_report_json == original_json

    base = f"/api/v1/assemblies/{assembly['id']}/report"
    current = client.get(base).json()
    assert current["polis_results"]["selected_snapshot_id"] == second_id
    selected = client.get(base, params={"polis_snapshot_id": first_id}).json()
    assert selected["polis_results"]["selected_snapshot_id"] == first_id
    assert client.get(base, params={"polis_snapshot_id": "unknown"}).status_code == 404
    markdown = client.get(f"{base}.md", params={"polis_snapshot_id": first_id})
    assert markdown.status_code == 200
    assert "Wider public vote (Polis)" in markdown.text
    assert "More cycle lanes." in markdown.text
    assert "Group 1" in markdown.text
    assert "version 12" in markdown.text
    pdf = client.get(f"{base}.pdf", params={"polis_snapshot_id": second_id})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # Republishing the selected version remains a separate, explicit action.
    refreshed = client.post(f"{base}/refresh", params={"polis_snapshot_id": first_id})
    assert refreshed.status_code == 200
    with session_scope() as session:
        frozen = lifecycle.frozen_report(session.get(Assembly, assembly["id"]))
        assert frozen["polis_results"]["selected_snapshot_id"] == first_id
        assert frozen["polis_results"]["result"]["calculation"]["math_tick"] == 12


def test_a_published_interim_report_stays_on_its_selected_snapshot(client):
    assembly = _assembly(client)
    _conversation(assembly["id"])
    first_id = _store_snapshot(assembly["id"], result_payload())
    publish = client.post(
        f"/api/v1/assemblies/{assembly['id']}/report/publish",
        params={"polis_snapshot_id": first_id},
    )
    assert publish.status_code == 200
    token = re.search(r"#/join/(.+)$", assembly["invites"][0]["url"]).group(1)
    joined = client.post(
        "/api/v1/public/join", json={"token": token}, headers={"X-Forwarded-For": "10.9.9.8"}
    ).json()
    headers = {"Authorization": f"Bearer {joined['session_token']}"}

    changed = deepcopy(result_payload())
    changed["generated_at"] = "2026-12-03T12:00:00Z"
    changed["calculation"]["math_tick"] = 99
    changed["votes"] = {"total": 21, "agree": 13, "disagree": 5, "pass": 3}
    _store_snapshot(assembly["id"], changed)
    public = client.get("/api/v1/public/recorder/report", headers=headers).json()
    assert public["polis_results"]["selected_snapshot_id"] == first_id
    assert public["polis_results"]["result"]["calculation"]["math_tick"] == 12

    # Publishing again is an explicit choice and advances the pinned version.
    assert client.post(f"/api/v1/assemblies/{assembly['id']}/report/publish").status_code == 200
    public = client.get("/api/v1/public/recorder/report", headers=headers).json()
    assert public["polis_results"]["result"]["calculation"]["math_tick"] == 99


def test_migration_0045_round_trips(database):
    cfg = Config()
    cfg.set_main_option("script_location", str(Path("citizens/db/migrations").resolve()))
    path = database.app_persistent_storage / "citizens.db"
    cfg.set_main_option("sqlalchemy.url", sqlite_url(path))

    def tables():
        import sqlite3

        with sqlite3.connect(path) as db:
            return {row[0] for row in db.execute("select name from sqlite_master where type='table'")}

    assert "polis_result_snapshots" in tables()
    command.downgrade(cfg, "0044")
    assert "polis_result_snapshots" not in tables()
    command.upgrade(cfg, "head")
    assert "polis_result_snapshots" in tables()
    with session_scope() as session:
        assembly = Assembly(name="After 45", created_by="tester", polis_conversation_id="conv-1")
        session.add(assembly)
        session.flush()
        polis.store_result_snapshot(
            session, assembly, polis.validate_results(result_payload(), "conv-1", 200)
        )
    with session_scope() as session:
        assert session.query(PolisResultSnapshot).one().assembly.name == "After 45"
