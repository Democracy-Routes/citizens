# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Organizer report endpoints: JSON structure, Markdown/PDF download, publish."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from citizens.api.downloads import download_headers
from citizens.db.models import Finding
from citizens.db.models.base import utcnow
from citizens.db.session import get_db, get_read_db
from citizens.security.identity import CurrentUser
from citizens.services import lifecycle, zero_retention
from citizens.services.assemblies import get_owned_assembly
from citizens.services.audit import record_audit_event
from citizens.services.branding import logo_path, organization_name
from citizens.services.polis import SnapshotNotFound
from citizens.services.report import build_report, render_markdown
from citizens.services.report_pdf import render_pdf

router = APIRouter()

DB = Annotated[Session, Depends(get_db, scope="function")]
# Rendering a report reads every transcript and finding, and the PDF path also
# asks Nextcloud for the organization name over OCS. None of that may happen
# while holding SQLite's single writer slot.
ReadDB = Annotated[Session, Depends(get_read_db, scope="function")]


def _report_filename(name: str, ext: str) -> str:
    return f"{name[:40].replace(' ', '-')}-report.{ext}"


def _require_closed(assembly) -> None:
    """Exports are the final artifact: they exist once the session is closed."""
    if assembly.closed_at is None:
        raise HTTPException(
            status_code=409,
            detail="Close the session to create the final report",
        )


def _build_report(session, assembly, include_drafts: bool, polis_snapshot_id: str | None) -> dict:
    try:
        return build_report(
            session, assembly,
            include_drafts=include_drafts,
            polis_snapshot_id=polis_snapshot_id,
        )
    except SnapshotNotFound as exc:
        raise HTTPException(status_code=404, detail="Polis result snapshot not found") from exc


@router.get("/assemblies/{assembly_id}/report")
def assembly_report(
    assembly_id: str,
    user: CurrentUser,
    session: ReadDB,
    include_drafts: Annotated[bool, Query()] = False,
    polis_snapshot_id: Annotated[str | None, Query()] = None,
):
    assembly = get_owned_assembly(session, assembly_id, user)
    return _build_report(session, assembly, include_drafts, polis_snapshot_id)


@router.get("/assemblies/{assembly_id}/report.md")
def assembly_report_markdown(
    assembly_id: str,
    user: CurrentUser,
    session: ReadDB,
    include_drafts: Annotated[bool, Query()] = False,
    polis_snapshot_id: Annotated[str | None, Query()] = None,
):
    assembly = get_owned_assembly(session, assembly_id, user)
    _require_closed(assembly)
    markdown = render_markdown(
        _build_report(session, assembly, include_drafts, polis_snapshot_id)
    )
    return PlainTextResponse(
        markdown,
        media_type="text/markdown; charset=utf-8",
        headers=download_headers(_report_filename(assembly.name, "md")),
    )


@router.get("/assemblies/{assembly_id}/report.pdf")
def assembly_report_pdf(
    assembly_id: str,
    user: CurrentUser,
    session: ReadDB,
    include_drafts: Annotated[bool, Query()] = False,
    polis_snapshot_id: Annotated[str | None, Query()] = None,
):
    assembly = get_owned_assembly(session, assembly_id, user)
    _require_closed(assembly)
    retained = zero_retention.retained_pdf_path(assembly.id)
    if assembly.zero_retention_done_at is not None and retained.is_file():
        # the transcripts are gone: the PDF written before they went is the
        # report, quotations included
        pdf = retained.read_bytes()
    else:
        pdf = render_pdf(
            _build_report(session, assembly, include_drafts, polis_snapshot_id),
            logo_path(),
            organization_name(),
        )
    return Response(
        pdf,
        media_type="application/pdf",
        headers=download_headers(_report_filename(assembly.name, "pdf")),
    )


@router.post("/assemblies/{assembly_id}/close")
def close_session(assembly_id: str, user: CurrentUser, session: DB):
    """Finish the assembly: no more recordings, and the report becomes final
    (frozen, so reopening cannot change what participants already read)."""
    assembly = get_owned_assembly(session, assembly_id, user)
    lifecycle.close_assembly(session, assembly)
    record_audit_event(
        session, "assembly_closed", "assembly", assembly.id, actor=user,
        data=lifecycle.assembly_progress(session, assembly),
    )
    return {
        "closed_at": assembly.closed_at.isoformat(),
        "progress": lifecycle.assembly_progress(session, assembly),
    }


@router.delete("/assemblies/{assembly_id}/close", status_code=204)
def reopen_session(assembly_id: str, user: CurrentUser, session: DB):
    assembly = get_owned_assembly(session, assembly_id, user)
    lifecycle.reopen_assembly(session, assembly)
    record_audit_event(session, "assembly_reopened", "assembly", assembly.id, actor=user)


@router.post("/assemblies/{assembly_id}/report/refresh")
def refresh_final_report(
    assembly_id: str,
    user: CurrentUser,
    session: DB,
    polis_snapshot_id: Annotated[str | None, Query()] = None,
):
    """Re-freeze the published version from current content and the selected Polis result."""
    assembly = get_owned_assembly(session, assembly_id, user)
    _require_closed(assembly)
    try:
        lifecycle.snapshot_final_report(session, assembly, polis_snapshot_id=polis_snapshot_id)
    except SnapshotNotFound as exc:
        raise HTTPException(status_code=404, detail="Polis result snapshot not found") from exc
    record_audit_event(session, "final_report_refreshed", "assembly", assembly.id, actor=user)
    return {"final_report_at": assembly.final_report_at.isoformat()}


@router.post("/assemblies/{assembly_id}/synthesis", status_code=202)
def generate_synthesis(assembly_id: str, user: CurrentUser, session: DB):
    """How the discussion developed across sessions: queue the synthesis
    (at least two sessions with a summary). Happens by itself at closing;
    this is for an organizer who wants it earlier or again."""
    from citizens.jobs.handlers import maybe_enqueue_synthesis
    from citizens.services.jobs import enqueue_job, has_live_job

    assembly = get_owned_assembly(session, assembly_id, user)
    summarised = [r for r in assembly.rounds if r.analysis_summary]
    if len(summarised) < 2:
        raise HTTPException(
            status_code=409, detail="The synthesis needs at least two sessions with a summary"
        )
    queued = maybe_enqueue_synthesis(session, assembly)
    if not queued and not has_live_job(session, "ANALYZE_ASSEMBLY", "assembly_id", assembly.id):
        # a round analysis is running: queue anyway, the runner orders them
        enqueue_job(session, "ANALYZE_ASSEMBLY", {"assembly_id": assembly.id})
        queued = True
    record_audit_event(session, "synthesis_requested", "assembly", assembly.id, actor=user)
    return {"queued": queued, "sessions": len(summarised)}


@router.get("/assemblies/{assembly_id}/progress")
def assembly_progress(assembly_id: str, user: CurrentUser, session: ReadDB):
    from citizens.services import job_failures

    assembly = get_owned_assembly(session, assembly_id, user)
    # a synthesis or a session's cross-table analysis that failed used to
    # fail silently: the Report tab just never changed (R25)
    synthesis = job_failures.latest_job_failure(
        session, "ANALYZE_ASSEMBLY", "assembly_id", assembly.id
    )
    rounds = {}
    for round_ in assembly.rounds:
        failure = job_failures.latest_job_failure(session, "ANALYZE_ROUND", "round_id", round_.id)
        if failure and failure["state"] == "FAILED":
            rounds[round_.id] = failure
    return {
        **lifecycle.assembly_progress(session, assembly),
        "failures": {
            "synthesis": synthesis if synthesis and synthesis["state"] == "FAILED" else None,
            "rounds": rounds,
        },
    }


@router.post("/assemblies/{assembly_id}/report/publish")
def publish_report(
    assembly_id: str,
    user: CurrentUser,
    session: DB,
    polis_snapshot_id: Annotated[str | None, Query()] = None,
):
    """Publish the report and pin its selected Polis version, if one exists."""
    from citizens.services import polis as polis_svc

    assembly = get_owned_assembly(session, assembly_id, user)
    if assembly.auto_organized:
        drafts = session.scalar(
            select(func.count()).select_from(Finding).where(
                Finding.assembly_id == assembly.id, Finding.status == "DRAFT"
            )
        )
        if drafts:
            raise HTTPException(status_code=409, detail="Review and approve all findings before publishing")
    try:
        results = polis_svc.report_results(session, assembly, snapshot_id=polis_snapshot_id)
    except SnapshotNotFound as exc:
        raise HTTPException(status_code=404, detail="Polis result snapshot not found") from exc
    assembly.polis_published_snapshot_id = results["selected_snapshot_id"] if results else None
    if assembly.closed_at is not None:
        lifecycle.snapshot_final_report(session, assembly, polis_snapshot_id=polis_snapshot_id)
    assembly.report_published_at = utcnow()
    record_audit_event(
        session, "report_published", "assembly", assembly.id, actor=user,
        data={"polis_snapshot_id": assembly.polis_published_snapshot_id},
    )
    return {"published_at": assembly.report_published_at.isoformat()}


@router.delete("/assemblies/{assembly_id}/report/publish", status_code=204)
def unpublish_report(assembly_id: str, user: CurrentUser, session: DB):
    assembly = get_owned_assembly(session, assembly_id, user)
    assembly.report_published_at = None
    record_audit_event(session, "report_unpublished", "assembly", assembly.id, actor=user)
