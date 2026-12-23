import { useState } from 'react';

interface Score {
  correct: number;
  duplicates: number;
}
interface Comparison {
  tasks_per_failure: number;
  rows: { failure: string; blind: Score; proofpilot: Score; actions: number[] }[];
}

const NAMES: Record<string, string> = {
  none: 'No failure',
  lost_response: 'Saved, response lost',
  failed_before_save: 'Failed before saving',
  wrong_details: 'Wrong detail saved',
  wrong_details_no_edit: 'Wrong detail, changes refused',
  false_success: 'Says success, saves nothing',
};

export function Compare() {
  const [data, setData] = useState<Comparison | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function compare() {
    setBusy(true);
    setError('');
    try {
      const response = await fetch('/api/compare', { method: 'POST' });
      if (!response.ok) throw new Error();
      setData(await response.json());
    } catch {
      setError('The comparison did not run. Restart the backend and try again.');
    } finally {
      setBusy(false);
    }
  }

  const each = data?.tasks_per_failure ?? 0;
  const total = (agent: 'blind' | 'proofpilot', key: keyof Score) =>
    data?.rows.reduce((sum, row) => sum + row[agent][key], 0) ?? 0;
  const learned = data?.rows.find((row) => row.failure === 'wrong_details_no_edit')?.actions;
  const cell = (score: Score) => (
    <td className={score.correct === each ? 'good' : 'bad'}>
      {score.correct} of {each} correct{score.duplicates > 0 && `, ${score.duplicates} duplicates`}
    </td>
  );

  return (
    <section>
      <h2>ProofPilot vs blind retry</h2>
      <p>Both get the same failures on an order, a meeting, a reminder, a message draft and a document. Blind retry repeats after an error and trusts every success message.</p>
      <button className="resume" disabled={busy} onClick={() => void compare()}>
        {busy ? 'Comparing...' : 'Run comparison'}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
      {data && (
        <>
          <table>
            <thead><tr><th>Failure</th><th>Blind retry</th><th>ProofPilot</th></tr></thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.failure}><th>{NAMES[row.failure]}</th>{cell(row.blind)}{cell(row.proofpilot)}</tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <th>Total</th>
                <td>{total('blind', 'correct')} of {each * data.rows.length}, {total('blind', 'duplicates')} duplicates</td>
                <td>{total('proofpilot', 'correct')} of {each * data.rows.length}, {total('proofpilot', 'duplicates')} duplicates</td>
              </tr>
            </tfoot>
          </table>
          {learned && (
            <p>
              Learning: when the service refuses changes, ProofPilot needed {learned[0]} actions the first time
              and {learned.at(-1)} by the last task, because it remembered what failed.
            </p>
          )}
          <small>Scripted agents testing the recovery logic. No AI model is called here.</small>
        </>
      )}
    </section>
  );
}
