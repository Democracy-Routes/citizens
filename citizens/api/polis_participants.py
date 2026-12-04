# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organizer API for consented Polis links and cluster-based table plans."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from citizens.db.models import PolisTablePlan
from citizens.db.session import get_db, get_read_db
from citizens.security.identity import CurrentUser
from citizens.services import polis_cycles as cycles_svc
from citizens.services import polis_participants as participants_svc
from citizens.services import provider_config
from citizens.services.assemblies import get_owned_assembly
from citizens.services.audit import record_audit_event
from citizens.services.jobs import enqueue_job, has_live_job

router = APIRouter(prefix="/assemblies/{assembly_id}/polis")
DB = Annotated[Session, Depends(get_db, scope="function")]
ReadDB = Annotated[Session, Depends(get_read_db, scope="function")]


class IssueLink(BaseModel):
    consent: bool


class TablePreviewIn(BaseModel):
    round_id: str
    mode: Literal["mixed", "homogeneous"] = "mixed"
    table_size: int | None = Field(default=None, ge=1)
    table_count: int | None = Field(default=None, ge=0)
    seed: str | None = Field(default=None, max_length=120)


def _cycle(session: Session, assembly, cycle_id: str):
    cycle = cycles_svc.get(session, assembly, cycle_id)
    if cycle is None:
        raise HTTPException(status_code=404, detail="Polis cycle not found")
    return cycle


def _participant(session: Session, assembly, participant_id: str):
    from citizens.db.models import Participant

    participant = session.get(Participant, participant_id)
    if participant is None or participant.assembly_id != assembly.id:
        raise HTTPException(status_code=404, detail="Participant not found")
    return participant


@router.get("/cycles/{cycle_id}/participants")
def list_participant_links(assembly_id: str, cycle_id: str, user: CurrentUser, session: ReadDB):
    assembly = get_owned_assembly(session, assembly_id, user)
    return participants_svc.list_links(session, assembly, _cycle(session, assembly, cycle_id))


@router.post("/cycles/{cycle_id}/participants/{participant_id}/link", status_code=201)
def issue_participant_link(
    assembly_id: str, cycle_id: str, participant_id: str, data: IssueLink,
    user: CurrentUser, session: DB
):
    """The organizer attests to explicit consent; no global xid whitelist changes."""
    assembly = get_owned_assembly(session, assembly_id, user)
    if not data.consent:
        raise HTTPException(status_code=409, detail="Explicit linkage consent is required")
    cycle = _cycle(session, assembly, cycle_id)
    participant = _participant(session, assembly, participant_id)
    try:
        link, url, created = participants_svc.issue_link(
            session, assembly, cycle, participant, actor=user, consent_method="ORGANIZER"
        )
    except participants_svc.ParticipantLinkError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit_event(
        session, "polis_participant_link_issued", "polis_participant_link", link.id, actor=user,
        data={"cycle_id": cycle.id, "participant_id": participant.id, "reissued": not created},
    )
    return {"url": url, "link": participants_svc.link_payload(link), "created": created}


@router.delete("/cycles/{cycle_id}/participants/{participant_id}/link", status_code=204)
def revoke_participant_link(
    assembly_id: str, cycle_id: str, participant_id: str, user: CurrentUser, session: DB
):
    from citizens.db.models import PolisParticipantLink

    assembly = get_owned_assembly(session, assembly_id, user)
    cycle = _cycle(session, assembly, cycle_id)
    participant = _participant(session, assembly, participant_id)
    link = session.execute(
        select(PolisParticipantLink).where(
            PolisParticipantLink.cycle_id == cycle.id,
            PolisParticipantLink.participant_id == participant.id,
        )
    ).scalar_one_or_none()
    if link is None:
        raise HTTPException(status_code=404, detail="Polis participant link not found")
    participants_svc.revoke_link(session, link)
    record_audit_event(
        session, "polis_participant_link_revoked", "polis_participant_link", link.id, actor=user,
        data={"cycle_id": cycle.id, "participant_id": participant.id},
    )
    return None


@router.post("/cycles/{cycle_id}/participants/refresh", status_code=202)
def refresh_participant_links(assembly_id: str, cycle_id: str, user: CurrentUser, session: DB):
    assembly = get_owned_assembly(session, assembly_id, user)
    cycle = _cycle(session, assembly, cycle_id)
    if not provider_config.polis_ready_cached() or not cycle.conversation_id:
        raise HTTPException(status_code=409, detail="Polis is not configured or has no conversation")
    if has_live_job(session, "PULL_POLIS_CLUSTERS", "cycle_id", cycle.id):
        return {"queued": False}
    enqueue_job(
        session, "PULL_POLIS_CLUSTERS", {"assembly_id": assembly.id, "cycle_id": cycle.id},
        max_attempts=3,
    )
    record_audit_event(
        session, "polis_participant_mapping_requested", "polis_cycle", cycle.id, actor=user
    )
    return {"queued": True}


@router.post("/cycles/{cycle_id}/table-preview", status_code=201)
def preview_cycle_tables(
    assembly_id: str, cycle_id: str, data: TablePreviewIn, user: CurrentUser, session: DB
):
    assembly = get_owned_assembly(session, assembly_id, user)
    cycle = _cycle(session, assembly, cycle_id)
    from citizens.db.models import Round

    round_ = session.get(Round, data.round_id)
    if round_ is None or round_.assembly_id != assembly.id:
        raise HTTPException(status_code=404, detail="Round not found")
    try:
        plan, created = participants_svc.preview_tables(
            session, assembly, cycle, round_, mode=data.mode, table_size=data.table_size,
            table_count=data.table_count, seed=data.seed,
        )
    except participants_svc.ParticipantLinkError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit_event(
        session, "polis_table_preview_created", "polis_table_plan", plan.id, actor=user,
        data={"cycle_id": cycle.id, "round_id": round_.id, "mode": plan.mode,
              "unchanged": not created},
    )
    return {**participants_svc.plan_payload(plan), "created": created}


@router.post("/table-plans/{plan_id}/apply")
def apply_table_plan(assembly_id: str, plan_id: str, user: CurrentUser, session: DB):
    assembly = get_owned_assembly(session, assembly_id, user)
    plan = session.get(PolisTablePlan, plan_id)
    if plan is None or plan.assembly_id != assembly.id:
        raise HTTPException(status_code=404, detail="Table plan not found")
    cycle = _cycle(session, assembly, plan.cycle_id)
    try:
        participants_svc.apply_tables(session, assembly, cycle, plan, user)
    except participants_svc.ParticipantLinkError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit_event(
        session, "polis_table_plan_applied", "polis_table_plan", plan.id, actor=user,
        data={"cycle_id": cycle.id, "round_id": plan.round_id, "mode": plan.mode},
    )
    return participants_svc.plan_payload(plan)
