// The developer console (MAC-10) at /console: sign-in, first-sign-in terms, and the console shell.

import { AboutFields, aboutOf, type About } from "./about";
import React, { useEffect, useRef, useState } from "react";
import {
  BarChart3,
  Bell,
  BookOpen,
  Check,
  ChevronsUpDown,
  Gauge,
  Globe,
  KeyRound,
  KeySquare,
  LayoutDashboard,
  LogOut,
  Menu,
  Plug,
  Plus,
  Settings,
  Users,
  Webhook,
  X,
  type LucideIcon,
} from "lucide-react";
import { createRoot } from "react-dom/client";
import "./console.css";
import { RootBoundary, safeDecode } from "../safe";
import { ApiError, api, go, setCsrf, signOut, type Me, type Organisation } from "./api";
import { onDay } from "../policy-dates";
import { Consent } from "./consent";
import { AccessPage, Apps, Connect, Keys, Overview, Usage } from "./pages";
import { currentPath, heldBack, isSettings, pageBehind } from "./route";
import { SETTINGS_TITLES, SettingsDialog, manages } from "./settings";
import { Dialog, External, Loading, Mark, Problem, useAsync } from "./ui";
import { ProjectSwitcher, ProjectsPage, rememberProject, rememberedProject, type Project } from "./projects";
import { Unsubscribe, WatchesPage } from "./watches";
import { WebhooksPage } from "./webhooks";

// The daily work. The organisation's settings are under your name (AccountMenu), its projects under the
// project switcher.
const NAV: { to: string; label: string; icon: LucideIcon }[] = [
  { to: "/console", label: "Dashboard", icon: LayoutDashboard },
  { to: "/console/monitor", label: "Monitor", icon: Bell },
  { to: "/console/keys", label: "API keys", icon: KeyRound },
  { to: "/console/apps", label: "Connected apps", icon: Plug },
  { to: "/console/webhooks", label: "Webhooks", icon: Webhook },
  { to: "/console/usage", label: "Usage", icon: BarChart3 },
];

const TITLES: Record<string, string> = {
  "/console": "Dashboard",
  "/console/monitor": "Monitor",
  "/console/unsubscribe": "Email settings",
  "/console/keys": "API keys",
  "/console/apps": "Connected apps",
  "/console/webhooks": "Webhooks",
  "/console/connect": "Connect an app",
  "/console/usage": "Usage",
  "/console/projects": "Projects",
  "/console/access": "Plan and limits",
  "/console/sign-in": "Sign in",
  "/console/welcome": "Welcome",
  ...SETTINGS_TITLES,
};

// path: the address. page: the page that shows, which is the one behind settings while settings is open.
function usePath() {
  const [at, setAt] = useState(() => {
    const path = currentPath();
    return { path, page: isSettings(path) ? (pageBehind() ?? "/console") : path };
  });
  const last = useRef({ path: at.path, entry: history.state as unknown });
  useEffect(() => {
    const update = () => {
      if (heldBack(last.current.path, last.current.entry)) return;
      const path = currentPath();
      last.current = { path, entry: history.state };
      setAt((was) => ({ path, page: isSettings(path) ? (pageBehind() ?? was.page) : path }));
    };
    window.addEventListener("popstate", update);
    return () => window.removeEventListener("popstate", update);
  }, []);
  useEffect(() => {
    document.title = `${TITLES[at.path] ?? "Console"} · OpenAlvary`;
  }, [at.path]);
  useEffect(() => {
    // Settings takes the focus itself.
    if (!isSettings(currentPath())) document.querySelector<HTMLElement>("main")?.focus({ preventScroll: true });
  }, [at.page]);
  return at;
}

function App() {
  const { path, page } = usePath();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const signingIn = path === "/console/sign-in" || path === "/console/oauth/consent";
  // A digest's unsubscribe link works without signing in: the token is the credential.
  const unsubscribing = path.startsWith("/console/unsubscribe/");
  useEffect(() => {
    if (signingIn || unsubscribing) return;
    api<Me>("/me").then(
      (data) => {
        setCsrf(data.csrf);
        setMe(data);
        remember({ name: data.person.display_name ?? "", email: data.person.email });
        setError(null);
        const welcomed = data.policies.pending.length === 0 && data.organisations.length > 0;
        if (!welcomed && path !== "/console/welcome") go("/console/welcome");
      },
      (e) => setError(e),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, signingIn]);
  if (unsubscribing) return <Unsubscribe token={safeDecode(path.slice("/console/unsubscribe/".length))} />;
  if (path === "/console/oauth/consent") return <Consent />;
  if (signingIn) return <SignIn />;
  if (error) {
    if (error instanceof ApiError && error.code === "credential_required") return <Loading />;
    return (
      <div className="solo">
        <div className="solo-card">
          <Problem error={error} />
        </div>
      </div>
    );
  }
  if (!me) return <Loading />;
  const refresh = () => setVersion((v) => v + 1);
  if (path === "/console/welcome") return <Welcome me={me} onDone={() => (toAsk() ? location.assign("/ask") : (refresh(), go("/console")))} />;
  return <Shell me={me} path={path} page={page} refresh={refresh} />;
}

function Shell({ me, path, page: shown, refresh }: { me: Me; path: string; page: string; refresh: () => void }) {
  const [orgId, setOrgId] = useState(() => {
    // Back from Stripe: the organisation that paid, even if another was chosen meanwhile.
    const returned = new URLSearchParams(location.search).get("organisation");
    if (returned && me.organisations.some((o) => o.id === returned)) return returned;
    try {
      return localStorage.getItem("oa_console_org");
    } catch {
      return null;
    }
  });
  const [menu, setMenu] = useState(false);
  const [listFirst, setListFirst] = useState(false);
  const org: Organisation | undefined = me.organisations.find((o) => o.id === orgId) ?? me.organisations[0];
  // The organisation's projects, and the one chosen in it (null: all of them).
  const projectList = useAsync(
    () => (org ? api<{ projects: Project[] }>(`/organisations/${org.id}/projects`) : Promise.resolve({ projects: [] })),
    [org?.id],
  );
  const [chosen, setChosen] = useState<Record<string, string | null>>({});
  if (!org) return <Loading />;
  const projects = projectList.data?.projects ?? [];
  const wanted = org.id in chosen ? chosen[org.id] : rememberedProject(org.id);
  // A project archived or gone since it was chosen falls back to all of them.
  const project = projects.some((p) => p.id === wanted && p.state === "active") ? wanted! : null;
  function choose(id: string) {
    setOrgId(id);
    try {
      localStorage.setItem("oa_console_org", id);
    } catch {
      /* the choice lasts for this page only */
    }
  }
  function chooseProject(id: string | null) {
    setChosen((c) => ({ ...c, [org!.id]: id }));
    rememberProject(org!.id, id);
  }
  const props = { me, org, refresh, project, projects, reloadProjects: projectList.reload };
  const page = (() => {
    switch (shown) {
      case "/console":
        return <Overview {...props} />;
      case "/console/keys":
        return <Keys {...props} />;
      case "/console/apps":
        return <Apps {...props} />;
      case "/console/connect":
        return <Connect {...props} />;
      case "/console/usage":
        return <Usage {...props} />;
      case "/console/projects":
        return (
          <ProjectsPage
            org={org}
            projects={projects}
            loading={projectList.loading}
            error={projectList.error}
            reload={projectList.reload}
            onOpen={(id) => (chooseProject(id), go("/console/keys"))}
          />
        );
      case "/console/access":
        return <AccessPage {...props} />;
      case "/console/monitor":
        return <WatchesPage {...props} />;
      case "/console/webhooks":
        return <WebhooksPage {...props} />;
      default:
        return (
          <div className="page-head">
            <h1>This page doesn't exist</h1>
            <button className="btn secondary" type="button" onClick={() => go("/console")}>
              Go to the dashboard
            </button>
          </div>
        );
    }
  })();
  const current = (to: string) => shown === to || (shown === "/console/connect" && to === "/console/apps");
  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <aside className="side">
        <div className="side-top">
          <a className="brand" href="/console" onClick={(e) => (e.preventDefault(), go("/console"))}>
            <Mark size={26} />
            <span>
              openalvary <small>console</small>
            </span>
          </a>
          <button
            className="menu-toggle"
            type="button"
            aria-expanded={menu}
            aria-controls="console-nav"
            onClick={() => setMenu(!menu)}
          >
            {menu ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
            <span className="sr-only">Menu</span>
          </button>
        </div>
        <div id="console-nav" className={"side-body" + (menu ? " open" : "")}>
          <OrgSwitcher me={me} org={org} onChoose={(id) => (choose(id), setMenu(false))} />
          {projects.length ? (
            <ProjectSwitcher projects={projects} project={project} onChoose={(id) => (chooseProject(id), setMenu(false))} />
          ) : null}
          <nav className="nav" aria-label="Console">
            <div className="nav-section">
              {NAV.map(({ to, label, icon: Icon }) => (
                <a
                  key={to}
                  href={to}
                  aria-current={current(to) ? "page" : undefined}
                  onClick={(e) => {
                    e.preventDefault();
                    setMenu(false);
                    go(to);
                  }}
                >
                  <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
                  {label}
                </a>
              ))}
            </div>
          </nav>
          <div className="side-foot">
            <External href="/docs" className="foot-link">
              <BookOpen size={17} strokeWidth={1.8} aria-hidden="true" />
              Documentation
            </External>
            <External href="/" className="foot-link">
              <Globe size={17} strokeWidth={1.8} aria-hidden="true" />
              OpenAlvary website
            </External>
            <AccountMenu
              me={me}
              org={org}
              onOpen={(to, list) => {
                setMenu(false);
                setListFirst(list);
                go(to);
              }}
            />
          </div>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <nav className="crumbs" aria-label="You are here">
            <span>{org.name}</span>
            <span aria-hidden="true">/</span>
            <b>{TITLES[shown] ?? "Console"}</b>
          </nav>
          <div className="topbar-links">
            <External href="/docs">Docs</External>
            <External href="/docs/help">Help</External>
          </div>
        </header>
        <main id="main" tabIndex={-1} className="content">
          {/* Each organisation's pages start afresh: no form keeps another organisation's values. */}
          <React.Fragment key={org.id}>{page}</React.Fragment>
        </main>
      </div>
      {isSettings(path) ? <SettingsDialog key={org.id} {...props} path={path} list={listFirst} /> : null}
    </div>
  );
}

function initials(text: string) {
  return text
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");
}

// The organisation switcher (as in the Claude and OpenAI consoles): the current organisation and
// its plan, the others to switch to, and a way to make a new one.
function OrgSwitcher({ me, org, onChoose }: { me: Me; org: Organisation; onChoose: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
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
  return (
    <div className="switcher" ref={ref}>
      <button className="switcher-button" type="button" aria-expanded={open} aria-haspopup="menu" onClick={() => setOpen(!open)}>
        <span className="org-badge" aria-hidden="true">
          {initials(org.name)}
        </span>
        <span className="switcher-text">
          <b>{org.name}</b>
          <small>{planName(org)}</small>
        </span>
        <ChevronsUpDown size={16} aria-hidden="true" />
      </button>
      {open ? (
        <div className="popover" role="menu">
          <div className="popover-label">Organisations</div>
          {me.organisations.map((o) => (
            <button
              key={o.id}
              role="menuitemradio"
              aria-checked={o.id === org.id}
              type="button"
              onClick={() => (setOpen(false), onChoose(o.id))}
            >
              <span className="org-badge small" aria-hidden="true">
                {initials(o.name)}
              </span>
              <span className="switcher-text">
                <b>{o.name}</b>
                <small>{planName(o)}</small>
              </span>
              {o.id === org.id ? <Check size={16} aria-hidden="true" /> : null}
            </button>
          ))}
          <div className="popover-rule" />
          <button role="menuitem" type="button" onClick={() => (setOpen(false), setCreating(true))}>
            <Plus size={16} aria-hidden="true" />
            Create organisation
          </button>
        </div>
      ) : null}
      {creating ? <CreateOrganisation onClose={() => setCreating(false)} onCreated={onChoose} /> : null}
    </div>
  );
}

function planName(org: Organisation) {
  if (org.access.state !== "active") return "No access";
  if (org.access.starter) return "Starter · free";
  return org.access.tier?.name ?? org.access.tier?.id ?? "Access";
}

function CreateOrganisation({ onClose, onCreated }: { onClose: () => void; onCreated: (id: string) => void }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState("company");
  const [error, setError] = useState<unknown>(null);
  async function create(event: React.FormEvent) {
    event.preventDefault();
    try {
      const made = await api<{ id: string }>("/organisations", { method: "POST", body: { name, kind } });
      onCreated(made.id);
      location.assign("/console/access?new_team=1");
    } catch (e) {
      setError(e);
    }
  }
  return (
    <Dialog title="Create an organisation" onClose={onClose}>
      <form className="form" onSubmit={create}>
        <p className="fine">
          An organisation has its own plan, bill, members, keys, connected apps and shared monitors. It starts on Starter, with 1 seat; you can choose Small team, for up to 3 people, Team, for up to 5, or another plan next.
        </p>
        <div className="field">
          <label htmlFor="new-org-name">Organisation name</label>
          <input
            id="new-org-name"
            type="text"
            required
            maxLength={120}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="new-org-kind">Organisation type</label>
          <select id="new-org-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="company">Company / Law firm</option>
            <option value="academic">Academic</option>
            <option value="non_profit">Non-profit</option>
            <option value="government">Government</option>
            <option value="individual">Individual</option>
            <option value="other">Other</option>
          </select>
        </div>
        <Problem error={error} />
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" type="submit">
            Create organisation
          </button>
        </div>
      </form>
    </Dialog>
  );
}

// The account menu at the foot of the sidebar: your settings, the organisation's, and sign out.
// list: Settings itself, which a phone opens at its list of sections.
function AccountMenu({ me, org, onOpen }: { me: Me; org: Organisation; onOpen: (to: string, list: boolean) => void }) {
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
  const name = me.person.display_name ?? me.person.email;
  const item = (to: string, label: string, Icon: LucideIcon, list = false) => (
    <button role="menuitem" type="button" onClick={() => (setOpen(false), onOpen(to, list))}>
      <Icon size={16} aria-hidden="true" />
      {label}
    </button>
  );
  return (
    <div className="account" ref={ref}>
      {open ? (
        <div className="popover up" role="menu">
          <div className="popover-label">{me.person.email}</div>
          {item("/console/profile", "Settings", Settings, true)}
          <div className="popover-rule" />
          <div className="popover-label">{org.name}</div>
          {item("/console/members", "Members", Users)}
          {manages(org.role) ? item("/console/admin-keys", "Admin keys", KeySquare) : null}
          {item("/console/access", "Plan and limits", Gauge)}
          <div className="popover-rule" />
          <button role="menuitem" type="button" onClick={signOut}>
            <LogOut size={16} aria-hidden="true" />
            Sign out
          </button>
        </div>
      ) : null}
      <button
        className="account-button"
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        onClick={() => setOpen(!open)}
      >
        <span className="avatar" aria-hidden="true">
          {initials(name)}
        </span>
        <span className="switcher-text">
          <b>{name}</b>
          <small>{me.person.email}</small>
        </span>
        <ChevronsUpDown size={16} aria-hidden="true" />
      </button>
    </div>
  );
}

const SIGN_IN_ERRORS: Record<string, string> = {
  expired: "That sign-in took too long or was opened in another browser. Start again.",
  cancelled: "The sign-in was cancelled. Start again when you're ready.",
  method_not_supported: "Sign in with Google or an email code.",
  email_in_use: "An account already uses this email. Sign in the way you did before, then add this method under Security.",
  account_inactive: "This account is suspended or closed. Contact us if you think this is a mistake.",
  wrong_account: "That was a different account. Sign in with the one you were using.",
  unavailable: "Sign-in isn't available right now. Try again in a few minutes.",
  signed_out: "Your session ended. Sign in again.",
  sign_in_refused: "The sign-in couldn't be verified. Try again.",
  second_factor_required: "The second factor wasn't completed. Try again.",
  invalid: "Something was wrong with that sign-in link. Start again.",
};

// The last account used in this browser, for "Continue as …" (a convenience on the person's own
// device, as at Google and GitHub: name, email and how they signed in; never a secret).
type Remembered = { name: string; email: string; method?: "google" | "email" };
function recall(): Remembered | null {
  try {
    const raw = localStorage.getItem("oa_console_account");
    return raw ? (JSON.parse(raw) as Remembered) : null;
  } catch {
    return null;
  }
}
function remember(update: Partial<Remembered>) {
  try {
    localStorage.setItem("oa_console_account", JSON.stringify({ ...recall(), ...update }));
  } catch {
    /* storage unavailable: the sign-in page offers every method */
  }
}
function forget() {
  try {
    localStorage.removeItem("oa_console_account");
  } catch {
    /* nothing to forget */
  }
}

function SignIn() {
  const params = new URLSearchParams(location.search);
  const error = params.get("error");
  // Back to the console, or to the assistant: nowhere else.
  const asked = params.get("return_to") ?? "";
  const returnTo = asked === "/ask" || /^\/console(\/|\?|$)/.test(asked) ? asked : "/console";
  const deleted = params.get("deleted") === "1";
  // After deleting an account, this browser forgets it too.
  const [known, setKnown] = useState(() => (deleted ? (forget(), null) : recall()));
  useEffect(() => {
    // Still signed in (the console session lasts up to 30 days): go straight back in.
    if (error) return;
    fetch("/console/api/v1/me", { credentials: "same-origin" }).then(
      (r) => r.ok && location.replace(returnTo),
      () => undefined,
    );
  }, [error, returnTo]);
  const start = (method: string, hint?: string) =>
    `/console/auth/start?method=${method}&return_to=${encodeURIComponent(returnTo)}` +
    (hint ? `&login_hint=${encodeURIComponent(hint)}` : "");
  return (
    <div className="solo">
      <main className="solo-card" id="main" tabIndex={-1}>
        <Mark size={40} />
        <h1>{known?.email ? "Welcome back" : "Sign in to OpenAlvary"}</h1>
        <p className="fine">{returnTo === "/ask" ? "To ask questions of the published law." : "For API and MCP access."} Reading the corpus on the website needs no account.</p>
        {error ? (
          <div className="callout bad" role="alert">
            {SIGN_IN_ERRORS[error] ?? SIGN_IN_ERRORS.invalid}
          </div>
        ) : null}
        {deleted ? (
          <p className="callout" role="status">
            Your account was deleted and you're signed out. We've emailed you a confirmation.
          </p>
        ) : null}
        {known?.email && known.method ? (
          <>
            <a className="provider remembered" href={start(known.method, known.email)}>
              <span className="avatar" aria-hidden="true">
                {(known.name || known.email).slice(0, 1).toUpperCase()}
              </span>
              <span className="switcher-text">
                <b>Continue as {known.name || known.email}</b>
                <small>
                  {known.email} · {known.method === "google" ? "Google" : "email code"}
                </small>
              </span>
            </a>
            <button className="link" type="button" onClick={() => (forget(), setKnown(null))}>
              Use another account
            </button>
          </>
        ) : (
          <>
            <a className="provider" href={start("google")} onClick={() => remember({ method: "google" })}>
              <GoogleIcon />
              Continue with Google
            </a>
            <a className="provider" href={start("email")} onClick={() => remember({ method: "email" })}>
              Continue with email
            </a>
            <p className="fine">We email you a code. No password to remember.</p>
          </>
        )}
        <p className="fine">
          <External href="/">Read the corpus without signing in</External>
        </p>
        <p className="fine">
          By continuing you agree to the <External href="/terms">terms of service</External> and the{" "}
          <External href="/acceptable-use">acceptable use policy</External>, and confirm you have read the{" "}
          <External href="/privacy">privacy notice</External>.
        </p>
      </main>
    </div>
  );
}

// Whether the person came from the assistant's page and goes back to it.
const toAsk = () => new URLSearchParams(location.search).get("return_to") === "/ask";

function Welcome({ me, onDone }: { me: Me; onDone: () => void }) {
  const pending = new Set(me.policies.pending);
  const [name, setName] = useState(me.person.display_name ?? "");
  const [orgName, setOrgName] = useState(""); // blank: the person's name is used (submit)
  const [about, setAbout] = useState<About>(() => aboutOf(me));
  const [agree, setAgree] = useState({ terms: !pending.has("terms") && !pending.has("acceptable_use"), privacy: !pending.has("privacy") });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const firstTime = me.organisations.length === 0;
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (pending.size) await api("/me/policies", { method: "POST", body: { versions: me.policies.current } });
      if (firstTime)
        await api("/me/welcome", {
          method: "POST",
          body: {
            display_name: name,
            organisation_name: orgName.trim() || name,
            describes: about.describes || null,
            works_in: about.works_in || null,
          },
        });
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="solo">
      <main className="solo-card wide" id="main" tabIndex={-1}>
        <Mark size={40} />
        <h1>{firstTime ? "Welcome to OpenAlvary" : "Our terms have changed"}</h1>
        <p className="fine">
          {firstTime ? "A few details before you start. You can change them later." : "Review and accept them to continue."}
        </p>
        <form className="form" onSubmit={submit}>
          {firstTime ? (
            <>
              <div className="field">
                <label htmlFor="welcome-name">Full name</label>
                <input
                  id="welcome-name"
                  type="text"
                  autoComplete="name"
                  required
                  maxLength={100}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="welcome-org">Organisation name</label>
                <input
                  id="welcome-org"
                  type="text"
                  maxLength={120}
                  placeholder={name.trim() || "Your company"}
                  aria-describedby="welcome-org-hint"
                  value={orgName}
                  onChange={(e) => setOrgName(e.target.value)}
                />
                <small id="welcome-org-hint">
                  Your company, or leave it blank to use your own name. Access, keys and usage belong to an organisation;
                  rename it any time. Inviting colleagues needs a plan with more than one seat, such as Small team or Team.
                </small>
              </div>
              <AboutFields value={about} onChange={setAbout} />
            </>
          ) : null}
          <label className="choice">
            <input type="checkbox" required checked={agree.terms} onChange={(e) => setAgree({ ...agree, terms: e.target.checked })} />
            <span>
              I agree to the{" "}
              <External href="/terms">terms of service</External>{" "}
              and the{" "}
              <External href="/acceptable-use">acceptable use policy</External>
              .
              {me.policies.coming ? null : (
                <small>
                  They limit what you can claim from us. <External href="/terms#limits">Read the limits</External>
                </small>
              )}
            </span>
          </label>
          <label className="choice">
            <input type="checkbox" required checked={agree.privacy} onChange={(e) => setAgree({ ...agree, privacy: e.target.checked })} />
            <span>
              I have read the{" "}
              <External href="/privacy">privacy notice</External>
              .
            </span>
          </label>
          {me.policies.coming ? (
            <p className="fine">
              New terms take effect on {onDay(me.policies.coming.takes_effect)}, and limit what you can claim from us. We will
              ask you to accept them then. <External href={me.policies.coming.paths.terms}>Read the new terms</External>
            </p>
          ) : null}
          <Problem error={error} />
          <button className="btn wide" type="submit" disabled={busy}>
            {busy ? "Saving…" : toAsk() ? "Continue to your question" : "Continue to the console"}
          </button>
        </form>
      </main>
    </div>
  );
}

function GoogleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.6 5.4 2.7 13.3l7.9 6.1C12.5 13.6 17.8 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.1 24.6c0-1.6-.1-3.1-.4-4.6H24v9h12.4c-.5 2.9-2.2 5.3-4.6 6.9l7.4 5.7c4.3-4 6.9-9.9 6.9-17z" />
      <path fill="#FBBC05" d="M10.6 28.6c-.5-1.4-.8-3-.8-4.6s.3-3.2.8-4.6l-7.9-6.1C1 16.6 0 20.2 0 24s1 7.4 2.7 10.7l7.9-6.1z" />
      <path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.4-5.7c-2.1 1.4-4.8 2.3-8.5 2.3-6.2 0-11.5-4.1-13.4-9.9l-7.9 6.1C6.6 42.6 14.6 48 24 48z" />
    </svg>
  );
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <RootBoundary home="/console">
      <App />
    </RootBoundary>
  </React.StrictMode>,
);
