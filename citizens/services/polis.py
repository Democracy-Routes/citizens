# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The bridge to a Polis instance: the approved statements of an assembly
become the seed comments of a Polis conversation.

One call, `POST /api/v3/citizens/import` on the Polis side (the fork at
Citizens-Polis, see its docs/citizens-integration.md), takes the very file
the export writes plus a topic and a description, creates the conversation
the first time and returns its ids and links. It is idempotent on the
assembly name: sending again adds only the statements whose text is new.

Only statement text leaves Citizens: no evidence, no names, no table
numbers, no participant data. Polis refuses the whole call when a statement
looks like it carries personal data, and says which positions.

Network work runs in the PUSH_POLIS and PULL_POLIS jobs (jobs/handlers.py),
never under a request or inside a database transaction. The pull accepts only
the validated, versioned aggregate results contract; snapshots never contain
individual votes, participant identifiers or cluster membership.
"""

import hashlib
import json
import re
from datetime import datetime
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from citizens.db.models import Assembly, PolisCycle, PolisResultSnapshot
from citizens.db.models.base import utcnow
from citizens.logging_setup import get_logger
from citizens.providers.http_detail import error_detail, retry_after_seconds
from citizens.services import provider_config
from citizens.services import seeds as seeds_svc

log = get_logger(__name__)


def _safe_url(value):
    """A link Polis returned, kept only if it is a plain http(s) address."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
        ok = parts.scheme in ("http", "https") and bool(parts.netloc)
    except ValueError:
        ok = False
    if not ok:
        log.warning("polis_url_dropped")
        return None
    return text[:500]

IMPORT_PATH = "/api/v3/citizens/import"
PING_PATH = "/api/v3/citizens/ping"
RESULTS_PATH = "/api/v3/citizens/results/"
CLUSTERS_PATH = "/api/v3/citizens/clusters/"
TIMEOUT = httpx.Timeout(120, connect=30)
RESULTS_SCHEMA = "citizens.polis-results/1"
MAX_RESULTS_BYTES = 2_000_000


class PolisError(Exception):
    """`permanent`: retrying would not help (bad key, refused content).
    `positions`: the export positions Polis refused for personal data."""

    def __init__(
        self,
        message: str,
        permanent: bool = False,
        status: int | None = None,
        retry_after: float | None = None,
        positions: list[int] | None = None,
    ):
        super().__init__(message)
        self.permanent = permanent
        self.status = status
        self.retry_after = retry_after
        self.positions = positions or []


class SnapshotNotFound(Exception):
    """The requested result snapshot is not a ready result of this assembly."""


class _ResultModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class _Conversation(_ResultModel):
    id: str = Field(min_length=1, max_length=120)
    topic: str = Field(max_length=50000)


class _Calculation(_ResultModel):
    status: Literal["ready", "not_ready"]
    math_tick: int | None = Field(ge=0)


class _Participation(_ResultModel):
    participants: int = Field(ge=0)
    voters: int = Field(ge=0)
    voters_in_analysis: int = Field(ge=0)


class _Votes(_ResultModel):
    total: int = Field(ge=0)
    agree: int = Field(ge=0)
    disagree: int = Field(ge=0)
    pass_: int = Field(ge=0, alias="pass")


class _Statement(_ResultModel):
    tid: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=1000)
    agree: int = Field(ge=0)
    disagree: int = Field(ge=0)
    pass_: int = Field(ge=0, alias="pass")
    group_informed_consensus: float | None = Field(ge=0, le=1)


class _ConsensusEntry(_ResultModel):
    tid: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=1000)
    n_success: int = Field(ge=0)
    n_trials: int = Field(ge=0)
    p_success: float | None = Field(ge=0, le=1)
    p_test: float | None = Field(ge=0, le=1)


class _Representative(_ResultModel):
    direction: Literal["agree", "disagree"]
    n_success: int = Field(ge=0)
    n_trials: int = Field(ge=0)
    p_success: float | None = Field(ge=0, le=1)
    p_test: float | None = Field(ge=0, le=1)
    repness: float | None
    repness_test: float | None
    best_agree: bool


class _GroupStatement(_ResultModel):
    tid: int = Field(ge=0)
    agree: int = Field(ge=0)
    disagree: int = Field(ge=0)
    pass_: int = Field(ge=0, alias="pass")
    representative: _Representative | None


class _Group(_ResultModel):
    id: int = Field(ge=0)
    size: int = Field(ge=0)
    statements: list[_GroupStatement] = Field(max_length=1000)


class _Consensus(_ResultModel):
    agree: list[_ConsensusEntry] = Field(max_length=1000)
    disagree: list[_ConsensusEntry] = Field(max_length=1000)


class ResultsPayload(_ResultModel):
    schema_: Literal[RESULTS_SCHEMA] = Field(alias="schema")
    conversation: _Conversation
    # JSON carries an RFC 3339 string; strict datetime would accept only a
    # Python datetime and reject every real HTTP response before validation.
    generated_at: datetime = Field(strict=False)
    calculation: _Calculation
    participation: _Participation
    votes: _Votes
    statements: list[_Statement] = Field(max_length=1000)
    groups: list[_Group] = Field(max_length=100)
    consensus: _Consensus

    @property
    def schema(self) -> str:
        return self.schema_


class _ClusterCalculation(_ResultModel):
    status: Literal["ready", "not_ready"]
    math_tick: int | None = Field(ge=0)


class _ClusterAssignment(_ResultModel):
    xid: str = Field(min_length=1, max_length=500)
    group_id: int = Field(ge=0)


class ClustersPayload(_ResultModel):
    schema_: Literal["citizens.polis-clusters/1"] = Field(alias="schema")
    conversation_id: str = Field(min_length=1, max_length=120)
    cycle_id: str | None = Field(max_length=80)
    calculation: _ClusterCalculation
    assignments: list[_ClusterAssignment] = Field(max_length=10000)
    ungrouped: list[str] = Field(min_length=0, max_length=10000)

    @property
    def schema(self) -> str:
        return self.schema_


def _base_url(value: str) -> str:
    """Only a plain HTTP(S) instance URL is a safe request destination."""
    text = str(value or "").strip().rstrip("/")
    try:
        parts = urlsplit(text)
        valid = (
            parts.scheme in ("http", "https")
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
        )
        # Accessing port catches a malformed numeric port that urlsplit alone accepts.
        _ = parts.port
    except ValueError:
        valid = False
    if not valid:
        raise PolisError("The Polis instance URL must be a plain http(s) URL", permanent=True)
    return text


def validate_results(data: dict, conversation_id: str, http_status: int) -> ResultsPayload:
    """Validate the complete versioned response before any of it is stored."""
    try:
        result = ResultsPayload.model_validate(data)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PolisError("Polis returned an invalid results payload", permanent=True) from exc
    expected_status = 200 if result.calculation.status == "ready" else 202
    if http_status != expected_status:
        raise PolisError(
            "Polis returned a results status that does not match its calculation", permanent=True
        )
    if result.conversation.id != conversation_id:
        raise PolisError("Polis returned results for a different conversation", permanent=True)
    if result.votes.total != result.votes.agree + result.votes.disagree + result.votes.pass_:
        raise PolisError("Polis returned inconsistent vote totals", permanent=True)

    tids = [statement.tid for statement in result.statements]
    known_tids = set(tids)
    if len(known_tids) != len(tids):
        raise PolisError("Polis returned duplicate statement ids", permanent=True)
    for direction in (result.consensus.agree, result.consensus.disagree):
        if any(entry.tid not in known_tids for entry in direction):
            raise PolisError("Polis returned consensus for an unknown statement", permanent=True)
    group_ids = [group.id for group in result.groups]
    if len(set(group_ids)) != len(group_ids):
        raise PolisError("Polis returned duplicate group ids", permanent=True)
    for group in result.groups:
        group_tids = [statement.tid for statement in group.statements]
        if len(set(group_tids)) != len(group_tids) or set(group_tids) != known_tids:
            raise PolisError("Polis returned inconsistent group statements", permanent=True)
    if result.calculation.status == "not_ready" and (
        result.calculation.math_tick is not None
        or result.groups
        or result.consensus.agree
        or result.consensus.disagree
        or result.participation.voters_in_analysis
        or any(statement.group_informed_consensus is not None for statement in result.statements)
    ):
        raise PolisError("Polis returned an inconsistent not-ready result", permanent=True)
    return result


def _headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


def ping(base_url: str, key: str) -> dict:
    """The Settings test: {ok, message}, never the key."""
    try:
        base = _base_url(base_url)
    except PolisError as exc:
        return {"ok": False, "message": str(exc)}
    try:
        response = httpx.get(f"{base}{PING_PATH}", headers=_headers(key), timeout=15)
    except httpx.HTTPError as exc:
        log.warning("polis_ping_failed", error=type(exc).__name__)
        return {"ok": False, "message": f"Could not reach the Polis instance: {type(exc).__name__}"}
    if response.status_code == 200:
        try:
            owner = response.json().get("owner_email") or ""
        except ValueError:
            owner = ""
        return {"ok": True, "message": f"Connected — key of {owner}" if owner else "Connected"}
    if response.status_code in (401, 403):
        return {"ok": False, "message": f"Polis rejected the API key (HTTP {response.status_code})"}
    if response.status_code == 404:
        return {
            "ok": False,
            "message": "This Polis instance has no Citizens endpoint (HTTP 404) — "
                       "it needs the Citizens-Polis fork",
        }
    return {"ok": False, "message": f"Polis returned HTTP {response.status_code}: {error_detail(response)}"}


def _positions(details) -> list[int]:
    found: list[int] = []
    for item in details if isinstance(details, list) else []:
        value = item.get("position") if isinstance(item, dict) else item
        try:
            found.append(int(value))
        except (TypeError, ValueError):
            continue
    return sorted(set(found))


def _refusal(response: httpx.Response) -> PolisError:
    status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = {}
    code = body.get("error") if isinstance(body, dict) else ""
    details = body.get("details") if isinstance(body, dict) else None
    if status == 400 and code == "polis_err_citizens_import_personal_data":
        positions = _positions(details)
        listed = ", ".join(str(p) for p in positions) or "unknown"
        return PolisError(
            f"Polis refused {len(positions) or 'some'} statement(s) that look like personal data "
            f"(positions {listed}) — edit them and send again",
            permanent=True, status=status, positions=positions,
        )
    if status == 400:
        reasons = "; ".join(
            f"{d.get('field')}: {d.get('reason')}" for d in (details or []) if isinstance(d, dict)
        )[:300]
        return PolisError(f"Polis rejected the statements ({code or 'HTTP 400'}): {reasons}",
                          permanent=True, status=status)
    detail = error_detail(response)
    if status in (401, 403):
        return PolisError(
            f"Polis rejected the API key (HTTP {status}): {detail}", permanent=True, status=status
        )
    if status == 404:
        return PolisError(
            "This Polis instance has no Citizens endpoint (HTTP 404)", permanent=True, status=status
        )
    if status == 429:
        return PolisError(f"Polis is rate limiting imports (HTTP 429): {detail}", status=status,
                          retry_after=retry_after_seconds(response.headers))
    return PolisError(f"Polis returned HTTP {status}: {detail}", status=status)


def _results_refusal(response: httpx.Response) -> PolisError:
    if response.status_code == 404:
        return PolisError(
            "The Polis conversation was not found, or its API key belongs to another owner",
            permanent=True,
            status=404,
        )
    if 400 <= response.status_code < 500 and response.status_code not in (408, 429):
        return PolisError(
            f"Polis refused the results request (HTTP {response.status_code}): {error_detail(response)}",
            permanent=True,
            status=response.status_code,
        )
    return _refusal(response)


AUTOMATIC_NOTE = "Statements selected automatically from the AI analysis, not reviewed by a person."


def push(
    session: Session,
    store: provider_config.ConfigStore,
    assembly: Assembly,
    cycle: PolisCycle | None = None,
    *,
    allow_empty: bool = False,
    unsent_only: bool = False,
) -> dict:
    """Send the approved statements; record the conversation and each
    statement's Polis id. With `unsent_only`, statements already sent to any
    conversation are excluded (used by a later process cycle). The caller
    commits before this runs (the config read and network call must not hold
    the writer slot)."""
    base, key = provider_config.polis_config(store)
    if not base or not key:
        raise PolisError("Polis is not configured — add the instance URL and API key in Settings",
                         permanent=True)
    base = _base_url(base)
    rows = seeds_svc.list_seeds(session, assembly.id)
    chosen = [] if allow_empty else seeds_svc.exportable(rows)
    if unsent_only:
        chosen = [seed for seed in chosen if seed.polis_conversation_id is None]
    if not chosen and not (allow_empty and cycle is not None):
        raise PolisError("No approved statements to send", permanent=True)
    # commit before the network call: the rows above were only read
    session.commit()
    now = utcnow()
    body = json.loads(seeds_svc.render_json(assembly, chosen, now))
    body["topic"] = assembly.name
    body["description"] = (assembly.description or "")[:2000]
    if cycle is not None:
        body["cycle_id"] = cycle.id
    if getattr(assembly, "auto_organized", False):
        # said where the voters read it: nobody reviewed these statements
        body["description"] = (
            f"{body['description']}\n\n{AUTOMATIC_NOTE}" if body["description"] else AUTOMATIC_NOTE
        )
    log.info("polis_push_started", assembly_id=assembly.id, statements=len(chosen))
    try:
        response = httpx.post(f"{base}{IMPORT_PATH}", headers=_headers(key), json=body, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise PolisError(f"Could not reach the Polis instance: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise _refusal(response)
    try:
        data = response.json()
        conversation_id = str(data["conversation_id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise PolisError("Polis returned an unexpected payload", permanent=True) from exc

    if cycle is not None and data.get("cycle_id") != cycle.id:
        raise PolisError("Polis returned the wrong cycle id", permanent=True)
    if cycle is None:
        assembly.polis_conversation_id = conversation_id
        assembly.polis_url = _safe_url(data.get("url"))
        assembly.polis_moderation_url = _safe_url(data.get("moderation_url"))
        assembly.polis_report_url = _safe_url(data.get("report_url"))
        assembly.polis_pushed_at = now
    else:
        from citizens.services import polis_cycles as cycles_svc

        cycle.conversation_id = conversation_id
        cycle.polis_url = _safe_url(data.get("url"))
        cycle.polis_moderation_url = _safe_url(data.get("moderation_url"))
        cycle.polis_report_url = _safe_url(data.get("report_url"))
        cycle.pushed_at = now
        cycle.status = "ACTIVE"
        cycles_svc.select_cycle(session, assembly, cycle.id)
    by_position = {number: seed for number, seed in enumerate(chosen, start=1)}
    results = (data.get("statements") or {}).get("results") or []
    for item in results:
        if not isinstance(item, dict):
            continue
        seed = by_position.get(item.get("position"))
        if seed is None:
            continue
        seed.polis_conversation_id = conversation_id
        seed.polis_cycle_id = cycle.id if cycle is not None else None
        if item.get("status") == "success" and item.get("tid") is not None:
            seed.polis_tid = int(item["tid"])
    seeds_svc.mark_exported(chosen, now)
    counts = data.get("statements") or {}
    summary = {
        "conversation_id": conversation_id,
        "cycle_id": cycle.id if cycle is not None else None,
        "created": bool(data.get("created")),
        "added": int(counts.get("added") or 0),
        "skipped_duplicate": int(counts.get("skipped_duplicate") or 0),
        "failed": int(counts.get("failed") or 0),
    }
    log.info("polis_push_completed", assembly_id=assembly.id, **summary)
    return summary


def fetch_results(base_url: str, key: str, conversation_id: str) -> ResultsPayload:
    """Fetch and validate one conversation's aggregate results."""
    base = _base_url(base_url)
    if not conversation_id:
        raise PolisError("Send the statements to Polis before refreshing results", permanent=True)
    url = f"{base}{RESULTS_PATH}{quote(conversation_id, safe='')}"
    try:
        response = httpx.get(url, headers=_headers(key), timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise PolisError(f"Could not reach the Polis instance: {type(exc).__name__}") from exc
    if response.status_code not in (200, 202):
        raise _results_refusal(response)
    content = getattr(response, "content", None)
    size = len(content) if isinstance(content, bytes) else len(response.text.encode("utf-8"))
    if size > MAX_RESULTS_BYTES:
        raise PolisError("Polis returned an oversized results payload", permanent=True)
    try:
        data = response.json()
    except ValueError as exc:
        raise PolisError("Polis returned non-JSON results", permanent=True) from exc
    if not isinstance(data, dict):
        raise PolisError("Polis returned an invalid results payload", permanent=True)
    return validate_results(data, conversation_id, response.status_code)


def fetch_clusters(
    base_url: str, key: str, conversation_id: str, cycle_id: str | None = None
) -> ClustersPayload:
    """Fetch only consented xid/group assignments, with strict validation."""
    base = _base_url(base_url)
    url = f"{base}{CLUSTERS_PATH}{quote(conversation_id, safe='')}"
    try:
        response = httpx.get(url, headers=_headers(key), timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        raise PolisError(f"Could not reach the Polis instance: {type(exc).__name__}") from exc
    if response.status_code not in (200, 202):
        raise _results_refusal(response)
    content = getattr(response, "content", None)
    size = len(content) if isinstance(content, bytes) else len(response.text.encode("utf-8"))
    if size > MAX_RESULTS_BYTES:
        raise PolisError("Polis returned an oversized cluster payload", permanent=True)
    try:
        data = response.json()
        result = ClustersPayload.model_validate(data)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PolisError("Polis returned an invalid cluster payload", permanent=True) from exc
    if result.conversation_id != conversation_id or result.cycle_id != cycle_id:
        raise PolisError("Polis returned clusters for a different conversation or cycle", permanent=True)
    expected_status = 200 if result.calculation.status == "ready" else 202
    if response.status_code != expected_status:
        raise PolisError("Polis returned a mismatched cluster status", permanent=True)
    assigned = [assignment.xid for assignment in result.assignments]
    if len(set(assigned)) != len(assigned) or set(assigned) & set(result.ungrouped):
        raise PolisError("Polis returned duplicate or ambiguous cluster links", permanent=True)
    if len(set(result.ungrouped)) != len(result.ungrouped):
        raise PolisError("Polis returned duplicate ungrouped links", permanent=True)
    return result


def _result_content(result: ResultsPayload) -> dict:
    return result.model_dump(mode="json", by_alias=True)


def _result_hash(content: dict) -> str:
    stable = {key: value for key, value in content.items() if key != "generated_at"}
    canonical = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def store_result_snapshot(
    session: Session,
    assembly: Assembly,
    result: ResultsPayload,
    cycle: PolisCycle | None = None,
) -> tuple[PolisResultSnapshot, bool]:
    """Store a new version, or refresh the fetch time of identical content."""
    content = _result_content(result)
    digest = _result_hash(content)
    existing = session.execute(
        select(PolisResultSnapshot).where(
            PolisResultSnapshot.assembly_id == assembly.id,
            PolisResultSnapshot.conversation_id == result.conversation.id,
            PolisResultSnapshot.content_hash == digest,
        )
    ).scalar_one_or_none()
    now = utcnow()
    if existing is not None:
        if cycle is not None:
            existing.cycle_id = cycle.id
        existing.generated_at = result.generated_at
        existing.fetched_at = now
        existing.payload_json = json.dumps(content, ensure_ascii=False)
        return existing, False
    snapshot = PolisResultSnapshot(
        assembly_id=assembly.id,
        conversation_id=result.conversation.id,
        cycle_id=cycle.id if cycle is not None else None,
        schema_version=result.schema,
        content_hash=digest,
        status=result.calculation.status,
        math_tick=result.calculation.math_tick,
        generated_at=result.generated_at,
        fetched_at=now,
        payload_json=json.dumps(content, ensure_ascii=False),
    )
    session.add(snapshot)
    session.flush()
    return snapshot, True


def pull(
    session: Session,
    store: provider_config.ConfigStore,
    assembly: Assembly,
    cycle: PolisCycle | None = None,
) -> dict:
    """Fetch outside the transaction, then persist a deduplicated version."""
    base, key = provider_config.polis_config(store)
    if not base or not key:
        raise PolisError("Polis is not configured — add the instance URL and API key in Settings",
                         permanent=True)
    conversation_id = cycle.conversation_id if cycle is not None else assembly.polis_conversation_id
    if not conversation_id:
        raise PolisError("Send the statements to Polis before refreshing results", permanent=True)
    session.commit()
    result = fetch_results(base, key, conversation_id)
    snapshot, changed = store_result_snapshot(session, assembly, result, cycle)
    if cycle is not None:
        from citizens.services import polis_cycles as cycles_svc

        cycles_svc.mark_pull_result(session, cycle, snapshot)
    log.info(
        "polis_pull_completed",
        assembly_id=assembly.id,
        status=snapshot.status,
        changed=changed,
    )
    return {
        "snapshot_id": snapshot.id, "changed": changed, "status": snapshot.status,
        "cycle_id": cycle.id if cycle is not None else None,
    }


def latest_snapshot(
    session: Session,
    assembly_id: str,
    *,
    ready_only: bool = False,
    cycle_id: str | None = None,
) -> PolisResultSnapshot | None:
    query = select(PolisResultSnapshot).where(PolisResultSnapshot.assembly_id == assembly_id)
    if cycle_id is not None:
        query = query.where(PolisResultSnapshot.cycle_id == cycle_id)
    if ready_only:
        query = query.where(PolisResultSnapshot.status == "ready")
    return session.execute(
        query.order_by(PolisResultSnapshot.fetched_at.desc(), PolisResultSnapshot.id.desc()).limit(1)
    ).scalar_one_or_none()


def snapshot_summary(snapshot: PolisResultSnapshot) -> dict:
    return {
        "id": snapshot.id,
        "status": snapshot.status,
        "math_tick": snapshot.math_tick,
        "generated_at": iso(snapshot.generated_at),
        "fetched_at": iso(snapshot.fetched_at),
    }


def snapshot_result(snapshot: PolisResultSnapshot) -> dict:
    return {"snapshot": snapshot_summary(snapshot), "result": json.loads(snapshot.payload_json)}


def results_state(session: Session, assembly: Assembly) -> dict:
    from citizens.services import polis_cycles as cycles_svc

    cycle = cycles_svc.active(session, assembly)
    latest = latest_snapshot(
        session, assembly.id, cycle_id=cycle.id if cycle is not None else None
    )
    return {
        "cycle_id": cycle.id if cycle is not None else None,
        "latest": snapshot_result(latest) if latest is not None else None,
    }


def report_results(
    session: Session, assembly: Assembly, snapshot_id: str | None = None
) -> dict | None:
    """A selected ready snapshot, or the latest ready one, plus refresh state."""
    if not assembly.polis_conversation_id:
        return None
    from citizens.services import polis_cycles as cycles_svc

    cycle = cycles_svc.active(session, assembly)
    cycle_id = cycle.id if cycle is not None else None
    selected: PolisResultSnapshot | None
    if snapshot_id:
        # An explicitly pinned/public snapshot may belong to an earlier cycle.
        selected = session.execute(
            select(PolisResultSnapshot).where(
                PolisResultSnapshot.id == snapshot_id,
                PolisResultSnapshot.assembly_id == assembly.id,
                PolisResultSnapshot.status == "ready",
            )
        ).scalar_one_or_none()
        if selected is None:
            raise SnapshotNotFound(snapshot_id)
    else:
        selected = latest_snapshot(session, assembly.id, ready_only=True, cycle_id=cycle_id)
    available_query = select(PolisResultSnapshot).where(
        PolisResultSnapshot.assembly_id == assembly.id,
        PolisResultSnapshot.status == "ready",
    )
    if cycle is not None:
        available_query = available_query.where(PolisResultSnapshot.cycle_id == cycle.id)
    else:
        available_query = available_query.where(
            PolisResultSnapshot.conversation_id == assembly.polis_conversation_id
        )
    available = list(
        session.execute(
            available_query
            .order_by(PolisResultSnapshot.fetched_at.desc(), PolisResultSnapshot.id.desc())
            .limit(50)
        ).scalars()
    )
    latest = latest_snapshot(session, assembly.id, cycle_id=cycle_id)
    from citizens.services import job_failures

    return {
        "cycle_id": selected.cycle_id if selected is not None and selected.cycle_id else cycle_id,
        "selected_snapshot_id": selected.id if selected is not None else None,
        "available_snapshots": [snapshot_summary(snapshot) for snapshot in available],
        "latest_status": latest.status if latest is not None else None,
        "refresh_job": job_failures.latest_job_failure(
            session, "PULL_POLIS", "cycle_id", cycle.id
        ) if cycle is not None else job_failures.latest_job_failure(
            session, "PULL_POLIS", "assembly_id", assembly.id
        ),
        "result": _result_content(ResultsPayload.model_validate_json(selected.payload_json))
        if selected is not None
        else None,
    }


_POSITIONS_IN_MESSAGE = re.compile(r"positions ([0-9, ]+)")


def refused_positions(failure_detail: str | None) -> list[int]:
    """The positions named by a personal-data refusal, back out of the job's
    failure text (the job row is the only place the refusal is kept)."""
    if not failure_detail or "personal data" not in failure_detail:
        return []
    match = _POSITIONS_IN_MESSAGE.search(failure_detail)
    if not match:
        return []
    return [int(p) for p in match.group(1).replace(" ", "").split(",") if p.isdigit()]


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
