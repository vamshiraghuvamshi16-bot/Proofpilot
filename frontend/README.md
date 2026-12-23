# ProofPilot frontend

The React and TypeScript page for ProofPilot. It connects to the visitor's own AI account with TensorPass AI Connect, and to the FastAPI backend for tools and verification.

```powershell
npm install
npm run dev
```

Start the backend first. See the [main README](../README.md) for the full setup.

| File | What it does |
|---|---|
| `src/App.tsx` | Chat, goal confirmation, approvals and the recovery timeline |
| `src/understand.ts` | Turns a message into an answer or an action |
| `src/agent.ts` | Runs the AI agent, its safety rules and the retries when the AI is down |
| `src/Recovery.tsx` | Explains each decision and shows the score and memory |
| `src/Compare.tsx` | Compares ProofPilot with a simple retry agent |
