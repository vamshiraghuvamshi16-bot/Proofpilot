# ProofPilot: AI actions, verified

ProofPilot is an AI agent that recovers safely when its tools fail. Instead of blindly retrying, it checks what really happened, protects the user's goal, picks a safe next step and verifies the result with plain code.

## The problem

An agent saves something and the connection drops. Did it work? An agent that simply retries may do it twice. A tool can also report success after saving the wrong thing, or nothing.

## What you can ask

Anything, in plain language. Questions, explanations and writing get a direct answer from your own AI model. These actions run through the recovery engine:

| Action | Example |
|---|---|
| Meeting | "Set a meeting with Asha tomorrow at 4 pm" |
| Reminder | "Remind me to submit the form on Friday at 6 pm" |
| Message draft | "Draft a leave email to my manager" |
| Document | "Write a one-page study plan and save it" |
| Order | "Order 2 keyboards under 5000 rupees" |

Everything is saved in a demo workspace (SQLite). Nothing is sent, booked or paid for.

## How it works

1. **Natural language input** turns a sentence into a goal and asks for missing details. The backend validates it and the user confirms it.
2. **Goal Lock** stores the goal. Actions use the locked goal, so the AI cannot change the details.
3. **Chaos Simulator** injects one of five failures into the first attempt.
4. **State Inspector** reads the database to find out what was really saved.
5. **Recovery Planner** chooses: finish, do it again, correct it, undo and redo, or stop and ask.
6. **Approval** asks the user before anything is saved, corrected or removed.
7. **Verifier** compares every detail with the goal in plain code, not AI.

## Advanced recovery

All of this is plain Python in `backend/recovery.py` and `backend/server.py`.

| Feature | What it really does |
|---|---|
| Goal Invariant Engine | Checks every plan: exactly one saved result, with every detail matching the goal |
| Digital Twin Simulator | Applies each strategy to a copy of the saved data and rejects any that would break a rule |
| Recovery Memory | Stores whether each strategy worked in each situation |
| Predictive Healing | Estimates success as (wins + 1) / (tries + 2), then prefers fewer actions |
| Explainable Recovery | Shows every option, why it was rejected or allowed, and why one was chosen |
| Recovery Intelligence Score | 50 points for a verified goal, 30 for safety (minus 10 per blocked attempt), 20 for efficiency (minus 5 per failed strategy) |

The prediction is simple statistics, not a trained model, and it needs several runs before it means much.

If the AI model itself goes down, ProofPilot retries the model call, and the run can be resumed from the saved state.

AI Connect already tells a model when an interrupted action has an unknown outcome. ProofPilot adds the enforced state check, the recovery plan and the independent verification.

## Results

| Agent | Correct results | Duplicates |
|---|---|---|
| Blind retry | 10 of 30 | 5 |
| ProofPilot recovery logic | 30 of 30 | 0 |

These are 30 scripted tasks: five kinds of action in each of six scenarios (no failure and five failure types). When the service refuses changes, memory cuts the work from 4 actions on the first task to 3 on the next ones. No AI model is called in this comparison. The live demo runs the same recovery logic with a real model.

## Stack

TensorPass AI Connect SDK, MCP, React, TypeScript, Python, FastAPI, SQLite and Pytest. The model runs on the visitor's own AI account through AI Wallet, so the app holds no provider key.

## Run it

Backend, on Windows:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q
python -m uvicorn server:app --port 8000
```

Frontend, in a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and connect an AI account. To use a TensorPass site key, add `VITE_TENSORPASS_SITE_KEY=tpk_...` to `frontend/.env.local`.

## Limits

This is a prototype with a demo workspace. It is not connected to a real calendar, mailbox or shop. To add another kind of action, add a class to `backend/actions.py` and describe it in `frontend/src/understand.ts`. Plain answers come straight from the model and are not verified. The backend has no login, and approval is enforced in the browser only. A public deployment needs both on the server.
