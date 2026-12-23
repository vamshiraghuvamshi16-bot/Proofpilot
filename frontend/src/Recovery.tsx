import { useEffect, useState } from 'react';

export interface Option {
  strategy: string;
  allowed: boolean;
  problem: string | null;
  wins: number;
  tries: number;
  estimate: number;
  steps: number;
}
export interface Decision {
  id: number;
  situation: string;
  strategy: string;
  reason: string;
  options: Option[];
  outcome: string | null;
}
export interface Score {
  total: number;
  success: number;
  safety: number;
  efficiency: number;
}
interface Memory {
  situation: string;
  strategy: string;
  wins: number;
  tries: number;
  estimate: number;
}

const STRATEGIES: Record<string, string> = {
  finish: 'Finish, do nothing more',
  retry: 'Do it again',
  amend: 'Correct it',
  undo_and_redo: 'Undo and redo',
  ask_user: 'Ask the user',
};
const percent = (value: number) => `${Math.round(value * 100)}%`;
const history = ({ wins, tries }: { wins: number; tries: number }) => (tries ? `${wins} of ${tries} worked` : 'No history yet');

export function ScoreCard({ score }: { score: Score }) {
  return (
    <div className="score">
      <p><strong>{score.total}</strong> of 100<br />Recovery Intelligence Score</p>
      <dl>
        <dt>Success</dt><dd>{score.success} of 50</dd>
        <dt>Safety</dt><dd>{score.safety} of 30</dd>
        <dt>Efficiency</dt><dd>{score.efficiency} of 20</dd>
      </dl>
    </div>
  );
}

export function Decisions({ decisions }: { decisions: Decision[] }) {
  if (!decisions.length) return null;
  return (
    <section>
      <h2>Why ProofPilot chose this</h2>
      <p>Each strategy is first tested on a copy of the saved data. Unsafe ones are rejected before anything real happens.</p>
      {decisions.map((decision, index) => (
        <details key={decision.id} open={index === 0}>
          <summary>
            {index + 1}. {STRATEGIES[decision.strategy]}
            {decision.outcome === 'worked' && <span className="good"> (worked)</span>}
            {decision.outcome === 'failed' && <span className="bad"> (failed)</span>}
          </summary>
          <p>{decision.reason}</p>
          <p>Situation: {decision.situation}</p>
          <table>
            <thead><tr><th>Strategy</th><th>Simulation</th><th>Predicted success</th></tr></thead>
            <tbody>
              {decision.options.map((option) => (
                <tr key={option.strategy} className={option.strategy === decision.strategy ? 'chosen' : ''}>
                  <th>{STRATEGIES[option.strategy]}</th>
                  <td className={option.allowed ? 'good' : 'bad'}>{option.allowed ? 'Safe, meets the goal' : option.problem}</td>
                  <td>{!option.allowed || option.strategy === 'finish' ? 'Not needed' : `${percent(option.estimate)} (${history(option)})`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ))}
    </section>
  );
}

export function RecoveryMemory({ version }: { version: number }) {
  const [rows, setRows] = useState<Memory[]>([]);
  useEffect(() => {
    let current = true;
    fetch('/api/memory')
      .then((response) => (response.ok ? response.json() : []))
      .then((latest) => current && setRows(latest))
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [version]);

  return (
    <section>
      <h2>Recovery memory</h2>
      {rows.length === 0 ? <p>Empty for now. ProofPilot learns here after its first recovery.</p> : (
        <table>
          <thead><tr><th>Situation</th><th>Strategy</th><th>Result so far</th><th>Prediction</th></tr></thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.situation + row.strategy}>
                <th>{row.situation}</th><td>{STRATEGIES[row.strategy]}</td><td>{history(row)}</td><td>{percent(row.estimate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
