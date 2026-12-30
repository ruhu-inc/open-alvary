// Monitor (SUB C2; "watches" in the specification): follow countries, records and kinds of change; matches arrive in the inbox here
// and, if chosen, in a daily or weekly email. Also the digest settings and the unsubscribe page.
import React, { useEffect, useRef, useState } from "react";
import { SERIES_KINDS } from "../site";
import { Bell, ListPlus, Pause, Pencil, Play, Plus, Trash2 } from "lucide-react";
import { ApiError, api, go } from "./api";
import { Dialog, External, Loading, Mark, Pill, Problem, useAsync, when } from "./ui";
import { Heading, type PageProps } from "./pages";
import { setUnsaved } from "./route";
import { type ChangeEvent, type Coverage, Inbox } from "./inbox";
import { CLOSED, LABEL, REFERENCE, TYPES } from "./kinds";

type Filters = {
  jurisdiction: string[];
  work: string[];
  type: string[];
  class: string[];
  language: string[];
  q: string | null;
  // The catalogue authorities followed; left out of a monitor that follows none.
  issuer?: string[];
  // The series (gazettes, official journals) followed; left out of a monitor that follows none.
  collection?: string[];
};
type Watch = {
  id: string;
  revision: number;
  name: string;
  filters: Filters;
  state: "active" | "paused";
  visibility: "private" | "organisation";
  mine: boolean;
  email: "off" | "daily" | "weekly";
  unread: number;
  activated_at: string;
  paused_at?: string | null;
  // Resumed, and still being compared with what was recorded while it was paused.
  catching_up?: boolean;
  // What its owner should know about it: an authority with no public records now, a webhook paused.
  notices: string[];
  missed_changes?: string;
  // The public series it follows, as they are named now. One no longer available is not among them.
  collections?: Series[];
};
type Limits = { watches: number; digest: "off" | "weekly" | "daily"; shared: boolean; used: number };
type Authority = { id: string; name: string; public_works?: number; last_change_at?: string | null };
type Series = { id: string; name: string; kind: string };
type Preview = {
  events: ChangeEvent[];
  coverage: Coverage;
  issuers: Authority[];
  issuer_notice: string | null;
  collections?: Series[];
  collection_notice?: string | null;
  withdrawal_notice: string | null;
  kinds_notice?: string | null;
  references_notice?: string | null;
};
// A catalogue search as a monitor: what is kept, what is left out, and how its matching differs.
type FromSearch = Preview & {
  filters: Filters;
  dropped: { filter: string; label: string; value: string }[];
  matching: string;
  starts: string;
};
type Prefill = { work?: string; title?: string; authority?: Authority; issuer?: string; search?: FromSearch };
// Several monitors made together. A pack is a list to choose from: each member becomes an ordinary monitor.
type PackMember = {
  name: string;
  filters: Partial<Filters>;
  kind: "jurisdiction" | "issuer" | "collection";
  authority_kind?: string;
  series_kind?: string;
  // Never counted for a series: nothing says how much of one is held.
  public_works: number | null;
};
type Pack = { id: string; name: string; members: PackMember[] };
type Offered = { packs: Pack[]; notice: string; max_members: number; series_notice?: string | null };
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
type PackPreview = {
  members: { name: string; filters: Filters; existing: { id: string; name: string } | null }[];
  quota: { limit: number; used: number; needs: number; left: number };
  fits: boolean;
  consent: string;
  notice: string;
};
type Country = { id: string; name: string; works: number };

function hasOtherFilters(filters: Partial<Filters>) {
  return Boolean(
    filters.jurisdiction?.length ||
    filters.work?.length ||
    filters.class?.length ||
    filters.language?.length ||
    filters.issuer?.length ||
    filters.collection?.length ||
    filters.q?.trim(),
  );
}

function sameKinds(a: string[], b: string[]) {
  return a.length === b.length && a.every((id) => b.includes(id));
}

function visibleKinds(kinds: string[]) {
  return kinds.filter((id) => TYPES.some(([kind]) => id === kind));
}

// Empty means the defaults only alongside another filter. A monitor that
// names just the kinds needs to keep them explicit, even for the default set.
function namedKinds(filters: Filters | undefined, everyKind: string[]) {
  const kinds = (filters?.type ?? []).filter((t) => t !== REFERENCE);
  if (!filters || !hasOtherFilters(filters)) return kinds;
  return sameKinds(everyKind, kinds) ? [] : kinds;
}

function describeKinds(filters: Filters, everyKind: string[]) {
  const names = namedKinds(filters, everyKind).map((t) => LABEL[t] ?? t).join(", ");
  if (!filters.type.includes(REFERENCE)) return names;
  // The edit form leaves the ordinary checkboxes empty for both of these selections.
  if (filters.type.length === 1) return "Reviewed references only";
  if (sameKinds(filters.type, [...everyKind, REFERENCE])) return "All default changes and reviewed references";
  return `${names} · Reviewed references`;
}

function describe(filters: Filters, countries: Country[], everyKind: string[]) {
  const name = (id: string) => countries.find((c) => c.id === id)?.name ?? id.toUpperCase();
  const parts = [
    filters.jurisdiction.length ? filters.jurisdiction.map(name).join(", ") : null,
    filters.work.length ? `${filters.work.length} ${filters.work.length === 1 ? "record" : "records"}` : null,
    filters.issuer?.length ? `${filters.issuer.length} ${filters.issuer.length === 1 ? "authority" : "authorities"}` : null,
    filters.collection?.length ? `${filters.collection.length} series` : null,
    filters.class.length ? filters.class.join(", ") : null,
    filters.language.length ? filters.language.map((l) => l.toUpperCase()).join(", ") : null,
    describeKinds(filters, everyKind),
    filters.q ? `“${filters.q}”` : null,
  ].filter(Boolean);
  return parts.join(" · ") || "Everything";
}

// Countries with public records, from the website's own data path.
function useCountries() {
  const [countries, setCountries] = useState<Country[]>([]);
  useEffect(() => {
    fetch("/site/v1/change-coverage")
      .then((r) => (r.ok ? r.json() : { jurisdictions: [] }))
      .then((data) => setCountries(data.jurisdictions ?? []))
      .catch(() => setCountries([]));
  }, []);
  return countries;
}

export function WatchesPage({ org }: PageProps) {
  const [tab, setTab] = useState<"inbox" | "watches">("inbox");
  const watches = useAsync(
    () => api<{ watches: Watch[]; unread?: number; limits: Limits; default_kinds?: string[] }>(`/organisations/${org.id}/watches`),
    [org.id],
  );
  const [version, setVersion] = useState(0);
  const countries = useCountries();
  const [editing, setEditing] = useState<Watch | "new" | null>(null);
  const [prefill, setPrefill] = useState<Prefill | null>(null);
  const [deleting, setDeleting] = useState<Watch | null>(null);
  const [resuming, setResuming] = useState<Watch | null>(null);
  const [packing, setPacking] = useState(false);
  const [made, setMade] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    // "Follow updates" on a record page arrives as /console/monitor?new=1&work=<id>. A search arrives
    // as ?new=1&from=search with the search itself in this tab's session storage, never in the address.
    const params = new URLSearchParams(location.search);
    const work = params.get("work");
    if (!params.get("new")) return;
    history.replaceState(null, "", "/console/monitor");
    if (work) {
      fetch("/site/v1/sources/" + encodeURIComponent(work))
        .then((r) => (r.ok ? r.json() : null))
        .then((source) => {
          const authority = source?.authority_id
            ? { id: source.authority_id, name: source.authority_name || source.authority_id }
            : undefined;
          setPrefill({ work, title: source?.title, authority });
          setEditing("new");
        });
    } else if (params.get("from") === "search") {
      let search: unknown = null;
      try {
        search = JSON.parse(sessionStorage.getItem("oa.monitor.search") ?? "null");
        sessionStorage.removeItem("oa.monitor.search");
      } catch {
        search = null;
      }
      if (!search) return;
      api<FromSearch>(`/organisations/${org.id}/watches/from-search`, { method: "POST", body: { search } })
        .then((found) => {
          setPrefill({ search: found });
          setEditing("new");
        })
        .catch(setError); // says why this search can't be a monitor: nothing is cut to fit
    }
  }, [org.id]);
  if (watches.loading && !watches.data) return <Loading />;
  if (watches.error) return <Problem error={watches.error} />;
  const { watches: list, limits } = watches.data!;
  const everyKind = watches.data!.default_kinds ?? [];
  const unread = watches.data!.unread ?? 0;
  const full = limits.used >= limits.watches;
  async function act(work: () => Promise<unknown>) {
    setError(null);
    try {
      await work();
      watches.reload();
      setVersion((v) => v + 1);
    } catch (e) {
      setError(e);
      // It changed meanwhile: show it as it is now, so that what is confirmed next is what is there.
      if (e instanceof ApiError && e.code === "revision_conflict") watches.reload();
    }
  }
  const setState = (w: Watch, state: Watch["state"], catchUp = false) =>
    act(() =>
      api(`/organisations/${org.id}/watches/${w.id}`, {
        method: "PATCH",
        revision: w.revision,
        body: { state, ...(catchUp ? { catch_up: true } : {}) },
      }),
    );
  // The tabs pattern: one stop for the Tab key, the arrow keys between them.
  function turn(event: React.KeyboardEvent) {
    const to = { ArrowLeft: "inbox", ArrowRight: "watches", Home: "inbox", End: "watches" }[event.key] as typeof tab | undefined;
    if (!to) return;
    event.preventDefault();
    setTab(to);
    document.getElementById(`tab-${to}`)?.focus();
  }
  return (
    <>
      <Heading
        title="Monitor"
        description="Monitor countries, records and kinds of change. Matches arrive here, and by email if you choose."
        action={
          <div className="row">
            <button className="btn secondary" type="button" disabled={full} onClick={() => setPacking(true)}>
              <ListPlus size={16} aria-hidden="true" /> Add several
            </button>
            <button className="btn" type="button" disabled={full} onClick={() => (setPrefill(null), setEditing("new"))}>
              <Plus size={16} aria-hidden="true" /> New monitor
            </button>
          </div>
        }
      />
      <p className="fine">
        {limits.used} of {limits.watches} monitors on your plan ·{" "}
        {limits.digest === "daily" ? "daily or weekly email" : "weekly email"}
        {limits.shared ? " · monitors can be shared with your organisation" : ""} ·{" "}
        <button className="link" type="button" onClick={() => go("/console/access")}>
          Plan and limits
        </button>
      </p>
      <Problem error={error} onDismiss={() => setError(null)} />
      {made ? (
        <p className="callout good" role="status">
          {made}
        </p>
      ) : null}
      <div className="tabs" role="tablist" aria-label="Inbox and monitors" onKeyDown={turn}>
        {(["inbox", "watches"] as const).map((id) => (
          <button
            key={id}
            id={`tab-${id}`}
            role="tab"
            type="button"
            aria-selected={tab === id}
            aria-controls={tab === id ? "monitor-panel" : undefined}
            tabIndex={tab === id ? 0 : -1}
            onClick={() => setTab(id)}
          >
            {id === "inbox" ? (
              <>Inbox {unread ? <Pill tone="good">{unread} new</Pill> : null}</>
            ) : (
              <>
                Your monitors <span className="fine">({list.length})</span>
              </>
            )}
          </button>
        ))}
      </div>
      <div id="monitor-panel" role="tabpanel" aria-labelledby={`tab-${tab}`}>
      {tab === "inbox" ? (
        <Inbox
          org={org.id}
          monitors={list}
          version={version}
          onRead={() => (watches.reload(), setVersion((v) => v + 1))}
          onNew={() => (setPrefill(null), setEditing("new"))}
          onMonitors={() => setTab("watches")}
        />
      ) : list.length ? (
        <div className="table-wrap keys-table monitors-table">
          <table>
            <thead>
              <tr>
                <th>Monitor</th>
                <th>Email</th>
                <th>State</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((w) => (
                <tr key={w.id} className={w.state === "paused" ? "dim" : ""}>
                  <td className="key-name">
                    {w.name} {w.visibility === "organisation" ? <Pill>Shared</Pill> : null}
                    <small>
                      {describe(w.filters, countries, everyKind)} · {w.state === "paused" && w.paused_at ? `paused since ${when(w.paused_at)}` : `started ${when(w.activated_at)}`}
                    </small>
                    {w.catching_up ? <small>Catching up on what was recorded during its pause.</small> : null}
                    {w.missed_changes && (
                      <a className="text-link" href={w.missed_changes}>See changes in these series during the pause</a>
                    )}
                    {(w.notices ?? []).map((notice) => (
                      <small key={notice} className="row-notice">
                        {notice}
                      </small>
                    ))}
                  </td>
                  <td data-label="Email">{w.email === "off" ? "Off" : w.email === "daily" ? "Daily" : "Weekly"}</td>
                  <td data-label="State">{w.state === "active" ? <Pill tone="good">Active</Pill> : <Pill tone="warn">Paused</Pill>}</td>
                  <td className="actions">
                    {w.mine ? (
                      <>
                        <button className="link" type="button" onClick={() => setEditing(w)} aria-label={`Edit ${w.name}`}>
                          <Pencil size={14} aria-hidden="true" /> Edit
                        </button>
                        <button
                          className="link"
                          type="button"
                          aria-label={`${w.state === "active" ? "Pause" : "Resume"} ${w.name}`}
                          onClick={() => (w.state === "active" ? setState(w, "paused") : setResuming(w))}
                        >
                          {w.state === "active" ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
                          {w.state === "active" ? " Pause" : " Resume"}
                        </button>
                        <button className="link danger" type="button" onClick={() => setDeleting(w)} aria-label={`Delete ${w.name}`}>
                          <Trash2 size={14} aria-hidden="true" /> Delete
                        </button>
                      </>
                    ) : (
                      <EmailChoice org={org.id} watch={w} limits={limits} onChange={() => watches.reload()} />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty">
          <Bell size={28} strokeWidth={1.5} aria-hidden="true" />
          <h2>Nothing monitored yet</h2>
          <button className="btn" type="button" onClick={() => setEditing("new")}>
            <Plus size={16} aria-hidden="true" /> New monitor
          </button>
        </div>
      )}
      </div>
      {resuming ? (
        <ResumeDialog
          watch={resuming}
          onClose={() => setResuming(null)}
          onResume={(catchUp) => {
            const watch = resuming;
            setResuming(null);
            setState(watch, "active", catchUp);
          }}
        />
      ) : null}
      {editing ? (
        <WatchDialog
          everyKind={everyKind}
          org={org.id}
          watch={editing === "new" ? null : editing}
          prefill={editing === "new" ? prefill : null}
          limits={limits}
          countries={countries}
          onClose={() => setEditing(null)}
          onSaved={(detached) => {
            setEditing(null);
            if (detached)
              setMade(
                `Your monitor is private now. It was taken off ${detached === 1 ? "a webhook endpoint" : `${detached} webhook endpoints`} that another member set up.`,
              );
            watches.reload();
            setTab("watches");
          }}
        />
      ) : null}
      {packing ? (
        <PackDialog
          org={org.id}
          limits={limits}
          onClose={() => setPacking(false)}
          onCreated={(count) => {
            setPacking(false);
            setMade(`${count} ${count === 1 ? "monitor" : "monitors"} created. Each is listed under Your monitors and can be edited on its own.`);
            setTab("watches");
            watches.reload();
          }}
        />
      ) : null}
      {deleting ? (
        <Dialog title={`Delete “${deleting.name}”?`} onClose={() => setDeleting(null)}>
          <p>The monitor, its filters and its matches are deleted now. This can't be undone.</p>
          <div className="dialog-actions">
            <button className="btn secondary" type="button" onClick={() => setDeleting(null)}>
              Cancel
            </button>
            <button
              className="btn danger"
              type="button"
              onClick={() => {
                const { id, revision } = deleting;
                setDeleting(null);
                act(() => api(`/organisations/${org.id}/watches/${id}`, { method: "DELETE", revision }));
              }}
            >
              Delete monitor
            </button>
          </div>
        </Dialog>
      ) : null}
    </>
  );
}

// Several monitors at once, in two steps: choose, then read exactly what would be created and what it
// takes of the plan, and only then create. All of them are made, or none.
function PackDialog({
  org,
  limits,
  onClose,
  onCreated,
}: {
  org: string;
  limits: Limits;
  onClose: () => void;
  onCreated: (count: number) => void;
}) {
  const offered = useAsync(() => api<Offered>(`/organisations/${org}/watch-packs`), [org]);
  const [chosen, setChosen] = useState<Record<string, PackMember>>({});
  const [email, setEmail] = useState<"off" | "daily" | "weekly">("off");
  const [preview, setPreview] = useState<PackPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const picked = Object.values(chosen);
  const members = picked.map((m) => ({ name: m.name, filters: m.filters }));
  const key = (pack: Pack, m: PackMember) => pack.id + ":" + JSON.stringify(m.filters);
  const room = limits.watches - limits.used;
  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  const review = () =>
    run(async () => setPreview(await api<PackPreview>(`/organisations/${org}/watch-packs/preview`, { method: "POST", body: { members } })));
  const create = () =>
    run(async () => {
      const answer = await api<{ watches: Watch[] }>(`/organisations/${org}/watch-packs`, {
        method: "POST",
        body: { members, consent: preview!.consent, email },
      });
      onCreated(answer.watches.length);
    });
  if (preview) {
    const { quota } = preview;
    const fresh = preview.members.filter((m) => !m.existing);
    return (
      <Dialog title={quota.needs ? `Create ${quota.needs} ${quota.needs === 1 ? "monitor" : "monitors"}?` : "Nothing to create"} onClose={onClose}>
        <div className="form">
          {fresh.length ? (
            <>
              <p>These will be created, each as a monitor of its own:</p>
              <ul className="plain-list">
                {fresh.map((m) => (
                  <li key={m.name}>{m.name}</li>
                ))}
              </ul>
            </>
          ) : (
            <p>You already have every monitor you chose.</p>
          )}
          {preview.members.some((m) => m.existing) ? (
            <p className="fine">
              Already yours, and not made again:{" "}
              {preview.members
                .filter((m) => m.existing)
                .map((m) => m.existing!.name)
                .join(", ")}
              .
            </p>
          ) : null}
          {quota.needs ? (
            <p className={"callout" + (preview.fits ? "" : " bad")} role={preview.fits ? "note" : "alert"}>
              {preview.fits
                ? `This uses ${quota.needs} of your plan's ${quota.limit} monitors. You have ${quota.used} now and will have ${quota.left} left.`
                : `This needs ${quota.needs} monitors and your plan has ${quota.limit - quota.used} left. Go back and choose fewer.`}
            </p>
          ) : null}
          <p className="fine">{preview.notice}</p>
          {quota.needs && preview.fits ? (
            <div className="field">
              <label htmlFor="pack-email">Email for each</label>
              <select id="pack-email" value={email} onChange={(e) => setEmail(e.target.value as typeof email)}>
                <option value="off">Off (inbox only)</option>
                <option value="weekly">Weekly</option>
                {limits.digest === "daily" ? <option value="daily">Daily</option> : null}
              </select>
            </div>
          ) : null}
          <Problem error={error} />
          <div className="dialog-actions">
            <button className="btn secondary" type="button" onClick={() => (setPreview(null), setError(null))}>
              Back
            </button>
            <button className="btn" type="button" disabled={busy || !quota.needs || !preview.fits} onClick={create}>
              {busy ? "Creating…" : `Create ${quota.needs || ""} ${quota.needs === 1 ? "monitor" : "monitors"}`}
            </button>
          </div>
        </div>
      </Dialog>
    );
  }
  return (
    <Dialog title="Add several monitors" onClose={onClose}>
      <div className="form">
        <p>
          Tick a country as a whole, or the authorities and series you want from it. Each tick becomes its own monitor, so "this country or
          that authority" is simply two ticks.
        </p>
        {offered.loading && !offered.data ? <Loading /> : null}
        <Problem error={offered.error} />
        {offered.data && !offered.data.packs.length ? <p className="fine">No country has authorities or series to choose from yet. Use New monitor.</p> : null}
        {(offered.data?.packs ?? []).map((pack) => (
          <details key={pack.id} className="pack" open={offered.data!.packs.length === 1}>
            <summary>
              <b>{pack.name}</b>{" "}
              <span className="fine">
                {[
                  pack.members.some((m) => m.kind === "issuer")
                    ? plural(pack.members.filter((m) => m.kind === "issuer").length, "authority", "authorities")
                    : null,
                  pack.members.some((m) => m.kind === "collection")
                    ? plural(pack.members.filter((m) => m.kind === "collection").length, "series", "series")
                    : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
                {pack.members.some((m) => chosen[key(pack, m)]) ? ` · ${pack.members.filter((m) => chosen[key(pack, m)]).length} chosen` : ""}
              </span>
            </summary>
            <fieldset className="field plain">
              <legend className="sr-only">{pack.name}</legend>
              {pack.members.map((m) => {
                const id = key(pack, m);
                return (
                  <label key={id} className={"choice" + (chosen[id] ? " on" : "")}>
                    <input
                      type="checkbox"
                      checked={!!chosen[id]}
                      onChange={() => {
                        const next = { ...chosen };
                        if (next[id]) delete next[id];
                        else next[id] = m;
                        setChosen(next);
                      }}
                    />
                    <span>
                      {m.kind === "jurisdiction" ? `All of ${pack.name}` : m.name.replace(` (${pack.name})`, "")}
                      <small>
                        {m.kind === "collection"
                          ? `Series · ${SERIES_KINDS[m.series_kind ?? ""] ?? "Official publication"}`
                          : `${(m.public_works ?? 0).toLocaleString()} public ${m.public_works === 1 ? "record" : "records"}${
                              m.authority_kind ? ` · ${m.authority_kind}` : ""
                            }`}
                      </small>
                    </span>
                  </label>
                );
              })}
            </fieldset>
          </details>
        ))}
        {picked.some((m) => m.kind === "collection") && offered.data?.series_notice ? (
          <p className="callout" role="note">
            {offered.data.series_notice}
          </p>
        ) : null}
        <p className={"fine" + (picked.length > room ? " bad-text" : "")} role="status">
          {picked.length} chosen · {room} of your plan's {limits.watches} monitors left
          {picked.length > room ? ". Choose fewer, or see Plan and limits." : ""}
        </p>
        <Problem error={error} />
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" type="button" disabled={busy || !picked.length || picked.length > (offered.data?.max_members ?? 50)} onClick={review}>
            {busy ? "Checking…" : "Review"}
          </button>
        </div>
      </div>
    </Dialog>
  );
}

// Resuming goes on from now. What was missed is offered, never sent unasked: it can be a lot at once.
function ResumeDialog({ watch, onClose, onResume }: { watch: Watch; onClose: () => void; onResume: (catchUp: boolean) => void }) {
  const [catchUp, setCatchUp] = useState(false);
  const long = Boolean(watch.paused_at) && Date.now() - new Date(watch.paused_at!).getTime() > 7 * 86400 * 1000;
  return (
    <Dialog title={`Resume “${watch.name}”?`} onClose={onClose}>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault();
          onResume(catchUp);
        }}
      >
        <fieldset className="field plain">
          <legend>{watch.paused_at ? `Paused since ${when(watch.paused_at)}` : "This monitor is paused"}</legend>
          <label className={"choice" + (catchUp ? "" : " on")}>
            <input type="radio" name="resume-from" checked={!catchUp} onChange={() => setCatchUp(false)} />
            <span>
              Continue from now
              <small>Changes recorded during the pause are not matched.</small>
            </span>
          </label>
          <label className={"choice" + (catchUp ? " on" : "")}>
            <input type="radio" name="resume-from" checked={catchUp} onChange={() => setCatchUp(true)} />
            <span>
              Also match what it missed
              <small>
                {long ? "The last 7 days only: anything earlier is not matched." : "Everything recorded during the pause."} Matches go to the
                inbox, and to any email or webhook this monitor uses.
              </small>
            </span>
          </label>
        </fieldset>
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" type="submit">
            Resume monitor
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function EmailChoice({ org, watch, limits, onChange }: { org: string; watch: Watch; limits: Limits; onChange: () => void }) {
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  async function choose(email: string) {
    setError(null);
    setSaving(true);
    try {
      await api(`/organisations/${org}/watches/${watch.id}/email`, { method: "POST", body: { email } });
      onChange();
    } catch (e) {
      setError(e); // the list still shows what is saved
    } finally {
      setSaving(false);
    }
  }
  return (
    <>
      <label className="inline-select">
        <span className="sr-only">Email for {watch.name}</span>
        <select value={watch.email} aria-busy={saving} onChange={(e) => !saving && choose(e.target.value)}>
          <option value="off">No email</option>
          <option value="weekly">Weekly</option>
          <option value="daily" disabled={limits.digest !== "daily"}>
            Daily
          </option>
        </select>
      </label>
      <Problem error={error} onDismiss={() => setError(null)} />
    </>
  );
}

function WatchDialog({
  everyKind,
  org,
  watch,
  prefill,
  limits,
  countries,
  onClose,
  onSaved,
}: {
  everyKind: string[];
  org: string;
  watch: Watch | null;
  prefill: Prefill | null;
  limits: Limits;
  countries: Country[];
  onClose: () => void;
  onSaved: (detachedWebhooks?: number) => void;
}) {
  const search = prefill?.search;
  const start = watch?.filters ?? search?.filters;
  const [name, setName] = useState(watch?.name ?? prefill?.title ?? search?.filters.q ?? "");
  const [chosen, setChosen] = useState<string[]>(start?.jurisdiction ?? []);
  const savedKinds = namedKinds(start, everyKind);
  const [types, setTypes] = useState(savedKinds);
  const [references, setReferences] = useState((start?.type ?? []).includes(REFERENCE));
  const [works, setWorks] = useState<string[]>(start?.work ?? (prefill?.work ? [prefill.work] : []));
  // Kept as they came: a monitor's document types, languages and authorities are not lost on an edit.
  const [classes, setClasses] = useState<string[]>(start?.class ?? []);
  const [languages, setLanguages] = useState<string[]>(start?.language ?? []);
  const [issuers, setIssuers] = useState<string[]>(start?.issuer ?? []);
  const [collections, setCollections] = useState<string[]>(start?.collection ?? []);
  // The authorities and series that can be followed now, by country: the same list as "Add several".
  const offered = useAsync(() => api<Offered>(`/organisations/${org}/watch-packs`), [org]);
  const [q, setQ] = useState(start?.q ?? "");
  const [email, setEmail] = useState<Watch["email"]>(watch?.email ?? "weekly");
  const [shared, setShared] = useState(watch?.visibility === "organisation");
  const [preview, setPreview] = useState<Preview | null>(search ?? null);
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const failure = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (error && !saving) failure.current?.focus();
  }, [error, saving]);
  // The checkbox adds references to the ordinary selection. A saved monitor
  // that requests only references keeps that narrower choice on edit.
  const referencesOnly = references && !types.length && start?.type?.length === 1 && start.type[0] === REFERENCE;
  const ordinary = types.length || referencesOnly ? types : everyKind;
  const filters = {
    jurisdiction: chosen,
    work: works,
    type: references ? [...ordinary, REFERENCE] : types,
    class: classes,
    language: languages,
    ...(issuers.length ? { issuer: issuers } : {}),
    ...(collections.length ? { collection: collections } : {}),
    q: q.trim() || undefined,
  };
  const empty = !filters.type.length && !hasOtherFilters(filters);
  // Preview validates a new selection. A rename can keep a retired kind.
  const hasRetiredKind = filters.type.includes(CLOSED);
  const canPreview = !empty && !hasRetiredKind;
  function changeKinds(next: string[]) {
    // Keep reserved kinds on an unchanged selection or removal of Treatment
    // alone. A new selection comes entirely from the visible checkboxes.
    const visible = visibleKinds(next);
    const kept = savedKinds.filter((id) => id !== CLOSED || next.includes(CLOSED));
    setTypes(visible.length && sameKinds(visible, visibleKinds(kept)) ? kept : visible);
  }
  const choices = (kind: PackMember["kind"]) =>
    (offered.data?.packs ?? [])
      .map((pack) => ({
        pack,
        members: pack.members
          .filter((m) => m.kind === kind)
          .map((m) => ({
            id: (kind === "issuer" ? m.filters.issuer : m.filters.collection)?.[0] ?? "",
            name: m.name.replace(` (${pack.name})`, ""),
            kind: m.series_kind,
          })),
      }))
      .filter((group) => group.members.length);
  const offeredName = (kind: PackMember["kind"], id: string) =>
    choices(kind)
      .flatMap((group) => group.members)
      .find((m) => m.id === id)?.name;
  // A series' name as it is now. One that is no longer public is never named.
  const seriesName = (id: string) =>
    offeredName("collection", id) ??
    preview?.collections?.find((s) => s.id === id)?.name ??
    watch?.collections?.find((s) => s.id === id)?.name ??
    "A series that is no longer available";
  // An authority's name: from the record that brought the person here, or from the last preview.
  const authorityName = (id: string) =>
    (prefill?.authority?.id === id ? prefill.authority.name : null) ??
    preview?.issuers.find((a) => a.id === id)?.name ??
    offeredName("issuer", id) ??
    id;
  const following = prefill?.authority && issuers.includes(prefill.authority.id) ? "authority" : "record";
  useEffect(() => {
    // Arriving from a record page: show what following it would have told you, without a click.
    if (!watch && prefill?.work) showPreview();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  function remove(list: string[], set: (v: string[]) => void, value: string, picker = "watch-name") {
    toggle(list, set, value);
    requestAnimationFrame(() => (document.getElementById(picker) ?? document.getElementById("watch-name"))?.focus());
  }
  function toggle(list: string[], set: (v: string[]) => void, value: string) {
    set(list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);
    setPreview(null);
  }
  async function showPreview() {
    if (!canPreview) return;
    setError(null);
    try {
      setPreview(await api<Preview>(`/organisations/${org}/watches/preview`, { method: "POST", body: { filters } }));
    } catch (e) {
      setError(e);
    }
  }
  async function save(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const body = { name, filters, email, visibility: shared ? "organisation" : "private" };
      if (watch) {
        const saved = await api<{ detached_webhooks?: number }>(`/organisations/${org}/watches/${watch.id}`, { method: "PATCH", revision: watch.revision, body });
        return onSaved(saved.detached_webhooks);
      } else {
        await api(`/organisations/${org}/watches`, { method: "POST", body });
      }
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Dialog title={watch ? "Edit monitor" : "New monitor"} onClose={onClose}>
      <form className="form" onSubmit={save}>
        <div className="field">
          <label htmlFor="watch-name">Name</label>
          <input id="watch-name" type="text" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="Nigerian legislation" />
        </div>
        {search ? (
          <div className="consent" role="note" aria-label="What this monitor keeps from your search">
            <p>{search.matching}</p>
            <p>{search.starts}</p>
            {search.dropped.length ? (
              <p>
                <b>Not kept:</b> {search.dropped.map((d) => `${d.label} (${d.value})`).join(", ")}. A monitor
                can't narrow by {search.dropped.length === 1 ? "this" : "these"}, and{" "}
                {search.dropped.length === 1 ? "it is" : "they are"} not saved anywhere.
              </p>
            ) : null}
          </div>
        ) : null}
        {!watch && prefill?.work && prefill.authority ? (
          <fieldset className="field plain">
            <legend>What to follow</legend>
            <div className="row">
              <label className={"choice compact" + (following === "record" ? " on" : "")}>
                <input
                  type="radio"
                  name="watch-follow"
                  checked={following === "record"}
                  onChange={() => (setWorks([prefill.work!]), setIssuers([]), setPreview(null))}
                />
                <span>This record</span>
              </label>
              <label className={"choice compact" + (following === "authority" ? " on" : "")}>
                <input
                  type="radio"
                  name="watch-follow"
                  checked={following === "authority"}
                  onChange={() => (setWorks([]), setIssuers([prefill.authority!.id]), setPreview(null))}
                />
                <span>Everything from {prefill.authority.name}</span>
              </label>
            </div>
          </fieldset>
        ) : null}
        {classes.length || languages.length ? (
          <div className="field">
            <span>Document type and language</span>
            <div className="row">
              {classes.map((c) => (
                <Pill key={"c" + c}>
                  {c.replace(/_/g, " ")}{" "}
                  <button className="link" type="button" aria-label={`Remove document type ${c}`} onClick={() => remove(classes, setClasses, c)}>
                    ×
                  </button>
                </Pill>
              ))}
              {languages.map((l) => (
                <Pill key={"l" + l}>
                  {l.toUpperCase()}{" "}
                  <button className="link" type="button" aria-label={`Remove language ${l}`} onClick={() => remove(languages, setLanguages, l)}>
                    ×
                  </button>
                </Pill>
              ))}
            </div>
          </div>
        ) : null}
        {works.length ? (
          <div className="field">
            <span>Record</span>
            <div className="row">
              {works.map((w) => (
                <Pill key={w}>
                  {w === prefill?.work && prefill.title ? prefill.title : w}{" "}
                  <button className="link" type="button" aria-label="Stop following this record" onClick={() => remove(works, setWorks, w)}>
                    ×
                  </button>
                </Pill>
              ))}
            </div>
          </div>
        ) : null}
        <fieldset className="field plain">
          <legend>Countries</legend>
          {countries.length ? (
            <div className="country-list">
              {countries.map((c) => (
                <label key={c.id} className={"choice" + (chosen.includes(c.id) ? " on" : "")}>
                  <input type="checkbox" checked={chosen.includes(c.id)} onChange={() => toggle(chosen, setChosen, c.id)} />
                  <span>
                    {c.name}
                    <small>{c.works} {c.works === 1 ? "record" : "records"}</small>
                  </span>
                </label>
              ))}
            </div>
          ) : (
            <p className="fine">No countries are published yet.</p>
          )}
          <small>None chosen means every country. A country includes its states and local law.</small>
        </fieldset>
        {issuers.length || choices("issuer").length ? (
          <div className="field">
            <label htmlFor="watch-issuer">Catalogue authority / issuer</label>
            {issuers.length ? (
              <div className="row">
                {issuers.map((id) => (
                  <Pill key={id}>
                    {authorityName(id)}{" "}
                    <button className="link" type="button" aria-label={`Stop following ${authorityName(id)}`} onClick={() => remove(issuers, setIssuers, id, "watch-issuer")}>
                      ×
                    </button>
                  </Pill>
                ))}
              </div>
            ) : null}
            {choices("issuer").length ? (
              <select id="watch-issuer" value="" onChange={(e) => e.target.value && toggle(issuers, setIssuers, e.target.value)}>
                <option value="">Add an authority…</option>
                {choices("issuer").map(({ pack, members }) => (
                  <optgroup key={pack.id} label={pack.name}>
                    {members.map((m) => (
                      <option key={m.id} value={m.id} disabled={issuers.includes(m.id)}>
                        {m.name}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            ) : null}
            <small>
              The authority a record is filed under in this catalogue. Changes are matched from when authorities
              began to be recorded, not before.
            </small>
          </div>
        ) : null}
        {collections.length || choices("collection").length ? (
          <div className="field">
            <label htmlFor="watch-series">Series (gazette or official journal)</label>
            {collections.length ? (
              <div className="row">
                {collections.map((id) => (
                  <Pill key={id}>
                    {seriesName(id)}{" "}
                    <button className="link" type="button" aria-label={`Stop following ${seriesName(id)}`} onClick={() => remove(collections, setCollections, id, "watch-series")}>
                      ×
                    </button>
                  </Pill>
                ))}
              </div>
            ) : null}
            {choices("collection").length ? (
              <select
                id="watch-series"
                value=""
                aria-describedby="watch-series-help"
                onChange={(e) => e.target.value && toggle(collections, setCollections, e.target.value)}
              >
                <option value="">Add a series…</option>
                {choices("collection").map(({ pack, members }) => (
                  <optgroup key={pack.id} label={pack.name}>
                    {members.map((m) => (
                      <option key={m.id} value={m.id} disabled={collections.includes(m.id)}>
                        {m.name} · {SERIES_KINDS[m.kind ?? ""] ?? "Official publication"}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            ) : null}
            <small id="watch-series-help">
              {collections.length
                ? (preview?.collection_notice ?? offered.data?.series_notice ?? "")
                : "Follow the records published in one gazette or official journal."}
            </small>
          </div>
        ) : null}
        <fieldset className="field plain">
          <legend>Kinds of change</legend>
          <div className="row">
            {TYPES.filter(([id]) => id !== CLOSED || types.includes(id)).map(([id, label]) => (
              <label key={id} className={"choice compact" + (types.includes(id) ? " on" : "")}>
                <input type="checkbox" checked={types.includes(id)} onChange={() => toggle(types, changeKinds, id)} />
                <span>{label}</span>
              </label>
            ))}
          </div>
          <small>
            {referencesOnly
              ? "This monitor follows reviewed references only. Choose a kind above to include it."
              : "None chosen means every kind listed here."}{" "}
            If Open Alvary adds another kind later, edit the monitor to include it.
          </small>
          <label className={"choice" + (references ? " on" : "")}>
            <input
              type="checkbox"
              checked={references}
              aria-describedby="watch-references-help"
              onChange={(e) => (setReferences(e.target.checked), setPreview(null))}
            />
            <span>
              Reviewed references
              <small id="watch-references-help">
                {referencesOnly ? "Tell" : "Also tell"} me when a reviewer confirms that another record cites a matching record.
                It is never a reading of how a court treated it. They go to the Inbox and this monitor's email. A webhook receives
                them only if you allow it on the Webhooks page.
              </small>
            </span>
          </label>
        </fieldset>
        <div className="field">
          <label htmlFor="watch-q">Keyword</label>
          <input id="watch-q" type="text" maxLength={200} value={q} onChange={(e) => (setQ(e.target.value), setPreview(null))} placeholder="Words in the title, citation or summary" aria-describedby="watch-q-help" />
          <small id="watch-q-help">Whole words in the title, citation or change summary. The full text is not searched. Up to 200 characters.</small>
        </div>
        <div className="grid2">
          <div className="field">
            <label htmlFor="watch-email">Email</label>
            <select id="watch-email" value={email} onChange={(e) => setEmail(e.target.value as Watch["email"])}>
              <option value="off">No email, inbox only</option>
              <option value="weekly">Weekly digest</option>
              <option value="daily" disabled={limits.digest !== "daily"}>
                Daily digest{limits.digest !== "daily" ? " (paid plans)" : ""}
              </option>
            </select>
          </div>
          <label className={"choice" + (limits.shared ? "" : " disabled")}>
            <input type="checkbox" checked={shared} disabled={!limits.shared} onChange={(e) => setShared(e.target.checked)} />
            <span>
              Share with my organisation
              <small>{limits.shared ? "Members see it and choose their own email." : "With the Small team plan and above."}</small>
            </span>
          </label>
        </div>
        <div className="preview-box">
          <div className="card-head">
            <span className="fine">A monitor tells you about changes after it starts.</span>
            <button
              className="link"
              type="button"
              disabled={!canPreview}
              aria-describedby={hasRetiredKind ? "watch-preview-retired" : undefined}
              onClick={showPreview}
            >
              Preview recent changes
            </button>
          </div>
          <div aria-live="polite">
            {hasRetiredKind ? (
              <p className="fine" id="watch-preview-retired">
                Treatment is retired. You can rename this monitor without changing its filters.
                Preview is unavailable while Treatment is selected.
              </p>
            ) : null}
            {preview ? (
              <>
                {preview.events.length ? (
                  <ul className="preview-list">
                    {preview.events.slice(0, 5).map((e) => (
                      <li key={e.event_id}>
                        <b>{LABEL[e.event_type] ?? e.event_type}</b> · {when(e.committed_at)} · {e.summary}
                      </li>
                    ))}
                  </ul>
                ) : null}
                <p className="fine">
                  {preview.events.length ? "" : "Last 90 days: "}
                  {preview.coverage.wording}
                </p>
                {preview.issuers.length ? (
                  <ul className="preview-list">
                    {preview.issuers.map((a) => (
                      <li key={a.id}>
                        <b>{a.name}</b> · {plural(a.public_works ?? 0, "public record", "public records")} ·{" "}
                        {a.last_change_at ? `last change recorded ${when(a.last_change_at)}` : "no change recorded yet"}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {preview.issuer_notice && issuers.length ? <p className="fine">{preview.issuer_notice}</p> : null}
                {preview.references_notice ? <p className="fine">{preview.references_notice}</p> : null}
              </>
            ) : null}
          </div>
          {preview?.withdrawal_notice ? (
            <p className="callout" role="note">
              {preview.withdrawal_notice}
            </p>
          ) : null}
        </div>
        {error ? <div ref={failure} tabIndex={-1}><Problem error={error} /></div> : null}
        {empty || !name.trim() ? (
          <p className="fine" id="watch-required" aria-live="polite">
            {!name.trim() ? "Enter a monitor name. " : ""}
            {empty ? "Choose at least one filter or enter a keyword." : ""}
          </p>
        ) : null}
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" type="submit" disabled={saving || empty || !name.trim()}
            aria-describedby={empty || !name.trim() ? "watch-required" : undefined}>
            {saving ? "Saving…" : watch ? "Save monitor" : "Create monitor"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

// ---------- the person's digest settings (in Settings, under Preferences) ----------
type Prefs = { timezone: string; daily_time: string; weekly_day: number; email_on: boolean; status_email?: boolean; bounced: boolean };
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function timeZones(): string[] {
  const supported = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
  return supported ? supported("timeZone") : ["UTC", "Africa/Kigali", "Africa/Lagos", "Africa/Nairobi", "Africa/Johannesburg"];
}

export function DigestSettings() {
  const prefs = useAsync(() => api<Prefs>("/me/notifications"), []);
  const [form, setForm] = useState<Prefs | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (prefs.data) setForm(prefs.data);
  }, [prefs.data]);
  if (!form) return null;
  async function save(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      setForm(await api<Prefs>("/me/notifications", { method: "PATCH", body: form }));
      setSaved(true);
      setUnsaved(false);
    } catch (e) {
      setError(e);
    }
  }
  const zones = timeZones();
  return (
    <form className="card form" onSubmit={save} onChange={() => (setSaved(false), setUnsaved(true))}>
      <h2>Email digests</h2>
      <p className="lede">When your monitors' digests arrive. Each monitor chooses daily, weekly or no email.</p>
      {form.bounced ? (
        <p className="callout">Emails to your address bounced, so digests are off. Turn them on again to retry.</p>
      ) : null}
      <label className="choice">
        <input type="checkbox" checked={form.email_on} onChange={(e) => setForm({ ...form, email_on: e.target.checked })} />
        <span>
          Send digest emails
          <small>Matches always stay in your inbox in the console.</small>
        </span>
      </label>
      <label className={"choice" + (form.email_on ? "" : " disabled")}>
        <input
          type="checkbox"
          checked={form.status_email ?? false}
          disabled={!form.email_on}
          onChange={(e) => setForm({ ...form, status_email: e.target.checked })}
        />
        <span>
          Also email me when nothing matched
          <small>A short note on the same schedule, so that silence is never mistaken for a missed email.</small>
        </span>
      </label>
      <div className="grid3">
        <div className="field">
          <label htmlFor="digest-zone">Time zone</label>
          <select id="digest-zone" value={form.timezone} onChange={(e) => setForm({ ...form, timezone: e.target.value })}>
            {(zones.includes(form.timezone) ? zones : [form.timezone, ...zones]).map((z) => (
              <option key={z}>{z}</option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="digest-time">Time</label>
          <input id="digest-time" type="time" value={form.daily_time} onChange={(e) => setForm({ ...form, daily_time: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="digest-day">Weekly on</label>
          <select id="digest-day" value={form.weekly_day} onChange={(e) => setForm({ ...form, weekly_day: Number(e.target.value) })}>
            {DAYS.map((d, i) => (
              <option key={d} value={i + 1}>
                {d}
              </option>
            ))}
          </select>
        </div>
      </div>
      <Problem error={error} />
      <div className="row">
        <button className="btn secondary" type="submit">
          Save
        </button>
        {saved ? <span className="fine">Saved.</span> : null}
      </div>
    </form>
  );
}

// ---------- the link in each digest (no sign-in needed) ----------
export function Unsubscribe({ token }: { token: string }) {
  const [state, setState] = useState<{ scope?: "all" | "watch"; watch_name?: string | null; done?: boolean; error?: string }>({});
  useEffect(() => {
    api<{ scope: "all" | "watch"; watch_name: string | null }>(`/unsubscribe/${encodeURIComponent(token)}`).then(
      (data) => setState(data),
      (e) => setState({ error: e instanceof ApiError ? e.message : "We couldn't verify this link." }),
    );
  }, [token]);
  async function confirm() {
    const response = await fetch(`/console/unsubscribe/${encodeURIComponent(token)}`, { method: "POST" });
    setState(response.ok ? { ...state, done: true } : { error: "We couldn't verify this link. Sign in to change your email settings." });
  }
  const what = state.scope === "watch" ? `emails for the monitor “${state.watch_name}”` : "all digest emails";
  return (
    <div className="solo">
      <div className="solo-card">
        <Mark size={36} />
        <h1>{state.done ? "You're unsubscribed" : "Stop these emails?"}</h1>
        {state.error ? (
          <>
            <p className="lede">{state.error}</p>
            <a className="btn" href="/console/preferences">
              Sign in to email settings
            </a>
          </>
        ) : state.done ? (
          <p className="lede">We won't send {what} any more. Your monitors and inbox are kept; change this any time in the console.</p>
        ) : state.scope ? (
          <>
            <p className="lede">This stops {what}. Your monitors and their inbox stay as they are.</p>
            <button className="btn wide" type="button" onClick={confirm}>
              Unsubscribe
            </button>
          </>
        ) : (
          <Loading />
        )}
      </div>
    </div>
  );
}
