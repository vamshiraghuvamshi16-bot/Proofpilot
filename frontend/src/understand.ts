import type { ProviderSession } from '@tensorpass/aiconnect';

export interface Line {
  role: 'user' | 'assistant';
  content: string;
  /** Sent to the model but not shown, such as a proposed goal. */
  hidden?: boolean;
}
export interface Reply {
  text: string;
  /** True when the reply asks for a detail that the action still needs. */
  asking: boolean;
}
export type Goal = { kind: string } & Record<string, unknown>;
export interface Proposal {
  goal: Goal;
  details: { label: string; value: string }[];
  problem: string | null;
}

const system = () => `You are ProofPilot, a helpful assistant. The user may write in any language, about anything, with spelling mistakes.
It is now ${new Date().toLocaleString('en-GB', { dateStyle: 'full', timeStyle: 'short' })}, and today's date is ${new Date().toLocaleDateString('en-CA')}.

Reply with one JSON object and nothing else, in one of these two forms.

1. When the user wants something saved, scheduled, drafted as a message, or ordered:
{"type": "action", "goal": GOAL}
GOAL is exactly one of:
{"kind": "meeting", "title": string, "date": "YYYY-MM-DD", "time": "HH:MM", "duration_minutes": integer, "attendees": string}
{"kind": "reminder", "title": string, "date": "YYYY-MM-DD", "time": "HH:MM"}
{"kind": "message", "to": string, "subject": string, "body": string}
{"kind": "document", "title": string, "body": string}
{"kind": "order", "product": "keyboard" | "mouse" | "webcam", "quantity": integer, "budget": integer}
Times use the 24 hour clock. Work out dates such as "tomorrow" from today's date.
For a meeting, use 30 minutes if no length is given and "" if no attendees are given.
For a message or document, write the full body yourself from what the user asked.
An order's budget is the most the user will pay in total, in rupees. "5k" means 5000. The prices are keyboard 2200, mouse 900, webcam 3100.
Use a document when the user asks to save or create a file, note, plan, list or report.

2. For everything else, such as questions, explanations, ideas, code, translation, or a detail you still need:
{"type": "reply", "text": string, "asking": boolean}
asking is true only when you ask for a detail that an action still needs.
Answer fully and helpfully in the user's language, in plain text.
If a date, time, recipient, product, quantity or budget is missing, ask for it here. Never guess it.
If the user wants several actions, say you will do them one at a time and ask which comes first.

You save things in a demo workspace only. You cannot send messages, invite people, book travel, browse the web or make payments.
If asked for one of those, say so and offer the closest thing you can do. Never say an action is done: the app does it after the user confirms.`;

/** Turns the conversation into a reply, or into an action that the backend has checked. */
export async function understand(session: ProviderSession, lines: Line[]): Promise<Reply | Proposal> {
  // The conversation sent to the model starts at a user message, as some providers require.
  const recent = lines.slice(-20);
  const messages = recent.slice(recent.findIndex((line) => line.role === 'user'))
    .map(({ role, content }) => ({ role, content }));
  const { message } = await session.chat({ messages: [{ role: 'system', content: system() }, ...messages] });
  const text = message.content.trim();
  let read: { type?: unknown; text?: unknown; goal?: unknown; asking?: unknown };
  try {
    read = JSON.parse(text.slice(text.indexOf('{'), text.lastIndexOf('}') + 1));
  } catch {
    // A model that answers in plain words, without the JSON, still gave an answer.
    const plain = text && !/^(```(json)?\s*)?\{/.test(text);
    return { text: plain ? text : 'I could not read that answer. Please send your message again.', asking: true };
  }
  if (read.type === 'action') {
    const response = await fetch('/api/check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(read.goal ?? null),
    });
    if (response.ok) return response.json();
    if (response.status !== 422) throw new Error('The backend is not answering. Is it running on port 8000?');
    const { detail } = await response.json();
    const fields = [...new Set((detail as { loc: unknown[] }[]).map(({ loc }) => String(loc.at(-1)).replaceAll('_', ' ')))];
    return { text: `Some details are missing or not valid: ${fields.join(', ')}. Please tell me again.`, asking: true };
  }
  return {
    text: typeof read.text === 'string' && read.text.trim() ? read.text : 'I could not read that answer. Please send your message again.',
    asking: read.asking === true,
  };
}
