# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recovery of unfinished recordings after a recorder session is revoked."""

import hashlib
import re

from citizens.db.models import Recording
from citizens.db.session import session_scope


def _assembly(client):
    assembly = client.post("/api/v1/assemblies", json={
        "name": "TEST revoked recovery", "default_table_count": 1,
        "rounds": [{"title": "R1", "question": "Q", "duration_minutes": 30}],
    }).json()
    client.post(f"/api/v1/rounds/{assembly['rounds'][0]['id']}/start")
    return assembly


def _join(client, url, device_id, recovery_token=None):
    token = re.search(r"#/join/(.+)$", url).group(1)
    payload = {"token": token, "device_id": device_id}
    if recovery_token is not None:
        payload["recovery_token"] = recovery_token
    response = client.post("/api/v1/public/join", json=payload)
    assert response.status_code == 200, response.text
    bearer = response.json()["session_token"]
    return {"Authorization": f"Bearer {bearer}"}, bearer


def _start_and_upload(client, headers, round_id):
    recording_id = client.post(
        "/api/v1/public/recorder/start", json={"round_id": round_id, "mime_type": "audio/webm"},
        headers=headers,
    ).json()["recording_id"]
    blob = b"first-acknowledged-chunk"
    response = client.post(
        f"/api/v1/public/recorder/recordings/{recording_id}/chunks/0", content=blob,
        headers={**headers, "Content-Type": "application/octet-stream",
                 "X-Chunk-SHA256": hashlib.sha256(blob).hexdigest()},
    )
    assert response.status_code == 200, response.text
    return recording_id


def _fresh_invite(client, assembly_id):
    return client.post(f"/api/v1/assemblies/{assembly_id}/invites/generate").json()[0]["url"]


def test_matching_device_rebinds_only_its_unfinished_recording(client):
    assembly = _assembly(client)
    round_id = assembly["rounds"][0]["id"]
    original, original_token = _join(client, assembly["invites"][0]["url"], "same-phone")
    recording_id = _start_and_upload(client, original, round_id)
    with session_scope() as session:
        original_session_id = session.get(Recording, recording_id).recorder_session_id

    assert client.post(f"/api/v1/assemblies/{assembly['id']}/invites/revoke").status_code == 204
    fresh, _ = _join(client, _fresh_invite(client, assembly["id"]), "same-phone", original_token)
    with session_scope() as session:
        recording = session.get(Recording, recording_id)
        assert recording.recorder_session_id != original_session_id
        assert recording.received_chunks == 1

    blob = b"second-recovered-chunk"
    recovered = client.post(
        f"/api/v1/public/recorder/recordings/{recording_id}/chunks/1", content=blob,
        headers={**fresh, "Content-Type": "application/octet-stream",
                 "X-Chunk-SHA256": hashlib.sha256(blob).hexdigest()},
    )
    assert recovered.status_code == 200, recovered.text
    with session_scope() as session:
        assert session.get(Recording, recording_id).received_chunks == 2


def test_other_device_cannot_rebind_and_completed_audio_keeps_attribution(client):
    assembly = _assembly(client)
    round_id = assembly["rounds"][0]["id"]
    original, _ = _join(client, assembly["invites"][0]["url"], "original-phone")
    recording_id = _start_and_upload(client, original, round_id)
    with session_scope() as session:
        session.get(Recording, recording_id).state = "UPLOAD_INCOMPLETE"
    completed_id = _start_and_upload(client, original, round_id)
    with session_scope() as session:
        original_session_id = session.get(Recording, recording_id).recorder_session_id
        session.get(Recording, completed_id).state = "AUDIO_READY"

    assert client.post(f"/api/v1/assemblies/{assembly['id']}/invites/revoke").status_code == 204
    other, _ = _join(
        client, _fresh_invite(client, assembly["id"]), "original-phone", "spoofed-recovery-token"
    )
    with session_scope() as session:
        assert session.get(Recording, recording_id).recorder_session_id == original_session_id
        assert session.get(Recording, completed_id).recorder_session_id == original_session_id

    blob = b"must-not-be-accepted"
    refused = client.post(
        f"/api/v1/public/recorder/recordings/{recording_id}/chunks/1", content=blob,
        headers={**other, "Content-Type": "application/octet-stream",
                 "X-Chunk-SHA256": hashlib.sha256(blob).hexdigest()},
    )
    assert refused.status_code == 404
    with session_scope() as session:
        assert session.get(Recording, recording_id).received_chunks == 1
