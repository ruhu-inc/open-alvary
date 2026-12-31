// The console API (/console/api/v1): same-origin JSON with the session cookie and CSRF token.
// Refusals carry a stable code; the sign-in ones become a way back in rather than an error.

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public requestId?: string,
  ) {
    super(message);
  }
}

let csrf = "";
export function setCsrf(token: string) {
  csrf = token;
}

export async function api<T = unknown>(
  path: string,
  options: { method?: string; body?: unknown; revision?: number } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  let response: Response;
  try {
    response = await fetch("/console/api/v1" + path, {
      method,
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(method !== "GET" ? { "X-CSRF-Token": csrf } : {}),
        // The revision this change was made from: one made meanwhile by someone else is not overwritten.
        ...(options.revision !== undefined ? { "If-Match": `"${options.revision}"` } : {}),
      },
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "network", "We couldn't reach OpenAlvary. Check your connection and try again.");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = data?.error ?? {};
    if (error.code === "credential_required") {
      location.assign(signInUrl());
    }
    throw new ApiError(
      response.status,
      error.code ?? "unknown",
      error.message ?? "Something went wrong. Try again.",
      error.request_id,
    );
  }
  return data as T;
}

// A POST that answers a file (an export): saved by the browser under the server's file name.
export async function download(path: string): Promise<void> {
  let response: Response;
  try {
    response = await fetch("/console/api/v1" + path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf },
    });
  } catch {
    throw new ApiError(0, "network", "We couldn't reach OpenAlvary. Check your connection and try again.");
  }
  if (!response.ok) {
    const error = (await response.json().catch(() => ({})))?.error ?? {};
    throw new ApiError(response.status, error.code ?? "unknown", error.message ?? "The export failed. Try again.");
  }
  const name = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? "open-alvary.json";
  const url = URL.createObjectURL(await response.blob());
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export { go } from "./route";

// Ends the console's session, then the sign-in provider's (its logout page comes back to the sign-in page),
// so the next person on this computer is not offered the account.
export async function signOut() {
  let next = "/console/sign-in";
  try {
    const response = await fetch("/console/auth/sign-out", {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf },
    });
    const answer = response.ok ? await response.json() : null;
    if (typeof answer?.next === "string" && /^(https:\/\/|\/console\/)/.test(answer.next)) next = answer.next;
  } catch {
    // Unreachable: the sign-in page, as before.
  }
  try {
    sessionStorage.removeItem("oa_ask");
    sessionStorage.removeItem("oa_ask_now");
    localStorage.removeItem("oa_ask_organisation");
  } catch {
    // Browser storage is optional.
  }
  location.assign(next);
}

export function here(): string {
  return location.pathname + location.search;
}

export function signInUrl(): string {
  return "/console/sign-in?return_to=" + encodeURIComponent(here());
}

// A fresh sign-in or second factor at the identity provider, coming back to the same place.
export function stepUpUrl(code: string, returnTo = here()): string {
  const purpose = code === "second_factor_required" ? "second_factor" : "reauthenticate";
  return `/console/auth/start?purpose=${purpose}&return_to=${encodeURIComponent(returnTo)}`;
}

export const STEP_UP = new Set(["second_factor_required", "reauthentication_required"]);

// What the person typed before stepping out to the provider, restored when they come back.
export function saveDraft(key: string, value: unknown) {
  try {
    sessionStorage.setItem("oa_draft_" + key, JSON.stringify(value));
  } catch {
    /* storage unavailable: the person retypes */
  }
}
// Read without removing: a render React discards and restarts must find the draft again.
export function peekDraft<T>(key: string): T | null {
  try {
    const raw = sessionStorage.getItem("oa_draft_" + key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}
export function clearDraft(key: string) {
  try {
    sessionStorage.removeItem("oa_draft_" + key);
  } catch {
    /* nothing to clear */
  }
}

export type Access = {
  state: "none" | "active" | "lapsed" | "revoked" | "ended" | "scheduled";
  entitlement?: string | null;
  starter?: boolean; // the free starter tier every organisation holds when it has nothing else
  tier?: { id: string; name?: string; includes: string[]; allowance: Record<string, number> };
  scope?: { all?: boolean; jurisdictions?: string[] };
  chosen?: boolean; // Starter: false while it reads the plan's default jurisdiction, not one an owner chose
  ends_at?: string | null;
};
export type Organisation = {
  id: string;
  name: string;
  kind: string;
  country: string | null;
  website: string | null;
  state: string;
  personal: boolean;
  role: "owner" | "admin" | "developer" | "viewer";
  access: Access;
  revision?: number;
  counts?: { members: number; pending_invitations: number };
  // Seats (teams-and-seats §5): members now, the plan's limit, and the grace while over it.
  seats?: { active: number; limit: number; over_limit: boolean; grace_until: string | null };
};
export type Me = {
  person: {
    id: string;
    email: string;
    display_name: string | null;
    describes: string | null; // what best describes them, if they chose to say (about.tsx)
    works_in: string | null; // the country they mainly work in, if they chose to say
    second_factor: string;
    created_at: string;
  };
  policies: {
    pending: string[];
    current: Record<string, string>;
    paths: Record<string, string>;
    // The published version not yet in force, if there is one.
    coming?: { version: string; takes_effect: string; paths: Record<string, string> } | null;
  };
  organisations: Organisation[];
  invitations: { id: string; role: string; expires_at: string; organisation: string }[];
  csrf: string;
  fresh_until: string;
  second_factor_until: string | null;
  dev_login: boolean;
};
