# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organizer actions for repeated Polis conversations of one assembly."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from citizens.db.session import get_db, get_read_db
from citizens.security.identity import CurrentUser
from citizens.services import polis_cycles as cycles_svc
from citizens.services import provider_config
from citizens.services.assemblies import get_owned_assembly
from citizens.services.audit import record_audit_event
from citizens.services.jobs import enqueue_job, has_live_job

router = APIRouter(prefix="/assemblies/{assembly_id}/polis/cycles")
DB = Annotated[Session, Depends(get_db, scope="function")]
ReadDB = Annotated[Session, Depends(get_read_db, scope="function")]


class SelectCycle(BaseModel):
    cycle_id: str = Field(min_length=1, max_length=36)


class AttachCycle(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=120)


@router.get("")
def list_cycles(assembly_id: str, user: CurrentUser, session: ReadDB):
    assembly = get_owned_assembly(session, assembly_id, user)
    return cycles_svc.listing(session, assembly)


@router.post("/select")
def select_cycle(assembly_id: str, data: SelectCycle, user: CurrentUser, session: DB):
    assembly = get_owned_assembly(session, assembly_id, user)
    try:
        cycle = cycles_svc.select_cycle(session, assembly, data.cycle_id)
    except cycles_svc.CycleError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    record_audit_event(session, "polis_cycle_selected", "polis_cycle", cycle.id, actor=user)
    return {"active_cycle_id": cycle.id, "cycle": cycles_svc.payload(session, cycle)}


@router.post("/start", status_code=202)
def start_cycle(assembly_id: str, user: CurrentUser, session: DB):
    """Start an empty, stable cycle before an assembly; PUSH_POLIS does HTTP."""
    assembly = get_owned_assembly(session, assembly_id, user)
    if not provider_config.polis_ready_cached():
        raise HTTPException(status_code=409, detail="Polis is not configured")
    cycle = cycles_svc.start_cycle(session, assembly)
    enqueue_job(
        session, "PUSH_POLIS",
        {"assembly_id": assembly.id, "cycle_id": cycle.id, "start_only": True},
        max_attempts=3,
    )
    record_audit_event(session, "polis_cycle_started", "polis_cycle", cycle.id, actor=user)
    return {"queued": True, "cycle": cycles_svc.payload(session, cycle)}


@router.post("/attach", status_code=202)
def attach_cycle(assembly_id: str, data: AttachCycle, user: CurrentUser, session: DB):
    """Attach by public id; the first pull proves the key owner may read it."""
    assembly = get_owned_assembly(session, assembly_id, user)
    if not provider_config.polis_ready_cached():
        raise HTTPException(status_code=409, detail="Polis is not configured")
    try:
        cycle, _ = cycles_svc.attach_cycle(session, assembly, data.conversation_id.strip())
    except cycles_svc.CycleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    queued = not has_live_job(session, "PULL_POLIS", "cycle_id", cycle.id)
    if queued:
        enqueue_job(
            session, "PULL_POLIS", {"assembly_id": assembly.id, "cycle_id": cycle.id},
            max_attempts=3,
        )
    record_audit_event(session, "polis_cycle_attached", "polis_cycle", cycle.id, actor=user)
    return {"queued": queued, "cycle": cycles_svc.payload(session, cycle)}


def _cycle(session: Session, assembly, cycle_id: str):
    cycle = cycles_svc.get(session, assembly, cycle_id)
    if cycle is None:
        raise HTTPException(status_code=404, detail="Polis cycle not found")
    return cycle


@router.get("/{cycle_id}/briefing")
def preview_briefing(assembly_id: str, cycle_id: str, user: CurrentUser, session: ReadDB):
    assembly = get_owned_assembly(session, assembly_id, user)
    cycle = _cycle(session, assembly, cycle_id)
    try:
        return cycles_svc.briefing_preview(session, assembly, cycle)
    except cycles_svc.CycleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{cycle_id}/briefing", status_code=201)
def create_briefing(assembly_id: str, cycle_id: str, user: CurrentUser, session: DB):
    """Turn the preview into a new draft round; a repeat is a 409, not an overwrite."""
    assembly = get_owned_assembly(session, assembly_id, user)
    cycle = _cycle(session, assembly, cycle_id)
    try:
        round_ = cycles_svc.create_briefing_round(session, assembly, cycle)
    except cycles_svc.CycleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit_event(
        session, "polis_briefing_round_created", "polis_cycle", cycle.id, actor=user,
        data={"round_id": round_.id, "snapshot_id": cycle.result_snapshot_id},
    )
    return {
        "round": {
            "id": round_.id, "position": round_.position, "title": round_.title,
            "question": round_.question, "status": round_.status,
        },
        "cycle": cycles_svc.payload(session, cycle),
    }
