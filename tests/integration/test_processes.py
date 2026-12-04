# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linear process schema, read model, ownership and provenance."""

import json
from copy import deepcopy
from pathlib import Path

from alembic import command
from alembic.config import Config

from citizens.db.models import (
    AppJob,
    Assembly,
    AuditEvent,
    PolisCycle,
    PolisTablePlan,
    ProcessStep,
    RecorderInvite,
    Round,
    StatementSeed,
    TableAssignment,
)
from citizens.db.models.base import utcnow
from citizens.db.session import session_scope, sqlite_url
from citizens.jobs import runner
from citizens.services import polis, polis_cycles, processes
from tests.integration.test_polis_cycles import Response, Store
from tests.unit.test_polis_results import result_payload


def test_process_templates_and_owner_scoped_read_api(client):
    templates = client.get("/api/v1/processes/templates")
    assert templates.status_code == 200
    assert {row["id"] for row in templates.json()["templates"]} == {
        "citizens",
        "polis",
        "polis-citizens",
        "citizens-polis",
        "polis-citizens-polis",
        "polis-homogeneous-mixed-polis",
    }

    with session_scope() as session:
        assembly = Assembly(name="Deliberation", kind="process", created_by="tester")
        session.add(assembly)
        session.flush()
        cycle = PolisCycle(
            assembly_id=assembly.id,
            conversation_id="process-conv",
            origin="POLIS",
            direction="POLIS_TO_CITIZENS",
            status="ACTIVE",
        )
        round_ = Round(
            assembly_id=assembly.id,
            position=1,
            title="Discussion",
            question="What now?",
            status="NOT_STARTED",
        )
        session.add_all([cycle, round_])
        session.flush()
        first = ProcessStep(
            assembly_id=assembly.id,
            position=1,
            type="POLIS_POLL",
            status="COMPLETE",
            title="Initial poll",
            configuration_json=json.dumps({"action": "attach", "conversation_id": "process-conv"}),
            cycle_id=cycle.id,
        )
        second = ProcessStep(
            assembly_id=assembly.id,
            position=2,
            type="CITIZENS_SESSION",
            status="READY",
            title="Discuss results",
            configuration_json=json.dumps({"question": "What now?", "table_mode": "mixed"}),
            round_id=round_.id,
        )
        third = ProcessStep(
            assembly_id=assembly.id,
            position=3,
            type="POLIS_POLL",
            status="PLANNED",
            title="Final poll",
            configuration_json="{}",
        )
        session.add_all([first, second, third])
        session.flush()
        assembly_id = assembly.id
        first_id, second_id = first.id, second.id
        cycle_id, round_id = cycle.id, round_.id

    response = client.get(f"/api/v1/processes/{assembly_id}")
    assert response.status_code == 200
    process = response.json()
    assert process["assembly_id"] == assembly_id
    assert process["revision"] == 1
    assert process["current_step_id"] == second_id
    assert process["next_action"] == {"type": "activate_step", "step_id": second_id}
    assert process["complete"] is False
    assert [row["position"] for row in process["steps"]] == [1, 2, 3]
    assert process["steps"][0]["cycle"]["id"] == cycle_id
    assert process["steps"][1]["round"]["id"] == round_id
    assert process["steps"][1]["provenance"] == {
        "source_step_id": first_id,
        "source_cycle_id": cycle_id,
        "source_conversation_id": "process-conv",
        "source_snapshot_id": None,
    }
    assert process["steps"][2]["provenance"]["source_round_id"] == round_id

    assert client.get(
        f"/api/v1/processes/{assembly_id}", headers={"X-Test-User": "other"}
    ).status_code == 404
    ordinary = client.post("/api/v1/assemblies", json={"name": "Ordinary"}).json()
    assert client.get(f"/api/v1/processes/{ordinary['id']}").status_code == 404


def test_migration_0048_round_trip_preserves_legacy_assemblies(database):
    with session_scope() as session:
        legacy = Assembly(name="Legacy", created_by="tester")
        session.add(legacy)
        session.flush()
        legacy_id = legacy.id

    cfg = Config()
    cfg.set_main_option("script_location", str(Path("citizens/db/migrations").resolve()))
    cfg.set_main_option("sqlalchemy.url", sqlite_url(database.app_persistent_storage / "citizens.db"))
    command.downgrade(cfg, "0047")
    command.upgrade(cfg, "head")

    with session_scope() as session:
        legacy = session.get(Assembly, legacy_id)
        assert legacy.name == "Legacy" and legacy.kind == "assembly"
        assert session.query(ProcessStep).count() == 0

    command.downgrade(cfg, "0047")
    command.upgrade(cfg, "head")


def _capture_jobs(queued):
    def enqueue(session, kind, payload, max_attempts):
        queued.append((kind, payload))
    return enqueue


def _process_payload():
    return {
        "assembly": {
            "name": "Community process",
            "description": "A complete cycle",
            "language": "en",
            "default_table_count": 2,
            "expected_participants": 20,
            "rounds": [],
        },
        "participants": [{"label": "A", "name": "Ada"}],
        "steps": [
            {
                "type": "POLIS_POLL",
                "title": "Initial poll",
                "configuration": {"action": "new", "conversation_id": ""},
            },
            {
                "type": "CITIZENS_SESSION",
                "title": "Discuss",
                "configuration": {
                    "question": "What should change?",
                    "duration_minutes": 30,
                    "table_mode": "mixed",
                    "table_size": 5,
                },
            },
            {
                "type": "POLIS_POLL",
                "title": "Final poll",
                "configuration": {"action": "new", "conversation_id": ""},
            },
        ],
    }


def test_process_draft_editing_revision_and_no_external_side_effects(client):
    created = client.post("/api/v1/processes", json=_process_payload())
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["assembly"]["kind"] == "process"
    assert body["assembly"]["rounds"] == []
    assert body["assembly"]["participant_count"] == 1
    process = body["process"]
    assembly_id = body["assembly"]["id"]
    assert process["revision"] == 1
    assert all(row["status"] == "PLANNED" for row in process["steps"])
    assert process["steps"][1]["configuration"]["table_mode"] == "mixed"
    with session_scope() as session:
        assert session.query(Round).count() == 0
        assert session.query(PolisCycle).count() == 0
        assert session.query(RecorderInvite).count() == 0
        assert session.query(AppJob).count() == 0
        assert session.query(AuditEvent).filter_by(event="process_created").count() == 1

    ids = [row["id"] for row in process["steps"]]
    reordered = client.put(
        f"/api/v1/processes/{assembly_id}/steps/order",
        json={"expected_revision": 1, "ids": [ids[1], ids[0], ids[2]]},
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["revision"] == 2
    assert [row["title"] for row in reordered.json()["steps"]] == [
        "Discuss", "Initial poll", "Final poll",
    ]

    added = client.post(
        f"/api/v1/processes/{assembly_id}/steps",
        json={
            "expected_revision": 2,
            "position": 2,
            "step": {"type": "POLIS_POLL", "title": "Extra poll", "configuration": {}},
        },
    )
    assert added.status_code == 201, added.text
    assert added.json()["revision"] == 3
    assert [row["position"] for row in added.json()["steps"]] == [1, 2, 3, 4]
    extra_id = added.json()["steps"][1]["id"]

    updated = client.put(
        f"/api/v1/processes/{assembly_id}/steps/{extra_id}",
        json={
            "expected_revision": 3,
            "title": "Extra attached poll",
            "configuration": {"action": "attach", "conversation_id": "conversation-1"},
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["steps"][1]["configuration"]["conversation_id"] == "conversation-1"
    stale = client.put(
        f"/api/v1/processes/{assembly_id}/steps/{extra_id}",
        json={"expected_revision": 3, "title": "Stale edit"},
    )
    assert stale.status_code == 409
    assert "PROCESS_REVISION_CONFLICT" in stale.json()["detail"]

    removed = client.request(
        "DELETE", f"/api/v1/processes/{assembly_id}/steps/{extra_id}",
        json={"expected_revision": 4},
    )
    assert removed.status_code == 200, removed.text
    assert len(removed.json()["steps"]) == 3
    assert removed.json()["revision"] == 5

    changed = client.put(
        f"/api/v1/processes/{assembly_id}",
        json={"expected_revision": 5, "name": "Renamed process", "default_table_count": 3},
    )
    assert changed.status_code == 200
    detail = client.get(f"/api/v1/assemblies/{assembly_id}").json()
    assert detail["name"] == "Renamed process" and detail["default_table_count"] == 3

    for method, path, payload in (
        ("PUT", f"/api/v1/processes/{assembly_id}", {"expected_revision": 6, "name": "No"}),
        ("PUT", f"/api/v1/processes/{assembly_id}/steps/order", {"expected_revision": 6, "ids": ids}),
        ("DELETE", f"/api/v1/processes/{assembly_id}/steps/{ids[0]}", {"expected_revision": 6}),
    ):
        response = client.request(method, path, json=payload, headers={"X-Test-User": "other"})
        assert response.status_code == 404


def test_process_validation_and_immutable_history(client):
    invalid = _process_payload()
    invalid["steps"][1]["configuration"]["table_mode"] = "normal"
    assert client.post("/api/v1/processes", json=invalid).status_code == 422
    invalid = _process_payload()
    invalid["steps"][0]["configuration"] = {"action": "attach", "conversation_id": "bad/id"}
    assert client.post("/api/v1/processes", json=invalid).status_code == 422
    invalid = _process_payload()
    invalid["steps"][0]["configuration"] = {"unexpected": True}
    assert client.post("/api/v1/processes", json=invalid).status_code == 422

    made = client.post("/api/v1/processes", json=_process_payload()).json()
    assembly_id = made["assembly"]["id"]
    process = made["process"]
    first_id = process["steps"][0]["id"]
    with session_scope() as session:
        first = session.get(ProcessStep, first_id)
        first.status = "ACTIVE"
        first.activated_at = utcnow()

    assert client.put(
        f"/api/v1/processes/{assembly_id}/steps/{first_id}",
        json={"expected_revision": 1, "title": "Rewrite history"},
    ).status_code == 409
    assert client.request(
        "DELETE", f"/api/v1/processes/{assembly_id}/steps/{first_id}",
        json={"expected_revision": 1},
    ).status_code == 409
    ids = [row["id"] for row in process["steps"]]
    assert client.put(
        f"/api/v1/processes/{assembly_id}/steps/order",
        json={"expected_revision": 1, "ids": [ids[1], ids[0], ids[2]]},
    ).status_code == 409
    assert client.put(
        f"/api/v1/processes/{assembly_id}",
        json={"expected_revision": 1, "language": "it"},
    ).status_code == 409
    assert client.put(
        f"/api/v1/processes/{assembly_id}",
        json={"expected_revision": 1, "name": "Still editable"},
    ).status_code == 200


def test_citizens_step_activation_completion_and_retry(client):
    payload = _process_payload()
    payload["steps"] = [payload["steps"][1]]
    made = client.post("/api/v1/processes", json=payload).json()
    assembly_id = made["assembly"]["id"]
    step_id = made["process"]["steps"][0]["id"]
    base = f"/api/v1/processes/{assembly_id}/steps/{step_id}"

    activated = client.post(base + "/activate", json={"expected_revision": 1})
    assert activated.status_code == 200, activated.text
    assert activated.json()["revision"] == 2
    round_id = activated.json()["steps"][0]["round_id"]
    assert activated.json()["steps"][0]["status"] == "ACTIVE"
    with session_scope() as session:
        round_ = session.get(Round, round_id)
        assert len(round_.tables) == 2
        assert session.query(RecorderInvite).filter_by(assembly_id=assembly_id).count() == 2
        assert session.query(PolisCycle).count() == 0

    repeated = client.post(base + "/activate", json={"expected_revision": 1})
    assert repeated.status_code == 200 and repeated.json()["revision"] == 2
    with session_scope() as session:
        assert session.query(Round).count() == 1
        assert session.query(RecorderInvite).filter_by(assembly_id=assembly_id).count() == 2
    assert client.post(base + "/complete", json={"expected_revision": 2}).status_code == 409

    with session_scope() as session:
        session.get(Round, round_id).status = "ENDED"
    completed = client.post(base + "/complete", json={"expected_revision": 2})
    assert completed.status_code == 200, completed.text
    assert completed.json()["complete"] is True
    assert completed.json()["steps"][0]["status"] == "COMPLETE"
    assert client.post(base + "/complete", json={"expected_revision": 2}).status_code == 200
    assert client.delete(f"/api/v1/rounds/{round_id}").status_code == 409
    assert client.delete(f"/api/v1/assemblies/{assembly_id}").status_code == 204
    with session_scope() as session:
        assert session.query(ProcessStep).filter_by(assembly_id=assembly_id).count() == 0
        assert session.query(Round).filter_by(assembly_id=assembly_id).count() == 0
        assert session.query(RecorderInvite).filter_by(assembly_id=assembly_id).count() == 0


def test_polis_step_activation_retry_and_permanent_failure(client, monkeypatch):
    monkeypatch.setattr(processes.provider_config, "polis_ready_cached", lambda: True)
    queued = []
    monkeypatch.setattr(processes, "enqueue_job", _capture_jobs(queued))
    payload = _process_payload()
    payload["steps"] = [payload["steps"][0]]
    made = client.post("/api/v1/processes", json=payload).json()
    assembly_id = made["assembly"]["id"]
    step_id = made["process"]["steps"][0]["id"]
    base = f"/api/v1/processes/{assembly_id}/steps/{step_id}"

    activated = client.post(base + "/activate", json={"expected_revision": 1})
    assert activated.status_code == 200, activated.text
    cycle_id = activated.json()["steps"][0]["cycle_id"]
    assert queued == [("PUSH_POLIS", {
        "assembly_id": assembly_id, "cycle_id": cycle_id,
        "start_only": True, "unsent_only": False,
    })]
    assert client.post(base + "/activate", json={"expected_revision": 1}).status_code == 200
    assert len(queued) == 1

    with session_scope() as session:
        cycle = session.get(PolisCycle, cycle_id)
        cycle.status = "FAILED"
        processes.mark_cycle_failed(session, cycle)
    failed = client.get(f"/api/v1/processes/{assembly_id}").json()
    assert failed["steps"][0]["status"] == "FAILED"
    assert failed["next_action"] == {"type": "retry_step", "step_id": step_id}

    retried = client.post(base + "/activate", json={"expected_revision": 3})
    assert retried.status_code == 200, retried.text
    assert retried.json()["steps"][0]["cycle_id"] == cycle_id
    assert len(queued) == 2
    with session_scope() as session:
        cycle = session.get(PolisCycle, cycle_id)
        assert cycle.status == "PLANNED"
        cycle.status = "ACTIVE"
        cycle.conversation_id = "polis-only-conversation"
    completed = client.post(base + "/complete", json={"expected_revision": 4})
    assert completed.status_code == 200, completed.text
    assert completed.json()["complete"] is True
    with session_scope() as session:
        assert session.query(PolisCycle).filter_by(assembly_id=assembly_id).count() == 1


def test_citizens_to_polis_sends_only_new_reviewed_statements(client, monkeypatch):
    monkeypatch.setattr(processes.provider_config, "polis_ready_cached", lambda: True)
    queued = []
    monkeypatch.setattr(processes, "enqueue_job", _capture_jobs(queued))
    payload = _process_payload()
    payload["steps"] = payload["steps"][1:3]
    made = client.post("/api/v1/processes", json=payload).json()
    assembly_id = made["assembly"]["id"]
    citizens_id, polis_id = [row["id"] for row in made["process"]["steps"]]
    assert client.post(
        f"/api/v1/processes/{assembly_id}/steps/{polis_id}/activate",
        json={"expected_revision": 1},
    ).status_code == 409
    first = client.post(
        f"/api/v1/processes/{assembly_id}/steps/{citizens_id}/activate",
        json={"expected_revision": 1},
    ).json()
    round_id = first["steps"][0]["round_id"]
    with session_scope() as session:
        session.get(Round, round_id).status = "READY_FOR_REVIEW"
    assert client.post(
        f"/api/v1/processes/{assembly_id}/steps/{citizens_id}/complete",
        json={"expected_revision": 2},
    ).status_code == 200

    polis_base = f"/api/v1/processes/{assembly_id}/steps/{polis_id}"
    assert client.post(polis_base + "/activate", json={"expected_revision": 3}).status_code == 409
    with session_scope() as session:
        session.add(StatementSeed(
            assembly_id=assembly_id, text="New approved statement", source_text="New approved statement",
            status="APPROVED", position=1,
        ))
        session.add(StatementSeed(
            assembly_id=assembly_id, text="Already sent", source_text="Already sent",
            status="EXPORTED", position=2, polis_conversation_id="old-conversation",
        ))
    activated = client.post(polis_base + "/activate", json={"expected_revision": 3})
    assert activated.status_code == 200, activated.text
    cycle_id = activated.json()["steps"][1]["cycle_id"]
    assert queued[-1][1]["unsent_only"] is True
    assert queued[-1][1]["start_only"] is False
    assert client.post(polis_base + "/activate", json={"expected_revision": 3}).status_code == 200
    assert len(queued) == 1

    sent = []
    def respond(url, headers=None, json=None, timeout=None):
        sent.append(json)
        return Response(200, {
            "conversation_id": "new-process-conversation", "cycle_id": cycle_id, "created": False,
            "url": "https://polis.example/new-process-conversation",
            "moderation_url": None, "report_url": None,
            "statements": {"results": [{"position": 1, "status": "success", "tid": 9}]},
        })
    monkeypatch.setattr(polis.provider_config, "default_store", lambda: Store())
    monkeypatch.setattr(polis.httpx, "post", respond)
    with session_scope() as session:
        assembly = session.get(Assembly, assembly_id)
        cycle = session.get(PolisCycle, cycle_id)
        polis.push(session, Store(), assembly, cycle, unsent_only=True)
        new_seed = session.query(StatementSeed).filter_by(text="New approved statement").one()
        assert new_seed.polis_tid == 9
    assert len(sent) == 1
    assert [row["statement"] for row in sent[0]["statements"]] == ["New approved statement"]
    assert client.post(polis_base + "/complete", json={"expected_revision": 4}).status_code == 200


def test_process_attach_refuses_another_assembly_conversation(client, monkeypatch):
    monkeypatch.setattr(processes.provider_config, "polis_ready_cached", lambda: True)
    monkeypatch.setattr(processes, "enqueue_job", lambda *args, **kwargs: None)
    with session_scope() as session:
        other = Assembly(name="Other", created_by="other")
        session.add(other)
        session.flush()
        session.add(PolisCycle(
            assembly_id=other.id, conversation_id="owned-elsewhere",
            origin="POLIS", direction="POLIS_TO_CITIZENS", status="ACTIVE",
        ))
    payload = _process_payload()
    payload["steps"] = [{
        "type": "POLIS_POLL", "title": "Attach",
        "configuration": {"action": "attach", "conversation_id": "owned-elsewhere"},
    }]
    made = client.post("/api/v1/processes", json=payload).json()
    step_id = made["process"]["steps"][0]["id"]
    response = client.post(
        f"/api/v1/processes/{made['assembly']['id']}/steps/{step_id}/activate",
        json={"expected_revision": 1},
    )
    assert response.status_code == 409
    with session_scope() as session:
        assert session.query(PolisCycle).count() == 1
        assert session.get(ProcessStep, step_id).cycle_id is None


def test_polis_to_citizens_freezes_snapshot_provenance_and_report(client, monkeypatch):
    monkeypatch.setattr(processes.provider_config, "polis_ready_cached", lambda: True)
    monkeypatch.setattr(processes, "enqueue_job", lambda *args, **kwargs: None)
    payload = _process_payload()
    payload["steps"] = payload["steps"][0:2]
    payload["steps"][1]["configuration"]["table_mode"] = "mixed"
    made = client.post("/api/v1/processes", json=payload).json()
    assembly_id = made["assembly"]["id"]
    poll_id, citizens_id = [row["id"] for row in made["process"]["steps"]]
    first = client.post(
        f"/api/v1/processes/{assembly_id}/steps/{poll_id}/activate",
        json={"expected_revision": 1},
    ).json()
    cycle_id = first["steps"][0]["cycle_id"]

    with session_scope() as session:
        assembly = session.get(Assembly, assembly_id)
        cycle = session.get(PolisCycle, cycle_id)
        cycle.conversation_id = "source-conversation"
        cycle.status = "ACTIVE"
        result = result_payload()
        result["conversation"]["id"] = "source-conversation"
        snapshot, _ = polis.store_result_snapshot(
            session, assembly, polis.validate_results(result, "source-conversation", 200), cycle
        )
        polis_cycles.mark_pull_result(session, cycle, snapshot)
        snapshot_id = snapshot.id
    assert client.post(
        f"/api/v1/processes/{assembly_id}/steps/{poll_id}/complete",
        json={"expected_revision": 2},
    ).status_code == 200

    activated = client.post(
        f"/api/v1/processes/{assembly_id}/steps/{citizens_id}/activate",
        json={"expected_revision": 3},
    )
    assert activated.status_code == 200, activated.text
    citizens_step = activated.json()["steps"][1]
    assert citizens_step["provenance"]["source_snapshot_id"] == snapshot_id
    assert "What should the assembly carry forward" in citizens_step["round"]["question"]
    round_id = citizens_step["round_id"]
    with session_scope() as session:
        assert session.get(ProcessStep, citizens_id).source_snapshot_id == snapshot_id
        assert len(session.get(Round, round_id).tables) == 2
        assert session.query(PolisTablePlan).count() == 0
        assert session.query(TableAssignment).count() == 0

        assembly = session.get(Assembly, assembly_id)
        cycle = session.get(PolisCycle, cycle_id)
        newer = deepcopy(result_payload())
        newer["conversation"]["id"] = "source-conversation"
        newer["calculation"]["math_tick"] += 1
        newer["generated_at"] = "2027-01-01T00:00:00Z"
        new_snapshot, _ = polis.store_result_snapshot(
            session, assembly, polis.validate_results(newer, "source-conversation", 200), cycle
        )
        polis_cycles.mark_pull_result(session, cycle, new_snapshot)
        assert new_snapshot.id != snapshot_id

    latest = client.get(f"/api/v1/processes/{assembly_id}").json()["steps"][1]
    assert latest["provenance"]["source_snapshot_id"] == snapshot_id
    report = client.get(f"/api/v1/assemblies/{assembly_id}/report?include_drafts=false")
    assert report.status_code == 200, report.text
    summary = report.json()["process"]
    assert summary["complete"] is False
    assert [row["title"] for row in summary["steps"]] == ["Initial poll", "Discuss"]
    assert summary["steps"][1]["result_snapshot_id"] == snapshot_id


def test_last_transient_polis_retry_marks_process_step_failed(database, monkeypatch):
    with session_scope() as session:
        assembly = Assembly(name="Retry process", kind="process", created_by="tester")
        session.add(assembly)
        session.flush()
        cycle = PolisCycle(
            assembly_id=assembly.id, origin="CITIZENS", direction="POLIS_TO_CITIZENS",
            status="PLANNED",
        )
        session.add(cycle)
        session.flush()
        step = ProcessStep(
            assembly_id=assembly.id, position=1, revision=1, type="POLIS_POLL",
            status="ACTIVE", title="Poll", configuration_json="{}", cycle_id=cycle.id,
        )
        job = AppJob(
            type="PUSH_POLIS",
            payload_json=json.dumps({"assembly_id": assembly.id, "cycle_id": cycle.id}),
            state="RUNNING", attempts=1, max_attempts=1,
        )
        session.add_all([step, job])
        session.flush()
        job_id, step_id = job.id, step.id

    def transient_failure(session, payload):
        raise RuntimeError("temporary network failure")

    monkeypatch.setitem(runner.HANDLERS, "PUSH_POLIS", transient_failure)
    runner._run_job_inner(job_id)
    with session_scope() as session:
        assert session.get(AppJob, job_id).state == "FAILED"
        step = session.get(ProcessStep, step_id)
        assert step.status == "FAILED" and step.revision == 2
