"""ProofPilot's recovery engine: goal invariants, digital twin, prediction, explanation and score.

Everything here is a plain function with no database and no AI, so each decision can be tested and explained.
"""
# Strategy -> number of actions it needs. Fewer is better when two look equally likely to work.
STEPS = {"finish": 0, "retry": 1, "amend": 1, "undo_and_redo": 2}
STEP_COST = 0.05

REASONS = {
    "finish": "The saved result already meets the goal, so any further action could only do harm.",
    "retry": "Nothing was saved, so doing it again cannot create a duplicate.",
    "amend": "One result was saved with a wrong detail. Correcting it takes one action.",
    "undo_and_redo": "One result was saved and it breaks the goal. Replacing it is the best remaining option.",
    "ask_user": "No strategy passes every rule, so the user has to decide.",
}


def broken_rules(goal, records):
    """Goal Invariant Engine: the user's rules that this set of saved records would break."""
    broken = []
    if not records:
        broken.append("nothing would be saved")
    if len(records) > 1:
        broken.append(f"there would be {len(records)} copies instead of 1")
    wrong = sorted({field for record in records for field in goal if record.get(field) != goal[field]})
    broken += [f"the {field.replace('_', ' ')} would be wrong" for field in wrong]
    return broken


def simulate(strategy, goal, records):
    """Digital twin: apply a strategy to a copy of the state. The real records are never touched."""
    twin = [dict(record) for record in records]
    if strategy == "retry":
        return twin + [dict(goal)]
    if strategy == "amend":
        return [dict(goal) for _ in twin]
    if strategy == "undo_and_redo":
        return [dict(goal)]
    return twin


def estimate(wins, tries):
    """Predicted chance of success. With no history it is 50%, and it moves as results come in."""
    return (wins + 1) / (tries + 2)


def decide(goal, records, attempts_left, amend_refused, memory):
    """Test every strategy in the twin, drop the unsafe ones and rank the rest by past results."""
    options = []
    for strategy, steps in STEPS.items():
        wins, tries = memory.get(strategy, (0, 0))
        if strategy in ("amend", "undo_and_redo") and not records:
            problem = "There is nothing saved to change."
        elif strategy == "amend" and amend_refused:
            problem = "The service already refused a change in this run."
        elif strategy in ("retry", "undo_and_redo") and attempts_left < 1:
            problem = "The attempt limit is reached."
        else:
            broken = broken_rules(goal, simulate(strategy, goal, records))
            problem = f"Simulation: {', '.join(broken)}." if broken else None
        options.append({
            "strategy": strategy, "allowed": problem is None, "problem": problem, "wins": wins, "tries": tries,
            "estimate": 1.0 if strategy == "finish" else round(estimate(wins, tries), 2),
            "steps": steps,
        })
    allowed = [option for option in options if option["allowed"]]
    if not allowed:
        return {"strategy": "ask_user", "reason": REASONS["ask_user"], "estimate": None, "options": options}
    best = max(allowed, key=lambda option: option["estimate"] - STEP_COST * option["steps"])
    reason = REASONS[best["strategy"]]
    if best["tries"]:
        reason += f" It worked {best['wins']} of {best['tries']} times in this situation."
    return {"strategy": best["strategy"], "reason": reason, "estimate": best["estimate"], "options": options}


def intelligence_score(verified, blocked, failed_strategies):
    """Recovery Intelligence Score: success is worth 50 points, safety 30 and efficiency 20."""
    parts = {
        "success": 50 if verified else 0,
        "safety": max(30 - 10 * blocked, 0),
        "efficiency": max(20 - 5 * failed_strategies, 0),
    }
    return {"total": sum(parts.values()), **parts}
