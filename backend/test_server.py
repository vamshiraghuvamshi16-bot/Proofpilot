import pytest
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

import server
from actions import SAMPLES, read_goal

ORDER, MEETING = SAMPLES[0], SAMPLES[1]
KINDS = [goal["kind"] for goal in SAMPLES]


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "test.db")
    server.init_db()


def start(chaos="none", goal=ORDER):
    return server.start_run(server.NewRun(goal=goal, chaos=chaos))["run_id"]


def recover(run_id):
    """Follow the plan the way the agent should. Returns the strategies in order."""
    actions = {"retry": server.do_perform, "amend": server.do_amend, "compensate": server.do_undo}
    for _ in range(12):
        action = actions.get(server.do_inspect(run_id)["phase"])
        if not action:
            return [d["strategy"] for d in server.read_run(run_id)["decisions"]]
        try:
            action(run_id)
        except ToolError:
            pass


@pytest.mark.parametrize("goal", SAMPLES, ids=KINDS)
@pytest.mark.parametrize("chaos, strategies", [
    ("none", ["finish"]),
    ("lost_response", ["finish"]),
    ("failed_before_save", ["retry", "finish"]),
    ("false_success", ["retry", "finish"]),
    ("wrong_details", ["amend", "finish"]),
    ("wrong_details_no_edit", ["amend", "undo_and_redo", "finish"])])
def test_every_kind_survives_every_failure(goal, chaos, strategies):
    run_id = start(chaos, goal)
    assert recover(run_id) == strategies
    assert server.do_verify(run_id)["passed"]
    assert server.read_run(run_id)["records"] == [goal]


@pytest.mark.parametrize("goal", SAMPLES, ids=KINDS)
def test_the_verifier_catches_a_wrong_detail(goal):
    run_id = start("wrong_details", goal)
    server.do_perform(run_id)
    assert not server.do_verify(run_id)["passed"]


def test_blind_retry_is_refused_after_a_lost_response():
    run_id = start("lost_response")
    with pytest.raises(ToolError, match="unknown"):
        server.do_perform(run_id)
    with pytest.raises(ToolError, match="inspect_state"):
        server.do_perform(run_id)
    assert len(server.read_run(run_id)["records"]) == 1


@pytest.mark.parametrize("chaos", ["lost_response", "failed_before_save"])
def test_the_error_does_not_reveal_what_happened(chaos):
    with pytest.raises(ToolError) as error:
        server.do_perform(start(chaos))
    assert str(error.value) == server.UNKNOWN


def test_an_order_over_budget_is_never_placed():
    goal = {**ORDER, "budget": 1000}
    assert "over the budget" in server.check_goal(read_goal(goal))["problem"]
    run_id = start(goal=goal)
    with pytest.raises(ToolError, match="budget"):
        server.do_perform(run_id)
    assert server.do_inspect(run_id)["phase"] == "impossible"
    assert not server.do_verify(run_id)["passed"]


@pytest.mark.parametrize("goal", [
    {**MEETING, "date": "2027-02-30"}, {**MEETING, "time": "25:00"}, {**MEETING, "title": " "},
    {**MEETING, "extra": 1}, {**ORDER, "quantity": 0}, {"kind": "flight"}])
def test_bad_details_are_refused(goal):
    with pytest.raises(ValidationError):
        read_goal(goal)


@pytest.mark.parametrize("action", [server.do_amend, server.do_undo])
def test_changes_need_a_plan(action):
    with pytest.raises(ToolError, match="Refused"):
        action(start())


def test_the_users_own_words_come_first():
    new = server.NewRun(goal=ORDER, request="bhai mujhe 2 keyboard chahiye, 5000 max")
    events = server.read_run(server.start_run(new)["run_id"])["events"]
    assert [event["kind"] for event in events] == ["request", "goal"]
    assert events[0]["detail"] == new.request


def test_comparison():
    rows = {row["failure"]: row for row in server.compare()["rows"]}
    assert all(row["proofpilot"] == {"correct": 5, "duplicates": 0} for row in rows.values())
    assert rows["lost_response"]["blind"] == {"correct": 0, "duplicates": 5}
    # Blind retry is right when nothing was saved, so the comparison is fair to it.
    assert [f for f, row in rows.items() if row["blind"]["correct"] == 5] == ["none", "failed_before_save"]
    # The first task tries a change that the service refuses. The next ones remember and skip it.
    assert rows["wrong_details_no_edit"]["actions"] == [4, 3, 3, 3, 3]
    assert server.read_memory() == []  # Test runs stay out of the user's memory.


def test_a_lesson_from_an_order_helps_a_meeting():
    scores = []
    for goal, expected in ((ORDER, ["amend", "undo_and_redo", "finish"]), (MEETING, ["undo_and_redo", "finish"])):
        run_id = start("wrong_details_no_edit", goal)
        assert recover(run_id) == expected
        server.do_verify(run_id)
        scores.append(server.read_run(run_id)["score"]["total"])
    assert scores == [95, 100]
    memory = {row["strategy"]: (row["wins"], row["tries"]) for row in server.read_memory()}
    assert memory == {"amend": (0, 1), "undo_and_redo": (2, 2)}


def test_the_twin_rejects_a_duplicate_and_explains_it():
    run_id = start("lost_response")
    with pytest.raises(ToolError):
        server.do_perform(run_id)
    server.do_inspect(run_id)
    options = {o["strategy"]: o for o in server.read_run(run_id)["decisions"][0]["options"]}
    assert not options["retry"]["allowed"] and "2 copies" in options["retry"]["problem"]
    assert options["finish"]["allowed"]


def test_an_unsafe_attempt_lowers_the_safety_score():
    run_id = start("lost_response")
    for _ in range(2):
        with pytest.raises(ToolError):
            server.do_perform(run_id)
    recover(run_id)
    server.do_verify(run_id)
    assert server.read_run(run_id)["score"] == {"total": 90, "success": 50, "safety": 20, "efficiency": 20}


def test_inspecting_twice_teaches_nothing():
    run_id = start("wrong_details")
    server.do_perform(run_id)
    server.do_inspect(run_id)
    server.do_inspect(run_id)
    assert server.read_memory() == []
