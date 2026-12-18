# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import re
import subprocess
import time
from datetime import timedelta

import pytest
from sqlalchemy import select

from citizens.db.models import AppJob, Assembly, Recording
from citizens.db.models.base import utcnow
from citizens.db.session import session_scope
from citizens.jobs import sweep
from citizens.services.files import delete_recording_audio


def media(tmp_path, fmt="webm", seconds=6):
    path = tmp_path / f"source.{fmt}"
    codec = "libopus"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={seconds}", "-c:a", codec,
                    "-b:a", "32k", *(["-cluster_time_limit", "2000"] if fmt == "webm" else []),
                    str(path)], check=True, timeout=60)
    return path.read_bytes()


def clusters(data):
    marker = b"\x1f\x43\xb6\x75"
    cuts = [m.start() for m in re.finditer(re.escape(marker), data)][1:]
    bounds = [0, *cuts, len(data)]
    return [data[bounds[i]:bounds[i + 1]] for i in range(len(bounds) - 1)]


@pytest.fixture
def audit_recorder(client):
    assembly = client.post("/api/v1/assemblies", json={
        "name": "AUDIT synthetic recording", "default_table_count": 1,
        "rounds": [{"title": "R1", "question": "Synthetic?", "duration_minutes": 30}],
    }).json()
    client.post(f"/api/v1/rounds/{assembly['rounds'][0]['id']}/start")
    invite = client.post(f"/api/v1/assemblies/{assembly['id']}/invites/generate").json()[0]
    token = re.search(r"#/join/(.+)$", invite["url"]).group(1)
    joined = client.post("/api/v1/public/join", json={"token": token},
                         headers={"X-Forwarded-For": "10.99.0.1"}).json()
    headers = {"Authorization": f"Bearer {joined['session_token']}"}
    started = client.post("/api/v1/public/recorder/start", headers=headers, json={
        "round_id": joined["rounds"][0]["id"], "mime_type": "audio/webm;codecs=opus",
    })
    assert started.status_code == 201, started.text
    return {"client": client, "headers": headers, "id": started.json()["recording_id"]}


def upload(rec, sequence, data, mime="audio/webm;codecs=opus"):
    return rec["client"].post(f"/api/v1/public/recorder/recordings/{rec['id']}/chunks/{sequence}",
        content=data, headers={**rec["headers"], "Content-Type": "application/octet-stream",
        "X-Chunk-SHA256": hashlib.sha256(data).hexdigest(), "X-Chunk-Segment": "0"})


def complete(rec, total):
    return rec["client"].post(f"/api/v1/public/recorder/recordings/{rec['id']}/complete",
                              json={"total_chunks": total}, headers=rec["headers"])


def status(rec):
    return rec["client"].get(f"/api/v1/public/recorder/recordings/{rec['id']}",
                             headers=rec["headers"]).json()


def wait_ready(rec):
    deadline = time.time() + 30
    current = {}
    while time.time() < deadline:
        current = status(rec)
        if current["state"] in ("AUDIO_READY", "AUDIO_INVALID", "TRANSCRIPTION_FAILED"):
            return current
        time.sleep(0.1)
    return current


def age(rec, minutes=6):
    with session_scope() as session:
        session.get(Recording, rec["id"]).updated_at = utcnow() - timedelta(minutes=minutes)


def test_AUDIT_REC_101_repeated_completion_with_the_same_gap_is_idempotent(audit_recorder, tmp_path):
    parts = clusters(media(tmp_path))
    assert upload(audit_recorder, 0, parts[0]).status_code == 200
    assert upload(audit_recorder, 2, parts[2]).status_code == 200
    first = complete(audit_recorder, 3)
    assert first.status_code == 200 and first.json()["missing_sequences"] == [1]
    audit_recorder["client"].raise_server_exceptions = False
    repeated = complete(audit_recorder, 3)
    assert repeated.status_code == 200 and repeated.json()["missing_sequences"] == [1], repeated.text


def test_AUDIT_REC_102_smaller_completion_cannot_exclude_received_audio(
    audit_recorder, tmp_path, settings_env
):
    raw = media(tmp_path, seconds=6)
    size = len(raw) // 3 + 1
    parts = [raw[i * size:(i + 1) * size] for i in range(3)]
    for seq, part in enumerate(parts):
        assert upload(audit_recorder, seq, part).status_code == 200
    assert complete(audit_recorder, 4).json()["missing_sequences"] == [3]
    smaller = complete(audit_recorder, 2)
    final = wait_ready(audit_recorder)
    canonical = list((settings_env.app_persistent_storage / "assembled").rglob("*.webm"))
    durations = []
    for path in canonical:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", str(path)], capture_output=True, text=True)
        durations.append(float(probe.stdout.strip()))
    assert smaller.status_code == 409, {
        "observed_status": smaller.status_code, "observed_body": smaller.text,
        "final_state": final["state"], "canonical_durations": durations,
        "received_sequences": [0, 1, 2], "assembled_sequences": [0, 1],
    }


def test_AUDIT_REC_103_lost_ack_replay_after_close_does_not_create_continuation(audit_recorder, tmp_path):
    parts = clusters(media(tmp_path))
    assert len(parts) >= 3
    assert upload(audit_recorder, 0, parts[0]).status_code == 200
    assert upload(audit_recorder, 1, parts[1]).status_code == 200
    age(audit_recorder)
    assert sweep.sweep_server_closes() == 1
    assert wait_ready(audit_recorder)["state"] == "AUDIO_READY"
    replay = upload(audit_recorder, 1, parts[1])
    with session_scope() as session:
        row = session.get(Recording, audit_recorder["id"])
        continuation = row.continued_by_id
    assert replay.json().get("duplicate") is True and continuation is None, {
        "replay_status": replay.status_code, "replay_body": replay.text,
        "incorrect_continuation_id": continuation,
    }


def test_AUDIT_REC_105_multipart_status_get_has_no_storage_side_effects(
    audit_recorder, tmp_path, settings_env
):
    parts = clusters(media(tmp_path))
    assert upload(audit_recorder, 0, parts[0]).status_code == 200
    assert upload(audit_recorder, 1, parts[1]).status_code == 200
    age(audit_recorder)
    assert sweep.sweep_server_closes() == 1
    assert wait_ready(audit_recorder)["state"] == "AUDIO_READY"
    root = settings_env.app_persistent_storage
    before = {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()}
    response = audit_recorder["client"].get(
        f"/api/v1/public/recorder/recordings/{audit_recorder['id']}/chunks/2/parts",
        headers=audit_recorder["headers"],
    )
    after = {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()}
    assert response.status_code == 200
    assert after == before, {"status": response.status_code, "body": response.text,
                             "files_created_by_read_only_get": sorted(after - before)}


def test_AUDIT_REC_104_authorized_deletion_removes_audio_bearing_recovery_header(
    audit_recorder, tmp_path, settings_env
):
    ogg = media(tmp_path, fmt="ogg", seconds=2)
    # The fixture starts WebM; change the synthetic recording's declared format to
    # match this exact server-side container-header path.
    with session_scope() as session:
        session.get(Recording, audit_recorder["id"]).mime_type = "audio/ogg;codecs=opus"
    assert upload(audit_recorder, 0, ogg).status_code == 200
    age(audit_recorder)
    assert sweep.sweep_server_closes() == 1
    assert wait_ready(audit_recorder)["state"] == "AUDIO_READY"
    headers = list(settings_env.app_persistent_storage.rglob("late-header-0.bin"))
    assert len(headers) == 1
    before = subprocess.run(["ffmpeg", "-v", "error", "-i", str(headers[0]),
                             "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                            capture_output=True, check=True).stdout
    with session_scope() as session:
        delete_recording_audio(session, session.get(Recording, audit_recorder["id"]))
    remaining = headers[0].exists()
    after = b""
    if remaining:
        after = subprocess.run(["ffmpeg", "-v", "error", "-i", str(headers[0]),
                                "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                               capture_output=True, check=True).stdout
    assert not remaining, {
        "audio_bearing_header": str(headers[0]), "decoded_samples_before": len(before) // 2,
        "decoded_samples_after_delete": len(after) // 2,
        "seconds_after_delete": len(after) / 32000,
    }


def test_empty_start_can_be_cancelled_but_audio_cannot(audit_recorder, tmp_path):
    client = audit_recorder["client"]
    recording_id = audit_recorder["id"]
    endpoint = f"/api/v1/public/recorder/recordings/{recording_id}/cancel-empty"
    cancelled = client.post(endpoint, headers=audit_recorder["headers"])
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] == "UPLOAD_INCOMPLETE"
    assert client.post(endpoint, headers=audit_recorder["headers"]).status_code == 409


def test_cannot_cancel_a_recording_after_audio_arrives(audit_recorder, tmp_path):
    assert upload(audit_recorder, 0, media(tmp_path, seconds=1)).status_code == 200
    response = audit_recorder["client"].post(
        f"/api/v1/public/recorder/recordings/{audit_recorder['id']}/cancel-empty",
        headers=audit_recorder["headers"],
    )
    assert response.status_code == 409
    assert status(audit_recorder)["state"] == "RECORDING"


def test_zero_retention_settles_partial_audio_before_deletion(audit_recorder, tmp_path):
    from citizens.services import zero_retention

    assert upload(audit_recorder, 0, media(tmp_path, seconds=1)).status_code == 200
    with session_scope() as session:
        recording = session.get(Recording, audit_recorder["id"])
        assembly = session.get(Assembly, recording.assembly_id)
        recording.state = "UPLOAD_INCOMPLETE"
        recording.superseded_at = utcnow()
        assembly.zero_retention = True
        assembly.closed_at = utcnow()

        outcome = zero_retention.apply_if_ready(session, assembly)

        assert outcome is None
        assert recording.state == "ASSEMBLING"
        assert recording.audio_deleted_at is None
        assert recording.closed_by == "organizer"
        jobs = list(session.execute(select(AppJob).where(AppJob.type == "ASSEMBLE_AUDIO")).scalars())
        assert len(jobs) == 1


def test_interrupted_provenance_survives_audio_cleanup(audit_recorder, tmp_path):
    assert upload(audit_recorder, 0, media(tmp_path, seconds=1)).status_code == 200
    completed = audit_recorder["client"].post(
        f"/api/v1/public/recorder/recordings/{audit_recorder['id']}/complete",
        json={"total_chunks": 1, "capture_interrupted": True}, headers=audit_recorder["headers"],
    )
    assert completed.status_code == 200, completed.text
    assert wait_ready(audit_recorder)["state"] == "AUDIO_READY"
    with session_scope() as session:
        recording = session.get(Recording, audit_recorder["id"])
        assembly_id = recording.assembly_id
        assert recording.closed_by == "interrupted"
        delete_recording_audio(session, recording)
    files = audit_recorder["client"].get(f"/api/v1/assemblies/{assembly_id}/files").json()
    entry = files["rounds"][0]["tables"][0]
    assert entry["closed_by"] == "interrupted"
    assert entry["audio_deleted_at"] is not None
    assert entry["audio_available"] is False


def test_captions_without_a_transcript_row_are_deleted(audit_recorder, settings_env):
    from citizens.services.files import delete_recording_transcript
    from citizens.storage.paths import live_caption_path

    with session_scope() as session:
        recording = session.get(Recording, audit_recorder["id"])
        caption = live_caption_path(settings_env.app_persistent_storage, recording.assembly_id, recording.id)
        caption.parent.mkdir(parents=True, exist_ok=True)
        caption.write_text('{"lines": [{"text": "synthetic private words"}]}')
        assert delete_recording_transcript(session, recording) is True
        assert not caption.exists()
        assert recording.transcript_deleted_at is not None
        assert delete_recording_transcript(session, recording) is False


def test_transcript_deletion_clears_linked_seed_evidence(audit_recorder):
    from citizens.db.models import Transcript, TranscriptSegment
    from citizens.db.models.seeds import StatementSeed
    from citizens.services.files import delete_recording_transcript

    with session_scope() as session:
        recording = session.get(Recording, audit_recorder["id"])
        transcript = Transcript(recording_id=recording.id, language="en", provider="synthetic")
        session.add(transcript)
        session.flush()
        segment = TranscriptSegment(
            transcript_id=transcript.id, sequence=0, start_seconds=0, end_seconds=1,
            text="synthetic private words",
        )
        session.add(segment)
        session.flush()
        seed = StatementSeed(
            assembly_id=recording.assembly_id, text="A retained statement",
            source_text="A retained statement", evidence_text=segment.text,
            evidence_segment_id=segment.id,
        )
        session.add(seed)
        session.flush()
        seed_id = seed.id

        assert delete_recording_transcript(session, recording) is True
        assert session.get(Transcript, transcript.id) is None
        remaining = session.get(StatementSeed, seed_id)
        assert remaining.evidence_text is None
        assert remaining.evidence_segment_id is None
        assert remaining.text == "A retained statement"
