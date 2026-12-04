# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organizer API for linear Citizens and Polis processes."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from citizens.api.assemblies import _detail as assembly_detail
from citizens.db.session import get_db, get_read_db
from citizens.domain import schemas
from citizens.security.identity import CurrentUser
from citizens.services import processes as svc

router = APIRouter(prefix="/processes")
DB = Annotated[Session, Depends(get_db, scope="function")]
ReadDB = Annotated[Session, Depends(get_read_db, scope="function")]


@router.get("/templates")
def list_templates(user: CurrentUser):
    return {"templates": svc.template_listing()}


@router.get("/{assembly_id}", response_model=schemas.ProcessDetail)
def get_process(assembly_id: str, user: CurrentUser, session: ReadDB):
    assembly = svc.get_owned_process(session, assembly_id, user)
    return svc.detail(session, assembly)


@router.post("", response_model=schemas.ProcessCreated, status_code=201)
def create_process(data: schemas.ProcessCreate, user: CurrentUser, session: DB):
    assembly = svc.create_process(session, user, data)
    return {
        "assembly": assembly_detail(session, assembly),
        "process": svc.detail(session, assembly),
    }


@router.put("/{assembly_id}", response_model=schemas.ProcessDetail)
def update_process(assembly_id: str, data: schemas.ProcessUpdate, user: CurrentUser, session: DB):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.update_process(session, assembly, data)
    return svc.detail(session, assembly)


@router.post("/{assembly_id}/steps", response_model=schemas.ProcessDetail, status_code=201)
def add_step(assembly_id: str, data: schemas.ProcessStepAdd, user: CurrentUser, session: DB):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.add_step(session, assembly, data)
    return svc.detail(session, assembly)


@router.put("/{assembly_id}/steps/order", response_model=schemas.ProcessDetail)
def reorder_steps(assembly_id: str, data: schemas.ProcessReorder, user: CurrentUser, session: DB):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.reorder(session, assembly, data)
    return svc.detail(session, assembly)


@router.put("/{assembly_id}/steps/{step_id}", response_model=schemas.ProcessDetail)
def update_step(
    assembly_id: str, step_id: str, data: schemas.ProcessStepUpdate,
    user: CurrentUser, session: DB,
):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.update_step(session, assembly, step_id, data)
    return svc.detail(session, assembly)


@router.post("/{assembly_id}/steps/{step_id}/activate", response_model=schemas.ProcessDetail)
def activate_step(
    assembly_id: str, step_id: str, data: schemas.ProcessRevisionIn,
    user: CurrentUser, session: DB,
):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.activate_step(session, assembly, step_id, data.expected_revision)
    return svc.detail(session, assembly)


@router.post("/{assembly_id}/steps/{step_id}/complete", response_model=schemas.ProcessDetail)
def complete_step(
    assembly_id: str, step_id: str, data: schemas.ProcessRevisionIn,
    user: CurrentUser, session: DB,
):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.complete_step(session, assembly, step_id, data.expected_revision)
    return svc.detail(session, assembly)


@router.delete("/{assembly_id}/steps/{step_id}", response_model=schemas.ProcessDetail)
def remove_step(
    assembly_id: str, step_id: str, data: schemas.ProcessRevisionIn,
    user: CurrentUser, session: DB,
):
    assembly = svc.get_owned_process(session, assembly_id, user)
    svc.remove_step(session, assembly, step_id, data.expected_revision)
    return svc.detail(session, assembly)
