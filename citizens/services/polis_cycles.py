# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Selection and provenance for repeated Polis conversations of an assembly."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from citizens.db.models import Assembly, PolisCycle, PolisResultSnapshot, Round
from citizens.db.models.base import utcnow
from citizens.services.polis import iso
from citizens.services.report_text import text

CONVERSATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$")


class CycleError(Exception):
    pass


def get(session: Session, assembly: Assembly, cycle_id: str) -> PolisCycle | None:
    cycle = session.get(PolisCycle, cycle_id)
    return cycle if cycle is not None and cycle.assembly_id == assembly.id else None


def active(session: Session, assembly: Assembly, *, create: bool = False) -> PolisCycle | None:
    if assembly.active_polis_cycle_id:
        found = get(session, assembly, assembly.active_polis_cycle_id)
        if found is not None:
            return found
    if assembly.polis_conversation_id:
        found = session.execute(
            select(PolisCycle).where(
                PolisCycle.assembly_id == assembly.id,
                PolisCycle.conversation_id == assembly.polis_conversation_id,
            )
        ).scalar_one_or_none()
        if found is not None:
            if assembly.active_polis_cycle_id != found.id:
                assembly.active_polis_cycle_id = found.id
            return found
    if not create:
        return None
    cycle = create_cycle(session, assembly)
    if assembly.polis_conversation_id:
        cycle.conversation_id = assembly.polis_conversation_id
        cycle.polis_url = assembly.polis_url
        cycle.polis_moderation_url = assembly.polis_moderation_url
        cycle.polis_report_url = assembly.polis_report_url
        cycle.pushed_at = assembly.polis_pushed_at
        cycle.status = "ACTIVE"
        select_cycle(session, assembly, cycle.id)
    return cycle


def create_cycle(
    session: Session,
    assembly: Assembly,
    *,
    origin: str = "CITIZENS",
    direction: str = "CITIZENS_TO_POLIS",
) -> PolisCycle:
    cycle = PolisCycle(
        assembly_id=assembly.id, origin=origin, direction=direction, status="PLANNED"
    )
    session.add(cycle)
    session.flush()
    return cycle


def mirror_legacy_fields(assembly: Assembly, cycle: PolisCycle) -> None:
    """Legacy clients continue to see the active cycle in the old fields."""
    assembly.polis_conversation_id = cycle.conversation_id
    assembly.polis_url = cycle.polis_url
    assembly.polis_moderation_url = cycle.polis_moderation_url
    assembly.polis_report_url = cycle.polis_report_url
    assembly.polis_pushed_at = cycle.pushed_at


def select_cycle(session: Session, assembly: Assembly, cycle_id: str) -> PolisCycle:
    cycle = get(session, assembly, cycle_id)
    if cycle is None:
        raise CycleError("Polis cycle not found")
    assembly.active_polis_cycle_id = cycle.id
    mirror_legacy_fields(assembly, cycle)
    return cycle


def start_cycle(session: Session, assembly: Assembly) -> PolisCycle:
    """A new empty conversation whose first direction is results back to Citizens."""
    cycle = create_cycle(
        session, assembly, origin="CITIZENS", direction="POLIS_TO_CITIZENS"
    )
    select_cycle(session, assembly, cycle.id)
    return cycle


def attach_cycle(
    session: Session, assembly: Assembly, conversation_id: str
) -> tuple[PolisCycle, bool]:
    """Attach a conversation; PULL_POLIS proves key ownership before activation."""
    if not CONVERSATION_ID.fullmatch(conversation_id):
        raise CycleError("Conversation id must be 1-120 letters, digits, underscores or hyphens")
    existing = session.execute(
        select(PolisCycle).where(PolisCycle.conversation_id == conversation_id)
    ).scalar_one_or_none()
    if existing is not None:
        if existing.assembly_id != assembly.id:
            raise CycleError("That Polis conversation is already attached to another assembly")
        select_cycle(session, assembly, existing.id)
        return existing, False
    cycle = create_cycle(
        session, assembly, origin="POLIS", direction="POLIS_TO_CITIZENS"
    )
    cycle.conversation_id = conversation_id
    cycle.status = "CHECKING"
    select_cycle(session, assembly, cycle.id)
    return cycle, True


def for_result(
    session: Session, assembly: Assembly, cycle_id: str | None = None
) -> PolisCycle | None:
    if cycle_id:
        return get(session, assembly, cycle_id)
    return active(session, assembly)


def latest_snapshot(
    session: Session, cycle: PolisCycle, *, ready_only: bool = False
) -> PolisResultSnapshot | None:
    query = select(PolisResultSnapshot).where(PolisResultSnapshot.cycle_id == cycle.id)
    if ready_only:
        query = query.where(PolisResultSnapshot.status == "ready")
    return session.execute(
        query.order_by(PolisResultSnapshot.fetched_at.desc(), PolisResultSnapshot.id.desc()).limit(1)
    ).scalar_one_or_none()


def payload(session: Session, cycle: PolisCycle) -> dict:
    latest = latest_snapshot(session, cycle)
    return {
        "id": cycle.id,
        "conversation_id": cycle.conversation_id,
        "origin": cycle.origin,
        "direction": cycle.direction,
        "status": cycle.status,
        "url": cycle.polis_url,
        "moderation_url": cycle.polis_moderation_url,
        "report_url": cycle.polis_report_url,
        "round_id": cycle.round_id,
        "result_snapshot_id": cycle.result_snapshot_id,
        "pushed_at": iso(cycle.pushed_at),
        "results_fetched_at": iso(cycle.results_fetched_at),
        "closed_at": iso(cycle.closed_at),
        "created_at": iso(cycle.created_at),
        "latest_status": latest.status if latest is not None else None,
        "latest_math_tick": latest.math_tick if latest is not None else None,
    }


def listing(session: Session, assembly: Assembly) -> dict:
    rows = list(session.execute(
        select(PolisCycle)
        .where(PolisCycle.assembly_id == assembly.id)
        .order_by(PolisCycle.created_at, PolisCycle.id)
    ).scalars())
    return {
        "active_cycle_id": assembly.active_polis_cycle_id,
        "cycles": [payload(session, cycle) for cycle in rows],
    }


def mark_pull_result(
    session: Session, cycle: PolisCycle, snapshot: PolisResultSnapshot
) -> None:
    cycle.status = "ACTIVE"
    cycle.results_fetched_at = utcnow()
    cycle.result_snapshot_id = snapshot.id
    if cycle.direction == "POLIS_TO_CITIZENS" and cycle.origin == "CITIZENS":
        cycle.direction = "BIDIRECTIONAL"


def _briefing_snapshot(session: Session, cycle: PolisCycle) -> PolisResultSnapshot:
    snapshot = (
        session.get(PolisResultSnapshot, cycle.result_snapshot_id)
        if cycle.result_snapshot_id else None
    )
    if snapshot is not None and snapshot.cycle_id == cycle.id and snapshot.status == "ready":
        return snapshot
    latest = latest_snapshot(session, cycle, ready_only=True)
    if latest is None:
        raise CycleError("No ready Polis result is available for a briefing")
    return latest


def briefing_preview(session: Session, assembly: Assembly, cycle: PolisCycle) -> dict:
    """Deterministic draft question material; no AI and no database writes."""
    snapshot = _briefing_snapshot(session, cycle)
    import json

    result = json.loads(snapshot.payload_json)
    language = assembly.language
    participation = result["participation"]
    lines = [
        text(
            language, "polis_participation", voters=participation["voters"],
            participants=participation["participants"],
            analysis=participation["voters_in_analysis"],
        ),
        "",
    ]
    statements = {statement["tid"]: statement["text"] for statement in result["statements"]}
    for direction in ("agree", "disagree"):
        entries = result["consensus"][direction]
        if entries:
            lines.append(text(language, f"polis_consensus_{direction}") + ":")
            lines.extend(f"- {entry['text']}" for entry in entries)
            lines.append("")
    for group in result["groups"]:
        representatives = [s for s in group["statements"] if s["representative"]]
        if not representatives:
            continue
        lines.append(text(language, "polis_group", number=group["id"] + 1, size=group["size"]))
        lines.extend(f"- {statements[s['tid']]}" for s in representatives)
        lines.append("")
    lines.append(text(language, "polis_briefing_prompt"))
    return {
        "cycle_id": cycle.id,
        "conversation_id": cycle.conversation_id,
        "snapshot_id": snapshot.id,
        "question": "\n".join(lines).strip(),
    }


def create_briefing_round(session: Session, assembly: Assembly, cycle: PolisCycle) -> Round:
    """Create a new draft round once; never overwrite an existing round."""
    if cycle.round_id:
        existing = session.get(Round, cycle.round_id)
        if existing is not None:
            raise CycleError("This cycle already has a draft briefing round")
    preview = briefing_preview(session, assembly, cycle)
    position = max((round_.position for round_ in assembly.rounds), default=0) + 1
    round_ = Round(
        assembly_id=assembly.id,
        position=position,
        title=text(assembly.language, "polis_briefing_title"),
        question=preview["question"],
        objective="",
        duration_minutes=30,
        status="NOT_STARTED",
    )
    session.add(round_)
    session.flush()
    cycle.round_id = round_.id
    return round_
