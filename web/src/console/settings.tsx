// Settings (owner, 2026-12-15): your account's and the organisation's settings in one dialog over the page
// you were on. Which section shows is the address's (route.ts). On a phone it fills the screen: the list of
// sections first, then one section with a way back to the list.

import React, { useEffect, useId, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Building2,
  Database,
  FileClock,
  KeySquare,
  ShieldCheck,
  SlidersHorizontal,
  User,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { AdminKeysPage } from "./admin-keys";
import { go } from "./api";
import { AuditLog, Heading, MembersPage, Profile, Security, Settings as General, type PageProps } from "./pages";
import { YourData } from "./privacy";
import { closeSettings, onLeaving, type SettingsPath } from "./route";
import { ThemeSettings } from "./theme";
import { Dialog, useModal } from "./ui";
import { DigestSettings } from "./watches";

// managers: shown to owners and admins only.
type Section = { to: SettingsPath; label: string; icon: LucideIcon; managers?: boolean };
const YOURS: Section[] = [
  { to: "/console/profile", label: "Profile", icon: User },
  { to: "/console/security", label: "Security", icon: ShieldCheck },
  { to: "/console/preferences", label: "Preferences", icon: SlidersHorizontal },
  { to: "/console/your-data", label: "Your data", icon: Database },
];
const ORGANISATIONS: Section[] = [
  { to: "/console/settings", label: "General", icon: Building2 },
  { to: "/console/members", label: "Members", icon: Users },
  { to: "/console/admin-keys", label: "Admin keys", icon: KeySquare, managers: true },
  { to: "/console/audit-log", label: "Audit log", icon: FileClock, managers: true },
];

export const SETTINGS_TITLES: Record<SettingsPath, string> = Object.fromEntries(
  [...YOURS, ...ORGANISATIONS].map((s) => [s.to, s.label]),
) as Record<SettingsPath, string>;

export const manages = (role: string) => role === "owner" || role === "admin";

// list: opened from the menu's Settings, so a phone shows the list of sections first.
export function SettingsDialog({ path, list, ...props }: PageProps & { path: SettingsPath; list: boolean }) {
  const { me, org, refresh } = props;
  const ref = useRef<HTMLDivElement>(null);
  const title = useId();
  const [listing, setListing] = useState(list);
  const [leaving, setLeaving] = useState<{ leave: () => void } | null>(null);
  useModal(ref, closeSettings, { focus: '.settings-nav a[aria-current="page"]', back: ".account-button" });
  useEffect(() => {
    onLeaving((leave) => setLeaving({ leave }));
    return () => onLeaving(null);
  }, []);
  // On a phone the list gives way to the section, and back: the control that had the focus is gone.
  useEffect(() => {
    const at = document.activeElement as HTMLElement | null;
    if (!at || !ref.current?.contains(at) || at.offsetParent === null) ref.current?.focus({ preventScroll: true });
  }, [path, listing]);

  const group = (label: string, sections: Section[]) => (
    <div className="settings-group">
      <div className="nav-group">{label}</div>
      {sections
        .filter((s) => !s.managers || manages(org.role))
        .map(({ to, label: name, icon: Icon }) => (
          <a
            key={to}
            href={to}
            aria-current={to === path ? "page" : undefined}
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey) return;
              e.preventDefault();
              setListing(false);
              go(to);
            }}
          >
            <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
            {name}
          </a>
        ))}
    </div>
  );

  const section = (() => {
    if (ORGANISATIONS.some((s) => s.to === path && s.managers) && !manages(org.role))
      return <Heading title={SETTINGS_TITLES[path]} description="Only owners and admins of this organisation see this." />;
    switch (path) {
      case "/console/profile":
        return <Profile me={me} refresh={refresh} />;
      case "/console/security":
        return <Security me={me} />;
      case "/console/preferences":
        return (
          <>
            <Heading title="Preferences" description="How the console looks to you, and when it emails you." />
            <ThemeSettings />
            <DigestSettings />
          </>
        );
      case "/console/your-data":
        return (
          <>
            <Heading title="Your data" description="Your copy of it, and deleting your account." />
            <YourData me={me} />
          </>
        );
      case "/console/settings":
        return <General {...props} />;
      case "/console/members":
        return <MembersPage {...props} />;
      case "/console/admin-keys":
        return <AdminKeysPage org={org} />;
      case "/console/audit-log":
        return <AuditLog {...props} />;
    }
  })();

  return (
    <div className="scrim settings-scrim" onMouseDown={(e) => e.target === e.currentTarget && closeSettings()}>
      <div
        className={"settings" + (listing ? " listing" : "")}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title}
        tabIndex={-1}
        ref={ref}
      >
        <div className="settings-head">
          <button className="icon-button settings-back" type="button" aria-label="All settings" onClick={() => setListing(true)}>
            <ArrowLeft size={19} aria-hidden="true" />
          </button>
          <b id={title}>Settings</b>
          <button className="icon-button" type="button" aria-label="Close settings" onClick={closeSettings}>
            <X size={19} aria-hidden="true" />
          </button>
        </div>
        <div className="settings-body">
          <nav className="nav settings-nav" aria-label="Settings">
            {group("Your account", YOURS)}
            {group(org.name, ORGANISATIONS)}
            <a
              className="settings-plan"
              href="/console/access"
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey) return;
                e.preventDefault();
                go("/console/access");
              }}
            >
              Plan and limits
              <ArrowRight size={16} aria-hidden="true" />
            </a>
          </nav>
          {/* Each section starts afresh, at its top. */}
          <div className="settings-pane" key={path}>
            {section}
          </div>
        </div>
        {leaving ? (
          <Dialog title="Leave without saving?" onClose={() => setLeaving(null)}>
            <p>You changed something here and haven't saved it.</p>
            <div className="dialog-actions">
              <button
                className="btn secondary"
                type="button"
                onClick={() => {
                  setLeaving(null);
                  leaving.leave();
                }}
              >
                Discard changes
              </button>
              <button className="btn" type="button" onClick={() => setLeaving(null)}>
                Keep editing
              </button>
            </div>
          </Dialog>
        ) : null}
      </div>
    </div>
  );
}
