# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Consented Polis participant links and safe cluster-based table plans."""

import hashlib
import json
from datetime import timedelta
from urllib.parse import urlencode, urlsplit, urlunsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from citizens.db.models import (
    Assembly,
    Participant,
    PolisCycle,
    PolisParticipantLink,
    PolisTablePlan,
    Recording,
    Round,
    Table,
    TableAssignment,
)
from citizens.db.models.base import utcnow
from citizens.security.invite_vault import decrypt_token, encrypt_token
from citizens.security.recorder_tokens import generate_token, hash_token
from citizens.services import polis as polis_svc
from citizens.services import provider_config
from citizens.services.polis_tables import assign_tables

LINK_LIFETIME_DAYS = 30


class ParticipantLinkError(Exception):
    pass


def _owned_cycle(assembly: Assembly, cycle: PolisCycle) -> None:
    if cycle.assembly_id != assembly.id:
        raise ParticipantLinkError("Polis cycle not found")


def _voting_url(base: str, xid: str) -> str:
    parts = urlsplit(base)
    query = urlencode({"xid": xid})
    return urlunsplit(parts._replace(query=f"{parts.query}&{query}" if parts.query else query))


def _active(link: PolisParticipantLink) -> bool:
    return link.revoked_at is None and link.expires_at > utcnow()


def link_url(cycle: PolisCycle, link: PolisParticipantLink) -> str | None:
    if not _active(link) or not cycle.polis_url:
        return None
    xid = decrypt_token(link.xid_encrypted)
    return _voting_url(cycle.polis_url, xid) if xid else None


def issue_link(
    session: Session,
    assembly: Assembly,
    cycle: PolisCycle,
    participant: Participant,
    *,
    actor: str,
    consent_method: str,
) -> tuple[PolisParticipantLink, str, bool]:
    """Issue only after the caller has explicitly recorded linkage consent."""
    _owned_cycle(assembly, cycle)
    if participant.assembly_id != assembly.id:
        raise ParticipantLinkError("Participant not found")
    if consent_method not in ("ORGANIZER", "PARTICIPANT"):
        raise ParticipantLinkError("Consent must come from the organizer or participant")
    if not cycle.conversation_id or not cycle.polis_url:
        raise ParticipantLinkError("Start or attach the Polis conversation first")
    link = session.execute(
        select(PolisParticipantLink).where(
            PolisParticipantLink.cycle_id == cycle.id,
            PolisParticipantLink.participant_id == participant.id,
        )
    ).scalar_one_or_none()
    if link is not None and _active(link):
        url = link_url(cycle, link)
        if url is not None:
            return link, url, False

    now = utcnow()
    xid = generate_token()
    if link is None:
        link = PolisParticipantLink(
            assembly_id=assembly.id, cycle_id=cycle.id, participant_id=participant.id,
            xid_hash=hash_token(xid), xid_encrypted=encrypt_token(xid),
        )
        session.add(link)
    else:
        # Revocation erases the reusable credential; reissue gets fresh randomness.
        link.xid_hash = hash_token(xid)
        link.xid_encrypted = encrypt_token(xid)
    link.consent_method = consent_method
    link.consent_at = now
    link.issued_by = actor
    link.expires_at = now + timedelta(days=LINK_LIFETIME_DAYS)
    link.revoked_at = None
    link.group_id = None
    link.mapping_state = "PENDING"
    link.mapped_at = None
    link.math_tick = None
    session.flush()
    return link, _voting_url(cycle.polis_url, xid), True


def revoke_link(session: Session, link: PolisParticipantLink) -> None:
    link.revoked_at = utcnow()
    link.xid_encrypted = ""
    link.group_id = None
    link.mapping_state = "PENDING"
    link.mapped_at = None
    link.math_tick = None


def link_payload(link: PolisParticipantLink) -> dict:
    return {
        "participant_id": link.participant_id,
        "state": (
            "REVOKED" if link.revoked_at is not None
            else "EXPIRED" if link.expires_at <= utcnow()
            else "ISSUED"
        ),
        "consent_method": link.consent_method,
        "consent_at": polis_svc.iso(link.consent_at),
        "expires_at": polis_svc.iso(link.expires_at),
        "revoked_at": polis_svc.iso(link.revoked_at),
        "mapping_state": link.mapping_state,
        "group_id": link.group_id,
        "mapped_at": polis_svc.iso(link.mapped_at),
        "math_tick": link.math_tick,
    }


def list_links(session: Session, assembly: Assembly, cycle: PolisCycle) -> dict:
    _owned_cycle(assembly, cycle)
    links = {
        link.participant_id: link
        for link in session.execute(
            select(PolisParticipantLink).where(PolisParticipantLink.cycle_id == cycle.id)
        ).scalars()
    }
    return {
        "cycle_id": cycle.id,
        "participants": [
            {
                "participant_id": participant.id,
                "label": participant.label,
                "name": participant.name,
                "link": link_payload(links[participant.id]) if participant.id in links else None,
            }
            for participant in sorted(assembly.participants, key=lambda row: row.label)
        ],
    }


def refresh_mappings(
    session: Session,
    store: provider_config.ConfigStore,
    assembly: Assembly,
    cycle: PolisCycle,
) -> dict:
    """Refresh existing links in place; unknown xids never create participants."""
    _owned_cycle(assembly, cycle)
    base, key = provider_config.polis_config(store)
    if not base or not key or not cycle.conversation_id:
        raise polis_svc.PolisError("Polis is not configured or the cycle has no conversation",
                                   permanent=True)
    session.commit()
    result = polis_svc.fetch_clusters(base, key, cycle.conversation_id, cycle.id)
    if result.calculation.status == "not_ready":
        return {"status": "not_ready", "mapped": 0, "ungrouped": 0}
    by_xid = {assignment.xid: assignment.group_id for assignment in result.assignments}
    links = list(session.execute(
        select(PolisParticipantLink).where(PolisParticipantLink.cycle_id == cycle.id)
    ).scalars())
    mapped = ungrouped = 0
    now = utcnow()
    for link in links:
        if not _active(link):
            continue
        xid = decrypt_token(link.xid_encrypted)
        if not xid:
            continue
        group_id = by_xid.get(xid)
        link.group_id = group_id
        link.mapping_state = "MAPPED" if group_id is not None else "UNGROUPED"
        link.mapped_at = now
        link.math_tick = result.calculation.math_tick
        if group_id is None:
            ungrouped += 1
        else:
            mapped += 1
    return {
        "status": "ready", "mapped": mapped, "ungrouped": ungrouped,
        "math_tick": result.calculation.math_tick,
    }


def _mapping_participants(
    session: Session, assembly: Assembly, cycle: PolisCycle
) -> list[dict]:
    links = {
        link.participant_id: link
        for link in session.execute(
            select(PolisParticipantLink).where(PolisParticipantLink.cycle_id == cycle.id)
        ).scalars()
    }
    rows = []
    for participant in sorted(assembly.participants, key=lambda row: row.id):
        link = links.get(participant.id)
        grouped = link is not None and _active(link) and link.mapping_state == "MAPPED"
        rows.append({
            "id": participant.id,
            "cluster": str(link.group_id) if grouped and link.group_id is not None else None,
        })
    return rows


def _mapping_hash(participants: list[dict]) -> str:
    canonical = json.dumps(participants, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def plan_payload(plan: PolisTablePlan) -> dict:
    return {
        "id": plan.id,
        "cycle_id": plan.cycle_id,
        "round_id": plan.round_id,
        "status": plan.status,
        "created_at": polis_svc.iso(plan.created_at),
        "applied_at": polis_svc.iso(plan.applied_at),
        "applied_by": plan.applied_by,
        "preview": json.loads(plan.preview_json),
    }


def preview_tables(
    session: Session,
    assembly: Assembly,
    cycle: PolisCycle,
    round_: Round,
    *,
    mode: str = "mixed",
    table_size: int | None = None,
    table_count: int | None = None,
    seed: str | None = None,
) -> tuple[PolisTablePlan, bool]:
    _owned_cycle(assembly, cycle)
    if round_.assembly_id != assembly.id:
        raise ParticipantLinkError("Round not found")
    if round_.status != "NOT_STARTED":
        raise ParticipantLinkError("Table previews require a not-started round")
    if table_count is None:
        table_count = len(round_.tables) or assembly.default_table_count or None
    seed = seed or f"{cycle.id}:{round_.id}"
    participants = _mapping_participants(session, assembly, cycle)
    try:
        preview = assign_tables(
            participants, mode=mode, table_size=table_size, table_count=table_count, seed=seed
        )
    except ValueError as exc:
        raise ParticipantLinkError(str(exc)) from exc
    digest = _mapping_hash(participants)
    existing = session.execute(
        select(PolisTablePlan).where(
            PolisTablePlan.cycle_id == cycle.id,
            PolisTablePlan.round_id == round_.id,
            PolisTablePlan.mode == mode,
            PolisTablePlan.mapping_hash == digest,
            PolisTablePlan.table_size == table_size,
            PolisTablePlan.table_count == table_count,
            PolisTablePlan.seed == seed,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False
    plan = PolisTablePlan(
        assembly_id=assembly.id, cycle_id=cycle.id, round_id=round_.id, mode=mode,
        seed=seed, table_size=table_size, table_count=table_count, mapping_hash=digest,
        preview_json=json.dumps(preview),
    )
    session.add(plan)
    session.flush()
    return plan, True


def apply_tables(
    session: Session, assembly: Assembly, cycle: PolisCycle, plan: PolisTablePlan, actor: str
) -> PolisTablePlan:
    """Apply only a current preview to an empty, not-started round."""
    _owned_cycle(assembly, cycle)
    if plan.cycle_id != cycle.id or plan.assembly_id != assembly.id:
        raise ParticipantLinkError("Table plan not found")
    if plan.status == "APPLIED":
        return plan
    round_ = session.get(Round, plan.round_id)
    if round_ is None or round_.assembly_id != assembly.id or round_.status != "NOT_STARTED":
        raise ParticipantLinkError("Assignments can be applied only to a not-started round")
    recordings = session.execute(
        select(func.count()).select_from(Recording).where(Recording.round_id == round_.id)
    ).scalar_one()
    assignments = session.execute(
        select(func.count()).select_from(TableAssignment).where(TableAssignment.round_id == round_.id)
    ).scalar_one()
    if recordings or assignments:
        raise ParticipantLinkError("The round already has recordings or assignments")
    current_hash = _mapping_hash(_mapping_participants(session, assembly, cycle))
    if current_hash != plan.mapping_hash:
        raise ParticipantLinkError("The group mapping changed; preview the tables again")
    preview = json.loads(plan.preview_json)
    tables = {table.number: table for table in round_.tables}
    for row in preview["assignments"]:
        number = row["table_number"]
        if number not in tables:
            table = Table(round_id=round_.id, number=number)
            session.add(table)
            session.flush()
            tables[number] = table
        session.add(TableAssignment(
            round_id=round_.id, table_id=tables[number].id,
            participant_id=row["participant_id"],
        ))
    plan.status = "APPLIED"
    plan.applied_at = utcnow()
    plan.applied_by = actor
    session.flush()
    return plan
