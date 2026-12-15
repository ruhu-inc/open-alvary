// The console's addresses. Settings opens over the page you were on, but each of its sections keeps an
// address of its own (emails, the docs and the sign-in page link to them), so the address still decides
// what shows. Opening it adds one step to the browser's history and moving between its sections adds none,
// so Back closes it from any section.

export const SETTINGS_PATHS = [
  "/console/profile",
  "/console/security",
  "/console/preferences",
  "/console/your-data",
  "/console/settings",
  "/console/members",
  "/console/admin-keys",
  "/console/audit-log",
] as const;
export type SettingsPath = (typeof SETTINGS_PATHS)[number];

export const isSettings = (path: string): path is SettingsPath =>
  (SETTINGS_PATHS as readonly string[]).includes(path);

export const currentPath = () => location.pathname.replace(/\/$/, "") || "/console";

// over: the page settings was opened from, kept in the history entry so a reload shows the same page behind.
type Entry = { over?: string } | null;

// The page behind settings, when it was opened from one.
export function pageBehind(): string | null {
  const over = (history.state as Entry)?.over;
  return over ? new URL(over, location.origin).pathname.replace(/\/$/, "") || "/console" : null;
}

// ---------- unsaved changes ----------
// A settings form says when it holds changes; leaving it then asks first (settings.tsx shows the question).
let unsaved = false;
let ask: ((leave: () => void) => void) | null = null;

export function setUnsaved(value: boolean) {
  unsaved = value;
}
export function onLeaving(question: ((leave: () => void) => void) | null) {
  ask = question;
}
function leave(action: () => void) {
  const go = () => {
    unsaved = false;
    action();
  };
  if (unsaved && ask) ask(go);
  else go();
}

// The browser's own Back, with changes unsaved: settings is put back as it was and the question asked.
// True when it was.
export function heldBack(from: string, entry: unknown): boolean {
  if (!unsaved || !ask || !isSettings(from) || currentPath() === from) return false;
  history.pushState(entry, "", from);
  ask(() => {
    unsaved = false;
    history.back();
  });
  return true;
}

// ---------- moving ----------
const moved = () => window.dispatchEvent(new PopStateEvent("popstate"));

// Moves the console to another page, or opens a settings section, without reloading it.
export function go(to: string) {
  const from = currentPath();
  const target = new URL(to, location.origin).pathname;
  if (isSettings(from) && target === from) return;
  leave(() => {
    const entry = history.state as Entry;
    if (isSettings(target)) {
      if (isSettings(from)) history.replaceState(entry, "", to);
      else history.pushState({ over: location.pathname + location.search }, "", to);
      moved();
      return;
    }
    // From settings to a page: the page takes settings' place, so Back returns to where settings was opened.
    if (isSettings(from) && entry?.over) history.replaceState(null, "", to);
    else history.pushState(null, "", to);
    moved();
    window.scrollTo(0, 0);
  });
}

export function closeSettings() {
  leave(() => {
    if (pageBehind()) {
      history.back();
      return;
    }
    // Opened by its address (an email, the sign-in page): the dashboard is behind it.
    history.replaceState(null, "", "/console");
    moved();
  });
}
