# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import re

import pytest

from citizens.db.models import Recording
from citizens.db.session import session_scope
from citizens.jobs import handlers


@pytest.fixture
def recorder(client):
    assembly = client.post("/api/v1/assemblies", json={
        "name": "TEST consent enforcement", "default_table_count": 1,
        "participant_consent": "optional",
        "rounds": [{"title": "R1", "question": "Q", "duration_minutes": 30}],
    }).json()
    client.post(f"/api/v1/rounds/{assembly['rounds'][0]['id']}/start")
    token = re.search(r"#/join/(.+)$", assembly["invites"][0]["url"]).group(1)
    joined = client.post("/api/v1/public/join", json={"token": token}).json()
    headers = {"Authorization": f"Bearer {joined['session_token']}"}
    notice = client.get("/api/v1/public/recorder/consent-notice", headers=headers).json()
    return {"client": client, "assembly": assembly, "joined": joined, "headers": headers,
            "notice": notice}


def _act(recorder, name="Synthetic person", read=True, **choices):
    return {
        "name": name, "email": "", "notice_hash": recorder["notice"]["hash"],
        "notice_read": read, "recording_consent": choices.get("recording", False),
        "transcription_consent": choices.get("transcription", False),
        "analysis_consent": choices.get("analysis", False),
        "publication_consent": choices.get("publication", False),
    }


def _register(recorder, **choices):
    return recorder["client"].post(
        "/api/v1/public/recorder/participants", headers=recorder["headers"],
        json=_act(recorder, **choices),
    )


def _start(recorder):
    return recorder["client"].post("/api/v1/public/recorder/start", headers=recorder["headers"], json={
        "round_id": recorder["joined"]["rounds"][0]["id"], "mime_type": "audio/webm",
    })


def _upload(recorder, recording_id, sequence):
    data = f"synthetic audio {sequence}".encode()
    return recorder["client"].post(
        f"/api/v1/public/recorder/recordings/{recording_id}/chunks/{sequence}",
        content=data, headers={**recorder["headers"], "X-Chunk-SHA256": hashlib.sha256(data).hexdigest()},
    )


def test_optional_mode_still_stops_for_an_explicit_recording_refusal(recorder):
    assert _register(recorder).status_code == 201
    response = _start(recorder)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "PARTICIPANT_REFUSED"


def test_affirmative_consent_requires_reading_the_notice(recorder):
    response = _register(recorder, read=False, recording=True, transcription=True)
    assert response.status_code == 422
    roster = recorder["client"].get(
        "/api/v1/public/recorder/consent-notice", headers=recorder["headers"]
    ).json()
    assert roster["participants"] == []


def test_withdrawal_stops_capture_and_queued_processing_without_provider_calls(recorder, monkeypatch):
    registered = _register(
        recorder, read=True, recording=True, transcription=True, analysis=True, publication=True
    )
    participant_id = registered.json()["participant"]["id"]
    recording_id = _start(recorder).json()["recording_id"]
    assert _upload(recorder, recording_id, 0).status_code == 200

    withdrawn = recorder["client"].post(
        f"/api/v1/public/recorder/participants/{participant_id}/consent",
        headers=recorder["headers"], json=_act(recorder, read=True),
    )
    assert withdrawn.status_code in (200, 201), withdrawn.text
    assert _upload(recorder, recording_id, 1).status_code == 409

    transcribe = []
    analyse = []
    monkeypatch.setattr(
        handlers.transcription_svc, "transcribe_recording", lambda *args: transcribe.append(args)
    )
    monkeypatch.setattr(handlers.analysis_svc, "analyze_table", lambda *args: analyse.append(args))
    with session_scope() as session:
        recording = session.get(Recording, recording_id)
        recording.state = "AUDIO_READY"
        with pytest.raises(handlers.PermanentJobError, match="refused or withdrew transcription"):
            handlers.handle_transcribe_final(session, {"recording_id": recording_id})
        recording.state = "TRANSCRIBED"
        with pytest.raises(handlers.PermanentJobError, match="refused or withdrew analysis"):
            handlers.handle_analyze_table(session, {"recording_id": recording_id})
    assert transcribe == [] and analyse == []
