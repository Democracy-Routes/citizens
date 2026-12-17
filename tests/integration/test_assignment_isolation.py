# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
from citizens.db.models import Participant
from citizens.db.session import session_scope


def _assembly(client, name, headers=None):
    return client.post("/api/v1/assemblies", headers=headers or {}, json={
        "name": name, "default_table_count": 2,
        "rounds": [{"title": "R1", "question": "Q", "duration_minutes": 30}],
    }).json()


def _participant(assembly_id, name):
    with session_scope() as session:
        participant = Participant(assembly_id=assembly_id, label="P001", name=name)
        session.add(participant)
        session.flush()
        return participant.id


def test_move_rejects_a_participant_from_another_assembly(client):
    target = _assembly(client, "Target")
    source = _assembly(client, "Other organizer", {"X-Test-User": "someone-else"})
    foreign = _participant(source["id"], "Foreign person")
    round_id = target["rounds"][0]["id"]
    table_id = client.get(f"/api/v1/rounds/{round_id}/tables").json()[0]["id"]

    response = client.post(f"/api/v1/rounds/{round_id}/assignments/move", json={
        "participant_id": foreign, "to_table_id": table_id,
    })

    assert response.status_code == 404
    tables = client.get(f"/api/v1/rounds/{round_id}/tables").json()
    assert all(not table["participants"] for table in tables)
    response = client.get(f"/api/v1/assemblies/{source['id']}", headers={"X-Test-User": "someone-else"})
    assert response.status_code == 200


def test_move_still_accepts_a_participant_in_the_same_assembly(client):
    assembly = _assembly(client, "Local")
    participant = _participant(assembly["id"], "Local person")
    round_id = assembly["rounds"][0]["id"]
    table_id = client.get(f"/api/v1/rounds/{round_id}/tables").json()[1]["id"]

    response = client.post(f"/api/v1/rounds/{round_id}/assignments/move", json={
        "participant_id": participant, "to_table_id": table_id,
    })

    assert response.status_code == 200
    assert response.json()[1]["participants"][0]["name"] == "Local person"
