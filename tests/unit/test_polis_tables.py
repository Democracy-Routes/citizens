# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pure Polis-cluster table previews: balance, grouping and safe edges."""

from collections import Counter

import pytest

from citizens.services.polis_tables import assign_tables


def _hundred_people():
    return [
        {"id": f"{cluster}-{number}", "cluster": cluster}
        for cluster, count in (("green", 40), ("red", 35), ("blue", 25))
        for number in range(count)
    ]


def _warning_codes(result):
    return {warning["code"] for warning in result["warnings"]}


def test_the_hundred_person_example_has_the_exact_cluster_table_types():
    participants = _hundred_people()

    homogeneous = assign_tables(
        participants, mode="homogeneous", table_size=5, table_count=20, seed=41
    )
    assert len(homogeneous["tables"]) == 20
    assert homogeneous["unassigned"] == []
    for table in homogeneous["tables"]:
        assert table["size"] == 5
        assert len(table["clusters"]) == 1
        assert table["ungrouped_count"] == 0
    cluster_tables = Counter(
        next(iter(table["clusters"])) for table in homogeneous["tables"]
    )
    assert cluster_tables == {"green": 8, "red": 7, "blue": 5}

    mixed = assign_tables(participants, mode="mixed", table_size=5, table_count=20, seed=41)
    assert mixed["unassigned"] == []
    table_types = Counter(
        tuple(sorted(table["clusters"].items())) for table in mixed["tables"]
    )
    assert table_types == {
        (("blue", 1), ("green", 2), ("red", 2)): 15,
        (("blue", 2), ("green", 2), ("red", 1)): 5,
    }
    assert len(mixed["assignments"]) == 100
    assert len({row["participant_id"] for row in mixed["assignments"]}) == 100


def test_reruns_and_input_order_are_deterministic_for_both_modes():
    participants = _hundred_people()[::3]
    for mode in ("mixed", "homogeneous"):
        first = assign_tables(participants, mode=mode, table_count=7, seed="preview-seed")
        rerun = assign_tables(participants, mode=mode, table_count=7, seed="preview-seed")
        reversed_input = assign_tables(
            list(reversed(participants)), mode=mode, table_count=7, seed="preview-seed"
        )
        assert first == rerun == reversed_input


def test_mixed_mode_balances_indivisible_groups_and_ungrouped_participants():
    participants = (
        [{"id": f"a-{number}", "cluster": "a"} for number in range(7)]
        + [{"id": f"b-{number}", "cluster": "b"} for number in range(5)]
        + [{"id": f"c-{number}", "cluster": "c"} for number in range(2)]
        + ["u-0", {"id": "u-1", "cluster": " "}]
    )

    result = assign_tables(participants, table_size=4, table_count=4, seed=8)

    assert [table["size"] for table in result["tables"]] == [4, 4, 4, 4]
    assert result["unassigned"] == []
    assert result["ungrouped"] == ["u-0", "u-1"]
    for label in ("a", "b", "c"):
        counts = [table["clusters"].get(label, 0) for table in result["tables"]]
        assert max(counts) - min(counts) <= 1
        assert sum(counts) == sum(
            participant.get("cluster") == label
            for participant in participants
            if isinstance(participant, dict)
        )
    ungrouped_counts = [table["ungrouped_count"] for table in result["tables"]]
    assert max(ungrouped_counts) - min(ungrouped_counts) <= 1
    assert {"small_groups", "ungrouped_participants"} <= _warning_codes(result)


@pytest.mark.parametrize("mode", ["mixed", "homogeneous"])
def test_capacity_overflow_is_unassigned_proportionally(mode):
    participants = {
        **{f"a-{number}": "a" for number in range(8)},
        **{f"b-{number}": "b" for number in range(4)},
        "u-0": None,
        "u-1": None,
    }

    result = assign_tables(participants, mode=mode, table_size=5, table_count=2, seed=3)

    assert len(result["assignments"]) == 10
    assert len(result["unassigned"]) == 4
    assigned = Counter(
        participant["cluster"]
        for participant in (
            {"id": participant_id, "cluster": cluster}
            for participant_id, cluster in participants.items()
        )
        if participant["id"] in {row["participant_id"] for row in result["assignments"]}
    )
    assert assigned == {"a": 6, "b": 3, None: 1}
    assert "capacity_exceeded" in _warning_codes(result)


def test_table_size_only_and_table_count_only_produce_balanced_previews():
    by_size = assign_tables([f"p-{number}" for number in range(12)], table_size=5, seed=2)
    assert by_size["table_count"] == 3
    assert by_size["table_size"] == 5
    assert [table["size"] for table in by_size["tables"]] == [4, 4, 4]

    by_count = assign_tables([f"p-{number}" for number in range(10)], table_count=3, seed=2)
    assert by_count["table_count"] == 3
    assert by_count["table_size"] == 4
    assert sorted(table["size"] for table in by_count["tables"]) == [3, 3, 4]
    assert "uneven_tables" in _warning_codes(by_count)


def test_homogeneous_remainders_share_tables_with_an_explicit_warning():
    participants = [f"a-{number}" for number in range(3)]
    participants = [{"id": participant_id, "cluster": "a"} for participant_id in participants]
    participants += [{"id": f"b-{number}", "cluster": "b"} for number in range(3)]

    result = assign_tables(participants, mode="homogeneous", table_size=4, seed=9)

    assert [table["size"] for table in result["tables"]] == [4, 2]
    assert result["unassigned"] == []
    assert {"mixed_clusters", "uneven_tables"} <= _warning_codes(result)
    mixed_warning = next(
        warning for warning in result["warnings"] if warning["code"] == "mixed_clusters"
    )
    assert mixed_warning["table_numbers"] == [1]


def test_surplus_tables_are_retained_without_splitting_full_homogeneous_tables():
    participants = [f"a-{number}" for number in range(5)]
    participants = [{"id": participant_id, "cluster": "a"} for participant_id in participants]
    participants += [{"id": f"b-{number}", "cluster": "b"} for number in range(5)]

    result = assign_tables(
        participants, mode="homogeneous", table_size=5, table_count=10, seed=12
    )

    assert [table["size"] for table in result["tables"]].count(5) == 2
    assert [table["size"] for table in result["tables"]].count(0) == 8
    assert all(len(table["clusters"]) <= 1 for table in result["tables"])
    assert "empty_tables" in _warning_codes(result)
    assert "mixed_clusters" not in _warning_codes(result)


def test_zero_participants_and_zero_tables_are_safe():
    empty = assign_tables([], table_size=5)
    assert empty["tables"] == []
    assert empty["assignments"] == empty["unassigned"] == []
    assert "no_participants" in _warning_codes(empty)

    no_tables = assign_tables(["p-0", "p-1"], table_count=0)
    assert no_tables["tables"] == []
    assert no_tables["assignments"] == []
    assert no_tables["unassigned"] == ["p-0", "p-1"]
    assert {"no_tables", "capacity_exceeded"} <= _warning_codes(no_tables)


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"table_size": 0},
        {"table_size": -1},
        {"table_size": 2.5},
        {"table_size": True},
        {"table_count": -1},
        {"table_count": 1.5},
        {"table_count": False},
        {"table_size": 5, "mode": "clusters"},
    ],
)
def test_invalid_dimensions_and_modes_are_rejected(kwargs):
    with pytest.raises(ValueError):
        assign_tables(["p-0"], **kwargs)


@pytest.mark.parametrize(
    "participants",
    [
        [{"cluster": "a"}],
        [{"id": " "}],
        [{"id": "duplicate"}, "duplicate"],
        [{"id": "p", "cluster": ["not", "a", "label"]}],
        None,
    ],
)
def test_malformed_participants_are_rejected(participants):
    with pytest.raises(ValueError):
        assign_tables(participants, table_size=5)


def test_extra_participant_fields_never_enter_the_preview():
    result = assign_tables(
        [{
            "id": "p-0",
            "cluster": "a",
            "name": "Private Name",
            "votes": {"statement": 1},
        }],
        table_size=5,
    )

    assert result["assignments"] == [{"participant_id": "p-0", "table_number": 1}]
    assert "Private Name" not in str(result)
    assert "statement" not in str(result)
