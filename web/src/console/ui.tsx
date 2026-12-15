// Shared pieces of the console: the mark, status pills, refusals with a way forward, dialogs and
// copy fields.

import React, { useEffect, useId, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import { ApiError, STEP_UP, stepUpUrl } from "./api";

export function Mark({ size = 28 }: { size?: number }) {
  // The site's outlined mark (web/brand/mark.py); the heavier line below 36px.
  const heavy = size < 36;
  return (
    <svg className="mark" width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" focusable="false">
      <g fill="none" stroke="currentColor" strokeWidth={heavy ? 3.2 : 2.2}>
        {(heavy
          ? [
              "32,7.77 20.23,32.85 32,40.42 43.77,32.85",
              "17.78,38.09 27.86,44.31 9.48,55.78",
              "46.22,38.09 54.52,55.78 36.14,44.31",
            ]
          : [
              "32,6.59 19.59,33.04 32,41.01 44.41,33.04",
              "17.56,37.37 28.81,44.31 8.31,57.1",
              "46.44,37.37 55.69,57.1 35.19,44.31",
            ]
        ).map((points) => (
          <polygon key={points} points={points} />
        ))}
      </g>
    </svg>
  );
}

export function Pill({ tone, children }: { tone?: "good" | "warn" | "bad"; children: React.ReactNode }) {
  return <span className={"pill" + (tone ? " " + tone : "")}>{children}</span>;
}

export function accessLabel(state: string): [string, "good" | "warn" | "bad" | undefined] {
  switch (state) {
    case "active":
      return ["Access active", "good"];
    case "lapsed":
    case "ended":
      return ["Access ended", "bad"];
    case "revoked":
      return ["Access revoked", "bad"];
    default:
      return ["No access yet", undefined];
  }
}

export const ROLE_NAMES: Record<string, string> = {
  owner: "Owner",
  admin: "Admin",
  developer: "Member",
  viewer: "Viewer",
};

export const ROLE_HELP: Record<string, string> = {
  owner: "Manages billing, plans, members, and organisation deletion",
  admin: "Manages members, service keys, webhooks, and audit logs",
  developer: "Creates personal API keys, connects MCP apps, and uses shared monitors",
  viewer: "Read-only access to the organisation, usage, and shared monitor inbox",
};

// A refusal, said plainly, with the step that fixes it when there is one.
export function Problem({ error, onDismiss }: { error: unknown; onDismiss?: () => void }) {
  if (!error) return null;
  const e = error instanceof ApiError ? error : new ApiError(0, "unknown", "Something went wrong. Try again.");
  if (STEP_UP.has(e.code)) {
    const second = e.code === "second_factor_required";
    return (
      <div className="callout" role="alert">
        <p>
          {second
            ? "Confirm with your second factor. You'll come straight back here."
            : "For your security, sign in again to confirm it's you. You'll come straight back here."}
        </p>
        <a className="btn" href={stepUpUrl(e.code)}>
          {second ? "Continue with second factor" : "Sign in again"}
        </a>
      </div>
    );
  }
  return (
    <div className="callout bad" role="alert">
      <p>
        {e.message}
        {e.requestId ? <span className="fine"> Reference {e.requestId}.</span> : null}
      </p>
      {onDismiss ? (
        <button className="link" type="button" onClick={onDismiss}>
          Dismiss
        </button>
      ) : null}
    </div>
  );
}

// What every dialog needs of the keyboard: focus moves in when it opens and back when it closes, Tab stays
// inside, Escape closes. With a dialog open over another (a confirmation in Settings), only the top one answers.
export function useModal(
  ref: React.RefObject<HTMLElement | null>,
  onClose: () => void,
  { closable = true, focus, back }: { closable?: boolean; focus: string; back?: string },
) {
  const latest = useRef({ onClose, closable });
  latest.current = { onClose, closable };
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>(focus)?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !ref.current || ref.current.querySelector('[role="dialog"]')) return;
      if (event.key === "Escape" && latest.current.closable) {
        event.preventDefault();
        latest.current.onClose();
      }
      // Tab and Shift+Tab go round the dialog's own controls, never to the page behind it.
      if (event.key !== "Tab") return;
      const controls = Array.from(
        ref.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((el) => el.offsetParent !== null || el === document.activeElement);
      if (!controls.length) return;
      const first = controls[0];
      const last = controls[controls.length - 1];
      const inside = ref.current.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("keydown", key);
      // Opened from a menu that has closed since: the menu's own button (back) takes the focus.
      if (opener && opener !== document.body && opener.isConnected) opener.focus({ preventScroll: true });
      else if (back) document.querySelector<HTMLElement>(back)?.focus({ preventScroll: true });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}

export function Dialog({
  title,
  onClose,
  children,
  closable = true,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
  closable?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const id = useId();
  useModal(ref, onClose, { closable, focus: "input, select, textarea, button" });
  return (
    <div className="scrim">
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby={id} ref={ref}>
        <h2 id={id}>{title}</h2>
        {children}
      </div>
    </div>
  );
}

export function CopyField({ value, label, onCopied }: { value: string; label: string; onCopied?: () => void }) {
  const [state, setState] = useState<"idle" | "copied" | "select">("idle");
  const ref = useRef<HTMLElement>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
      onCopied?.();
    } catch {
      // No clipboard access: select the text so the person can copy it themselves.
      const range = document.createRange();
      if (ref.current) {
        range.selectNodeContents(ref.current);
        const selection = window.getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
      }
      setState("select");
    }
  }
  return (
    <div className="copyline">
      <code className="code" ref={ref} aria-label={label} dir="ltr">
        {value}
      </code>
      <button className="btn secondary" type="button" aria-label={`Copy ${label}`} onClick={copy}>
        {state === "copied" ? "Copied" : "Copy"}
      </button>
      <span className="sr-status" role="status" aria-live="polite">
        {state === "copied" ? "Copied to the clipboard." : state === "select" ? "Selected. Press Ctrl+C or ⌘C to copy." : ""}
      </span>
    </div>
  );
}

export function when(value: string | null | undefined, withTime = false): string {
  if (!value) return "—";
  const date = new Date(value);
  return date.toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    ...(withTime ? { hour: "2-digit", minute: "2-digit", timeZone: "UTC", timeZoneName: "short" } : {}),
  });
}

export function ago(value: string | null | undefined): string {
  if (!value) return "Never";
  const seconds = (Date.now() - new Date(value).getTime()) / 1000;
  if (seconds < 90) return "Just now";
  if (seconds < 3600) return `${Math.round(seconds / 60)} minutes ago`;
  if (seconds < 86400 * 2) return `${Math.round(seconds / 3600)} hours ago`;
  return when(value);
}

export function number(value: number): string {
  return value.toLocaleString("en-GB");
}

// What load() gives for these deps. A reload keeps the data on screen while it runs; data loaded for other
// deps (another organisation) is never returned, so nothing shows or saves one organisation's details as
// another's.
export function useAsync<T>(load: () => Promise<T>, deps: unknown[]) {
  const key = JSON.stringify(deps);
  const [state, setState] = useState<{ data?: T; error?: unknown; loading: boolean; key?: string }>({
    loading: true,
  });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, loading: true }));
    load().then(
      (data) => live && setState({ data, loading: false, key }),
      (error) => live && setState({ error, loading: false, key }),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version]);
  const current = state.key === key;
  return {
    data: current ? state.data : undefined,
    error: current ? state.error : undefined,
    loading: state.loading || !current,
    reload: () => setVersion((v) => v + 1),
  };
}

export function Loading() {
  return (
    <p className="fine" role="status">
      Loading…
    </p>
  );
}

// A link that leaves the console: a new tab, marked so people know before they click.
export function External({
  href,
  children,
  className,
  icon = true,
}: {
  href: string;
  children: React.ReactNode;
  className?: string;
  icon?: boolean;
}) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className}>
      {children}
      {icon ? <ExternalLink size={13} strokeWidth={1.8} className="ext-icon" aria-hidden="true" /> : null}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  );
}

// How a key is shown everywhere: its prefix and public ID start, then its last four characters.
export function maskedKey(id: string, lastFour?: string) {
  return `oa_live_${id.replace(/^key_/, "").slice(0, 6)}…${lastFour ?? ""}`;
}

// Countries by their English names, from ISO 3166-1 codes (the organisation's optional country).
const CODES =
  "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW";
export const COUNTRIES: [string, string][] = (() => {
  let names: Intl.DisplayNames | null = null;
  try {
    names = new Intl.DisplayNames(["en"], { type: "region" });
  } catch {
    names = null;
  }
  return CODES.split(" ")
    .map((code): [string, string] => [code, names?.of(code) ?? code])
    .sort((a, b) => a[1].localeCompare(b[1]));
})();
