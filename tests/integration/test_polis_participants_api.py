# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Consented Polis participant links and safe table assignment integration."""

import json
import sqlite3
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from alembic import command
from alembic.config import Config

from citizens.db.models import (
    AppJob,
    Assembly,
    Participant,
    ParticipantSession,
    PolisCycle,
    PolisParticipantLink,
    PolisTablePlan,
    Recording,
    Round,
    TableAssignment,
)
from citizens.db.models.base import utcnow
from citizens.db.session import session_scope, sqlite_url
from citizens.security.invite_vault import decrypt_token
from citizens.security.recorder_tokens import hash_token
from citizens.services import polis, polis_cycles, polis_participants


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


def _assembly(client, count=3):
    made = client.post("/api/v1/assemblies", json={
        "name": "TEST Linked tables", "default_table_count": 2,
        "rounds": [{"title": "R1", "question": "Q", "duration_minutes": 10}],
    }).json()
    people = client.post(f"/api/v1/assemblies/{made['id']}/participants", json={
        "participants": [{"label": f"P{i}", "name": f"Person {i}"} for i in range(1, count + 1)],
    }).json()
    with session_scope() as session:
        assembly = session.get(Assembly, made["id"])
        cycle = polis_cycles.start_cycle(session, assembly)
        cycle.conversation_id = "conv-1"
        cycle.polis_url = "https://polis.example/conv-1"
        cycle.status = "ACTIVE"
        polis_cycles.select_cycle(session, assembly, cycle.id)
        cycle_id = cycle.id
    return made, [p["id"] for p in people], cycle_id


def _wait_job(client, assembly_id, state="SUCCEEDED"):
    deadline = time.time() + 10
    while time.time() < deadline:
        with session_scope() as session:
            rows = session.query(AppJob).filter_by(type="PULL_POLIS_CLUSTERS").all()
        if rows and rows[-1].state == state:
            return
        if rows and rows[-1].state == "FAILED":
            raise AssertionError(rows[-1].last_error)
        time.sleep(0.1)
    raise AssertionError(f"job did not settle: {[row.state for row in rows]}")


def test_links_require_consent_are_random_revocable_and_owner_only(client):
    assembly, people, cycle_id = _assembly(client)
    base = f"/api/v1/assemblies/{assembly['id']}/polis/cycles/{cycle_id}/participants"
    assert client.post(f"{base}/{people[0]}/link", json={"consent": False}).status_code == 409
    issued = client.post(f"{base}/{people[0]}/link", json={"consent": True})
    assert issued.status_code == 201 and issued.json()["created"] is True
    url = issued.json()["url"]
    xid = parse_qs(urlsplit(url).query)["xid"][0]
    assert len(xid) >= 40
    repeated = client.post(f"{base}/{people[0]}/link", json={"consent": True})
    assert repeated.json()["created"] is False and repeated.json()["url"] == url

    with session_scope() as session:
        link = session.query(PolisParticipantLink).one()
        assert link.xid_hash == hash_token(xid)
        assert decrypt_token(link.xid_encrypted) == xid
        assert xid not in str(link.__dict__)
    assert client.post(
        f"{base}/{people[0]}/link", headers={"X-Test-User": "other"}, json={"consent": True}
    ).status_code == 404

    assert client.delete(f"{base}/{people[0]}/link").status_code == 204
    with session_scope() as session:
        link = session.query(PolisParticipantLink).one()
        assert link.revoked_at is not None and link.xid_encrypted == ""
    reissued = client.post(f"{base}/{people[0]}/link", json={"consent": True}).json()
    assert reissued["created"] is True and reissued["url"] != url

    # A participant may opt in through their own bearer instead. The third
    # person remains unlinked and can still use the ordinary anonymous poll.
    with session_scope() as session:
        session.add(ParticipantSession(
            participant_id=people[1], assembly_id=assembly["id"],
            token_hash=hash_token("participant-bearer"), expires_at=utcnow() + timedelta(days=1),
        ))
    own = client.post("/api/v1/public/participant/polis-link", headers={
        "Authorization": "Bearer participant-bearer",
    }, json={"cycle_id": cycle_id, "consent": True})
    assert own.status_code == 201 and own.json()["link"]["consent_method"] == "PARTICIPANT"
    listing = client.get(base).json()["participants"]
    assert listing[2]["link"] is None
    assert client.get(base, headers={"X-Test-User": "other"}).status_code == 404


def test_mapping_refresh_is_idempotent_preserves_not_ready_and_feeds_safe_previews(
    client, monkeypatch
):
    assembly, people, cycle_id = _assembly(client)
    monkeypatch.setattr("citizens.services.provider_config.polis_ready_cached", lambda: True)
    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())
    base = f"/api/v1/assemblies/{assembly['id']}/polis"
    xids = []
    for person in people[:2]:
        result = client.post(
            f"{base}/cycles/{cycle_id}/participants/{person}/link", json={"consent": True}
        ).json()
        xids.append(parse_qs(urlsplit(result["url"]).query)["xid"][0])

    response = {
        "schema": "citizens.polis-clusters/1", "conversation_id": "conv-1", "cycle_id": cycle_id,
        "calculation": {"status": "ready", "math_tick": 8},
        "assignments": [{"xid": xids[0], "group_id": 0}],
        # Unknown xids are ignored; the second consented voter is ungrouped.
        "ungrouped": [xids[1], "unknown-xid"],
    }
    monkeypatch.setattr(
        polis.httpx, "get",
        lambda *a, **k: Response(202 if response["calculation"]["status"] == "not_ready" else 200, response),
    )
    refresh = f"{base}/cycles/{cycle_id}/participants/refresh"
    assert client.post(refresh).json()["queued"] is True
    _wait_job(client, assembly["id"])
    rows = client.get(f"{base}/cycles/{cycle_id}/participants").json()["participants"]
    assert rows[0]["link"]["mapping_state"] == "MAPPED" and rows[0]["link"]["group_id"] == 0
    assert rows[1]["link"]["mapping_state"] == "UNGROUPED"
    assert rows[2]["link"] is None
    assert client.post(refresh).json()["queued"] is True
    _wait_job(client, assembly["id"])
    with session_scope() as session:
        assert session.query(PolisParticipantLink).count() == 2

    # A 202 is not an error and does not erase a previously good mapping.
    response["calculation"] = {"status": "not_ready", "math_tick": None}
    response["assignments"] = []
    response["ungrouped"] = []
    client.post(refresh)
    _wait_job(client, assembly["id"])
    refreshed_rows = client.get(f"{base}/cycles/{cycle_id}/participants").json()["participants"]
    assert refreshed_rows[0]["link"]["group_id"] == 0

    with session_scope() as session:
        round_id = session.get(Assembly, assembly["id"]).rounds[0].id
    preview_url = f"{base}/cycles/{cycle_id}/table-preview"
    mixed = client.post(preview_url, json={"round_id": round_id, "mode": "mixed", "table_size": 2})
    assert mixed.status_code == 201
    preview = mixed.json()
    assert preview["created"] is True
    assert set(preview["preview"]["ungrouped"]) == {people[1], people[2]}
    assert len(preview["preview"]["assignments"]) == 3
    repeated = client.post(preview_url, json={"round_id": round_id, "mode": "mixed", "table_size": 2})
    assert repeated.json()["created"] is False and repeated.json()["id"] == preview["id"]
    different_seed = client.post(preview_url, json={
        "round_id": round_id, "mode": "mixed", "table_size": 2, "seed": "another-seed",
    })
    assert different_seed.json()["created"] is True
    assert different_seed.json()["id"] != preview["id"]
    homogeneous = client.post(preview_url, json={
        "round_id": round_id, "mode": "homogeneous", "table_size": 2,
    })
    assert homogeneous.status_code == 201 and homogeneous.json()["id"] != preview["id"]

    apply_url = f"{base}/table-plans/{preview['id']}/apply"
    applied = client.post(apply_url)
    assert applied.status_code == 200 and applied.json()["status"] == "APPLIED"
    assert client.post(apply_url).status_code == 200  # idempotent, no duplicate rows
    assert client.post(f"{base}/table-plans/{homogeneous.json()['id']}/apply").status_code == 409
    with session_scope() as session:
        assert session.query(TableAssignment).filter_by(round_id=round_id).count() == 3
        session.add(ParticipantSession(
            participant_id=people[2], assembly_id=assembly["id"],
            token_hash=hash_token("table-bearer"), expires_at=utcnow() + timedelta(days=1),
        ))
    status = client.get("/api/v1/public/participant/status", headers={
        "Authorization": "Bearer table-bearer",
    }).json()
    assert status["rounds"][0]["table_number"] is not None
    assert "group" not in json.dumps(status).lower()
    assert "cluster" not in json.dumps(status).lower()


def test_preview_apply_refuses_stale_mappings_active_rounds_and_recordings(client):
    assembly, people, cycle_id = _assembly(client, count=2)
    with session_scope() as session:
        row = session.get(Assembly, assembly["id"])
        round_ = row.rounds[0]
        round_id = round_.id
        link = polis_participants.issue_link(
            session, row, session.get(PolisCycle, cycle_id), session.get(Participant, people[0]),
            actor="tester", consent_method="ORGANIZER",
        )[0]
        link.mapping_state = "MAPPED"
        link.group_id = 0
        active = Round(assembly_id=row.id, position=2, title="Active", status="ACTIVE")
        session.add(active)
        session.flush()
        active_id = active.id
    base = f"/api/v1/assemblies/{assembly['id']}/polis"
    preview_url = f"{base}/cycles/{cycle_id}/table-preview"
    assert client.post(preview_url, json={"round_id": active_id}).status_code == 409
    plan = client.post(preview_url, json={"round_id": round_id, "table_size": 2}).json()

    with session_scope() as session:
        link = session.query(PolisParticipantLink).one()
        link.group_id = 1
    assert client.post(f"{base}/table-plans/{plan['id']}/apply").status_code == 409

    # A fresh preview is safe to make, but a recording landing before apply
    # blocks it rather than being overwritten or seated after the fact.
    plan = client.post(preview_url, json={"round_id": round_id, "table_size": 2}).json()
    with session_scope() as session:
        round_ = session.get(Round, round_id)
        session.add(Recording(
            assembly_id=assembly["id"], round_id=round_id, table_id=round_.tables[0].id,
            table_number=1, state="AUDIO_READY",
        ))
    assert client.post(f"{base}/table-plans/{plan['id']}/apply").status_code == 409


def test_migration_0047_round_trips_and_cascades(database):
    with session_scope() as session:
        assembly = Assembly(name="Cascade", created_by="tester")
        session.add(assembly)
        session.flush()
        round_ = Round(assembly_id=assembly.id, position=1, title="R1")
        participant = Participant(assembly_id=assembly.id, label="P1")
        session.add_all([round_, participant])
        session.flush()
        cycle = polis_cycles.start_cycle(session, assembly)
        cycle.conversation_id = "conv-1"
        cycle.polis_url = "https://polis.example/conv-1"
        link, _, _ = polis_participants.issue_link(
            session, assembly, cycle, participant, actor="tester", consent_method="ORGANIZER"
        )
        plan, _ = polis_participants.preview_tables(session, assembly, cycle, round_, table_size=2)
        assert link.id and plan.id

    cfg = Config()
    cfg.set_main_option("script_location", str(Path("citizens/db/migrations").resolve()))
    path = database.app_persistent_storage / "citizens.db"
    cfg.set_main_option("sqlalchemy.url", sqlite_url(path))
    command.downgrade(cfg, "0046")
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("select name from sqlite_master where type='table'")}
        assert "polis_participant_links" not in tables and "polis_table_plans" not in tables
    command.upgrade(cfg, "head")
    with session_scope() as session:
        assert session.query(PolisParticipantLink).count() == 0  # down migration dropped old rows
        cycle = session.query(PolisCycle).one()
        assembly = session.get(Assembly, cycle.assembly_id)
        participant = session.query(Participant).one()
        round_ = session.query(Round).one()
        link, _, _ = polis_participants.issue_link(
            session, assembly, cycle, participant, actor="tester", consent_method="ORGANIZER"
        )
        plan, _ = polis_participants.preview_tables(session, assembly, cycle, round_, table_size=2)
        session.delete(assembly)
    with session_scope() as session:
        assert session.query(PolisParticipantLink).count() == 0
        assert session.query(PolisTablePlan).count() == 0
