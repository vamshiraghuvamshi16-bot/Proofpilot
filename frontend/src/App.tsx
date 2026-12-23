import { Fragment, useState } from 'react';
import type { FormEvent } from 'react';
import { failureCodeOf } from '@tensorpass/aiconnect';
import type { ApprovalAnswer, ToolCall } from '@tensorpass/aiconnect';
import { ConnectButton, useAiConnect } from '@tensorpass/aiconnect-react';
import { runAgent, withRetries } from './agent.ts';
import { Compare } from './Compare.tsx';
import { understand } from './understand.ts';
import type { Line, Proposal } from './understand.ts';
import { Decisions, RecoveryMemory, ScoreCard } from './Recovery.tsx';
import type { Decision, Score } from './Recovery.tsx';
import './proofpilot.css';

interface Run {
  verified: number;
  events: { id: number; kind: string; detail: string }[];
  decisions: Decision[];
  score: Score | null;
}
const STEPS: Record<string, string> = {
  request: 'You asked',
  goal: 'Goal locked',
  action: 'Action',
  chaos: 'Failure injected',
  inspect: 'State checked',
  plan: 'Recovery plan',
  blocked: 'Unsafe step blocked',
  learn: 'Lesson learned',
  verify: 'Final check',
};
const FAILURES: Record<string, string> = {
  lost_response: 'The result was saved, but the response was lost',
  failed_before_save: 'The connection dropped before anything was saved',
  wrong_details: 'A wrong detail was saved, but the tool reported success',
  wrong_details_no_edit: 'A wrong detail was saved, and the service will refuse changes',
  false_success: 'The tool reported success, but saved nothing',
};

interface Task {
  runId: string;
  goal: string;
  details: Proposal['details'];
}
interface Pending {
  call: ToolCall;
  answer: (answer: ApprovalAnswer) => void;
}

const APPROVALS: Record<string, string> = {
  perform_action: 'Save this?',
  amend_action: 'Correct the saved result to match this?',
  undo_action: 'Remove the wrong result? This is the goal it should match:',
};

function Details({ rows }: { rows: Proposal['details'] }) {
  return <dl>{rows.map(({ label, value }) => <Fragment key={label}><dt>{label}</dt><dd>{value}</dd></Fragment>)}</dl>;
}

export default function App() {
  const { state } = useAiConnect();
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState('');
  const [lines, setLines] = useState<Line[]>([]);
  const [request, setRequest] = useState<string[]>([]);
  const [text, setText] = useState('');
  const [chaos, setChaos] = useState('lost_response');
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [notice, setNotice] = useState('');
  const [task, setTask] = useState<Task | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);

  const retrying = (attempt: number) => setNotice(`The AI is not answering. Trying again (${attempt} of 3)...`);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const words = text.trim();
    if (!words || state.status !== 'connected') return;
    const { session } = state;
    const stopped: Line[] = task && run && !run.verified
      ? [{ role: 'assistant', content: 'That action stopped before it was verified.' }] : [];
    const next: Line[] = [...lines, ...stopped, { role: 'user', content: words }];
    // Keeps only the words that belong to this action, for the "You asked" step.
    const said = [...(task ? [] : request), words];
    setLines(next);
    setRequest(said);
    setText('');
    setProposal(null);
    setRun(null);
    setTask(null);
    await work(async () => {
      setNotice('Thinking...');
      const read = await understand(withRetries(session, retrying), next);
      if ('text' in read) {
        setLines([...next, { role: 'assistant', content: read.text }]);
        if (!read.asking) setRequest([]);
      } else {
        setProposal(read);
        // The model reads its own draft again, so the user can say "make it shorter" or "same for Friday".
        const draft = JSON.stringify({ type: 'action', goal: read.goal });
        setLines([...next, { role: 'assistant', content: draft, hidden: true }]);
      }
    });
  }

  async function start({ goal, details }: Proposal) {
    setProposal(null);
    await work(async () => {
      const response = await fetch('/api/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ goal, chaos, request: request.join('\n').slice(-5000) }),
      });
      if (!response.ok) throw new Error('The backend did not start the run. Is it running on port 8000?');
      const { run_id: runId } = await response.json();
      const next = { runId, goal: `My request: ${request.join(' ')}\nLocked goal: ${JSON.stringify(goal)}`, details };
      setTask(next);
      await drive(next, false);
    });
  }

  async function work(job: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await job();
    } catch (problem) {
      const code = failureCodeOf(problem);
      const message = problem instanceof Error ? problem.message : String(problem);
      setError(code ? `${message} (${code})` : message);
    } finally {
      setPending(null);
      setNotice('');
      setBusy(false);
    }
  }

  async function drive({ runId, goal }: Pick<Task, 'runId' | 'goal'>, resume: boolean) {
    if (state.status !== 'connected') return;
    const refresh = async () => {
      const latest = await fetch(`/api/runs/${runId}`);
      if (latest.ok) setRun(await latest.json());
    };
    await refresh();
    try {
      const answer = await runAgent({
        session: state.session,
        goal,
        runId,
        resume,
        mcpUrl: '/mcp',
        ask: (call) => new Promise((resolve) => setPending({
          call,
          answer: (choice) => {
            setPending(null);
            resolve(choice);
          },
        })),
        onStep: () => {
          setNotice('');
          void refresh();
        },
        onRetry: retrying,
      });
      if (answer) setLines((before) => [...before, { role: 'assistant', content: answer }]);
    } finally {
      await refresh();
    }
  }

  return (
    <main>
      <header>
        <div>
          <h1>ProofPilot</h1>
          <p>AI actions, verified</p>
        </div>
        {state.status === 'connected' ? <p>Connected to {state.providerName}</p> : <ConnectButton />}
      </header>

      {lines.length > 0 && (
        <div className="chat" aria-live="polite">
          {lines.map((line, index) => !line.hidden && <p key={index} className={line.role}>{line.content}</p>)}
        </div>
      )}

      {proposal && (
        <section className="lock">
          <h2>Is this right?</h2>
          <Details rows={proposal.details} />
          {proposal.problem
            ? <p className="error">{proposal.problem} Type a change below.</p>
            : <button disabled={busy} onClick={() => void start(proposal)}>Lock goal and run</button>}
          <p>To change something, type it below.</p>
        </section>
      )}

      <form onSubmit={send}>
        <label className="ask">What should ProofPilot do?
          <textarea
            value={text}
            rows={2}
            maxLength={4000}
            placeholder="Ask anything, or try: set a meeting with Asha tomorrow at 4 pm"
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
          />
        </label>
        <label>Failure to inject (demo)
          <select value={chaos} disabled={busy} onChange={(event) => setChaos(event.target.value)}>
            <option value="none">None</option>
            <option value="lost_response">Saved, response lost</option>
            <option value="failed_before_save">Failed before saving</option>
            <option value="wrong_details">Wrong detail saved</option>
            <option value="wrong_details_no_edit">Wrong detail, changes refused</option>
            <option value="false_success">Says success, saves nothing</option>
          </select>
        </label>
        <button disabled={busy || !text.trim() || state.status !== 'connected'}>{busy ? 'Working...' : 'Send'}</button>
      </form>

      {pending && (
        <section className="approval" role="alert">
          <p><strong>{APPROVALS[pending.call.name] ?? `Approve ${pending.call.name}?`}</strong></p>
          {task && <Details rows={task.details} />}
          <button onClick={() => pending.answer('approve')}>Approve</button>
          <button className="plain" onClick={() => pending.answer('decline')}>Decline</button>
        </section>
      )}
      {notice && <p role="status">{notice}</p>}
      {error && <p className="error" role="alert">{error}</p>}

      {run && (
        <section>
          <h2>What happened</h2>
          <ol>
            {run.events.map((item) => (
              <li key={item.id} className={item.kind}><b>{STEPS[item.kind] ?? item.kind}</b><span>{FAILURES[item.detail] ?? item.detail}</span></li>
            ))}
          </ol>
          {!busy && <p className={run.verified ? 'pass' : 'error'}>{run.verified ? 'Verified: goal met' : 'Not verified'}</p>}
          {!busy && !run.verified && task && state.status === 'connected' && (
            <button className="resume" onClick={() => void work(() => drive(task, true))}>Resume this run</button>
          )}
          {!busy && run.score && <ScoreCard score={run.score} />}
        </section>
      )}

      {run && <Decisions decisions={run.decisions} />}
      <RecoveryMemory version={run?.events.length ?? 0} />
      <Compare />
    </main>
  );
}
