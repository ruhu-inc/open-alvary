// Reporting a problem with a record (owner, 2026-12-05; docs: usefulness-and-describes-you-proposal).
//
// A reader can point at a problem in three ways, and each says where it is:
//   - the link under the record's buttons, for the whole record, or a part of the text picked from the
//     record's own Contents ("Where?", starting on the article last on screen);
//   - selecting words in the text: a small toolbar (Copy · Report) on a computer, a bar at the bottom on a
//     phone, then the reasons;
//   - the faint flag on an article's heading, for the whole article.
// One tap on a reason sends it, after a few seconds in which it can be undone. Nothing typed is ever sent:
// the server takes words only if they are in the text the reader had open. The page offers reporting only
// when the record's answer carries a ticket (X-Report-Ticket): where reports are not taken, nothing shows.

import { Flag } from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { Reading } from "./published";
import { copyText } from "./tools";

const RECORD_REASONS = [
  ["text_missing", "The text is missing"],
  ["different_law", "The text is for a different law"],
  ["status_wrong", "Dates or legal status are wrong"],
  ["details_wrong", "The title or other details are wrong"],
] as const;
// Pointing at words or a part, "here" is where; picked from the record's link, it is the part chosen.
const TEXT_REASONS = [
  ["words_wrong", "Words or numbers are wrong"],
  ["missing_here", "Something is missing here"],
  ["layout_broken", "The layout is broken here"],
] as const;
const PART_REASONS = [
  ["words_wrong", "Words or numbers are wrong"],
  ["missing_here", "Something is missing"],
  ["layout_broken", "The layout is broken (table, list or paragraphs)"],
] as const;
export const QUOTE_MAX = 300;
const UNDO_SECONDS = 4;

type Report = {
  scope: "record" | "part" | "quote";
  reason: string;
  text_id?: string;
  anchor?: string | null;
  quote?: string;
  changed_by?: string;
};

// What the reader is shown once a report has gone, by what the server said.
function answered(outcome: string | null, detail?: string): string {
  if (outcome === "taken")
    return "Sent. A reviewer will check it against the official copy. The page stays as it is until they do.";
  if (outcome === "repeat") return "Thanks, we already have this one.";
  if (outcome === "over_limit" || outcome === "capped")
    return "Thanks, we have enough reports on this record today.";
  return detail || "The report could not be sent. Please try again later.";
}

async function send(
  sourceId: string,
  ticket: string,
  report: Report,
): Promise<string> {
  try {
    const response = await fetch(
      "/site/v1/sources/" + encodeURIComponent(sourceId) + "/reports",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...report, ticket }),
      },
    );
    const body = await response.json().catch(() => ({}));
    return response.ok
      ? answered(body.outcome)
      : answered(null, response.status === 403 ? body.detail : undefined);
  } catch {
    return answered(null);
  }
}

// A report held for a few seconds before it is sent, so a wrong tap can be undone.
function useHeldSend(sourceId: string, ticket: string) {
  const [state, setState] = useState<{
    phase: "idle" | "held" | "sending" | "done";
    said?: string;
  }>({
    phase: "idle",
  });
  const timer = useRef<number | null>(null);
  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );
  const hold = useCallback(
    (report: Report) => {
      if (timer.current !== null) window.clearTimeout(timer.current);
      setState({ phase: "held" });
      timer.current = window.setTimeout(async () => {
        timer.current = null;
        setState({ phase: "sending" });
        setState({ phase: "done", said: await send(sourceId, ticket, report) });
      }, UNDO_SECONDS * 1000);
    },
    [sourceId, ticket],
  );
  const undo = useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    setState({ phase: "done", said: "Not sent." });
  }, []);
  const reset = useCallback(() => setState({ phase: "idle" }), []);
  return { state, hold, undo, reset };
}

function Sending({
  state,
  undo,
}: {
  state: { phase: string; said?: string };
  undo: () => void;
}) {
  if (state.phase === "idle") return null;
  return (
    <p className="report-status" role="status">
      {state.phase === "held" ? (
        <>
          Sending…{" "}
          <button type="button" className="report-undo" onClick={undo}>
            Undo
          </button>
        </>
      ) : state.phase === "sending" ? (
        "Sending…"
      ) : (
        state.said
      )}
    </p>
  );
}

function Reasons({
  reasons,
  onPick,
  disabled,
  autoFocus,
}: {
  reasons: readonly (readonly [string, string])[];
  onPick: (reason: string) => void;
  disabled: boolean;
  autoFocus?: boolean;
}) {
  return (
    <div className="report-reasons">
      {reasons.map(([reason, label], index) => (
        <button
          key={reason}
          type="button"
          className="report-reason"
          disabled={disabled}
          autoFocus={autoFocus && index === 0}
          onClick={() => onPick(reason)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

// ---------- what the page shares: the ticket, the text open, the article last on screen ----------

type Target =
  | { kind: "part"; anchor: string; label: string; rect: DOMRect }
  | {
      kind: "quote";
      quote: string;
      anchor: string | null;
      label: string | null;
      rect: DOMRect;
    };

type Reporting = {
  sourceId: string;
  ticket: string;
  reading: Reading | null;
  lastRead: () => string | null;
  open: (target: Target) => void;
};

const ReportContext = createContext<Reporting | null>(null);
export const useReporting = () => useContext(ReportContext);

// Which provision the reader was in: kept as they scroll, for the "Where?" list to start on.
function useLastRead(reading: Reading | null) {
  const last = useRef<string | null>(null);
  useEffect(() => {
    const ids =
      reading?.laid?.contents
        .filter((entry) => !entry.part)
        .map((entry) => entry.id) ?? [];
    if (!ids.length) return;
    const look = () => {
      // The article the reader is in: the last heading that has reached the top of the window, or else the
      // first one in view.
      let found: string | null = null;
      for (const id of ids) {
        const top = document.getElementById(id)?.getBoundingClientRect().top;
        if (top === undefined) continue;
        if (top <= 96) found = id;
        else {
          if (!found && top < window.innerHeight) found = id;
          break;
        }
      }
      if (found) last.current = found;
    };
    look();
    window.addEventListener("scroll", look, { passive: true });
    return () => window.removeEventListener("scroll", look);
  }, [reading]);
  return useCallback(() => last.current, []);
}

export function ReportProvider({
  sourceId,
  ticket,
  reading,
  children,
}: {
  sourceId: string;
  ticket: string | null;
  reading: Reading | null;
  children: ReactNode;
}) {
  const lastRead = useLastRead(reading);
  const [target, setTarget] = useState<Target | null>(null);
  if (!ticket) return <>{children}</>;
  const value: Reporting = {
    sourceId,
    ticket,
    reading,
    lastRead,
    open: setTarget,
  };
  return (
    <ReportContext.Provider value={value}>
      {children}
      {target && reading ? (
        <TextReport
          key={JSON.stringify(target)}
          target={target}
          reading={reading}
          close={() => setTarget(null)}
        />
      ) : null}
    </ReportContext.Provider>
  );
}

// ---------- B2 and B3: a part or words of the text ----------

const coarse = () => window.matchMedia?.("(pointer: coarse)").matches ?? false;

function TextReport({
  target,
  reading,
  close,
}: {
  target: Target;
  reading: Reading;
  close: () => void;
}) {
  const reporting = useReporting()!;
  const { state, hold, undo } = useHeldSend(
    reporting.sourceId,
    reporting.ticket,
  );
  const panel = useRef<HTMLDivElement>(null);
  const before = useRef<Element | null>(document.activeElement);
  const titleId = useId();
  // Held in refs so that the listeners are set once: focus goes back where it was only when the box closes.
  const latest = useRef({ close, phase: state.phase });
  latest.current = { close, phase: state.phase };
  useEffect(() => {
    const away = (event: KeyboardEvent) => {
      if (event.key === "Escape") latest.current.close();
    };
    const outside = (event: PointerEvent) => {
      if (
        panel.current &&
        !panel.current.contains(event.target as Node) &&
        latest.current.phase === "idle"
      )
        latest.current.close();
    };
    document.addEventListener("keydown", away);
    document.addEventListener("pointerdown", outside);
    const restore = before.current;
    return () => {
      document.removeEventListener("keydown", away);
      document.removeEventListener("pointerdown", outside);
      if (restore instanceof HTMLElement)
        restore.focus({ preventScroll: true });
    };
  }, []);
  const sheet = coarse();
  const style = sheet
    ? undefined
    : {
        top: Math.round(target.rect.bottom + window.scrollY + 8),
        left: Math.round(
          Math.max(
            16,
            Math.min(
              target.rect.left + window.scrollX,
              window.innerWidth - 376,
            ),
          ),
        ),
      };
  const where =
    target.kind === "quote"
      ? [`“${target.quote}”`, target.label].filter(Boolean).join(" · ")
      : target.label;
  const report: Omit<Report, "reason"> =
    target.kind === "quote"
      ? {
          scope: "quote",
          text_id: reading.version.id,
          anchor: target.anchor,
          quote: target.quote,
        }
      : { scope: "part", text_id: reading.version.id, anchor: target.anchor };
  return (
    <div
      ref={panel}
      className={"report-pop" + (sheet ? " report-sheet" : "")}
      style={style}
      role="dialog"
      aria-labelledby={titleId}
    >
      <p className="report-pop-title" id={titleId}>
        {target.kind === "part"
          ? `Report a problem in ${target.label}`
          : "Report a problem here"}
      </p>
      <p className="report-where">{where}</p>
      {target.kind === "quote" && target.quote.length >= QUOTE_MAX ? (
        <p className="report-note">
          Only the first {QUOTE_MAX} characters are sent.
        </p>
      ) : null}
      <Reasons
        reasons={TEXT_REASONS}
        disabled={state.phase !== "idle"}
        autoFocus
        onPick={(reason) => hold({ ...report, reason })}
      />
      <Sending state={state} undo={undo} />
      {state.phase === "done" ? (
        <button type="button" className="report-close" onClick={close}>
          Close
        </button>
      ) : null}
    </div>
  );
}

// The provision a node of the text is in: the nearest provision heading before it.
function provisionOf(
  node: Node | null,
  reading: Reading,
): { anchor: string | null; label: string | null } {
  const provisions = new Map(
    (reading.laid?.contents ?? [])
      .filter((entry) => !entry.part)
      .map((entry) => [entry.id, entry.label]),
  );
  let element: Element | null =
    node instanceof Element ? node : (node?.parentElement ?? null);
  while (element && !element.parentElement?.classList.contains("pub-text"))
    element = element.parentElement;
  for (let at: Element | null = element; at; at = at.previousElementSibling) {
    if (at.id && provisions.has(at.id))
      return { anchor: at.id, label: provisions.get(at.id) ?? null };
  }
  return { anchor: null, label: null };
}

// Selecting words in the text: a small toolbar at the selection on a computer, a bar at the bottom on a phone.
export function SelectionReport() {
  const reporting = useReporting();
  const [chosen, setChosen] = useState<{
    quote: string;
    rect: DOMRect;
    anchor: string | null;
    label: string | null;
  } | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!reporting?.reading) return;
    const reading = reporting.reading;
    const seen = () => {
      const selection = document.getSelection();
      const text = document.querySelector(".pub-text");
      if (!selection || selection.isCollapsed || !text || !selection.rangeCount)
        return setChosen(null);
      const range = selection.getRangeAt(0);
      if (
        !text.contains(range.startContainer) ||
        !text.contains(range.endContainer)
      )
        return setChosen(null);
      const quote = selection.toString().split(/\s+/).join(" ").trim();
      if (quote.length < 2) return setChosen(null);
      setCopied(false);
      setChosen({
        quote: quote.slice(0, QUOTE_MAX),
        rect: range.getBoundingClientRect(),
        ...provisionOf(range.startContainer, reading),
      });
    };
    document.addEventListener("selectionchange", seen);
    return () => document.removeEventListener("selectionchange", seen);
  }, [reporting?.reading]);
  if (!reporting || !chosen) return null;
  const sheet = coarse();
  const keep = (event: React.MouseEvent | React.PointerEvent) =>
    event.preventDefault(); // the selection stays
  const report = () => {
    reporting.open({ kind: "quote", ...chosen });
    setChosen(null);
  };
  if (sheet)
    return (
      <div className="report-bar" onPointerDown={keep}>
        <span className="report-bar-quote">
          “{chosen.quote}”{chosen.label ? ` · ${chosen.label}` : ""}
        </span>
        <button type="button" className="report-bar-button" onClick={report}>
          <Flag size={16} aria-hidden="true" /> Report
        </button>
      </div>
    );
  return (
    <div
      className="report-tool"
      role="toolbar"
      aria-label="Selected words"
      style={{
        top: Math.round(chosen.rect.top + window.scrollY - 44),
        left: Math.round(
          Math.max(
            8,
            chosen.rect.left + window.scrollX + chosen.rect.width / 2 - 70,
          ),
        ),
      }}
      onMouseDown={keep}
    >
      <button
        type="button"
        onClick={async () => setCopied(await copyText(chosen.quote))}
      >
        {copied ? "Copied" : "Copy"}
      </button>
      <button type="button" className="report-tool-report" onClick={report}>
        <Flag size={14} aria-hidden="true" /> Report
      </button>
    </div>
  );
}

// B3: the faint flag on a provision's heading. It holds no text, so the heading's words are unchanged.
export function HeadingFlag({
  anchor,
  label,
}: {
  anchor: string;
  label: string;
}) {
  const reporting = useReporting();
  if (!reporting) return null;
  return (
    <button
      type="button"
      className="pub-flag"
      aria-label={`Report a problem in ${label}`}
      title={`Report a problem in ${label}`}
      onClick={(event) =>
        reporting.open({
          kind: "part",
          anchor,
          label,
          rect: event.currentTarget.getBoundingClientRect(),
        })
      }
    >
      <Flag size={15} aria-hidden="true" />
    </button>
  );
}

// The hint in the text's bar.
export function TextReportHint() {
  return useReporting()?.reading ? (
    <span className="report-hint">Found a mistake? Select the words.</span>
  ) : null;
}

// ---------- B1: the link under the record's buttons ----------

type Found = {
  id: string;
  title: string;
  jurisdiction_id: string;
  year?: number | null;
};

function ChangedBy({
  sourceId,
  chosen,
  choose,
}: {
  sourceId: string;
  chosen: Found | null;
  choose: (found: Found | null) => void;
}) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<Found[]>([]);
  const inputId = useId();
  useEffect(() => {
    const words = q.trim();
    if (words.length < 2) return setFound([]);
    const controller = new AbortController();
    const wait = window.setTimeout(() => {
      // Not counted as a search: the page asks it to find the law that changed this one.
      fetch("/site/v1/search?q=" + encodeURIComponent(words), {
        signal: controller.signal,
        headers: { "X-Report-Search": "1" },
      })
        .then((r) => (r.ok ? r.json() : { items: [] }))
        .then((page) =>
          setFound(
            (page.items as Found[])
              .filter((item) => item.id !== sourceId)
              .slice(0, 5),
          ),
        )
        .catch(() => undefined);
    }, 250);
    return () => {
      window.clearTimeout(wait);
      controller.abort();
    };
  }, [q, sourceId]);
  return (
    <div className="report-changed">
      <label htmlFor={inputId}>
        Which law changed it?{" "}
        <span className="report-optional">(optional)</span>
      </label>
      <input
        id={inputId}
        type="search"
        value={q}
        onChange={(event) => setQ(event.target.value)}
        placeholder="Search Open Alvary"
        autoComplete="off"
      />
      {found.length ? (
        <ul className="report-found">
          {found.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                aria-pressed={chosen?.id === item.id}
                className={chosen?.id === item.id ? "chosen" : undefined}
                onClick={() => choose(chosen?.id === item.id ? null : item)}
              >
                {item.title}
                <span>
                  {[item.jurisdiction_id.toUpperCase(), item.year]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <p className="report-note">
        If it isn't on Open Alvary, just send. Only the chosen record goes with
        the report, never what you typed.
      </p>
    </div>
  );
}

export function RecordReport({ sourceId }: { sourceId: string }) {
  const reporting = useReporting();
  const [open, setOpen] = useState(false);
  if (!reporting) return null;
  return (
    <div className="record-report">
      <button
        type="button"
        className="record-report-link"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Flag size={14} aria-hidden="true" /> Report a problem with this record
      </button>
      {open ? (
        <RecordReportPanel sourceId={sourceId} reporting={reporting} />
      ) : null}
    </div>
  );
}

function RecordReportPanel({
  sourceId,
  reporting,
}: {
  sourceId: string;
  reporting: Reporting;
}) {
  const { state, hold, undo } = useHeldSend(sourceId, reporting.ticket);
  const [step, setStep] = useState<"" | "status" | "text">("");
  const [changedBy, setChangedBy] = useState<Found | null>(null);
  const reading = reporting.reading;
  const contents = reading?.laid?.contents.filter((entry) => !entry.part) ?? [];
  const [where, setWhere] = useState<string>(() => reporting.lastRead() ?? "");
  const lastRead = useRef(reporting.lastRead());
  const busy = state.phase !== "idle";
  const textId = reading?.version.id;
  const whole = (reason: string) =>
    hold({ scope: "record", reason, ...(textId ? { text_id: textId } : {}) });
  const whereId = useId();
  return (
    <div
      className="record-report-panel"
      role="group"
      aria-label="Report a problem with this record"
    >
      <p className="report-pop-title">What's wrong with this record?</p>
      <div className="report-reasons">
        {RECORD_REASONS.map(([reason, label]) =>
          reason === "status_wrong" ? (
            <button
              key={reason}
              type="button"
              className={"report-reason" + (step === "status" ? " chosen" : "")}
              aria-expanded={step === "status"}
              disabled={busy}
              onClick={() => setStep(step === "status" ? "" : "status")}
            >
              {label}
            </button>
          ) : (
            <button
              key={reason}
              type="button"
              className="report-reason"
              disabled={busy}
              onClick={() => whole(reason)}
            >
              {label}
            </button>
          ),
        )}
        {step === "status" ? (
          <div className="report-step">
            <ChangedBy
              sourceId={sourceId}
              chosen={changedBy}
              choose={setChangedBy}
            />
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() =>
                hold({
                  scope: "record",
                  reason: "status_wrong",
                  ...(textId ? { text_id: textId } : {}),
                  ...(changedBy ? { changed_by: changedBy.id } : {}),
                })
              }
            >
              Send report
            </button>
          </div>
        ) : null}
        {reading ? (
          <button
            type="button"
            className={"report-reason" + (step === "text" ? " chosen" : "")}
            aria-expanded={step === "text"}
            disabled={busy}
            onClick={() => setStep(step === "text" ? "" : "text")}
          >
            A mistake in the text…
          </button>
        ) : null}
        {step === "text" && reading ? (
          <div className="report-step">
            <label htmlFor={whereId}>Where?</label>
            <select
              id={whereId}
              value={where}
              onChange={(event) => setWhere(event.target.value)}
            >
              <option value="">I'm not sure where</option>
              {contents.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.label}
                  {entry.id === lastRead.current
                    ? " · you were reading this"
                    : ""}
                </option>
              ))}
            </select>
            <Reasons
              reasons={PART_REASONS}
              disabled={busy}
              onPick={(reason) =>
                hold({
                  scope: "part",
                  reason,
                  text_id: reading.version.id,
                  anchor: where || null,
                })
              }
            />
          </div>
        ) : null}
      </div>
      <Sending state={state} undo={undo} />
    </div>
  );
}
