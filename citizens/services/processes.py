# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linear process plans built from existing Citizens rounds and Polis cycles."""

import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from citizens.db.models import Assembly, PolisCycle, ProcessStep, Round, Table
from citizens.db.models.base import new_uuid, utcnow
from citizens.domain import schemas
from citizens.domain.tables import color_for
from citizens.services import assemblies as assemblies_svc
from citizens.services import invites as invite_svc
from citizens.services import polis_cycles as cycles_svc
from citizens.services import provider_config
from citizens.services import seeds as seeds_svc
from citizens.services.assemblies import get_owned_assembly
from citizens.services.audit import record_audit_event
from citizens.services.jobs import enqueue_job, has_live_job
from citizens.services.polis_cycles import CONVERSATION_ID
from citizens.services.polis_cycles import payload as cycle_payload

TEMPLATES = {
    "citizens": ["CITIZENS_SESSION"],
    "polis": ["POLIS_POLL"],
    "polis-citizens": ["POLIS_POLL", "CITIZENS_SESSION"],
    "citizens-polis": ["CITIZENS_SESSION", "POLIS_POLL"],
    "polis-citizens-polis": ["POLIS_POLL", "CITIZENS_SESSION", "POLIS_POLL"],
    "polis-homogeneous-mixed-polis": [
        "POLIS_POLL",
        "CITIZENS_SESSION",
        "CITIZENS_SESSION",
        "POLIS_POLL",
    ],
}


def template_listing() -> list[dict]:
    templates = []
    for template_id, types in TEMPLATES.items():
        steps = []
        for position, type_ in enumerate(types, start=1):
            configuration = default_configuration(type_)
            if template_id == "polis-homogeneous-mixed-polis" and type_ == "CITIZENS_SESSION":
                configuration["table_mode"] = "homogeneous" if position == 2 else "mixed"
            steps.append({
                "type": type_,
                "title": "Citizens discussion" if type_ == "CITIZENS_SESSION" else "Polis poll",
                "configuration": configuration,
            })
        templates.append({"id": template_id, "steps": steps})
    return templates


def default_configuration(type_: str) -> dict:
    if type_ == "CITIZENS_SESSION":
        return {
            "question": "",
            "objective": "",
            "duration_minutes": 30,
            "use_previous_results": True,
            "table_mode": "normal",
            "table_size": None,
            "table_count": None,
            "seed": "",
        }
    if type_ == "POLIS_POLL":
        return {"action": "new", "conversation_id": ""}
    raise HTTPException(status_code=422, detail="Unknown process step type")


def validate_configuration(type_: str, configuration: dict[str, object]) -> dict:
    unknown = set(configuration) - set(default_configuration(type_))
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"Unknown process configuration: {', '.join(sorted(unknown))}"
        )
    value = default_configuration(type_) | configuration
    if type_ == "POLIS_POLL":
        if value["action"] not in {"new", "attach"}:
            raise HTTPException(status_code=422, detail="Polis action must be new or attach")
        conversation_id = value["conversation_id"]
        if not isinstance(conversation_id, str):
            raise HTTPException(status_code=422, detail="Conversation id must be text")
        conversation_id = conversation_id.strip()
        if value["action"] == "attach" and not CONVERSATION_ID.fullmatch(conversation_id):
            raise HTTPException(status_code=422, detail="A valid Polis conversation id is required")
        if value["action"] == "new" and conversation_id:
            raise HTTPException(
                status_code=422, detail="A new Polis conversation cannot have an existing id"
            )
        return {"action": value["action"], "conversation_id": conversation_id}

    for field, maximum in (("question", 4000), ("objective", 2000), ("seed", 120)):
        if not isinstance(value[field], str) or len(value[field]) > maximum:
            raise HTTPException(status_code=422, detail=f"Invalid {field.replace('_', ' ')}")
        value[field] = value[field].strip()
    duration = value["duration_minutes"]
    if isinstance(duration, bool) or not isinstance(duration, int) or not 0 <= duration <= 600:
        raise HTTPException(status_code=422, detail="Duration must be between 0 and 600 minutes")
    if not isinstance(value["use_previous_results"], bool):
        raise HTTPException(status_code=422, detail="Use previous results must be true or false")
    if value["table_mode"] not in {"normal", "mixed", "homogeneous"}:
        raise HTTPException(status_code=422, detail="Unknown table mode")
    for field in ("table_size", "table_count"):
        number = value[field]
        if number is not None and (
            isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= 200
        ):
            raise HTTPException(status_code=422, detail=f"Invalid {field.replace('_', ' ')}")
    if value["table_mode"] == "normal" and any(
        value[field] is not None for field in ("table_size", "table_count")
    ):
        raise HTTPException(
            status_code=422, detail="Table size or count requires a Polis cluster table mode"
        )
    return value


def create_process(session: Session, user_id: str, data: schemas.ProcessCreate) -> Assembly:
    if data.assembly.rounds:
        raise HTTPException(
            status_code=422, detail="Process steps replace the assembly wizard's rounds"
        )
    assembly = assemblies_svc.create_assembly(session, user_id, data.assembly)
    assembly.kind = "process"
    for position, step_in in enumerate(data.steps, start=1):
        configuration = validate_configuration(step_in.type, step_in.configuration)
        title = step_in.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="Step title cannot be empty")
        assembly.process_steps.append(ProcessStep(
            position=position,
            revision=1,
            type=step_in.type,
            status="PLANNED",
            title=title,
            configuration_json=json.dumps(configuration),
        ))
    session.flush()
    if data.participants:
        assemblies_svc.add_participants(session, assembly, data.participants)
    record_audit_event(
        session, "process_created", "process", assembly.id, actor=user_id,
        data={"steps": len(data.steps)},
    )
    session.flush()
    return assembly


def _checked_steps(
    session: Session, assembly: Assembly, expected_revision: int
) -> list[ProcessStep]:
    rows = steps(session, assembly.id)
    if not rows or revision(rows) != expected_revision:
        raise HTTPException(
            status_code=409,
            detail="PROCESS_REVISION_CONFLICT: refresh the process before applying this change",
        )
    return rows


def _bump_revision(rows: list[ProcessStep]) -> None:
    next_revision = revision(rows) + 1
    for row in rows:
        row.revision = next_revision


def update_process(
    session: Session, assembly: Assembly, data: schemas.ProcessUpdate
) -> None:
    rows = _checked_steps(session, assembly, data.expected_revision)
    fields = data.model_dump(exclude_unset=True, exclude={"expected_revision"})
    started = any(row.activated_at is not None or row.round_id or row.cycle_id for row in rows)
    locked = {"language", "recording_mode", "default_table_count"}
    if fields.get("recording_mode") == "plenary":
        fields["default_table_count"] = 1
    changed_locked = {
        field for field in locked & fields.keys() if fields[field] != getattr(assembly, field)
    }
    if started and changed_locked:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot change {', '.join(sorted(changed_locked))} after activation",
        )
    for field, value in fields.items():
        setattr(assembly, field, value)
    _bump_revision(rows)
    record_audit_event(
        session, "process_updated", "process", assembly.id, actor=assembly.created_by,
        data={"fields": sorted(fields)},
    )
    session.flush()


def add_step(
    session: Session, assembly: Assembly, data: schemas.ProcessStepAdd
) -> None:
    rows = _checked_steps(session, assembly, data.expected_revision)
    if len(rows) >= 50:
        raise HTTPException(status_code=422, detail="A process can have at most 50 steps")
    position = data.position if data.position is not None else len(rows) + 1
    if position > len(rows) + 1:
        raise HTTPException(status_code=422, detail="Step position is outside the process")
    if any(row.position >= position and row.status != "PLANNED" for row in rows):
        raise HTTPException(status_code=409, detail="Cannot insert a step before immutable history")
    configuration = validate_configuration(data.step.type, data.step.configuration)
    title = data.step.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Step title cannot be empty")
    new_step = ProcessStep(
        id=new_uuid(),
        assembly_id=assembly.id,
        position=len(rows) + 101,
        revision=revision(rows),
        type=data.step.type,
        status="PLANNED",
        title=title,
        configuration_json=json.dumps(configuration),
    )
    session.add(new_step)
    order = [row.id for row in rows]
    order.insert(position - 1, new_step.id)
    _apply_order(session, rows + [new_step], order)
    _bump_revision(rows + [new_step])
    record_audit_event(
        session, "process_step_added", "process", assembly.id, actor=assembly.created_by,
        data={"step_id": new_step.id, "position": position},
    )
    session.flush()


def update_step(
    session: Session, assembly: Assembly, step_id: str, data: schemas.ProcessStepUpdate
) -> None:
    rows = _checked_steps(session, assembly, data.expected_revision)
    row = next((item for item in rows if item.id == step_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Process step not found")
    if row.status != "PLANNED" or row.round_id or row.cycle_id:
        raise HTTPException(status_code=409, detail="Only a future planned step can be edited")
    if data.title is not None:
        title = data.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="Step title cannot be empty")
        row.title = title
    if data.configuration is not None:
        row.configuration_json = json.dumps(validate_configuration(row.type, data.configuration))
    _bump_revision(rows)
    record_audit_event(
        session, "process_step_updated", "process", assembly.id, actor=assembly.created_by,
        data={"step_id": row.id},
    )
    session.flush()


def remove_step(
    session: Session, assembly: Assembly, step_id: str, expected_revision: int
) -> None:
    rows = _checked_steps(session, assembly, expected_revision)
    row = next((item for item in rows if item.id == step_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Process step not found")
    if row.status != "PLANNED" or row.round_id or row.cycle_id:
        raise HTTPException(status_code=409, detail="Only an unstarted future step can be removed")
    if len(rows) == 1:
        raise HTTPException(status_code=422, detail="A process must retain at least one step")
    remaining = [item for item in rows if item is not row]
    session.delete(row)
    _apply_order(session, remaining, [item.id for item in remaining])
    _bump_revision(remaining)
    record_audit_event(
        session, "process_step_removed", "process", assembly.id, actor=assembly.created_by,
        data={"step_id": step_id, "position": row.position},
    )
    session.flush()


def reorder(
    session: Session, assembly: Assembly, data: schemas.ProcessReorder
) -> None:
    rows = _checked_steps(session, assembly, data.expected_revision)
    if len(data.ids) != len(rows) or set(data.ids) != {row.id for row in rows}:
        raise HTTPException(status_code=422, detail="The order must contain every step exactly once")
    historical = [row.id for row in rows if row.status != "PLANNED"]
    if data.ids[:len(historical)] != historical:
        raise HTTPException(status_code=409, detail="Running and completed steps cannot be reordered")
    if any(row.round_id or row.cycle_id for row in rows if row.status == "PLANNED"):
        raise HTTPException(status_code=409, detail="A linked step cannot be reordered")
    _apply_order(session, rows, data.ids)
    _bump_revision(rows)
    record_audit_event(
        session, "process_steps_reordered", "process", assembly.id, actor=assembly.created_by,
        data={"ids": data.ids},
    )
    session.flush()


def _apply_order(session: Session, rows: list[ProcessStep], ids: list[str]) -> None:
    by_id = {row.id: row for row in rows}
    if set(ids) != set(by_id) or len(ids) != len(rows):
        raise HTTPException(status_code=422, detail="Invalid process order")
    session.flush()
    offset = len(rows) + 100
    for row in rows:
        row.position += offset
    session.flush()
    for position, step_id in enumerate(ids, start=1):
        by_id[step_id].position = position
    session.flush()


def activate_step(
    session: Session, assembly: Assembly, step_id: str, expected_revision: int
) -> None:
    rows = steps(session, assembly.id)
    row = next((item for item in rows if item.id == step_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Process step not found")
    if row.status in {"ACTIVE", "WAITING_REVIEW"} and (row.round_id or row.cycle_id):
        return
    checked = _checked_steps(session, assembly, expected_revision)
    row = next(item for item in checked if item.id == step_id)
    current = next((item for item in checked if item.status != "COMPLETE"), None)
    if current is None or current.id != row.id or row.status not in {"PLANNED", "READY", "FAILED"}:
        raise HTTPException(status_code=409, detail="Complete the current step before activating this one")
    if row.round_id or row.cycle_id:
        if row.status != "FAILED":
            raise HTTPException(status_code=409, detail="This step already has its execution artifact")
        if row.type == "POLIS_POLL":
            _activate_polis(session, assembly, row, checked)
    elif row.type == "CITIZENS_SESSION":
        _activate_citizens(session, assembly, row, checked)
    else:
        _activate_polis(session, assembly, row, checked)
    row.status = "ACTIVE"
    row.activated_at = row.activated_at or utcnow()
    assembly.status = "ACTIVE" if row.type == "POLIS_POLL" else "READY"
    _bump_revision(checked)
    record_audit_event(
        session, "process_step_activated", "process", assembly.id, actor=assembly.created_by,
        data={"step_id": row.id, "round_id": row.round_id, "cycle_id": row.cycle_id},
    )
    session.flush()


def _activate_citizens(
    session: Session, assembly: Assembly, row: ProcessStep, rows: list[ProcessStep]
) -> None:
    configuration = json.loads(row.configuration_json)
    previous = next((item for item in rows if item.position == row.position - 1), None)
    previous_cycle = None
    if previous is not None and previous.type == "POLIS_POLL":
        previous_cycle = session.get(PolisCycle, previous.cycle_id) if previous.cycle_id else None
        if previous_cycle is None or previous_cycle.assembly_id != assembly.id:
            raise HTTPException(status_code=409, detail="The previous Polis cycle is not available")
    if previous_cycle is not None and configuration["use_previous_results"]:
        try:
            preview = cycles_svc.briefing_preview(session, assembly, previous_cycle)
            if previous_cycle.round_id:
                round_ = session.get(Round, previous_cycle.round_id)
                if round_ is None or round_.assembly_id != assembly.id:
                    raise HTTPException(status_code=409, detail="The linked briefing round is invalid")
            else:
                round_ = cycles_svc.create_briefing_round(session, assembly, previous_cycle)
            row.source_snapshot_id = preview["snapshot_id"]
        except cycles_svc.CycleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        round_.title = row.title
        round_.objective = configuration["objective"] or None
        round_.duration_minutes = configuration["duration_minutes"]
        if not round_.tables:
            for number in range(1, assembly.default_table_count + 1):
                round_.tables.append(Table(number=number, color_key=color_for(number)))
    else:
        if not configuration["question"]:
            raise HTTPException(status_code=422, detail="A Citizens discussion needs a question")
        round_ = assemblies_svc.add_round(session, assembly, schemas.RoundIn(
            title=row.title,
            question=configuration["question"],
            objective=configuration["objective"] or None,
            duration_minutes=configuration["duration_minutes"],
        ))
    row.round_id = round_.id
    session.flush()
    if not any(invite.active for invite in invite_svc.list_invites(session, assembly.id)):
        invite_svc.generate_invites(session, assembly)


def _activate_polis(
    session: Session, assembly: Assembly, row: ProcessStep, rows: list[ProcessStep]
) -> None:
    if not provider_config.polis_ready_cached():
        raise HTTPException(status_code=409, detail="Polis is not configured")
    configuration = json.loads(row.configuration_json)
    previous = next((item for item in rows if item.position == row.position - 1), None)
    follows_citizens = previous is not None and previous.type == "CITIZENS_SESSION"
    start_only = not follows_citizens
    if follows_citizens and configuration["action"] == "new":
        eligible = [
            seed for seed in seeds_svc.list_seeds(session, assembly.id)
            if seed.polis_conversation_id is None
        ]
        if not seeds_svc.ready_to_export(eligible):
            raise HTTPException(
                status_code=409,
                detail="Review the new statements and approve at least one before starting the poll",
            )
    cycle = session.get(PolisCycle, row.cycle_id) if row.cycle_id else None
    try:
        if cycle is None and configuration["action"] == "attach":
            cycle, _ = cycles_svc.attach_cycle(
                session, assembly, configuration["conversation_id"]
            )
            job_type = "PULL_POLIS"
            payload = {"assembly_id": assembly.id, "cycle_id": cycle.id}
        elif cycle is None:
            if follows_citizens:
                cycle = cycles_svc.create_cycle(
                    session, assembly, origin="CITIZENS", direction="CITIZENS_TO_POLIS"
                )
                cycles_svc.select_cycle(session, assembly, cycle.id)
            else:
                cycle = cycles_svc.start_cycle(session, assembly)
            job_type = "PUSH_POLIS"
            payload = {
                "assembly_id": assembly.id,
                "cycle_id": cycle.id,
                "start_only": start_only,
                "unsent_only": follows_citizens,
            }
        else:
            if cycle.assembly_id != assembly.id:
                raise HTTPException(status_code=409, detail="The Polis cycle belongs to another process")
            job_type = "PULL_POLIS" if configuration["action"] == "attach" else "PUSH_POLIS"
            payload = {
                "assembly_id": assembly.id,
                "cycle_id": cycle.id,
                "start_only": start_only,
                "unsent_only": follows_citizens,
            }
            cycle.status = "CHECKING" if job_type == "PULL_POLIS" else "PLANNED"
    except cycles_svc.CycleError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    row.cycle_id = cycle.id
    session.flush()
    if not has_live_job(session, job_type, "cycle_id", cycle.id):
        enqueue_job(session, job_type, payload, max_attempts=3)


def complete_step(
    session: Session, assembly: Assembly, step_id: str, expected_revision: int
) -> None:
    rows = steps(session, assembly.id)
    row = next((item for item in rows if item.id == step_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Process step not found")
    if row.status == "COMPLETE":
        return
    checked = _checked_steps(session, assembly, expected_revision)
    row = next(item for item in checked if item.id == step_id)
    current = next((item for item in checked if item.status != "COMPLETE"), None)
    if current is None or current.id != row.id or row.status not in {"ACTIVE", "WAITING_REVIEW"}:
        raise HTTPException(status_code=409, detail="Only the current active step can be completed")
    if row.type == "CITIZENS_SESSION":
        round_ = session.get(Round, row.round_id) if row.round_id else None
        if round_ is None or round_.assembly_id != assembly.id:
            raise HTTPException(status_code=409, detail="Activate the Citizens discussion first")
        if round_.status in {"NOT_STARTED", "ACTIVE"}:
            raise HTTPException(
                status_code=409, detail="End the Citizens discussion before completing this step"
            )
    else:
        cycle = session.get(PolisCycle, row.cycle_id) if row.cycle_id else None
        if cycle is None or cycle.assembly_id != assembly.id or not cycle.conversation_id:
            raise HTTPException(status_code=409, detail="Wait until the Polis conversation is available")
        if cycle.status not in {"ACTIVE", "CLOSED"}:
            raise HTTPException(status_code=409, detail="The Polis conversation is not active")
    row.status = "COMPLETE"
    row.completed_at = utcnow()
    next_step = next((item for item in checked if item.position > row.position), None)
    if next_step is not None:
        next_step.status = "READY"
        assembly.status = "READY"
    else:
        assembly.status = "COMPLETE"
    _bump_revision(checked)
    record_audit_event(
        session, "process_step_completed", "process", assembly.id, actor=assembly.created_by,
        data={"step_id": row.id},
    )
    session.flush()


def mark_cycle_failed(session: Session, cycle: PolisCycle) -> None:
    row = session.execute(
        select(ProcessStep).where(ProcessStep.cycle_id == cycle.id)
    ).scalar_one_or_none()
    if row is None or row.status != "ACTIVE":
        return
    row.status = "FAILED"
    rows = steps(session, row.assembly_id)
    _bump_revision(rows)
    record_audit_event(
        session, "process_step_failed", "process", row.assembly_id, actor="system",
        data={"step_id": row.id, "cycle_id": cycle.id},
    )


def report_summary(session: Session, assembly: Assembly) -> dict | None:
    if assembly.kind != "process":
        return None
    rows = steps(session, assembly.id)
    result = []
    for row in rows:
        cycle = session.get(PolisCycle, row.cycle_id) if row.cycle_id else None
        result.append({
            "position": row.position,
            "title": row.title,
            "type": row.type,
            "status": row.status,
            "round_id": row.round_id,
            "cycle_id": row.cycle_id,
            "conversation_id": cycle.conversation_id if cycle else None,
            "result_snapshot_id": row.source_snapshot_id,
            "activated_at": row.activated_at.isoformat() if row.activated_at else None,
            "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        })
    return {
        "complete": bool(rows) and all(row.status == "COMPLETE" for row in rows),
        "steps": result,
    }


def get_owned_process(session: Session, assembly_id: str, user_id: str) -> Assembly:
    assembly = get_owned_assembly(session, assembly_id, user_id)
    if assembly.kind != "process":
        raise HTTPException(status_code=404, detail="Process not found")
    return assembly


def steps(session: Session, assembly_id: str) -> list[ProcessStep]:
    return list(session.execute(
        select(ProcessStep)
        .where(ProcessStep.assembly_id == assembly_id)
        .order_by(ProcessStep.position, ProcessStep.id)
    ).scalars())


def revision(rows: list[ProcessStep]) -> int:
    return max((row.revision for row in rows), default=1)


def detail(session: Session, assembly: Assembly) -> dict:
    rows = steps(session, assembly.id)
    current = next((row for row in rows if row.status != "COMPLETE"), None)
    if current is None:
        next_action = None
    elif current.status in {"ACTIVE", "WAITING_REVIEW"}:
        next_action = {"type": "complete_step", "step_id": current.id}
    elif current.status == "FAILED":
        next_action = {"type": "retry_step", "step_id": current.id}
    else:
        next_action = {"type": "activate_step", "step_id": current.id}
    return {
        "assembly_id": assembly.id,
        "revision": revision(rows),
        "current_step_id": current.id if current is not None else None,
        "next_action": next_action,
        "complete": current is None and bool(rows),
        "steps": [_step_payload(session, row, rows) for row in rows],
    }


def _step_payload(session: Session, row: ProcessStep, rows: list[ProcessStep]) -> dict:
    round_ = session.get(Round, row.round_id) if row.round_id else None
    cycle = session.get(PolisCycle, row.cycle_id) if row.cycle_id else None
    previous = next((item for item in rows if item.position == row.position - 1), None)
    provenance = None
    if previous is not None and row.type == "CITIZENS_SESSION" and previous.type == "POLIS_POLL":
        previous_cycle = session.get(PolisCycle, previous.cycle_id) if previous.cycle_id else None
        provenance = {
            "source_step_id": previous.id,
            "source_cycle_id": previous.cycle_id,
            "source_conversation_id": previous_cycle.conversation_id if previous_cycle else None,
            "source_snapshot_id": (
                row.source_snapshot_id
                or (previous_cycle.result_snapshot_id if previous_cycle else None)
            ),
        }
    elif previous is not None and row.type == "POLIS_POLL" and previous.type == "CITIZENS_SESSION":
        provenance = {
            "source_step_id": previous.id,
            "source_round_id": previous.round_id,
        }
    return {
        "id": row.id,
        "position": row.position,
        "type": row.type,
        "status": row.status,
        "title": row.title,
        "configuration": json.loads(row.configuration_json),
        "round_id": row.round_id,
        "cycle_id": row.cycle_id,
        "activated_at": row.activated_at,
        "completed_at": row.completed_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "round": None if round_ is None else {
            "id": round_.id,
            "position": round_.position,
            "title": round_.title,
            "question": round_.question,
            "objective": round_.objective,
            "duration_minutes": round_.duration_minutes,
            "status": round_.status,
            "started_at": round_.started_at,
            "ended_at": round_.ended_at,
        },
        "cycle": None if cycle is None else cycle_payload(session, cycle),
        "provenance": provenance,
    }
