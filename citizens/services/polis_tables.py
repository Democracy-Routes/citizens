# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deterministic, in-memory Polis-cluster table previews.

``assign_tables`` accepts participant IDs (strings or integers), optionally
with cluster labels, and returns IDs and aggregate cluster counts only. Input
mappings use ``id`` and ``cluster``; other fields are ignored. Bare IDs and an
ID-to-cluster mapping are also accepted. Missing or blank clusters form an
``ungrouped`` group which receives the same capacity and balancing treatment
as every labelled cluster.

Mixed mode apportions limited seats proportionally, gives every cluster an
equal base allocation per table, then places each cluster's remainder in the
tables with most residual capacity. Thus cluster counts differ by at most one
between tables whenever capacity allows, and table sizes differ by at most one.
Homogeneous mode packs each cluster contiguously, using full tables before a
remainder table when a size is supplied. Indivisible groups can share remainder
tables, which is reported instead of silently claiming perfect homogeneity.

A table size, a table count, or both are required. With only a count, sizes are
balanced automatically; with only a size, the necessary number of tables is
created. Zero tables and over-subscribed capacity leave fairly selected IDs in
``unassigned``. Surplus tables remain visible with zero participants. Sizes
must be positive integers and counts non-negative integers; invalid modes,
malformed participants and duplicate IDs raise ``ValueError``. Seeded ordering
is independent of input order and makes identical reruns byte-for-byte stable.
"""

import random
from collections import Counter
from collections.abc import Iterable, Mapping


def _positive_integer(value, name: str, *, zero: bool = False) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < (0 if zero else 1):
        qualifier = "non-negative" if zero else "positive"
        raise ValueError(f"{name} must be a {qualifier} integer or None")
    return value


def _text(value, name: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{name} must be a string or integer")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{name} must not be blank")
    return text


def _read_participants(participants) -> dict[str | None, list[str]]:
    if isinstance(participants, Mapping):
        entries: Iterable = (
            {"id": participant_id, "cluster": cluster}
            for participant_id, cluster in participants.items()
        )
    else:
        entries = participants

    groups: dict[str | None, list[str]] = {}
    seen: set[str] = set()
    try:
        iterator = iter(entries)
    except TypeError as exc:
        raise ValueError("participants must be an iterable or an ID-to-cluster mapping") from exc
    for entry in iterator:
        if isinstance(entry, Mapping):
            if "id" not in entry:
                raise ValueError("participant mappings must contain an id")
            raw_id = entry["id"]
            raw_cluster = entry.get("cluster")
        else:
            raw_id = entry
            raw_cluster = None
        participant_id = _text(raw_id, "participant id")
        if participant_id in seen:
            raise ValueError(f"duplicate participant id: {participant_id}")
        seen.add(participant_id)
        if raw_cluster is None or (isinstance(raw_cluster, str) and not raw_cluster.strip()):
            cluster = None
        else:
            cluster = _text(raw_cluster, "cluster")
        groups.setdefault(cluster, []).append(participant_id)
    return groups


def _apportion(
    groups: dict[str | None, list[str]], seats: int, group_order: list[str | None]
) -> dict[str | None, int]:
    """Largest-remainder quotas keep capacity-related exclusions proportional."""
    total = sum(map(len, groups.values()))
    if seats == total:
        return {group: len(members) for group, members in groups.items()}
    quotas = {group: len(members) * seats // total for group, members in groups.items()}
    rank = {group: position for position, group in enumerate(group_order)}
    remainder_order = sorted(
        groups,
        key=lambda group: (-(len(groups[group]) * seats % total), rank[group]),
    )
    for group in remainder_order[: seats - sum(quotas.values())]:
        quotas[group] += 1
    return quotas


def _table_capacities(
    mode: str,
    participant_count: int,
    table_size: int | None,
    table_count: int,
    table_order: list[int],
) -> tuple[int, list[int]]:
    size = table_size
    if size is None:
        size = (participant_count + table_count - 1) // table_count if table_count else 0
    seats = min(participant_count, table_count * size)
    capacities = [0] * table_count
    if not table_count or not seats:
        return size, capacities

    if mode == "homogeneous" and table_size is not None:
        used = (seats + size - 1) // size
        for table in range(used - 1):
            capacities[table] = size
        capacities[used - 1] = seats - size * (used - 1)
    else:
        base, extra = divmod(seats, table_count)
        capacities = [base] * table_count
        for table in table_order[:extra]:
            capacities[table] += 1
    return size, capacities


def _mixed_tables(
    groups: dict[str | None, list[str]],
    quotas: dict[str | None, int],
    capacities: list[int],
    group_order: list[str | None],
    table_order: list[int],
) -> list[list[tuple[str, str | None]]]:
    tables: list[list[tuple[str, str | None]]] = [[] for _ in capacities]
    rank = {table: position for position, table in enumerate(table_order)}
    for group in group_order:
        members = groups[group][: quotas[group]]
        base, extra = divmod(len(members), len(capacities)) if capacities else (0, 0)
        position = 0
        for table in table_order:
            for _ in range(base):
                tables[table].append((members[position], group))
                position += 1
        residual_order = sorted(
            range(len(capacities)),
            key=lambda table: (len(tables[table]) - capacities[table], rank[table]),
        )
        for table in residual_order[:extra]:
            tables[table].append((members[position], group))
            position += 1
    return tables


def _homogeneous_tables(
    groups: dict[str | None, list[str]],
    quotas: dict[str | None, int],
    capacities: list[int],
    group_order: list[str | None],
) -> list[list[tuple[str, str | None]]]:
    tables: list[list[tuple[str, str | None]]] = [[] for _ in capacities]
    table = 0
    for group in group_order:
        for participant_id in groups[group][: quotas[group]]:
            while table < len(capacities) and len(tables[table]) == capacities[table]:
                table += 1
            tables[table].append((participant_id, group))
    return tables


def _warning(warnings: list[dict], code: str, message: str, **details) -> None:
    warnings.append({"code": code, "message": message, **details})


def assign_tables(
    participants,
    *,
    mode: str = "mixed",
    table_size: int | None = None,
    table_count: int | None = None,
    seed: int | str = 0,
) -> dict:
    """Build a deterministic table-assignment preview without side effects."""
    if mode not in ("mixed", "homogeneous"):
        raise ValueError("mode must be 'mixed' or 'homogeneous'")
    table_size = _positive_integer(table_size, "table_size")
    table_count = _positive_integer(table_count, "table_count", zero=True)
    if table_size is None and table_count is None:
        raise ValueError("table_size and/or table_count is required")

    groups = _read_participants(participants)
    participant_count = sum(map(len, groups.values()))
    if table_count is None:
        table_count = (participant_count + table_size - 1) // table_size

    rng = random.Random(seed)
    group_order = sorted(groups, key=lambda group: (group is not None, group or ""))
    rng.shuffle(group_order)
    for group in group_order:
        members = groups[group]
        members.sort()
        rng.shuffle(members)
    table_order = list(range(table_count))
    rng.shuffle(table_order)

    resolved_size, capacities = _table_capacities(
        mode, participant_count, table_size, table_count, table_order
    )
    seats = sum(capacities)
    quotas = _apportion(groups, seats, group_order) if groups else {}
    if mode == "mixed":
        tables = _mixed_tables(groups, quotas, capacities, group_order, table_order)
    else:
        tables = _homogeneous_tables(groups, quotas, capacities, group_order)

    assignments = []
    summaries = []
    for number, members in enumerate(tables, start=1):
        counts = Counter(cluster for _, cluster in members if cluster is not None)
        summaries.append({
            "number": number,
            "participant_ids": [participant_id for participant_id, _ in members],
            "size": len(members),
            "capacity": capacities[number - 1],
            "clusters": dict(sorted(counts.items())),
            "ungrouped_count": sum(cluster is None for _, cluster in members),
        })
        assignments.extend(
            {"participant_id": participant_id, "table_number": number}
            for participant_id, _ in members
        )
    assignments.sort(key=lambda assignment: assignment["participant_id"])
    unassigned = sorted(
        participant_id
        for group, members in groups.items()
        for participant_id in members[quotas[group] :]
    )
    ungrouped = sorted(groups.get(None, []))

    warnings: list[dict] = []
    if not participant_count:
        _warning(warnings, "no_participants", "There are no participants to assign.")
    if not table_count:
        _warning(warnings, "no_tables", "No tables were requested; all participants are unassigned.")
    if unassigned:
        _warning(
            warnings,
            "capacity_exceeded",
            "The requested tables cannot seat every participant; exclusions are proportional by cluster.",
            unassigned_count=len(unassigned),
        )
    empty_count = sum(not members for members in tables)
    if empty_count:
        _warning(
            warnings,
            "empty_tables",
            "More tables were requested than needed; empty tables are retained in the preview.",
            empty_table_count=empty_count,
        )
    if ungrouped:
        _warning(
            warnings,
            "ungrouped_participants",
            "Participants without a cluster are balanced as their own group.",
            ungrouped_count=len(ungrouped),
        )
    active_tables = sum(bool(capacity) for capacity in capacities)
    if mode == "mixed" and active_tables:
        small = [group for group, quota in quotas.items() if quota < active_tables]
        if small:
            _warning(
                warnings,
                "small_groups",
                "Some groups are too small to appear at every non-empty table.",
                clusters=["ungrouped" if group is None else group for group in sorted(
                    small, key=lambda group: (group is not None, group or "")
                )],
            )
    if any(0 < capacity < resolved_size for capacity in capacities):
        _warning(
            warnings,
            "uneven_tables",
            "The participant count is indivisible across the tables; smaller tables are included.",
        )
    if mode == "homogeneous":
        mixed_numbers = [
            number
            for number, members in enumerate(tables, start=1)
            if len({cluster for _, cluster in members}) > 1
        ]
        if mixed_numbers:
            _warning(
                warnings,
                "mixed_clusters",
                "Indivisible cluster remainders share some tables in homogeneous mode.",
                table_numbers=mixed_numbers,
            )

    return {
        "mode": mode,
        "seed": seed,
        "table_size": resolved_size,
        "table_count": table_count,
        "assignments": assignments,
        "tables": summaries,
        "ungrouped": ungrouped,
        "unassigned": unassigned,
        "warnings": warnings,
    }
