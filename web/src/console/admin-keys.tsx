// Admin keys (projects plan 6.9, phase 8): an organisation's keys for the management API. Owners make them
// (no extra check since 2026-12-09); owners and admins see and revoke them. They manage projects, their
// members, service keys and connected apps, and read usage; they never read the law.
import React, { useState } from "react";
import { Plus } from "lucide-react";
import { api, type Organisation } from "./api";
import { CopyField, Dialog, Loading, Pill, Problem, useAsync, when } from "./ui";

type AdminKey = {
  id: string;
  name: string;
  last_four: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  created_by: string | null;
  state: "active" | "expired" | "revoked";
};
type NewAdminKey = {
  id: string;
  name: string;
  secret: string;
  expires_at: string;
};

const API_ORIGIN = location.hostname === "open.alvary.ai" ? "https://api.open.alvary.ai" : location.origin;
const MAX = 5;

export function AdminKeysPage({ org }: { org: Organisation }) {
  const owner = org.role === "owner";
  const list = useAsync(() => api<{ admin_keys: AdminKey[] }>(`/organisations/${org.id}/admin-keys`), [org.id]);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<NewAdminKey | null>(null);
  const [revoking, setRevoking] = useState<AdminKey | null>(null);
  const [deleting, setDeleting] = useState<AdminKey | null>(null);
  const keys = list.data?.admin_keys ?? [];
  const working = keys.filter((k) => k.state === "active").length;
  return (
    <>
      <div className="page-head">
        <div className="page-title">
          <h1>Admin keys</h1>
          <p className="lede">
            Admin keys let your own tools manage this organisation through the management API: create projects, add
            people to them, make and revoke service keys, revoke connected apps and read usage. They can't read the law,
            invite people or change the plan. Keep them in a secret store.
          </p>
        </div>
        {owner ? (
          <div className="row">
            <button className="btn" type="button" disabled={working >= MAX} onClick={() => setCreating(true)}>
              <Plus size={16} aria-hidden="true" />
              Create admin key
            </button>
          </div>
        ) : null}
      </div>
      {list.loading && !list.data ? <Loading /> : null}
      <Problem error={list.error} />
      {keys.length ? (
        <div className="table-wrap keys-table">
          <table>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Key</th>
                <th scope="col">Created by</th>
                <th scope="col">Created</th>
                <th scope="col">Expires</th>
                <th scope="col">Last used</th>
                <th scope="col">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id} className={k.state === "active" ? "" : "dim"}>
                  <td className="key-name">{k.name}</td>
                  <td data-label="Key">
                    <code>oa_admin_…{k.last_four}</code>
                  </td>
                  <td data-label="Created by">{k.created_by ?? "—"}</td>
                  <td data-label="Created">{when(k.created_at)}</td>
                  <td data-label="Expires">
                    {k.state === "revoked" ? (
                      <Pill tone="bad">Revoked</Pill>
                    ) : k.state === "expired" ? (
                      <Pill tone="warn">Expired</Pill>
                    ) : (
                      when(k.expires_at)
                    )}
                  </td>
                  <td data-label="Last used">{k.last_used_at ? when(k.last_used_at, true) : "Never"}</td>
                  <td className="actions">
                    <div className="row">
                      {k.state === "active" ? (
                        <button className="link danger" type="button" onClick={() => setRevoking(k)}>
                          Revoke
                        </button>
                      ) : null}
                      <button className="link danger" type="button" onClick={() => setDeleting(k)}>
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : list.data ? (
        <div className="empty">
          <p>No admin keys yet.</p>
          <p className="fine">
            {owner ? `You can have up to ${MAX} at once, each for up to 90 days.` : "Owners create admin keys."}
          </p>
        </div>
      ) : null}
      <div className="card">
        <h3>Using an admin key</h3>
        <p className="fine">
          Send it as a bearer token to <code className="wrap">/api/v1/organisations/&lt;organisation ID&gt;/…</code>.
          What it does is recorded in the organisation's audit log under the key's name.
        </p>
        <CopyField value={org.id} label="organisation ID" />
        <div className="code wrap" dir="ltr">
          {`curl ${API_ORIGIN}/api/v1/organisations/${org.id}/projects \\\n  -H "Authorization: Bearer $OPEN_ALVARY_ADMIN_KEY"`}
        </div>
        <p className="fine">
          <a href="/docs/management-api" target="_blank" rel="noreferrer">
            Management API reference
          </a>
        </p>
      </div>
      {creating ? (
        <CreateAdminKey
          org={org}
          onClose={() => setCreating(false)}
          onCreated={(made) => {
            setCreating(false);
            setCreated(made);
            list.reload();
          }}
        />
      ) : null}
      {created ? <RevealAdminKey created={created} onClose={() => setCreated(null)} /> : null}
      {revoking ? (
        <RevokeAdminKey
          org={org}
          adminKey={revoking}
          onClose={() => setRevoking(null)}
          onRevoked={() => {
            setRevoking(null);
            list.reload();
          }}
        />
      ) : null}
      {deleting ? (
        <RevokeAdminKey
          org={org}
          adminKey={deleting}
          remove
          onClose={() => setDeleting(null)}
          onRevoked={() => {
            setDeleting(null);
            list.reload();
          }}
        />
      ) : null}
    </>
  );
}

function CreateAdminKey({
  org,
  onClose,
  onCreated,
}: {
  org: Organisation;
  onClose: () => void;
  onCreated: (made: NewAdminKey) => void;
}) {
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onCreated(
        await api<NewAdminKey>(`/organisations/${org.id}/admin-keys`, {
          method: "POST",
          body: { name, days },
        }),
      );
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="Create an admin key" onClose={onClose}>
      <form className="form" onSubmit={submit}>
        <div className="field">
          <label htmlFor="admin-key-name">Name</label>
          <input
            id="admin-key-name"
            type="text"
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
          />
          <small>Its name shows in the audit log beside everything it does.</small>
        </div>
        <div className="field">
          <label htmlFor="admin-key-days">Expires</label>
          <select id="admin-key-days" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>In 7 days</option>
            <option value={30}>In 30 days</option>
            <option value={90}>In 90 days</option>
          </select>
          <small>Admin keys last 90 days at most.</small>
        </div>
        <Problem error={error} />
        <div className="dialog-actions">
          <button className="btn secondary" type="button" onClick={onClose}>
            Cancel
          </button>
          <button className="btn" type="submit" disabled={busy || !name.trim()}>
            {busy ? "Creating…" : "Create admin key"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function RevealAdminKey({ created, onClose }: { created: NewAdminKey; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const [warn, setWarn] = useState(false);
  function done() {
    if (!copied && !warn) {
      setWarn(true);
      return;
    }
    onClose();
  }
  return (
    <Dialog title="Copy your admin key now" onClose={done} closable={false}>
      <p>
        This is the only time it's shown. It can manage this organisation's projects and keys, so store it in your
        secret store, never in code.
      </p>
      <CopyField value={created.secret} label="Your new admin key" onCopied={() => setCopied(true)} />
      {warn ? (
        <div className="callout" role="alert">
          You haven't copied the key. Once closed, it can't be shown again; you would need to create a new one.
        </div>
      ) : null}
      <div className="dialog-actions">
        {warn ? (
          <button className="btn secondary" type="button" onClick={onClose}>
            Close without copying
          </button>
        ) : null}
        <button className="btn" type="button" onClick={done}>
          I've stored it
        </button>
      </div>
    </Dialog>
  );
}

// Revoke, or with remove, Delete (owner, 2026-12-14): a working key is revoked first, then leaves the list.
function RevokeAdminKey({
  org,
  adminKey,
  remove = false,
  onClose,
  onRevoked,
}: {
  org: Organisation;
  adminKey: AdminKey;
  remove?: boolean;
  onClose: () => void;
  onRevoked: () => void;
}) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function revoke() {
    setBusy(true);
    setError(null);
    try {
      if (remove) await api(`/organisations/${org.id}/admin-keys/${adminKey.id}`, { method: "DELETE" });
      else await api(`/organisations/${org.id}/admin-keys/${adminKey.id}/revoke`, { method: "POST" });
      onRevoked();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title={`${remove ? "Delete" : "Revoke"} ${adminKey.name}?`} onClose={onClose}>
      <p>
        {remove && adminKey.state !== "active"
          ? "It's removed from this list."
          : remove
            ? "It stops working at once and is removed from this list."
            : "It stops working at once."}{" "}
        Keys it made and changes it made stay as they are. This can't be undone.
      </p>
      <Problem error={error} />
      <div className="dialog-actions">
        <button className="btn secondary" type="button" onClick={onClose}>
          Cancel
        </button>
        <button className="btn danger" type="button" disabled={busy} onClick={revoke}>
          {busy ? (remove ? "Deleting…" : "Revoking…") : remove ? "Delete admin key" : "Revoke admin key"}
        </button>
      </div>
    </Dialog>
  );
}
