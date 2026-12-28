// The inbox of what a person's monitors matched (M11, SUB-04): a page at a time, by monitor or unread only,
// each match with why it matched, and, where nothing is shown, why that may be.
import React, { useEffect, useRef, useState } from "react";
import { Bell, Check, Plus } from "lucide-react";
import { api } from "./api";
import { LABEL } from "./kinds";
import { External, Loading, Pill, Problem, useAsync } from "./ui";
import { type Card, ChangeCard } from "../change-card";

export type ChangeEvent = {
  event_id: string;
  event_type: string;
  committed_at: string;
  jurisdiction: { id: string; name: string } | null;
  // A record no longer public, named by its IDs only, has no title or link.
  work: { id: string; title: string | null; url: string | null } | null;
  summary: string;
  card?: Card;
};
// What a list of matches may be taken to mean, and what is known of each country it looks at.
export type Coverage = {
  wording: string;
  status: { id: string; name: string; state: "checked" | "incomplete" | "unavailable"; wording: string }[];
  not_covered: string[];
};
type Delivery = {
  matched_through: string | null;
  late: boolean;
  catching_up: number;
  email: { cadence: "daily" | "weekly"; outcome: "failed" | "uncertain"; window_end: string } | null;
};
type InboxItem = {
  id: string;
  watch: { id: string; name: string };
  // The other monitors that matched the same change: it is shown once.
  also?: { id: string; name: string }[];
  match_reasons?: { matched?: string[] };
  matched_at: string;
  read: boolean;
  event: ChangeEvent;
};
type Page = { items: InboxItem[]; next?: string | null; coverage?: Coverage; delivery?: Delivery };
type Followed = { id: string; name: string; state: "active" | "paused" };

const REASON: Record<string, string> = {
  jurisdiction: "country",
  work: "record",
  class: "document type",
  language: "language",
  issuer: "authority",
  collection: "series",
  q: "keyword",
  type: "kind of change",
};

function why(reasons?: string[]): string | null {
  if (!reasons?.length) return null;
  if (reasons.includes("notice")) return "Sent to every monitor, because a copy may already be held";
  const named = reasons.map((r) => REASON[r]).filter(Boolean);
  return named.length ? "Matched by " + named.join(", ") : null;
}

// An instant in UTC, and in the time zone the person chose for their emails where that is another.
function Instant({ value, zone }: { value: string; zone?: string }) {
  const at = new Date(value);
  const clock = (timeZone: string) => at.toLocaleTimeString("en-GB", { timeZone, hour: "2-digit", minute: "2-digit" });
  // Put together here: browsers join a date and a time differently.
  const date = at.toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
  let local: string | null = null;
  if (zone && zone !== "UTC") {
    const day = (timeZone: string) => at.toLocaleDateString("en-GB", { timeZone, day: "numeric", month: "short" });
    local = `${day(zone) === day("UTC") ? "" : day(zone) + ", "}${clock(zone)} in ${zone.split("/").at(-1)!.replaceAll("_", " ")}`;
  }
  return (
    <time dateTime={value}>
      {`${date}, ${clock("UTC")} UTC`}
      {local ? ` (${local})` : ""}
    </time>
  );
}

// What a list of matches may be taken to mean, and what is known of each country's sources. A country
// with a known gap, or none held, is said in the open; the rest open beneath.
export function CoverageNote({ coverage }: { coverage?: Coverage | null }) {
  if (!coverage) return null;
  const gaps = coverage.status.filter((s) => s.state === "incomplete");
  const rest = coverage.status.filter((s) => s.state !== "incomplete");
  const unchecked = rest.filter((s) => s.state === "unavailable").length;
  return (
    <div className="coverage-note">
      {coverage.wording ? <p className="fine">{coverage.wording}</p> : null}
      {gaps.length || coverage.not_covered.length ? (
        <ul>
          {gaps.map((s) => (
            <li key={s.id}>
              <b>{s.name}</b> {s.wording}
            </li>
          ))}
          {coverage.not_covered.map((id) => (
            <li key={id}>
              <b>{id.toUpperCase()}</b> No public records are held for this country.
            </li>
          ))}
        </ul>
      ) : null}
      {rest.length ? (
        <details>
          <summary>
            {unchecked
              ? `Last check not recorded for ${unchecked} of ${coverage.status.length} ${coverage.status.length === 1 ? "country" : "countries"}`
              : "When each country's sources were checked"}
          </summary>
          <ul>
            {rest.map((s) => (
              <li key={s.id}>
                <b>{s.name}</b> {s.wording}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

// What stands between a change and this inbox, which an empty list alone would hide.
function DeliveryNote({ delivery, zone }: { delivery?: Delivery; zone?: string }) {
  if (!delivery) return null;
  const { late, matched_through, catching_up, email } = delivery;
  if (!late && !catching_up && !email) return null;
  return (
    <div className="callout" role="status">
      {late ? (
        <p>
          <b>Matching is running late.</b>{" "}
          {matched_through ? (
            <>
              Changes recorded after <Instant value={matched_through} zone={zone} /> may not be here yet.
            </>
          ) : (
            "Your monitors have not been compared with any change yet."
          )}
        </p>
      ) : null}
      {catching_up ? (
        <p>
          <b>Catching up.</b> {catching_up === 1 ? "One monitor is" : `${catching_up} monitors are`} still being compared with what was
          recorded during a pause.
        </p>
      ) : null}
      {email ? (
        <p>
          <b>{email.outcome === "failed" ? `Your last ${email.cadence} email was not sent.` : `Your last ${email.cadence} email may not have arrived.`}</b>{" "}
          It will not be sent again. Everything it covered is in this inbox.
        </p>
      ) : null}
    </div>
  );
}

export function Inbox({
  org,
  monitors,
  version,
  onRead,
  onNew,
  onMonitors,
}: {
  org: string;
  monitors: Followed[];
  // Changes when the monitors do, so the inbox is read again.
  version: number;
  onRead: () => void;
  onNew: () => void;
  onMonitors: () => void;
}) {
  const [watch, setWatch] = useState("");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [older, setOlder] = useState<Page[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [said, setSaid] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const chosen = monitors.some((m) => m.id === watch) ? watch : "";
  const query = (before?: string) => {
    const params = new URLSearchParams();
    if (chosen) params.set("watch", chosen);
    if (unreadOnly) params.set("unread", "true");
    if (before) params.set("before", before);
    const text = params.toString();
    return `/organisations/${org}/inbox${text ? "?" + text : ""}`;
  };
  const first = useAsync(() => api<Page>(query()), [org, chosen, unreadOnly]);
  const read = useRef(version);
  useEffect(() => {
    // Read again in place: what is shown stays until the new list is here.
    if (read.current !== version) first.reload();
    read.current = version;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version]);
  const current = useRef(first.data);
  current.current = first.data;
  const prefs = useAsync(() => api<{ timezone?: string }>("/me/notifications").catch(() => ({ timezone: undefined })), []);
  const zone = prefs.data?.timezone;
  // Older pages follow on from the first one: read again, they are asked for again.
  useEffect(() => setOlder([]), [first.data]);
  const pages = first.data ? [first.data, ...older] : [];
  const items = pages.flatMap((p) => p.items);
  const next = pages.at(-1)?.next;
  const unread = items.filter((i) => !i.read);
  const filtered = Boolean(chosen || unreadOnly);

  async function more() {
    if (!next) return;
    setBusy(true);
    setError(null);
    const under = first.data;
    try {
      const page = await api<Page>(query(next));
      if (under !== current.current) return; // the choice changed while it was read
      setOlder((held) => [...held, page]);
      setSaid(page.items.length ? `${page.items.length} older ${page.items.length === 1 ? "match" : "matches"} shown.` : "No older matches.");
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  async function mark(ids: string[] | null) {
    setError(null);
    try {
      if (ids === null) await api(`/organisations/${org}/inbox/read`, { method: "POST", body: {} });
      else for (let i = 0; i < ids.length; i += 500) await api(`/organisations/${org}/inbox/read`, { method: "POST", body: { ids: ids.slice(i, i + 500) } });
      heading.current?.focus(); // the button pressed is gone
      setSaid("Marked as read.");
      onRead();
    } catch (e) {
      setError(e);
    }
  }

  if (!monitors.length && !items.length && !first.loading)
    return (
      <div className="empty">
        <Bell size={28} strokeWidth={1.5} aria-hidden="true" />
        <h2>Nothing monitored yet</h2>
        <p className="lede">Create a monitor to hear when laws in a country, or a record you follow, change.</p>
        <button className="btn" type="button" onClick={onNew}>
          <Plus size={16} aria-hidden="true" /> New monitor
        </button>
      </div>
    );
  const state = monitors.find((m) => m.id === chosen);
  const paused = state ? state.state === "paused" : monitors.length > 0 && monitors.every((m) => m.state === "paused");
  return (
    <div className="card">
      <div className="card-head">
        <h2 ref={heading} tabIndex={-1}>
          Latest matches
        </h2>
        {unread.length ? (
          <button className="link" type="button" onClick={() => mark(filtered ? unread.map((i) => i.id) : null)}>
            <Check size={14} aria-hidden="true" /> {filtered ? "Mark these read" : "Mark all read"}
          </button>
        ) : null}
      </div>
      <div className="inbox-filters">
        <div>
          <label htmlFor="inbox-monitor">Monitor</label>
          <select id="inbox-monitor" value={chosen} onChange={(e) => { setSaid(""); setWatch(e.target.value); }}>
            <option value="">All monitors</option>
            {monitors.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
                {m.state === "paused" ? " (paused)" : ""}
              </option>
            ))}
          </select>
        </div>
        <label className="check">
          <input type="checkbox" checked={unreadOnly} onChange={(e) => { setSaid(""); setUnreadOnly(e.target.checked); }} />
          <span>Unread only</span>
        </label>
      </div>
      <DeliveryNote delivery={first.data?.delivery} zone={zone} />
      <Problem error={first.error ?? error} onDismiss={error ? () => setError(null) : undefined} />
      <p className="sr-status" role="status" aria-live="polite">
        {said}
      </p>
      {first.loading && !first.data ? <Loading /> : null}
      {first.data && !items.length ? (
        <div className="inbox-empty">
          <h3>
            {paused
              ? state
                ? "This monitor is paused"
                : "Your monitors are paused"
              : unreadOnly
                ? "Nothing unread"
                : first.data.delivery?.late && !first.data.delivery.matched_through
                  ? "Not compared yet"
                  : "No matches yet"}
          </h3>
          <p>
            {paused
              ? "A paused monitor is not compared with new changes. Resume it to hear of them."
              : unreadOnly
                ? "Every match for this choice has been read."
                : "A monitor tells you about changes recorded after it starts. New matches will appear here."}
          </p>
          {paused ? (
            <button className="btn secondary" type="button" onClick={onMonitors}>
              Go to your monitors
            </button>
          ) : filtered ? (
            <button className="btn secondary" type="button" onClick={() => (setWatch(""), setUnreadOnly(false))}>
              Show every match
            </button>
          ) : null}
        </div>
      ) : null}
      {first.data ? <CoverageNote coverage={first.data.coverage} /> : null}
      {items.length ? (
        <ol className="inbox">
          {items.map((item) => (
            <li key={item.id} className={item.read ? "" : "unread"}>
              <div className="inbox-meta">
                <Pill>{LABEL[item.event.event_type] ?? item.event.event_type}</Pill>
                {item.read ? null : <span className="sr-only">Unread.</span>}
                <span>
                  Recorded by Open Alvary <Instant value={item.event.committed_at} zone={zone} />
                </span>
              </div>
              {item.event.work?.url ? (
                <External href={item.event.work.url} className="inbox-title">
                  {item.event.work.title}
                </External>
              ) : item.event.work ? (
                <span className="inbox-title">{item.event.work.id}</span>
              ) : null}
              <p>{item.event.summary}</p>
              <ChangeCard
                card={item.event.card}
                summary={item.event.summary}
                record={(id, title) => <External href={"/sources/" + encodeURIComponent(id)}>{title}</External>}
              />
              <div className="inbox-foot">
                <span>
                  {[item.watch, ...(item.also ?? [])].map((w) => w.name).join(", ")}
                  {why(item.match_reasons?.matched) ? ` · ${why(item.match_reasons?.matched)}` : ""}
                </span>
                {item.read ? null : (
                  <button className="link" type="button" onClick={() => mark([item.id])}>
                    Mark read<span className="sr-only">: {item.event.work?.title ?? item.event.summary}</span>
                  </button>
                )}
              </div>
            </li>
          ))}
        </ol>
      ) : null}
      {next ? (
        <button className="btn secondary inbox-more" type="button" disabled={busy} onClick={more}>
          {busy ? "Loading…" : "Show older matches"}
        </button>
      ) : null}
    </div>
  );
}
