// Shared catalogue of AI tools that connect to Open Alvary over MCP (or REST with an API key).
// Imported by /connect, /developers, /docs/ai-tools (at build time in Node and in the browser),
// and /console/* so host lists, setup commands and consent notes never drift across surfaces.

export type AiHostInstallStep = {
  label: string;
  command?: string;
  copyable?: boolean;
};

// What the Open Alvary side of a host check depends on. A check made against other protocol revisions,
// another permission or another way of signing in no longer supports a "verified" label (HOST-T3).
// tests/test_s3_m10a_hosts.py holds these to api/mcp.py and the sign-in service, so changing either
// there forces a change here, and every host not checked again stops being listed as verified.
export const CURRENT_CONTRACT = {
  protocols: "2026-07-28, 2025-06-18",
  scope: "corpus:read",
  // Every tool offered, with what a call must give. A host tried with a tool that is gone, or that now
  // asks for more, has to be tried again; a tool added since takes nothing away from it.
  tools: [
    "check_claim()",
    "check_currentness(items)",
    "get_anchor(anchor_id)",
    "get_change(event_id)",
    "get_coverage()",
    "get_legal_changes(source_id)",
    "get_relationships(source_id)",
    "get_source(source_id)",
    "list_changes()",
    "list_expressions(source_id)",
    "resolve_citation(citation)",
    "retrieve_evidence(query)",
    "search_catalogue(query)",
    "search_text(query)",
  ],
} as const;

// The tools offered when the four carried-over hosts were listed (commits cf8ce2c0 and 9eff1e16).
const TOOLS_WHEN_LISTED = CURRENT_CONTRACT.tools.filter((tool) => !tool.startsWith("get_legal_changes("));

// The proof behind one "verified" label (HOST-T3, expiry contract). Times are UTC, written with a Z.
export type HostVerification = {
  verifiedAt: string; // when the journey was last carried out on the host
  expiresAt: string; // the label lapses at this instant unless the journey is carried out again
  testedBuild: {
    host: string; // the host's own version, or "not recorded"
    protocols: string; // CURRENT_CONTRACT.protocols at the time
    server: string; // the Open Alvary commit the host was tried against
    tools: readonly string[]; // as CURRENT_CONTRACT.tools: the tools the host could call then
  };
  versions: string; // the host versions the claim is made for, or "not recorded"
  owner: string; // who keeps this claim true
  backup: string; // who does when the owner cannot, or "not named"
  authMode: AiHost["authMethod"];
  clientSurface: "web" | "desktop" | "cli" | "ide";
  scope: string;
  evidence: string; // where the proof is kept, with nothing private in it
};

export type AiHost = {
  id: string;
  name: string;
  summary: string;
  audience: "consumer" | "agent";
  status: "verified" | "developer_fallback" | "deferred";
  verification?: HostVerification;
  authMethod: "oauth_cimd" | "oauth_dcr" | "api_key";
  pluginRepoUrl?: string;
  consentNote: string;
  installSteps: AiHostInstallStep[];
};

export const PLUGIN_REPO_URL = "https://github.com/ruhu-inc/open-alvary-skills";
export const DEFAULT_MCP_URL = "https://api.open.alvary.ai/mcp";

// Node-safe for Vite build scripts (web/docs-files.ts), while keeping staging and localhost
// origin derivation in the browser matching web/src/console/pages.tsx.
export function mcpUrl(origin?: string): string {
  const resolved = origin ?? (typeof location !== "undefined" ? location.origin : "");
  if (!resolved) return DEFAULT_MCP_URL;
  try {
    const url = new URL(resolved);
    if (url.hostname === "open.alvary.ai") return DEFAULT_MCP_URL;
    return `${url.origin}/mcp`;
  } catch {
    return DEFAULT_MCP_URL;
  }
}

export function formatCommand(command: string, origin?: string): string {
  return command.replaceAll("{{mcpUrl}}", mcpUrl(origin));
}

// The four labels that existed before the expiry contract had no test record. They are carried over for
// 30 days from the day the contract landed (owner's default D3-6) and lapse then unless each journey is
// carried out again and recorded here with its own date, build and evidence.
const CARRIED_OVER_UNTIL = "2027-01-23T00:00:00Z";

export const AI_HOSTS: readonly AiHost[] = [
  {
    id: "claude",
    name: "Claude",
    summary: "Settings → Plugins → Browse plugins → Add custom connector, paste the MCP address, then sign in.",
    audience: "consumer",
    status: "verified",
    verification: {
      verifiedAt: "2026-11-26T18:06:34Z",
      expiresAt: CARRIED_OVER_UNTIL,
      testedBuild: { host: "not recorded", protocols: CURRENT_CONTRACT.protocols, server: "cf8ce2c0", tools: TOOLS_WHEN_LISTED },
      versions: "not recorded",
      owner: "Ruhu, Inc.",
      backup: "not named",
      authMode: "oauth_cimd",
      clientSurface: "web",
      scope: CURRENT_CONTRACT.scope,
      evidence: "git:cf8ce2c0 (the commit that listed it; no test record was kept)",
    },
    authMethod: "oauth_cimd",
    consentNote: "Shows Verified publisher on the Open Alvary approval page.",
    installSteps: [
      {
        label:
          "In Claude, open Settings → Plugins → Browse plugins (or Customize → Connectors / claude.ai/settings/connectors) and choose Add custom connector.",
      },
      { label: "Paste the Open Alvary MCP address and add it:", command: "{{mcpUrl}}", copyable: true },
      { label: "Choose Connect. Sign in to Open Alvary, pick your organisation, and approve." },
    ],
  },
  {
    id: "code",
    name: "Claude Code",
    summary: "Run claude mcp add with the MCP address, then authenticate via /mcp.",
    audience: "agent",
    status: "verified",
    verification: {
      verifiedAt: "2026-11-26T18:06:34Z",
      expiresAt: CARRIED_OVER_UNTIL,
      testedBuild: { host: "not recorded", protocols: CURRENT_CONTRACT.protocols, server: "cf8ce2c0", tools: TOOLS_WHEN_LISTED },
      versions: "not recorded",
      owner: "Ruhu, Inc.",
      backup: "not named",
      authMode: "oauth_cimd",
      clientSurface: "cli",
      scope: CURRENT_CONTRACT.scope,
      evidence: "git:cf8ce2c0 (the commit that listed it; no test record was kept)",
    },
    authMethod: "oauth_cimd",
    pluginRepoUrl: PLUGIN_REPO_URL,
    consentNote: "Shows Verified publisher with a local browser sign-in notice on the Open Alvary approval page.",
    installSteps: [
      {
        label: "Add the Open Alvary MCP server:",
        command: "claude mcp add --transport http open-alvary {{mcpUrl}}",
        copyable: true,
      },
      {
        label: "Run /mcp in Claude Code, choose open-alvary, and select Authenticate to approve in your browser.",
      },
    ],
  },
  {
    id: "codex",
    name: "Codex",
    summary: "Run codex mcp add with the MCP address, then sign in with codex mcp login.",
    audience: "agent",
    status: "verified",
    verification: {
      verifiedAt: "2026-11-26T18:06:34Z",
      expiresAt: CARRIED_OVER_UNTIL,
      testedBuild: { host: "not recorded", protocols: CURRENT_CONTRACT.protocols, server: "cf8ce2c0", tools: TOOLS_WHEN_LISTED },
      versions: "not recorded",
      owner: "Ruhu, Inc.",
      backup: "not named",
      authMode: "oauth_cimd",
      clientSurface: "cli",
      scope: CURRENT_CONTRACT.scope,
      evidence: "git:cf8ce2c0 (the commit that listed it; no test record was kept)",
    },
    authMethod: "oauth_cimd",
    pluginRepoUrl: PLUGIN_REPO_URL,
    consentNote: "Shows Verified publisher with a local browser sign-in notice on the Open Alvary approval page.",
    installSteps: [
      {
        label: "Add the Open Alvary MCP server:",
        command: "codex mcp add open-alvary --url {{mcpUrl}}",
        copyable: true,
      },
      {
        label: "Sign in and approve in the browser window that opens:",
        command: "codex mcp login open-alvary",
        copyable: true,
      },
    ],
  },
  {
    id: "antigravity",
    name: "Antigravity",
    summary: "Install the Open Alvary plugin with agy plugin install, then approve in your browser.",
    audience: "agent",
    status: "verified",
    verification: {
      verifiedAt: "2026-11-28T00:41:03Z",
      expiresAt: CARRIED_OVER_UNTIL,
      testedBuild: { host: "not recorded", protocols: CURRENT_CONTRACT.protocols, server: "9eff1e16", tools: TOOLS_WHEN_LISTED },
      versions: "not recorded",
      owner: "Ruhu, Inc.",
      backup: "not named",
      authMode: "oauth_cimd",
      clientSurface: "ide",
      scope: CURRENT_CONTRACT.scope,
      evidence: "git:9eff1e16 (the commit that listed it; no test record was kept)",
    },
    authMethod: "oauth_cimd",
    pluginRepoUrl: PLUGIN_REPO_URL,
    consentNote: "Shows Verified publisher on the Open Alvary approval page.",
    installSteps: [
      {
        label: "Install the Open Alvary plugin (MCP server and legal research skills):",
        command: "agy plugin install https://github.com/ruhu-inc/open-alvary-skills",
        copyable: true,
      },
      { label: "When Antigravity connects to Open Alvary, sign in, pick your organisation, and approve." },
    ],
  },
  {
    id: "chatgpt",
    name: "ChatGPT",
    summary: "Add the Open Alvary MCP address in ChatGPT connector settings once enabled.",
    audience: "consumer",
    status: "deferred",
    authMethod: "oauth_cimd",
    consentNote: "Deferred pending OAuth client verification.",
    installSteps: [
      { label: "Add a custom MCP connector using the Open Alvary address:", command: "{{mcpUrl}}", copyable: true },
      { label: "Sign in to Open Alvary, pick your organisation, and approve." },
    ],
  },
  {
    id: "cowork",
    name: "Claude Cowork",
    summary: "Connect Open Alvary in Claude Cowork once verified.",
    audience: "consumer",
    status: "deferred",
    authMethod: "oauth_cimd",
    pluginRepoUrl: PLUGIN_REPO_URL,
    consentNote: "Deferred pending verification in Claude Cowork.",
    installSteps: [
      { label: "Add the Open Alvary MCP address in Claude Cowork:", command: "{{mcpUrl}}", copyable: true },
      { label: "Sign in to Open Alvary, pick your organisation, and approve." },
    ],
  },
  {
    id: "gemini-cli",
    name: "Gemini CLI",
    summary: "Install the Open Alvary extension in Gemini CLI once verified.",
    audience: "agent",
    status: "deferred",
    authMethod: "oauth_cimd",
    pluginRepoUrl: PLUGIN_REPO_URL,
    consentNote: "Deferred pending Gemini CLI verification.",
    installSteps: [
      { label: "Add the Open Alvary MCP address in Gemini CLI:", command: "{{mcpUrl}}", copyable: true },
      { label: "Approve the connection in the browser window that opens." },
    ],
  },
  {
    id: "cursor",
    name: "Cursor",
    summary: "Add the Open Alvary MCP server in Cursor once verified.",
    audience: "agent",
    status: "deferred",
    authMethod: "oauth_dcr",
    pluginRepoUrl: PLUGIN_REPO_URL,
    consentNote: "Shows Unverified app when connecting through dynamic client registration.",
    installSteps: [
      { label: "Add the Open Alvary MCP address in Cursor MCP settings:", command: "{{mcpUrl}}", copyable: true },
      { label: "Approve the connection in the browser window that opens." },
    ],
  },
  {
    id: "rest",
    name: "Your own code",
    summary: "Create an API key under /console/keys and send it in the Authorization header.",
    audience: "agent",
    status: "developer_fallback",
    authMethod: "api_key",
    consentNote: "Uses an API key created in /console/keys rather than browser approval.",
    installSteps: [
      { label: "Create an API key in the console under API keys (/console/keys)." },
      {
        label: "Send Authorization: Bearer <key> to the REST API or this MCP address:",
        command: "{{mcpUrl}}",
        copyable: true,
      },
    ],
  },
];

const UTC_INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;
// Written as a UTC instant, and a real one: a day that does not exist (2027-02-31) is read by no
// engine the same way, so it is no date.
const realInstant = (value: string) => {
  if (!UTC_INSTANT.test(value)) return false;
  const at = new Date(value);
  return !Number.isNaN(at.getTime()) && at.toISOString().slice(0, 19) + "Z" === value;
};

// Why a host may not be shown as verified at `now`, or null when its proof holds. Anything missing,
// inconsistent, dated in the future, lapsed or made against another contract fails; nothing is assumed.
export function claimProblem(
  host: AiHost,
  now: Date = new Date(),
  contract: { protocols: string; scope: string; tools: readonly string[] } = CURRENT_CONTRACT,
): string | null {
  if (host.status !== "verified") return "not_claimed";
  const proof = host.verification;
  if (!proof) return "no_record";
  const build = proof.testedBuild;
  const texts = [proof.owner, proof.backup, proof.versions, proof.evidence, proof.scope, proof.clientSurface, proof.authMode];
  if (!build?.tools?.length || [build.host, build.protocols, build.server, ...texts].some((value) => !value || !value.trim()))
    return "incomplete_record";
  if (!realInstant(proof.verifiedAt) || !realInstant(proof.expiresAt)) return "invalid_date";
  const verified = Date.parse(proof.verifiedAt);
  const expires = Date.parse(proof.expiresAt);
  const at = now.getTime();
  if (Number.isNaN(verified) || Number.isNaN(expires) || Number.isNaN(at)) return "invalid_date";
  if (expires <= verified) return "inconsistent_dates";
  if (verified > at) return "dated_in_the_future";
  if (at >= expires) return "expired";
  if (proof.authMode !== host.authMethod) return "sign_in_changed";
  if (proof.scope !== contract.scope) return "permission_changed";
  if (build.protocols !== contract.protocols) return "build_changed";
  if (build.tools.some((tool) => !contract.tools.includes(tool))) return "tools_changed";
  return null;
}

// An old device clock cannot revive a proof already expired when the site was built.
// Elapsed time since navigation also survives a backwards change to the device clock.
declare const __HOST_BUILD_TIME__: number;
const buildTime = typeof __HOST_BUILD_TIME__ === "number" ? __HOST_BUILD_TIME__ : 0;
function displayTime(): Date {
  const elapsed = typeof performance === "undefined" ? 0 : performance.now();
  const opened = typeof performance === "undefined" ? 0 : performance.timeOrigin;
  return new Date(Math.max(Date.now(), Math.max(buildTime, opened) + elapsed));
}

export function verifiedHosts(now: Date = displayTime()): AiHost[] {
  return AI_HOSTS.filter((host) => claimProblem(host, now) === null);
}

// The day a host's label lapses, as "23 January 2027", for the guides that are built ahead of time.
export function lapsesOn(host: AiHost): string {
  const at = new Date(host.verification?.expiresAt ?? "");
  if (Number.isNaN(at.getTime())) return "";
  return at.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
}

export function hostListText(
  hosts: readonly AiHost[] = verifiedHosts(),
  conjunction: "and" | "or" = "and",
): string {
  const names = hosts.map((host) => host.name);
  // With no host listed as verified the sentences still read: "connect an AI app", "AI apps don't need one".
  if (!names.length) return conjunction === "or" ? "an AI app" : "AI apps";
  if (names.length === 1) return names[0];
  if (names.length === 2) return `${names[0]} ${conjunction} ${names[1]}`;
  return `${names.slice(0, -1).join(", ")} ${conjunction} ${names[names.length - 1]}`;
}
