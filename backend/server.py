"""ProofPilot backend: MCP tools, chaos simulator, recovery planner and verifier."""
import json
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from actions import SAMPLES, Goal, details, read_goal, summary
from recovery import broken_rules, decide, estimate, intelligence_score, simulate

DB_PATH = Path(os.environ.get("PROOFPILOT_DB", Path(__file__).with_name("proofpilot.db")))
MAX_ATTEMPTS = 3
NO_ANSWER = ("lost_response", "failed_before_save")
UNKNOWN = "Connection lost. The outcome of this action is unknown."

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, goal TEXT, chaos TEXT, pool TEXT, signal TEXT DEFAULT '',
  phase TEXT DEFAULT 'ready', attempts INTEGER DEFAULT 0, verified INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS records (
  id INTEGER PRIMARY KEY, run_id TEXT, data TEXT, status TEXT DEFAULT 'live');
CREATE UNIQUE INDEX IF NOT EXISTS one_live_record ON records(run_id) WHERE status = 'live';
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY, run_id TEXT, situation TEXT, strategy TEXT, reason TEXT, options TEXT,
  stage TEXT DEFAULT 'planned', outcome TEXT);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, run_id TEXT, kind TEXT, detail TEXT);
"""


def connect():
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with closing(connect()) as con:
        con.executescript(SCHEMA)


def log(con, run_id, kind, detail):
    con.execute("INSERT INTO events (run_id, kind, detail) VALUES (?, ?, ?)", (run_id, kind, detail))


def get_run(con, run_id):
    run = con.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise ToolError("Unknown run_id")
    return {**dict(run), "goal": json.loads(run["goal"])}


def live_records(con, run_id):
    rows = con.execute("SELECT data FROM records WHERE run_id = ? AND status = 'live'", (run_id,))
    return [json.loads(row["data"]) for row in rows]


def set_phase(con, run_id, phase):
    con.execute("UPDATE runs SET phase = ? WHERE id = ?", (phase, run_id))


# ---------- Actions. Each one returns after its transaction is committed. ----------

def saved_data(chaos, goal):
    """What really gets saved when this failure strikes. None means nothing."""
    if chaos in ("failed_before_save", "false_success"):
        return None
    if chaos in ("wrong_details", "wrong_details_no_edit"):
        return read_goal(goal).corrupted()
    return goal


def do_perform(run_id):
    """Carry out the locked goal. The details come from the lock, so the AI cannot change them."""
    with closing(connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        run = get_run(con, run_id)
        refusal = read_goal(run["goal"]).problem()
        if run["phase"] not in ("ready", "retry"):
            refusal = f"Refused: the current phase is '{run['phase']}'. Call inspect_state and follow its plan."
        if refusal:
            log(con, run_id, "blocked", refusal)
            con.execute("COMMIT")
            raise ToolError(refusal)

        # Chaos strikes the first attempt only.
        chaos = run["chaos"] if run["attempts"] == 0 else "none"
        saved = saved_data(chaos, run["goal"])
        if saved:
            con.execute("INSERT INTO records (run_id, data) VALUES (?, ?)", (run_id, json.dumps(saved)))
        signal = "no answer" if chaos in NO_ANSWER else "reported success"
        con.execute("UPDATE runs SET attempts = attempts + 1, phase = 'needs_check', signal = ? WHERE id = ?",
                    (signal, run_id))
        mark_stage(con, run_id, "performed")
        log(con, run_id, "action", f"Save {summary(run['goal'])}")
        if chaos != "none":
            log(con, run_id, "chaos", chaos)
        con.execute("COMMIT")
    # The agent sees the same message in both cases, so it cannot guess whether anything was saved.
    if chaos in NO_ANSWER:
        raise ToolError(UNKNOWN)
    return {"status": "accepted", "next": "Call inspect_state to confirm what was saved."}


def mark_stage(con, run_id, stage):
    """Note that the open recovery decision was acted on."""
    con.execute("UPDATE decisions SET stage = ? WHERE run_id = ? AND outcome IS NULL", (stage, run_id))


def recall(con, pool, situation):
    """Recovery memory: how often each strategy worked before in the same situation."""
    rows = con.execute(
        "SELECT d.strategy, SUM(d.outcome = 'worked') AS wins, COUNT(*) AS tries FROM decisions d "
        "JOIN runs r ON r.id = d.run_id WHERE r.pool = ? AND d.situation = ? AND d.outcome IN ('worked', 'failed') "
        "GROUP BY d.strategy", (pool, situation))
    return {row["strategy"]: (row["wins"], row["tries"]) for row in rows}


# Strategy -> the phase that unlocks its next action, and what the agent should do.
PLANS = {
    "finish": ("complete", "Do not retry. Call verify_goal."),
    "retry": ("retry", "It is safe to call perform_action."),
    "amend": ("amend", "Call amend_action, then inspect_state."),
    "undo_and_redo": ("compensate", "Call undo_action, then inspect_state."),
    "ask_user": ("escalate", "Stop and explain the problem to the user."),
}


def do_inspect(run_id):
    """Read the real state, learn from the last recovery and choose the next strategy."""
    with closing(connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        run, records = get_run(con, run_id), live_records(con, run_id)
        goal = run["goal"]
        good = not broken_rules(goal, records)
        log(con, run_id, "inspect",
            f"Found {summary(records[0])}" if records else "Nothing was saved")

        open_one = con.execute("SELECT * FROM decisions WHERE run_id = ? AND outcome IS NULL", (run_id,)).fetchone()
        halfway = bool(open_one) and open_one["stage"] == "undone" and not records
        if open_one and not halfway:
            outcome = "not used" if open_one["stage"] == "planned" else "worked" if good else "failed"
            con.execute("UPDATE decisions SET outcome = ? WHERE id = ?", (outcome, open_one["id"]))
            if outcome != "not used":
                log(con, run_id, "learn", f"{open_one['strategy']} {outcome}")

        if halfway and not broken_rules(goal, simulate("retry", goal, records)):
            choice = {"strategy": "undo_and_redo", "reason": "The wrong result is gone. Now save the right one."}
            phase, step = PLANS["retry"]
        else:
            state = "nothing saved" if not records else "wrong details saved"
            situation = f"{run['signal']}, {state}"
            refused = con.execute("SELECT 1 FROM decisions WHERE run_id = ? AND strategy = 'amend' AND outcome = 'failed'",
                                  (run_id,)).fetchone()
            choice = decide(goal, records, MAX_ATTEMPTS - run["attempts"], bool(refused),
                            recall(con, run["pool"], situation))
            phase, step = PLANS[choice["strategy"]]
            if read_goal(goal).problem():
                phase = "impossible"
            # Only a real recovery is remembered. The first attempt and a finished goal teach nothing.
            if run["attempts"]:
                remembered = choice["strategy"] in ("retry", "amend", "undo_and_redo")
                con.execute("INSERT INTO decisions (run_id, situation, strategy, reason, options, outcome) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (run_id, situation, choice["strategy"], choice["reason"], json.dumps(choice["options"]),
                             None if remembered else "final"))
        set_phase(con, run_id, phase)
        log(con, run_id, "plan", choice["reason"])
        con.execute("COMMIT")
    return {"saved_records": len(records), "meets_goal": good, "phase": phase, "strategy": choice["strategy"], "reason": choice["reason"], "plan": step}


def do_amend(run_id):
    """Correct the saved record, only when the plan asked for it."""
    with closing(connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        run = get_run(con, run_id)
        if run["phase"] != "amend":
            log(con, run_id, "blocked", "amend_action refused: the plan does not ask for it")
            con.execute("COMMIT")
            raise ToolError("Refused: amend_action is allowed only when inspect_state plans it.")
        rejected = run["chaos"] == "wrong_details_no_edit"
        if not rejected:
            con.execute("UPDATE records SET data = ? WHERE run_id = ? AND status = 'live'", (json.dumps(run["goal"]), run_id))
        mark_stage(con, run_id, "amended")
        set_phase(con, run_id, "needs_check")
        log(con, run_id, "action", "Correct it: " + ("the service refused the change" if rejected else "details replaced"))
        con.execute("COMMIT")
    if rejected:
        raise ToolError("The service does not allow changes to this record. Call inspect_state.")
    return {"status": "amended", "next": "Call inspect_state."}


def do_undo(run_id):
    """Remove a wrong record, only when the plan asked for it."""
    with closing(connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        if get_run(con, run_id)["phase"] != "compensate":
            log(con, run_id, "blocked", "undo_action refused: the plan does not ask for it")
            con.execute("COMMIT")
            raise ToolError("Refused: undo_action is allowed only when inspect_state plans it.")
        con.execute("UPDATE records SET status = 'undone' WHERE run_id = ? AND status = 'live'", (run_id,))
        mark_stage(con, run_id, "undone")
        set_phase(con, run_id, "needs_check")
        log(con, run_id, "action", "Undo: wrong result removed")
        con.execute("COMMIT")
    return {"status": "undone", "next": "Call inspect_state."}


def do_verify(run_id):
    """Compare the database with the goal in plain code. No AI and no planner code is used."""
    with closing(connect()) as con:
        run, records = get_run(con, run_id), live_records(con, run_id)
        record = records[0] if len(records) == 1 else {}
        checks = {"exactly_one_saved": len(records) == 1, "goal_is_possible": read_goal(run["goal"]).problem() is None}
        for field, wanted in run["goal"].items():
            checks[f"correct_{field}"] = record.get(field) == wanted
        passed = all(checks.values())
        con.execute("UPDATE runs SET verified = ? WHERE id = ?", (int(passed), run_id))
        failed = ", ".join(name.replace("_", " ") for name, ok in checks.items() if not ok)
        log(con, run_id, "verify", f"All {len(checks)} checks passed" if passed else f"Failed: {failed}")
    return {"passed": passed, "checks": checks}


# ---------- Comparison: the same failures given to two scripted agents. No AI is called. ----------

FAILURES = ("none", "lost_response", "failed_before_save", "wrong_details", "wrong_details_no_edit", "false_success")


def blind_retry(chaos, goal):
    """Retries after any error and trusts any success message. Returns everything it really saved."""
    saved = []
    for attempt in range(MAX_ATTEMPTS):
        fault = chaos if attempt == 0 else "none"
        if data := saved_data(fault, goal):
            saved.append(data)
        if fault not in NO_ANSWER:
            break
    return saved


def proofpilot_mode(chaos, goal, pool):
    """Follows inspect_state's plan with the same code the AI agent uses. Returns the records and the actions used."""
    run_id = new_run(NewRun(goal=goal, chaos=chaos), pool)
    actions = {"retry": do_perform, "amend": do_amend, "compensate": do_undo}
    used = 0
    while action := actions.get(do_inspect(run_id)["phase"]):
        used += 1
        try:
            action(run_id)
        except ToolError:
            pass  # The next inspection finds out what really happened.
    with closing(connect()) as con:
        return live_records(con, run_id), used


def score(results):
    return {
        "correct": sum(saved == [goal] for goal, saved in results),
        "duplicates": sum(max(len(saved) - 1, 0) for _, saved in results),
    }


def compare_one(chaos):
    # A pool of its own keeps test runs out of the user's recovery memory.
    pool = f"compare-{uuid.uuid4().hex}"
    proofpilot = [(goal, *proofpilot_mode(chaos, goal, pool)) for goal in SAMPLES]
    return {
        "failure": chaos,
        "blind": score([(goal, blind_retry(chaos, goal)) for goal in SAMPLES]),
        "proofpilot": score([(goal, saved) for goal, saved, _ in proofpilot]),
        "actions": [used for *_, used in proofpilot],
    }


# ---------- MCP tools ----------

mcp = MCPServer("ProofPilot")


@mcp.tool()
def perform_action(run_id: str) -> dict:
    """Carry out the locked goal. After any result or error, call inspect_state before anything else."""
    return do_perform(run_id)


@mcp.tool()
def inspect_state(run_id: str) -> dict:
    """Read what was really saved for this run and get the safe next step."""
    return do_inspect(run_id)


@mcp.tool()
def amend_action(run_id: str) -> dict:
    """Correct a wrong result to match the goal. Use it only when inspect_state's plan says so."""
    return do_amend(run_id)


@mcp.tool()
def undo_action(run_id: str) -> dict:
    """Remove a wrong result. Use it only when inspect_state's plan says so."""
    return do_undo(run_id)


@mcp.tool()
def verify_goal(run_id: str) -> dict:
    """Check the final result against the user's locked goal. Always call this last."""
    return do_verify(run_id)


# ---------- HTTP API for the dashboard ----------

class NewRun(BaseModel):
    goal: Goal
    chaos: Literal["none", "lost_response", "failed_before_save", "wrong_details", "wrong_details_no_edit",
                   "false_success"] = "none"
    request: str = Field(default="", max_length=5000)  # The user's own words, kept with the run.


mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp")


@asynccontextmanager
async def lifespan(_app):
    init_db()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="ProofPilot", lifespan=lifespan)


def new_run(new: NewRun, pool: str):
    run_id = uuid.uuid4().hex[:12]
    goal = new.goal.model_dump(mode="json")
    with closing(connect()) as con:
        con.execute("INSERT INTO runs (id, goal, chaos, pool) VALUES (?, ?, ?, ?)", (run_id, json.dumps(goal), new.chaos, pool))
        if new.request.strip():
            log(con, run_id, "request", new.request.strip())
        log(con, run_id, "goal", summary(goal))
    return run_id


@app.post("/api/check")
def check_goal(goal: Goal):
    """Validate what the AI understood, before the user is asked to confirm it."""
    return {"goal": goal.model_dump(mode="json"), "details": details(goal), "problem": goal.problem()}


@app.post("/api/runs")
def start_run(new: NewRun):
    return {"run_id": new_run(new, "user")}


@app.get("/api/runs/{run_id}")
def read_run(run_id: str):
    with closing(connect()) as con:
        try:
            run = get_run(con, run_id)
        except ToolError:
            raise HTTPException(404, "Unknown run") from None
        events = [dict(r) for r in con.execute("SELECT id, kind, detail FROM events WHERE run_id = ? ORDER BY id", (run_id,))]
        decisions = [{**dict(r), "options": json.loads(r["options"])} for r in con.execute(
            "SELECT id, situation, strategy, reason, options, outcome FROM decisions WHERE run_id = ? ORDER BY id", (run_id,))]
        kinds = [event["kind"] for event in events]
        result = None
        if "verify" in kinds:
            failed = sum(decision["outcome"] == "failed" for decision in decisions)
            result = intelligence_score(bool(run["verified"]), kinds.count("blocked"), failed)
        return {**run, "events": events, "records": live_records(con, run_id), "decisions": decisions, "score": result}


@app.get("/api/memory")
def read_memory():
    with closing(connect()) as con:
        situations = con.execute("SELECT DISTINCT d.situation FROM decisions d JOIN runs r ON r.id = d.run_id "
                                 "WHERE r.pool = 'user' AND d.outcome IN ('worked', 'failed') ORDER BY 1").fetchall()
        return [{"situation": row["situation"], "strategy": strategy, "wins": wins, "tries": tries,
                 "estimate": round(estimate(wins, tries), 2)}
                for row in situations for strategy, (wins, tries) in recall(con, "user", row["situation"]).items()]


@app.post("/api/compare")
def compare():
    return {
        "tasks_per_failure": len(SAMPLES),
        "rows": [compare_one(failure) for failure in FAILURES],
    }


app.mount("/", mcp_app)
