// Every checked link of a record, a page at a time (M9d-1, Q07.5): the links one step from this record,
// or the instruments made under it, in the words of the History section, with the passage where a
// reviewer recorded one. Read from the website's own route (GET /site/v1/sources/{id}/relationships
// with `list`), which continues a list from a sealed cursor and answers 409 when the list changed since
// the page before: then the list is shown again from its start, never as a mix of the old and the new.
//
// What is read here stays in this component: nothing goes into the page's address, into storage or into
// the counts the site keeps. A cursor is no research pin and is dropped when the record or filter changes.
import { useEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import { KINDS, Where, day, reach, type Related } from "./history";
import { Link } from "./site";

type Which = "links" | "enables";
type Page = {
  source_id: string;
  list: Which;
  kind: string | null;
  total: number;
  items: Related[];
  next_cursor: string | null;
};
type State = {
  items: Related[];
  total: number | null;
  next: string | null;
  loading: boolean;
  problem: "" | "failed" | "unavailable";
  restarted: boolean;
};

const EMPTY: State = {
  items: [],
  total: null,
  next: null,
  loading: false,
  problem: "",
  restarted: false,
};
const LABEL = Object.fromEntries(KINDS);
const record = (id: string) => "/sources/" + encodeURIComponent(id);
// The kinds a reader can ask for: every kind but the instruments made under the record, which are the
// other list.
const FILTERS = KINDS.filter(([kind]) => kind !== "enables");

export const RESTARTED =
  "The list changed while you were reading, so it is shown again from the start.";
export const UNAVAILABLE = "This list is unavailable. Return to the record.";
export const NOT_ASSESSED =
  "Only links a reviewer has checked against the official text are listed. A link that is not listed has not been assessed: its absence says nothing about whether a law is in force or a judgment is still followed.";

function LinkItem({ item, which }: { item: Related; which: Which }) {
  return (
    <li>
      {which === "links" ? (
        <span className="link-kind">{LABEL[item.kind] ?? item.kind} </span>
      ) : null}
      <Link to={record(item.source_id)}>{item.title}</Link>
      <span className="timeline-detail">
        {/* A link with no passage is between the two records as wholes: it says nothing of one section. */}
        {item.citing_pinpoint ? <Where item={item} /> : "whole record"}
        {item.effects ? (
          <>
            {" · "}
            {/* The same reviewed facts, seen as changes to the law's words: on this page when this is
                the law changed, on the other record's page when it is the law that changed it. */}
            {item.kind.endsWith("_by") ? (
              <a href="#law-changes">{reach(item)}</a>
            ) : (
              <>{reach(item)}, listed on that record</>
            )}
          </>
        ) : null}
        {item.effective_date ? ` · from ${day(item.effective_date)}` : ""}
        {item.review?.reviewed_at ? ` · checked ${day(item.review.reviewed_at.slice(0, 10))}` : ""}
        {" · "}
        <a href={item.evidence_url} target="_blank" rel="noreferrer">
          official text <ExternalLink size={12} aria-hidden="true" />
        </a>
      </span>
    </li>
  );
}

export function LinkedRecords({
  sourceId,
  which,
  total,
  onOpen,
}: {
  sourceId: string;
  which: Which;
  total: number; // how many there were when the record page was read: the list says its own count once open
  onOpen?: () => void; // the page drops its own short copy of the list, so no link is shown twice
}) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("");
  const [state, setState] = useState<State>(EMPTY);
  const request = useRef<AbortController | null>(null);
  const ticket = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const name =
    which === "links" ? "linked records" : "instruments made under it";

  // One request at a time: a newer one cancels the one before, and an answer that arrives after its
  // request was replaced is dropped, so a late page never lands in another filter's list.
  function load(filter: string, cursor: string | null, restarted = false) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const mine = ++ticket.current;
    setState((before) =>
      cursor
        ? { ...before, loading: true, problem: "" }
        : { ...EMPTY, loading: true, restarted },
    );
    const query = new URLSearchParams({ list: which });
    if (filter) query.set("kind", filter);
    if (cursor) query.set("cursor", cursor);
    fetch(`/site/v1${record(sourceId)}/relationships?${query}`, {
      signal: controller.signal,
    })
      .then((answer) => {
        if (mine !== ticket.current) return;
        if (answer.status === 409 && cursor) {
          load(filter, null, true); // the list changed: its start again, whole
          return;
        }
        if (answer.status === 404 || answer.status === 410) {
          setState({ ...EMPTY, problem: "unavailable" });
          heading.current?.focus();
          return;
        }
        if (!answer.ok) throw new Error(String(answer.status));
        return answer.json().then((page: Page) => {
          if (mine !== ticket.current) return;
          setState((before) => ({
            items: cursor ? [...before.items, ...page.items] : page.items,
            total: page.total,
            next: page.next_cursor,
            loading: false,
            problem: "",
            restarted: cursor ? before.restarted : restarted,
          }));
          // The button that was pressed is gone at the end of the list or after a restart: focus goes
          // to the list's heading, not to the top of the page.
          if (!page.next_cursor || restarted) heading.current?.focus();
        });
      })
      .catch((error) => {
        if (mine !== ticket.current || error.name === "AbortError") return;
        setState((before) => ({
          ...before,
          loading: false,
          problem: "failed",
        }));
      });
  }

  useEffect(() => () => request.current?.abort(), []);
  // The button that opened the list is gone once it is open: focus goes to the list's heading.
  useEffect(() => {
    if (open) heading.current?.focus();
  }, [open]);
  // A page restored from the browser's back-forward cache may be older than the list: read it again.
  useEffect(() => {
    if (!open) return;
    const restored = (event: PageTransitionEvent) => {
      if (event.persisted) load(kind, null);
    };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  });

  if (!total) return null;
  if (!open)
    return (
      <p className="timeline-more">
        <button
          type="button"
          className="link-button"
          onClick={() => {
            setOpen(true);
            onOpen?.();
            load("", null);
          }}
        >
          {which === "links"
            ? `Linked records as a list (${total})`
            : `Show all ${total} instruments`}
        </button>
      </p>
    );
  const shown = state.items.length;
  const of = state.total ?? 0;
  const what = kind ? `${LABEL[kind]} links` : name;
  return (
    <section className="linked-records" aria-labelledby={`linked-${which}`}>
      <h3 id={`linked-${which}`} tabIndex={-1} ref={heading}>
        {which === "links" ? "All linked records" : "Instruments made under it"}
      </h3>
      {which === "links" ? (
        <p className="linked-filter">
          <label>
            Kind of link{" "}
            <select
              value={kind}
              onChange={(event) => {
                setKind(event.target.value);
                load(event.target.value, null);
              }}
            >
              <option value="">All kinds</option>
              {FILTERS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>{" "}
          {kind ? (
            <button
              type="button"
              className="link-button"
              onClick={() => {
                setKind("");
                load("", null);
              }}
            >
              Show all kinds
            </button>
          ) : null}
        </p>
      ) : null}
      <p role="status" aria-live="polite" className="linked-status">
        {state.problem === "unavailable"
          ? UNAVAILABLE
          : state.loading && !shown
            ? "Loading…"
            : `${state.restarted ? RESTARTED + " " : ""}${
                of
                  ? `Showing ${shown} of ${of} ${what}.`
                  : `No checked ${what}.`
              }`}
      </p>
      {shown ? (
        <ul>
          {state.items.map((item) => (
            <LinkItem
              key={(item.assertion_id ?? "") + item.kind + item.source_id}
              item={item}
              which={which}
            />
          ))}
        </ul>
      ) : null}
      {state.problem === "failed" ? (
        <p role="alert">
          The rest of the list could not be loaded.{" "}
          <button
            type="button"
            className="link-button"
            onClick={() => load(kind, shown ? state.next : null)}
          >
            Try again
          </button>
        </p>
      ) : null}
      {state.next && state.problem !== "failed" ? (
        <p>
          <button
            type="button"
            className="button outline"
            disabled={state.loading}
            onClick={() => load(kind, state.next)}
          >
            {state.loading ? "Loading…" : `Show more (${of - shown} left)`}
          </button>
        </p>
      ) : null}
      {which === "links" ? (
        <p className="timeline-detail">{NOT_ASSESSED}</p>
      ) : null}
    </section>
  );
}
