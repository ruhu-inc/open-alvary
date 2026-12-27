// Projects inside an organisation (projects plan, phase 4): the switcher beside the organisation's, and the
// Projects page. The organisation keeps the plan, the bill and the members; a project holds keys, connected
// apps and usage. Every organisation has a default project, which can be renamed but not archived.

import React, { useEffect, useRef, useState } from "react";
import { Check, ChevronsUpDown, FolderKanban, Layers, Plus } from "lucide-react";
import { ApiError, api, go, type Organisation } from "./api";
import { CopyField, Dialog, Loading, Pill, Problem, number, useAsync, when } from "./ui";

export type Project = {
  id: string;
  name: string;
  is_default: boolean;
  state: "active" | "archived";
  revision: number;
  created_at: string;
  archived_at: string | null;
  keys: number;
  apps: number;
  // This person's role in it (projects plan, phase 5).
  role: "project_admin" | "developer" | "viewer";
  // Its own caps, and each limit as it applies now (phase 6).
  caps: Partial<Record<Limit, number>>;
  limits: Record<Limit, { value: number | null; from: "project" | "plan" | null; plan?: number | null }>;
  // What its keys and apps may do, narrower than the plan (phase 7).
  restrictions: Restrictions;
};

export type Restrictions = {
  classes?: string[];
  jurisdictions?: string[];
  withdrawals?: "not_told";
  anchor_text_bytes?: number;
};
const CLASS_NAMES: Record<string, string> = { rest: "REST API", mcp: "MCP", bulk: "Bulk releases" };

type Limit = "requests_per_minute" | "burst" | "concurrency" | "bytes_per_day";
const LIMITS: { name: Limit; label: string; help: string; unit?: "MB" }[] = [
  { name: "requests_per_minute", label: "Requests a minute", help: "Refilled evenly through each minute" },
  { name: "burst", label: "Burst", help: "Requests that can arrive at once before the rate applies" },
  { name: "concurrency", label: "Requests at once", help: "Requests in progress at the same time" },
  { name: "bytes_per_day", label: "Data a day", help: "Data sent back, refilled evenly through the day", unit: "MB" },
];
const MB = 1_000_000;

function limitText(name: Limit, value: number | null | undefined): string {
  if (value == null) return "No limit";
  if (name === "bytes_per_day") return `${number(Math.round((value / MB) * 10) / 10)} MB`;
  return number(value);
}

export const PROJECT_ROLE_NAMES: Record<string, string> = {
  project_admin: "Project admin",
  developer: "Developer",
  viewer: "Viewer",
};
const PROJECT_ROLE_HELP: Record<string, string> = {
  project_admin: "Renames the project, adds and removes its members, makes shared keys, revokes any key or app in it",
  developer: "Makes personal keys and connects apps in the project",
  viewer: "Sees the project's keys (never their secrets) and usage",
};
const BUILD = new Set(["project_admin", "developer"]);

export function roleIn(projects: Project[], id: string | null | undefined): string | undefined {
  return projects.find((p) => p.id === id)?.role;
}

// The active projects where this person may make keys and connect apps.
export function buildable(projects: Project[]): Project[] {
  return projects.filter((p) => p.state === "active" && BUILD.has(p.role));
}

// Whether the page's chosen project (or, with all of them, any) lets this person make keys.
export function mayBuild(projects: Project[], project: string | null): boolean {
  return project ? BUILD.has(roleIn(projects, project) ?? "") : buildable(projects).length > 0;
}

const MANAGERS = new Set(["owner", "admin"]);

// The project chosen in each organisation, kept in this browser; null is "All projects".
const STORE = "oa_console_project";

export function rememberedProject(orgId: string): string | null {
  try {
    const all = JSON.parse(localStorage.getItem(STORE) ?? "{}");
    return typeof all[orgId] === "string" ? all[orgId] : null;
  } catch {
    return null;
  }
}

export function rememberProject(orgId: string, projectId: string | null) {
  try {
    const all = JSON.parse(localStorage.getItem(STORE) ?? "{}");
    if (projectId) all[orgId] = projectId;
    else delete all[orgId];
    localStorage.setItem(STORE, JSON.stringify(all));
  } catch {
    /* the choice lasts for this page only */
  }
}

export function projectName(projects: Project[], id: string | null | undefined): string {
  return projects.find((p) => p.id === id)?.name ?? "—";
}

// The project switcher, under the organisation's (as OpenAI's console has it): "All projects", each active
// project, and the Projects page.
export function ProjectSwitcher({
  projects,
  project,
  onChoose,
}: {
  projects: Project[];
  project: string | null;
  onChoose: (id: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  const active = projects.filter((p) => p.state === "active");
  const current = active.find((p) => p.id === project);
  return (
    <div className="switcher project-switcher" ref={ref}>
      <button
        className="switcher-button"
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`Project: ${current ? current.name : "All projects"}`}
        onClick={() => setOpen(!open)}
      >
        <Layers size={16} aria-hidden="true" />
        <span className="switcher-text">
          <small>Project</small>
          <b>{current ? current.name : "All projects"}</b>
        </span>
        <ChevronsUpDown size={16} aria-hidden="true" />
      </button>
      {open ? (
        <div className="popover" role="menu">
          <button role="menuitemradio" aria-checked={!current} type="button" onClick={() => (setOpen(false), onChoose(null))}>
            <span className="switcher-text">
              <b>All projects</b>
            </span>
            {!current ? <Check size={16} aria-hidden="true" /> : null}
          </button>
          <div className="popover-label">Projects</div>
          {active.map((p) => (
            <button
              key={p.id}
              role="menuitemradio"
              aria-checked={p.id === current?.id}
              type="button"
              onClick={() => (setOpen(false), onChoose(p.id))}
            >
              <span className="switcher-text">
                <b>{p.name}</b>
              </span>
              {p.id === current?.id ? <Check size={16} aria-hidden="true" /> : null}
            </button>
          ))}
          <div className="popover-rule" />
          <button role="menuitem" type="button" onClick={() => (setOpen(false), go("/console/projects"))}>
            <FolderKanban size={16} aria-hidden="true" />
            Manage projects
          </button>
        </div>
      ) : null}
    </div>
  );
}

// A project picker for a form (a new key, an app's approval): active projects, the given one chosen.
export function ProjectField({
  id,
  projects,
  value,
  onChange,
  help,
}: {
  id: string;
  projects: { id: string; name: string; is_default: boolean; state?: string }[];
  value: string;
  onChange: (id: string) => void;
  help?: string;
}) {
  const active = projects.filter((p) => (p.state ?? "active") === "active");
  if (active.length < 2) return null;
  return (
    <div className="field">
      <label htmlFor={id}>Project</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {active.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
            {p.is_default ? " (default)" : ""}
          </option>
        ))}
      </select>
      {help ? <small>{help}</small> : null}
    </div>
  );
}

export function ProjectsPage({
  org,
  projects,
  loading,
  error: loadError,
  reload,
  onOpen,
}: {
  org: Organisation;
  projects: Project[];
  loading: boolean;
  error: unknown;
  reload: () => void;
  onOpen: (id: string) => void;
}) {
  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState<Project | null>(null);
  const [limiting, setLimiting] = useState<Project | null>(null);
  const [restricting, setRestricting] = useState<Project | null>(null);
  const [archiving, setArchiving] = useState<Project | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [members, setMembers] = useState<Project | null>(null);
  const manager = MANAGERS.has(org.role);
  const archived = projects.filter((p) => p.state === "archived");
  const shown = projects.filter((p) => p.state === "active" || showArchived);
  return (
    <>
      <div className="page-head">
        <div className="page-title">
          <h1>Projects</h1>
          <p className="lede">
            Projects divide this organisation's keys, connected apps and usage, for example one for production and
            one for testing. The plan, bill and members stay with the organisation. Every organisation has a
            default project; keys and apps go there unless you choose another.
          </p>
        </div>
        {manager ? (
          <div className="row">
            <button className="btn" type="button" onClick={() => setCreating(true)}>
              <Plus size={16} aria-hidden="true" />
              Create project
            </button>
          </div>
        ) : null}
      </div>
      {loading && !projects.length ? <Loading /> : null}
      <Problem error={loadError} />
      {shown.length ? (
        <div className="table-wrap projects-table">
          <table>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">ID</th>
                <th scope="col">Your role</th>
                <th scope="col">Keys</th>
                <th scope="col">Connected apps</th>
                <th scope="col">Created</th>
                <th scope="col">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {shown.map((p) => (
                <tr key={p.id} className={p.state === "archived" ? "dim" : ""}>
                  <td>
                    {p.state === "active" ? (
                      <button className="link" type="button" onClick={() => onOpen(p.id)}>
                        {p.name}
                      </button>
                    ) : (
                      p.name
                    )}{" "}
                    {p.is_default ? <Pill>Default</Pill> : null}
                    {p.state === "archived" ? <Pill tone="bad">Archived {when(p.archived_at)}</Pill> : null}
                  </td>
                  <td data-label="ID" className="project-id">
                    <CopyField value={p.id} label={`${p.name} project ID`} />
                  </td>
                  <td data-label="Your role">{PROJECT_ROLE_NAMES[p.role]}</td>
                  <td data-label="Keys">{number(p.keys)}</td>
                  <td data-label="Connected apps">{number(p.apps)}</td>
                  <td data-label="Created">{when(p.created_at)}</td>
                  <td className="actions">
                    {p.state === "active" ? (
                      <button className="link" type="button" onClick={() => setMembers(p)}>
                        Members
                      </button>
                    ) : null}
                    {p.state === "active" ? (
                      <>
                        <button className="link" type="button" onClick={() => setLimiting(p)}>
                          Limits
                        </button>
                        <button className="link" type="button" onClick={() => setRestricting(p)}>
                          Restrictions
                        </button>
                      </>
                    ) : null}
                    {p.role === "project_admin" && p.state === "active" ? (
                      <button className="link" type="button" onClick={() => setRenaming(p)}>
                        Rename
                      </button>
                    ) : null}
                    {manager && p.state === "active" ? (
                      <>
                        {!p.is_default ? (
                          <button className="link danger" type="button" onClick={() => setArchiving(p)}>
                            Archive
                          </button>
                        ) : null}
                      </>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {archived.length ? (
        <label className="check-inline">
          <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
          <span>Show {archived.length === 1 ? "1 archived project" : `${archived.length} archived projects`}</span>
        </label>
      ) : null}
      {!manager ? (
        <p className="fine">
          Owners and admins create and archive projects. You see the projects you're a member of.
        </p>
      ) : null}
      {members ? <MembersDialog org={org} project={members} onClose={() => setMembers(null)} /> : null}
      {creating ? (
        <NameDialog
          title="Create a project"
          action="Create project"
          initial=""
          onClose={() => setCreating(false)}
          onSave={async (name) => {
            const made = await api<{ id: string }>(`/organisations/${org.id}/projects`, {
              method: "POST",
              body: { name },
            });
            setCreating(false);
            reload();
            onOpen(made.id);
          }}
        />
      ) : null}
      {restricting ? (
        <RestrictionsDialog
          org={org}
          project={restricting}
          onClose={() => setRestricting(null)}
          onSaved={() => {
            setRestricting(null);
            reload();
          }}
        />
      ) : null}
      {limiting ? (
        <LimitsDialog
          org={org}
          project={limiting}
          onClose={() => setLimiting(null)}
          onSaved={() => {
            setLimiting(null);
            reload();
          }}
        />
      ) : null}
      {renaming ? (
        <NameDialog
          title={`Rename ${renaming.name}`}
          action="Rename"
          initial={renaming.name}
          onClose={() => setRenaming(null)}
          onSave={async (name) => {
            await api(`/organisations/${org.id}/projects/${renaming.id}`, {
              method: "PATCH",
              revision: renaming.revision,
              body: { name },
            });
            setRenaming(null);
            reload();
          }}
        />
      ) : null}
      {archiving ? (
        <ArchiveDialog
          org={org}
          project={archiving}
          onClose={() => setArchiving(null)}
          onDone={() => (setArchiving(null), reload())}
        />
      ) : null}
    </>
  );
}

function NameDialog({
  title,
  action,
  initial,
  onClose,
  onSave,
}: {
  title: string;
  action: string;
  initial: string;
  onClose: () => void;
  onSave: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState(initial);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSave(name);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title={title} onClose={onClose}>
      <form className="form" onSubmit={submit}>
        <div className="field">
          <label htmlFor="project-name">Project name</label>
          <input
            id="project-name"
            type="text"
            required
            maxLength={80}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Production"
            autoFocus
          />
          <small>Up to 80 characters, different from this organisation's other active projects.</small>
        </div>
        <Problem error={error} />
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" type="submit" disabled={busy || !name.trim()}>
            {busy ? "Saving…" : action}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function ArchiveDialog({
  org,
  project,
  onClose,
  onDone,
}: {
  org: Organisation;
  project: Project;
  onClose: () => void;
  onDone: () => void;
}) {
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function archive() {
    setBusy(true);
    setError(null);
    try {
      await api(`/organisations/${org.id}/projects/${project.id}/archive`, {
        method: "POST",
        revision: project.revision,
        body: {},
      });
      onDone();
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unknown", "Something went wrong. Try again."));
    } finally {
      setBusy(false);
    }
  }
  const ends = [
    project.keys ? (project.keys === 1 ? "1 key" : `${number(project.keys)} keys`) : null,
    project.apps ? (project.apps === 1 ? "1 connected app" : `${number(project.apps)} connected apps`) : null,
  ].filter(Boolean);
  return (
    <Dialog title={`Archive ${project.name}?`} onClose={onClose}>
      <p>
        {ends.length
          ? `Archiving stops its ${ends.join(" and ")} at their next request.`
          : "It has no working keys or connected apps."}{" "}
        Its usage stays in your reports. An archived project can't be used again; create a new one if you need it.
      </p>
      <div className="field">
        <label htmlFor="archive-confirm">Type the project's name to confirm</label>
        <input id="archive-confirm" type="text" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
      </div>
      <Problem error={error} />
      <div className="dialog-actions">
        <button className="btn secondary" type="button" onClick={onClose}>
          Cancel
        </button>
        <button className="btn danger" type="button" disabled={busy || typed.trim() !== project.name} onClick={archive}>
          {busy ? "Archiving…" : "Archive project"}
        </button>
      </div>
    </Dialog>
  );
}

type ProjectMember = {
  membership_id: string;
  display_name: string | null;
  email: string | null;
  you: boolean;
  organisation_role: string;
  role: string;
  added: boolean;
};
type OrgMember = { id: string; role: string; display_name: string | null; email: string | null };

// A project's members and their roles. Owners and admins of the organisation are admins of every project,
// and in the default project everyone has their organisation role; the project's admins add, change and
// remove the others. Removing someone, or making them a viewer, revokes their own keys and apps in it.
function MembersDialog({ org, project, onClose }: { org: Organisation; project: Project; onClose: () => void }) {
  const list = useAsync(
    () => api<{ members: ProjectMember[] }>(`/organisations/${org.id}/projects/${project.id}/members`),
    [org.id, project.id],
  );
  const admin = project.role === "project_admin" && !project.is_default;
  const everyone = useAsync(
    () => (admin ? api<{ members: OrgMember[] }>(`/organisations/${org.id}/members`) : Promise.resolve({ members: [] })),
    [org.id, admin],
  );
  const [error, setError] = useState<unknown>(null);
  const [adding, setAdding] = useState("");
  const [role, setRole] = useState("developer");
  const members = list.data?.members ?? [];
  const inProject = new Set(members.map((m) => m.membership_id));
  const candidates = (everyone.data?.members ?? []).filter(
    (m) => !inProject.has(m.id) && (m.role === "developer" || m.role === "viewer"),
  );
  async function put(memberId: string, newRole: string) {
    setError(null);
    try {
      await api(`/organisations/${org.id}/projects/${project.id}/members/${memberId}`, {
        method: "PUT",
        body: { role: newRole },
      });
      setAdding("");
      list.reload();
    } catch (e) {
      setError(e);
    }
  }
  async function remove(memberId: string) {
    setError(null);
    try {
      await api(`/organisations/${org.id}/projects/${project.id}/members/${memberId}`, { method: "DELETE" });
      list.reload();
    } catch (e) {
      setError(e);
    }
  }
  return (
    <Dialog title={`Members of ${project.name}`} onClose={onClose}>
      <p className="fine">
        {project.is_default
          ? "Everyone in the organisation is in the default project, with their role under Members."
          : "Owners and admins of the organisation are admins of every project. Removing someone, or making them a viewer, revokes their own keys and connected apps in this project."}
      </p>
      {list.loading && !list.data ? <Loading /> : null}
      <Problem error={list.error ?? error} onDismiss={error ? () => setError(null) : undefined} />
      {members.length ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Role in this project</th>
                <th scope="col">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {members.map((m) => (
                <tr key={m.membership_id}>
                  <td>
                    {m.display_name ?? "—"}
                    {m.you ? " (you)" : ""}
                    {m.email ? <small>{m.email}</small> : null}
                  </td>
                  <td>
                    {admin && m.added && !m.you ? (
                      <select
                        aria-label={`Role of ${m.display_name ?? "member"}`}
                        value={m.role}
                        onChange={(e) => put(m.membership_id, e.target.value)}
                      >
                        {Object.entries(PROJECT_ROLE_NAMES).map(([value, label]) => (
                          <option key={value} value={value}>
                            {label}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span title={PROJECT_ROLE_HELP[m.role]}>
                        {PROJECT_ROLE_NAMES[m.role]}
                        {!m.added && !project.is_default ? <small>As organisation {m.organisation_role}</small> : null}
                      </span>
                    )}
                  </td>
                  <td className="actions">
                    {m.added && (admin || m.you) ? (
                      <button className="link danger" type="button" onClick={() => remove(m.membership_id)}>
                        {m.you ? "Leave" : "Remove"}
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {admin ? (
        candidates.length ? (
          <form
            className="form"
            onSubmit={(e) => {
              e.preventDefault();
              if (adding) put(adding, role);
            }}
          >
            <div className="row">
              <div className="field">
                <label htmlFor="project-add">Add a member of the organisation</label>
                <select id="project-add" value={adding} onChange={(e) => setAdding(e.target.value)}>
                  <option value="">Choose someone</option>
                  {candidates.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name ?? m.email ?? "Member"}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="project-add-role">Role</label>
                <select id="project-add-role" value={role} onChange={(e) => setRole(e.target.value)}>
                  {Object.entries(PROJECT_ROLE_NAMES).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <small className="fine">{PROJECT_ROLE_HELP[role]}.</small>
            <div className="dialog-actions">
              <button className="btn" type="submit" disabled={!adding}>
                Add to project
              </button>
            </div>
          </form>
        ) : (
          <p className="fine">Everyone who can be added is in this project. Invite more people under Members.</p>
        )
      ) : null}
      <div className="dialog-actions">
        <button className="btn secondary" type="button" onClick={onClose}>
          Close
        </button>
      </div>
    </Dialog>
  );
}

// A project's own limits: ceilings under the plan's, never reservations. Its admins set them; everyone in
// it sees what applies. An empty field leaves the plan's.
function LimitsDialog({
  org,
  project,
  onClose,
  onSaved,
}: {
  org: Organisation;
  project: Project;
  onClose: () => void;
  onSaved: () => void;
}) {
  const admin = project.role === "project_admin";
  const [values, setValues] = useState<Record<Limit, string>>(() => {
    const start = {} as Record<Limit, string>;
    for (const { name, unit } of LIMITS) {
      const own = project.caps?.[name];
      start[name] = own == null ? "" : String(unit === "MB" ? own / MB : own);
    }
    return start;
  });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const caps: Partial<Record<Limit, number>> = {};
    for (const { name, label, unit } of LIMITS) {
      const typed = values[name].trim().replace(/,/g, "");
      if (!typed) continue;
      const own = project.caps?.[name];
      const amount = Number(typed);
      // Something that isn't a number is said so, never sent: it would arrive as no limit at all.
      if (!Number.isFinite(amount) || (unit !== "MB" && !Number.isInteger(amount))) {
        setError(new ApiError(400, "invalid_input", `${label}: enter a whole number${unit ? ` of ${unit}` : ""}.`));
        setBusy(false);
        return;
      }
      const sent = unit === "MB" ? Math.round(amount * MB) : amount;
      // A value left as it was is sent exactly as stored, even one above a lowered plan.
      caps[name] = own != null && unit === "MB" && String(own / MB) === typed ? own : sent;
    }
    try {
      await api(`/organisations/${org.id}/projects/${project.id}/limits`, {
        method: "PUT",
        revision: project.revision,
        body: { caps },
      });
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title={`Limits of ${project.name}`} onClose={onClose}>
      <form className="form" onSubmit={submit}>
        <p className="fine">
          A project's limits apply as well as the organisation's, never instead of them, and can't be higher than the
          plan's. Every project's limits together may add up to more than the plan.
        </p>
        {LIMITS.map(({ name, label, help, unit }) => {
          const now = project.limits?.[name];
          return (
            <div className="field" key={name}>
              <label htmlFor={`limit-${name}`}>
                {label}
                {unit ? ` (${unit})` : ""}
              </label>
              <input
                id={`limit-${name}`}
                type="text"
                inputMode="decimal"
                disabled={!admin}
                value={values[name]}
                placeholder={now?.plan != null ? `Plan: ${limitText(name, now.plan)}` : "No limit"}
                onChange={(e) => setValues({ ...values, [name]: e.target.value })}
              />
              <small>
                {help}. Applies now: {limitText(name, now?.value)}
                {now?.from === "plan" ? " (the plan's)" : now?.from === "project" ? " (this project's)" : ""}.
              </small>
            </div>
          );
        })}
        {!admin ? <p className="fine">The project's admins change its limits.</p> : null}
        <Problem error={error} />
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            {admin ? "Cancel" : "Close"}
          </button>
          {admin ? (
            <button className="btn" type="submit" disabled={busy}>
              {busy ? "Saving…" : "Save limits"}
            </button>
          ) : null}
        </div>
      </form>
    </Dialog>
  );
}

// On Plan and limits: the projects with limits of their own, under the plan's (phase 6).
export function ProjectLimits({ projects }: { projects: Project[] }) {
  const limited = projects.filter((p) => p.state === "active" && Object.keys(p.caps ?? {}).length > 0);
  if (!limited.length) return null;
  return (
    <div className="card">
      <h2>Project limits</h2>
      <p className="fine">
        These projects have limits of their own, which apply as well as the plan's. Change them under Projects.
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Project</th>
              {LIMITS.map((l) => (
                <th scope="col" key={l.name}>
                  {l.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {limited.map((p) => (
              <tr key={p.id}>
                <td data-label="Project">{p.name}</td>
                {LIMITS.map((l) => (
                  <td data-label={l.label} key={l.name}>
                    {limitText(l.name, p.limits?.[l.name]?.value)}
                    {p.limits?.[l.name]?.from === "plan" ? <small>The plan's</small> : null}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// What a project's keys and apps may do, narrower than the plan: kinds of request, jurisdictions, hiding
// withdrawn records' names, a smaller largest part. Its admins set them; everyone in it sees them.
function RestrictionsDialog({
  org,
  project,
  onClose,
  onSaved,
}: {
  org: Organisation;
  project: Project;
  onClose: () => void;
  onSaved: () => void;
}) {
  const admin = project.role === "project_admin";
  const now = project.restrictions ?? {};
  const includes = (org.access.tier?.includes ?? []).filter((c) => c in CLASS_NAMES);
  const countries = useAsync(() => api<{ countries: { id: string; name: string }[] }>("/countries"), []);
  const planned = org.access.scope?.all ? null : (org.access.scope?.jurisdictions ?? []);
  const choices = (countries.data?.countries ?? []).filter((c) => !planned || planned.includes(c.id));
  const [classes, setClasses] = useState<string[]>(now.classes ?? includes);
  const [narrowed, setNarrowed] = useState(Boolean(now.jurisdictions));
  const [jurisdictions, setJurisdictions] = useState<string[]>(now.jurisdictions ?? []);
  const [hide, setHide] = useState(now.withdrawals === "not_told");
  const [part, setPart] = useState(now.anchor_text_bytes ? String(now.anchor_text_bytes) : "");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const toggle = (list: string[], value: string) =>
    list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const restrictions: Restrictions = {};
    if (classes.length !== includes.length || includes.some((c) => !classes.includes(c))) restrictions.classes = classes;
    if (narrowed) restrictions.jurisdictions = jurisdictions;
    if (hide) restrictions.withdrawals = "not_told";
    if (part.trim()) {
      const bytes = Number(part.trim().replace(/,/g, ""));
      // Something that isn't a whole number is said so, never sent: it would arrive as no ceiling at all.
      if (!Number.isInteger(bytes)) {
        setError(new ApiError(400, "invalid_input", "Largest part returned: enter a whole number of bytes."));
        setBusy(false);
        return;
      }
      restrictions.anchor_text_bytes = bytes;
    }
    try {
      await api(`/organisations/${org.id}/projects/${project.id}/restrictions`, {
        method: "PUT",
        revision: project.revision,
        body: { restrictions },
      });
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title={`Restrictions of ${project.name}`} onClose={onClose}>
      <form className="form" onSubmit={submit}>
        <p className="fine">
          These narrow what this project's keys and connected apps may do. They can't give more than the plan.
        </p>
        <fieldset className="field" disabled={!admin}>
          <legend>Kinds of request</legend>
          <div className="check-row">
            {includes.map((c) => (
              <label className="check-inline" key={c}>
                <input type="checkbox" checked={classes.includes(c)} onChange={() => setClasses(toggle(classes, c))} />
                {CLASS_NAMES[c]}
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className="field" disabled={!admin}>
          <legend>Jurisdictions</legend>
          <div className="check-row">
            <label className="check-inline">
              <input type="radio" name="project-jurisdictions" checked={!narrowed} onChange={() => setNarrowed(false)} />
              The plan's
            </label>
            <label className="check-inline">
              <input type="radio" name="project-jurisdictions" checked={narrowed} onChange={() => setNarrowed(true)} />
              Only some of them
            </label>
          </div>
          {narrowed ? (
            countries.loading && !countries.data ? (
              <Loading />
            ) : (
              <div className="check-grid">
                {choices.map((c) => (
                  <label className="check-inline" key={c.id}>
                    <input
                      type="checkbox"
                      checked={jurisdictions.includes(c.id)}
                      onChange={() => setJurisdictions(toggle(jurisdictions, c.id))}
                    />
                    {c.name}
                  </label>
                ))}
              </div>
            )
          ) : null}
          <small>Requests about other jurisdictions are refused (continental and regional law stays readable).</small>
        </fieldset>
        <fieldset className="field" disabled={!admin}>
          <legend>For AI tools (MCP)</legend>
          <label className="check-inline">
            <input type="checkbox" checked={hide} onChange={() => setHide(!hide)} />
            Don't name withdrawn records
          </label>
          <div className="field">
            <label htmlFor="project-part">Largest part returned (bytes)</label>
            <input
              id="project-part"
              type="text"
              inputMode="numeric"
              value={part}
              placeholder="The plan's"
              onChange={(e) => setPart(e.target.value)}
            />
            <small>At least 1,024. Larger parts are refused, so answers stay short.</small>
          </div>
        </fieldset>
        {!admin ? <p className="fine">The project's admins change its restrictions.</p> : null}
        <Problem error={error} />
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            {admin ? "Cancel" : "Close"}
          </button>
          {admin ? (
            <button className="btn" type="submit" disabled={busy || !classes.length || (narrowed && !jurisdictions.length)}>
              {busy ? "Saving…" : "Save restrictions"}
            </button>
          ) : null}
        </div>
      </form>
    </Dialog>
  );
}
