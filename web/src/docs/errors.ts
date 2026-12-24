// What each error code means (MAC-06). Every refusal from the API, MCP, the change feed and the
// website's data carries a problem type https://open.alvary.ai/docs/errors#<code>; each code has
// an anchor on the errors page, which is generated from this list.

export const CODES: [number, string, string][] = [
  [
    400,
    "invalid_input",
    "The request is malformed: an unknown parameter, a value out of range, or a parameter sent twice. `detail` names the parameter.",
  ],
  [
    400,
    "beyond_bounds",
    "The request goes past a bound of the interface, such as a page after the 25th or a 501st result.",
  ],
  [
    400,
    "credential_not_accepted",
    "A key or token was sent where none is taken (the website's own data), or in the address instead of the Authorization header. Use /api/v1 with the key in the header.",
  ],
  [
    400,
    "invalid_filter",
    "A change feed filter is not valid: an unknown change type, too many values or a keyword query over 200 characters.",
  ],
  [400, "unsupported_filter", "The change feed cannot filter by this yet."],
  [
    400,
    "unsupported_protocol_version",
    "The AI tools address does not speak the MCP revision named in MCP-Protocol-Version. It speaks 2026-07-28 and 2025-06-18 (and takes 2025-03-26 as the older one).",
  ],
  [
    400,
    "unsupported_method_for_version",
    "The method does not exist in the MCP revision the request names: under 2026-07-28 use server/discover, not initialize.",
  ],
  [
    400,
    "header_mismatch",
    "Under MCP 2026-07-28 the MCP-Protocol-Version, Mcp-Method and Mcp-Name headers must say what the request body says. Send the same method, tool name and revision in both.",
  ],
  [
    400,
    "invalid_meta",
    "Under MCP 2026-07-28 params._meta must carry the protocol revision and the client's capabilities. `message` names what is missing.",
  ],
  [
    400,
    "notifications_unsupported",
    "The AI tools address keeps no session, so under MCP 2026-07-28 it takes no notifications. Send requests only.",
  ],
  [
    400,
    "quote_too_short",
    "Check a claim needs more words to match: the quote, or one of its pieces around an omission, is too short. Quote more of the passage.",
  ],
  [
    400,
    "quote_too_spread",
    "The pieces of a quote with omissions lie too far apart in the published text to be one quotation. Check each piece on its own.",
  ],
  [
    400,
    "invalid_cursor",
    "The cursor or resume token is not valid, or was issued for other filters or another page size.",
  ],
  [401, "credential_required", "No key or token was sent. The WWW-Authenticate header says where to get one."],
  [
    401,
    "invalid_credentials",
    "The key or token is unknown, revoked or expired, or was issued for another resource. Create a new key in the console.",
  ],
  [403, "insufficient_scope", "The token does not include corpus:read. Connect the app again."],
  [
    403,
    "entitlement_required",
    "The organisation has no access, or its access does not include what was asked for, such as bulk releases with full text. Ask for access in the console; bulk releases are granted by agreement.",
  ],
  [
    403,
    "entitlement_lapsed",
    "The organisation's access ended or was revoked. Its keys are kept and work again when access is renewed.",
  ],
  [
    403,
    "jurisdiction_not_included",
    "On Starter, the request is about a jurisdiction other than your plan's one: an owner changes it in the console, under Plan and limits. On a paid plan, a bulk release file's jurisdiction is outside the plan; any other request outside a paid plan's jurisdictions is answered at the Starter rate.",
  ],
  [
    403,
    "outside_project",
    "The request is about a jurisdiction the key's project leaves out. A project admin changes the project's jurisdictions in the console, under Projects. It is refused, not answered at the Starter rate.",
  ],
  [
    403,
    "project_class_excluded",
    "The key's project doesn't allow this kind of request (REST, MCP or bulk releases). A project admin changes it under Projects.",
  ],
  [
    403,
    "key_class_excluded",
    "The key was created for another kind of request (REST only or MCP only). Use a key that allows this one; a key's restrictions can't be widened.",
  ],
  [
    403,
    "network_not_allowed",
    "The key can only be used from the networks it was created for, and this request came from elsewhere. Use it from one of them, or create a key for this network.",
  ],
  [
    403,
    "admin_key_not_for_reading",
    "An admin key was sent to the API that reads the law. Admin keys only manage an organisation, through the management API; use an API key to read.",
  ],
  [
    403,
    "admin_key_required",
    "An API key was sent to the management API. Managing an organisation's projects and keys needs an admin key, which an owner makes in the console under Admin keys.",
  ],
  [403, "account_inactive", "The person's account is suspended or closed."],
  [403, "organisation_suspended", "The organisation is suspended."],
  [
    403,
    "seat_limit_exceeded",
    "The organisation has more members than its plan allows. An owner changes the plan or removes members in the console.",
  ],
  [
    403,
    "host_not_allowed",
    "The AI tools address was reached under a host name it does not answer to. Use https://api.open.alvary.ai/mcp.",
  ],
  [
    403,
    "origin_not_allowed",
    "A web page on another site called the AI tools address from the browser. Call it from your server or from an AI app, not from a page.",
  ],
  [403, "wrong_address", "The request did not come through open.alvary.ai or api.open.alvary.ai. Use those addresses."],
  [404, "unavailable", "There is no such record or change, or it is not public."],
  [404, "method_not_found", "The AI tools address has no such MCP method. It answers discovery or initialisation, ping, tools/list and tools/call."],
  [
    404,
    "not_found_route",
    "There is no route at this address: a mistyped path, or one the API doesn't have. A missing record is `unavailable` instead. Check the path against the API reference.",
  ],
  [
    409,
    "stale_cursor",
    "The cursor expired (after 15 minutes), or what it continued has changed. On the change feed, continue from your last resume token. On a record's links, start again from the first page.",
  ],
  [
    409,
    "feed_reset",
    "The change feed was reset. Take a new start=now token, reconcile from a current release, then replay from that token.",
  ],
  [
    410,
    "gone",
    "The anonymous API has closed. Use /api/v1 with a key or a connected app; the change feed stays open at /api/changes.",
  ],
  [
    410,
    "withdrawn",
    "The release file, record or text was withdrawn and is no longer served: stop serving any copy you hold. A record or text answers this only to a keyed caller, when it was public and was withdrawn because its rights record changed or lapsed or its approval was withdrawn; withdrawn for a confidential reason, or never public, it answers unavailable, as one that never existed does.",
  ],
  [410, "replay_window_expired", "Changes after this position are no longer kept. Reconcile from a current release."],
  [413, "result_too_large", "The answer is too large for one response."],
  [413, "request_too_large", "The request body is larger than this address accepts. Send less at once."],
  [
    429,
    "rate_limited",
    "An allowance is used up for now: requests a minute, requests at once, or data a day, the organisation's or the key's project's own (then the body has \"limit\": \"project\" and its project_id). Retry-After says when to try again. Outside a paid plan's jurisdictions, requests run at the Starter rate.",
  ],
  [
    503,
    "temporarily_unavailable",
    "Access cannot be checked right now, so the request is refused rather than let through. Try again after Retry-After.",
  ],
  [503, "capacity_exhausted", "The service is at capacity for now. Try again after Retry-After."],
];

// The console's own refusals that these pages mention. They answer the console, not the API, and carry
// no problem type; they are listed so a code you meet there has a meaning here.
export const CONSOLE_CODES: [number, string, string][] = [
  [401, "reauthentication_required", "The action needs a sign-in within the last 10 minutes. Sign in again, then repeat it."],
  [
    403,
    "second_factor_required",
    "The second factor was not completed when you set it up or used it. Try again.",
  ],
  [
    409,
    "already_rotated",
    "This key has already been replaced, so it can't be rotated again. Rotate or revoke its replacement.",
  ],
  [
    409,
    "limit_reached",
    "Something your plan or account allows is used up: keys of this kind, monitors, members and invitations, or organisations. Revoke or delete one, or change your plan.",
  ],
];

const STATUS_NAMES: Record<number, string> = {
  400: "Bad request",
  401: "Unauthorised",
  403: "Forbidden",
  404: "Not found",
  409: "Conflict",
  410: "Gone",
  413: "Too large",
  429: "Too many requests",
  503: "Unavailable",
};

export function errorsMarkdown(): string {
  const statuses = [...new Set(CODES.map(([status]) => status))];
  return [
    "Every refusal is a problem document ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457)) with the HTTP status, a `code` and a `type` that links here. Branch on `code`, never on the wording of `detail`.",
    "```json\n" +
      JSON.stringify(
        {
          type: "https://open.alvary.ai/docs/errors#rate_limited",
          title: "Request refused",
          status: 429,
          detail: "Too many requests. Wait for the time in Retry-After.",
          code: "rate_limited",
          retryable: true,
          request_id: "3f1c9a2e7b4d4f0e",
          retry_after_seconds: 12,
        },
        null,
        2,
      ) +
      "\n```",
    "`retryable` says whether the same request may succeed later; when it is true, wait for `Retry-After` (seconds) before trying again. Quote `request_id` when you write to us about a request. MCP gives the same codes: a refusal before a tool runs in the JSON-RPC error's `data.code`, and a tool that ran and failed in its result's `structuredContent.code` (see [MCP tools](/docs/api/mcp)).",
    ...statuses.flatMap((status) => [
      `## ${status} ${STATUS_NAMES[status] ?? ""}`.trimEnd(),
      ...CODES.filter(([s]) => s === status).flatMap(([, code, meaning]) => [`### \`${code}\` {#${code}}`, meaning]),
    ]),
    "## In the console",
    "The console answers its own refusals with a code too. These are the ones these pages mention:",
    ...CONSOLE_CODES.flatMap(([status, code, meaning]) => [`### \`${code}\` {#${code}}`, `\`${status}\`. ${meaning}`]),
  ].join("\n\n");
}
