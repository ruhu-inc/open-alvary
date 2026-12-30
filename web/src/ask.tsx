// The legal research assistant at /ask, for signed-in people. The answer arrives as it is written, with the
// provisions it rests on beside it: each one's status, any later change found, and the published words.
// The conversation is kept in this tab only (sessionStorage) and goes when the tab is closed.
import { useEffect, useId, useRef, useState } from "react";
import { ArrowRight, ArrowUpRight, Check, CircleAlert, Square } from "lucide-react";
import { AnswerText } from "./ask-text";
import { LEGAL_STATUS, LEGAL_STATUS_DETAIL, Link, navigate } from "./site";

type Change = {
  effect: string;
  by: string;
  found: "reviewed" | "read";
  in_text: "yes" | "no" | "partly" | "unknown";
  when: string | null;
  url: string | null;
  whole?: boolean;
  did?: string;
};
type AskSource = {
  n: number;
  source_id: string;
  anchor_id: string;
  part: number;
  citation: string;
  heading: string;
  text: string;
  status: string | null;
  status_note: string;
  official_url: string | null;
  url: string;
  changes: Change[];
  changes_note: string;
};
type Quote = { quote: string; ok: boolean; n: number | null };
type Turn = {
  question: string;
  answer: string;
  step: string;
  state: "working" | "done" | "stopped" | "failed";
  status?: string;
  sources: AskSource[] | null;
  checkedOn?: string;
  quotes: Quote[];
  cited: number[];
  error?: string;
};
type Allowance = {
  state: "ok" | "pace" | "low" | "used_up";
  used_percent: number;
  about_left: number;
  resets_on: string;
  runs_out_on: string | null;
};
// Whose monthly AI usage a message counts towards.
type Organisation = { id: string; name: string; paused: boolean; usage: Allowance };
type Access =
  | { is: "loading" | "signed_out" | "setup" | "off" | "unreachable" }
  | { is: "ready"; csrf: string; jurisdictions: { id: string; name: string }[]; organisations: Organisation[] };

const KEPT = "oa_ask";
const PAYER = "oa_ask_organisation";
const API = "/console/api/v1/ask";
const EXAMPLES = [
  "How long does a public institution have to answer a freedom of information request?",
  "Can I run a pooled investment fund for friends without SEC approval?",
  "How long can a baby stay with its mother in prison?",
];

function kept(): { turns: Turn[]; draft: string } {
  try {
    const was = JSON.parse(sessionStorage.getItem(KEPT) ?? "null");
    if (was && Array.isArray(was.turns) && typeof was.draft === "string")
      return {
        draft: was.draft,
        // An answer cut off by a reload is not still coming.
        turns: was.turns.map((t: Turn) => (t.state === "working" ? { ...t, state: "stopped", step: "" } : t)),
      };
  } catch {
    /* storage unavailable or unreadable: start afresh */
  }
  return { turns: [], draft: "" };
}

async function access(): Promise<Access> {
  try {
    const r = await fetch(API, { credentials: "same-origin", headers: { Accept: "application/json" } });
    if (r.ok) return { is: "ready", ...(await r.json()) };
    if (r.status === 401) return { is: "signed_out" };
    if (r.status === 403) return { is: "setup" };
    return { is: r.status === 404 ? "off" : "unreachable" };
  } catch {
    return { is: "unreachable" };
  }
}

export type AskState = Access["is"];
export const askState = async (): Promise<AskState> => (await access()).is;

const NOW = "oa_ask_now";
// A question typed on the home page starts a new conversation at /ask, and is asked as soon as it may be: at once,
// or when the person comes back from signing in.
export function askFrom(question: string, state: AskState) {
  try {
    sessionStorage.setItem(KEPT, JSON.stringify({ turns: [], draft: question.trim() }));
    sessionStorage.setItem(NOW, "1");
  } catch {
    /* storage unavailable: it is typed again */
  }
  if (state === "signed_out") location.assign("/console/sign-in?return_to=%2Fask");
  else navigate("/ask");
}

const date = (iso: string) =>
  new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

const dayMonth = (iso: string) =>
  new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "long", timeZone: "UTC" });

function SourceCard({ s, id, checkedOn, cited }: { s: AskSource; id: string; checkedOn?: string; cited: boolean }) {
  const status = s.status ? (LEGAL_STATUS_DETAIL[s.status] ?? LEGAL_STATUS[s.status]) : undefined;
  const ended = !!s.status && ["repealed", "expired", "superseded", "struck_down", "lapsed", "withdrawn"].includes(s.status);
  return (
    <li id={id} className={cited ? "ask-source" : "ask-source ask-source-uncited"} tabIndex={-1}>
      <span className="ask-source-n" aria-hidden="true">{s.n}</span>
      <div>
        <a className="ask-source-name" href={s.url} target="_blank" rel="noreferrer">
          {s.citation}
        </a>
        {s.heading ? <p className="ask-source-heading">{s.heading}</p> : null}
        <ul className="ask-checks">
          <li className={ended ? "warn" : ""}>
            {ended || !status || s.status === "unknown" ? <CircleAlert size={14} aria-hidden="true" /> : <Check size={14} aria-hidden="true" />}
            {status ?? "Status not yet confirmed"}
          </li>
          {s.changes.map((c, i) => (
            <li key={i} className="warn">
              <CircleAlert size={14} aria-hidden="true" />
              <span>
                {c.whole ? "A change to this law, which may not touch this section. " : ""}
                {c.effect} by{" "}
                {c.url ? (
                  <a href={c.url} target="_blank" rel="noreferrer">
                    {c.by}
                  </a>
                ) : (
                  c.by
                )}
                {c.in_text === "yes" ? ". The words here include it." : c.in_text === "no" ? ". The words here do not include it." : "."}
                {c.did ? ` What it did: ${c.did}` : ""}
              </span>
            </li>
          ))}
          {s.changes_note ? (
            <li className="warn">
              <CircleAlert size={14} aria-hidden="true" />
              <span>{s.changes_note}</span>
            </li>
          ) : null}
          {!s.changes.length && !s.changes_note ? (
            <li>
              <Check size={14} aria-hidden="true" />
              No later change among the laws published here{checkedOn ? ` (checked ${date(checkedOn)})` : ""}
            </li>
          ) : null}
        </ul>
        <details>
          <summary>Read the words</summary>
          <blockquote>{s.text}</blockquote>
        </details>
        {s.status_note ? (
          <details>
            <summary>What our record says of this law</summary>
            <p className="ask-record">{s.status_note}</p>
          </details>
        ) : null}
        {s.official_url ? (
          <a className="ask-official" href={s.official_url} target="_blank" rel="noreferrer">
            Official copy <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        ) : null}
      </div>
    </li>
  );
}

function Answered({ turn, onRetry }: { turn: Turn; onRetry?: () => void }) {
  const base = useId();
  const [all, setAll] = useState(false);
  const wrong = turn.quotes.filter((q) => !q.ok);
  const finished = turn.state === "done";
  const sources = turn.sources ?? [];
  // Once the answer is written, what it cites comes first; the rest stays one press away.
  const used = finished ? sources.filter((s) => turn.cited.includes(s.n)) : sources;
  const listed = all ? sources : used;
  const cite = (n: number) => {
    const card = document.getElementById(`${base}s${n}`);
    card?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    card?.focus({ preventScroll: true });
  };
  return (
    <article className="ask-turn">
      <h2 className="ask-question">{turn.question}</h2>
      <div className="ask-answer" aria-busy={turn.state === "working"}>
        {turn.state === "working" && !turn.answer ? (
          <p className="ask-step" role="status">
            <span className="ask-pulse" aria-hidden="true" />
            {turn.step}
          </p>
        ) : null}
        <AnswerText text={turn.answer} writing={turn.state === "working"} sources={sources.length} wrong={wrong.map((q) => q.quote)} onCite={cite} />
        {turn.status === "cut_short" ? <p className="ask-notice">The answer reached its length limit. Ask about the part you need next.</p> : null}
        {turn.status === "refused" || turn.status === "empty" ? <p className="ask-notice">No answer was written. Try asking it another way.</p> : null}
        {turn.state === "stopped" ? (
          <p className="ask-notice">
            This answer was stopped before it was finished.{" "}
            {onRetry ? <button type="button" className="ask-again" onClick={onRetry}>Ask again</button> : null}
          </p>
        ) : null}
        {turn.state === "failed" ? (
          <p className="ask-notice" role="alert">
            {turn.error} {onRetry ? <button type="button" className="ask-again" onClick={onRetry}>Try again</button> : null}
          </p>
        ) : null}
        {finished && turn.quotes.length ? (
          <p className={wrong.length ? "ask-quotes warn" : "ask-quotes"}>
            {wrong.length ? <CircleAlert size={15} aria-hidden="true" /> : <Check size={15} aria-hidden="true" />}
            {wrong.length
              ? `${wrong.length} of ${turn.quotes.length} quotations could not be found in the sources cited and ${wrong.length === 1 ? "is" : "are"} marked above.`
              : turn.quotes.length === 1
                ? "The quotation matches the published text."
                : `All ${turn.quotes.length} quotations match the published text.`}
          </p>
        ) : null}
      </div>
      {sources.length ? (
        <aside className="ask-sources" aria-label="Sources">
          <h3>Sources</h3>
          <ol>
            {listed.map((s) => (
              <SourceCard key={s.n} s={s} id={`${base}s${s.n}`} checkedOn={turn.checkedOn} cited={!finished || turn.cited.includes(s.n)} />
            ))}
          </ol>
          {used.length < sources.length ? (
            <button type="button" className="ask-more" aria-expanded={all} onClick={() => setAll(!all)}>
              {all
                ? used.length ? "Show only the sources cited" : "Hide what was read"
                : `Show ${sources.length - used.length} ${used.length ? "more " : ""}that ${sources.length - used.length === 1 ? "was" : "were"} read`}
            </button>
          ) : null}
        </aside>
      ) : null}
    </article>
  );
}

export function AskPage() {
  const [start] = useState(kept);
  const [turns, setTurns] = useState<Turn[]>(start.turns);
  const [draft, setDraft] = useState(start.draft);
  const [may, setMay] = useState<Access>({ is: "loading" });
  const [place, setPlace] = useState("ng");
  const [chosen, setChosen] = useState(() => {
    try {
      return localStorage.getItem(PAYER) ?? "";
    } catch {
      return "";
    }
  });
  const running = useRef<AbortController | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const talk = useRef<HTMLElement>(null);
  const working = turns.at(-1)?.state === "working";

  const payers = may.is === "ready" ? may.organisations.filter((o) => !o.paused) : [];
  // The one chosen before, or else the one with the most left.
  const payer = payers.find((o) => o.id === chosen) ?? [...payers].sort((a, b) => b.usage.about_left - a.usage.about_left)[0];
  const usedUp = payer?.usage.state === "used_up";
  const told = (usage: Allowance) =>
    setMay((m) => (m.is === "ready" ? { ...m, organisations: m.organisations.map((o) => (o.id === payer?.id ? { ...o, usage } : o)) } : m));

  useEffect(() => {
    void access().then(setMay);
    return () => running.current?.abort();
  }, []);
  useEffect(() => {
    try {
      sessionStorage.setItem(KEPT, JSON.stringify({ turns, draft }));
    } catch {
      /* storage unavailable or full: the conversation lasts until the page is left */
    }
  }, [turns, draft]);

  const change = (values: Partial<Turn> | ((t: Turn) => Partial<Turn>)) =>
    setTurns((all) => all.map((t, i) => (i === all.length - 1 ? { ...t, ...(typeof values === "function" ? values(t) : values) } : t)));

  async function ask(question: string, before: Turn[]) {
    question = question.trim();
    if (!question) return field.current?.focus();
    if (may.is === "signed_out") {
      // The question waits in this tab while the person signs in.
      try {
        sessionStorage.setItem(KEPT, JSON.stringify({ turns, draft: question }));
      } catch {
        /* storage unavailable: it is typed again */
      }
      location.assign("/console/sign-in?return_to=%2Fask");
      return;
    }
    if (may.is !== "ready" || running.current || !payer || usedUp) return;
    const control = new AbortController();
    running.current = control;
    setDraft("");
    setTurns([...before, { question, answer: "", step: "Searching the published laws", state: "working", sources: null, quotes: [], cited: [] }]);
    // The first question moves the box to the foot of the page; whoever was typing in it still is.
    const typing = document.activeElement === field.current;
    requestAnimationFrame(() => {
      if (typing) field.current?.focus({ preventScroll: true });
      if (before.length) talk.current?.querySelector(".ask-turn:last-of-type")?.scrollIntoView({ block: "start" });
      else scrollTo(0, 0);
    });
    try {
      const r = await fetch(API, {
        method: "POST",
        credentials: "same-origin",
        signal: control.signal,
        headers: { "Content-Type": "application/json", "X-CSRF-Token": may.csrf },
        body: JSON.stringify({
          question,
          jurisdiction: place,
          organisation: payer.id,
          history: before
            .filter((t) => t.state === "done" && t.answer)
            .slice(-4)
            .map((t) => ({
              question: t.question,
              answer: t.answer,
              // What it cited, by name only: a rewording is written from the same provisions, without a new search.
              sources: (t.sources ?? []).filter((s) => t.cited.includes(s.n)).map(({ n, source_id, anchor_id, part }) => ({ n, source_id, anchor_id, part })),
            })),
        }),
      });
      if (!r.ok || !r.body) {
        const said = (await r.json().catch(() => null))?.error?.message;
        if (r.status === 401) setMay({ is: "signed_out" });
        else if (r.status === 429) void access().then(setMay); // used up meanwhile, here or by a colleague
        throw new Error(said ?? "The answer could not be started. Please try again.");
      }
      const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = "";
      let over = false;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        const lines = (rest + value).split("\n");
        rest = lines.pop() ?? "";
        for (const line of lines) {
          if (!line) continue;
          const e = JSON.parse(line);
          if (e.type === "step") change({ step: e.text });
          else if (e.type === "sources") change({ sources: e.items, checkedOn: e.checked_on });
          else if (e.type === "text") change((t) => ({ answer: t.answer + e.text }));
          else if (e.type === "done") {
            over = true;
            change({ state: "done", status: e.status, quotes: e.quotes, cited: e.cited, step: "" });
          } else if (e.type === "usage") told(e.usage);
          else if (e.type === "error") throw new Error(e.message);
        }
      }
      if (!over) throw new Error("The connection was lost before the answer was finished.");
    } catch (e) {
      if (control.signal.aborted) change({ state: "stopped", step: "" });
      else
        change({
          state: "failed",
          step: "",
          error: e instanceof TypeError ? "We couldn't reach Open Alvary. Check your connection and try again." : (e as Error).message,
        });
    } finally {
      if (running.current === control) running.current = null;
    }
  }

  // A question brought from the home page is asked without a second press.
  useEffect(() => {
    if (may.is !== "ready") return;
    try {
      if (!sessionStorage.getItem(NOW)) return;
      sessionStorage.removeItem(NOW);
    } catch {
      return;
    }
    void ask(draft, turns);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [may.is]);

  const places = may.is === "ready" ? may.jurisdictions : [{ id: "ng", name: "Nigeria" }];
  const closed = (may.is === "ready" && (!payer || usedUp)) || may.is === "off" || may.is === "unreachable" || may.is === "setup";
  const box = (
    <form
      className="ask-box"
      onSubmit={(e) => {
        e.preventDefault();
        if (!working) void ask(draft, turns);
      }}
    >
      <textarea
        ref={field}
        rows={2}
        maxLength={2000}
        value={draft}
        aria-label={turns.length ? "Your next question" : "Your question"}
        placeholder={turns.length ? "Ask a follow-up question" : "Ask about a law, a section, or what changed"}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            e.currentTarget.form?.requestSubmit();
          }
        }}
      />
      <div className="ask-row">
        <label>
          <span>Jurisdiction</span>
          <select value={place} onChange={(e) => setPlace(e.target.value)}>
            {places.map((j) => (
              <option key={j.id} value={j.id}>
                {j.name}
              </option>
            ))}
          </select>
        </label>
        {payers.length > 1 ? (
          <label>
            <span>Counts towards</span>
            <select
              value={payer?.id}
              onChange={(e) => {
                setChosen(e.target.value);
                try {
                  localStorage.setItem(PAYER, e.target.value);
                } catch {
                  /* storage unavailable: chosen for this visit */
                }
              }}
            >
              {payers.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {working ? (
          <button key="stop" type="button" className="button outline" onClick={() => running.current?.abort()}>
            <Square size={13} aria-hidden="true" /> Stop
          </button>
        ) : (
          <button key="ask" type="submit" className="button primary" disabled={closed || may.is === "loading"}>
            {may.is === "signed_out" ? "Sign in to ask" : "Ask"} <ArrowRight size={16} aria-hidden="true" />
          </button>
        )}
      </div>
    </form>
  );
  const notice =
    may.is === "off" ? (
      "Ask isn't available here yet."
    ) : may.is === "unreachable" ? (
      <>
        We couldn't reach Open Alvary.{" "}
        <button type="button" className="ask-again" onClick={() => void access().then(setMay)}>
          Try again
        </button>
      </>
    ) : may.is === "setup" ? (
      <>
        Your account needs a few details before you can ask. <a href="/console/welcome?return_to=%2Fask">Finish setting up</a>
      </>
    ) : may.is === "ready" && !payer ? (
      <>Your access is paused. <a href="/console/access">See why</a></>
    ) : usedUp ? (
      <>
        This month's AI usage is used up. It starts again on {dayMonth(payer.usage.resets_on)}. <a href="/console/access">See plans</a>
      </>
    ) : payer && payer.usage.state !== "ok" ? (
      <>
        {payer.usage.state === "pace"
          ? `At this pace, this month's AI usage will run out around ${dayMonth(payer.usage.runs_out_on!)}.`
          : `You have used ${payer.usage.used_percent}% of this month's AI usage. It resets on ${dayMonth(payer.usage.resets_on)}.`}{" "}
        <a href="/console/usage">See usage</a>
      </>
    ) : null;

  if (!turns.length)
    return (
      <section className="ask-page ask-start">
        <div className="eyebrow">
          <span className="dot" /> NIGERIA · FIRST VERSION
        </div>
        <h1>
          Ask <em>African law.</em>
        </h1>
        <p className="lead">Answers drawn only from the legal texts published here. Every quotation is checked, and every source is beside the answer.</p>
        {notice ? <p className="ask-notice" role="status">{notice}</p> : null}
        {box}
        {usedUp ? null : (
          <ul className="ask-examples" aria-label="Example questions">
            {EXAMPLES.map((q) => (
              <li key={q}>
                <button type="button" onClick={() => (setDraft(q), field.current?.focus())}>
                  {q} <ArrowRight size={16} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        )}
        <p className="ask-fine">
          This finds and explains the law; it is not legal advice, and it can be wrong. Your question and the passages found are sent to OpenAI to
          write the answer, so leave out names and private details. <Link to="/coverage">See what is covered</Link>
        </p>
      </section>
    );
  return (
    <section className="ask-page ask-talk" ref={talk}>
      <div className="ask-bar">
        <h1>Ask</h1>
        <button
          type="button"
          className="ask-again"
          onClick={() => {
            running.current?.abort();
            running.current = null;
            setTurns([]);
            setDraft("");
            scrollTo(0, 0);
          }}
        >
          New conversation
        </button>
      </div>
      {turns.map((t, i) => (
        <Answered
          key={i}
          turn={t}
          onRetry={i === turns.length - 1 && !working ? () => void ask(t.question, turns.slice(0, -1)) : undefined}
        />
      ))}
      <p className="visually-hidden" role="status">{turns.at(-1)?.state === "done" ? "The answer is ready." : ""}</p>
      <div className="ask-dock">
        {notice ? <p className="ask-notice" role="status">{notice}</p> : null}
        {box}
        <p className="ask-fine">Not legal advice. Check the official copy before you rely on an answer.</p>
      </div>
    </section>
  );
}
