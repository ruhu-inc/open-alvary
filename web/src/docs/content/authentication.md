---
title: Authentication
description: API keys, connected apps, roles and the second factor.
---

Every request to the REST API and the MCP server carries a credential in the `Authorization` header:

```http
Authorization: Bearer <credential>
```

The credential is either an **API key**, for your own code, or an **access token** that an AI tool gets when you connect it. Both read the same published corpus, within your organisation's plan, and share its limits. Neither can change anything: the API is read-only.

Four things need no credential: the change feed at `https://open.alvary.ai/api/changes`, the [plans](/docs/api/list-plans), the [quota policy](/docs/api/get-quota-policy) and the [OpenAPI document](https://api.open.alvary.ai/api/v1/openapi.json).

## API keys

Create keys in the console under **API keys** ([pictures](/docs/console#keys)). A key looks like `oa_live_` followed by its ID and a secret, and is shown once, when you create it.

| | Personal | Shared, for servers |
|---|---|---|
| For | Your own scripts and experiments | Production servers and scheduled jobs |
| Who can create one | Owners, admins and members | Owners, admins, and a project's admins in that project |
| When the person leaves | Stops working | Keeps working; it belongs to the organisation |
| How many | 10 per person per organisation | 20 per organisation |

Every key expires: after 90 days unless you choose otherwise, and after at most 365. The console shows when each key was last used. Your code can read its own key's expiry from [Get the calling key](/docs/api/get-key) (`GET /api/v1/key`): `expires_at`, whether a rotation has `replaced` it, and your organisation's plan and jurisdictions, never the secret. A server can check it once a day and warn well before `expires_at`.

- **Rotate** a key to replace it. The new key has the old one's name, type and lifetime: a key made for 90 days is replaced by one that lasts 90 days from now. The old key keeps working for an overlap of at most 24 hours, or until its own expiry if that comes sooner, so you can switch over; the console marks it **Replaced**. Rotation is never refused because you have as many keys as allowed: the new key takes the old one's place, and a replaced key isn't counted. A replaced key can't be rotated again: that answers `409` with the code `already_rotated`, so rotate or revoke its replacement. Rotating the replacement during the overlap stops the old key at once.
- **Revoke** a key to stop it at once.
- If your organisation's access ends, its keys are kept and refused with [`entitlement_lapsed`](/docs/errors#entitlement_lapsed) until access is renewed.

## Projects

Projects divide an organisation's keys, connected apps and usage, for example one for production and one for testing. The plan, the bill, the members and the limits stay with the organisation. Every organisation has a **Default** project; keys and apps go there unless you choose another.

- Owners and admins create and archive projects under **Projects** in the console, and a project's admins rename it. An organisation can have up to 100 active projects. Each has an ID that starts `prj_`.
- A key belongs to the project it was made in, and a rotation keeps it there. To use a key in another project, create a new key there. [Get the calling key](/docs/api/get-key) names a key's project (`project_id`, `project_name`).
- When you approve an AI tool, you choose its project as well as its organisation.
- Choose a project in the console's switcher to see only its keys, apps and usage, or **All projects** to see them all. **Usage** can be downloaded as a CSV file.
- **Project roles.** Owners and admins of the organisation are **project admins** of every project. In the default project, everyone else has their organisation role. Any other project is open only to those a project admin adds, as:
  - **Project admin**: renames the project, adds and removes its members, makes shared keys, and revokes any key or app in it.
  - **Developer**: makes personal keys and connects apps in the project.
  - **Viewer**: sees the project's keys (never their secrets) and usage.

  Someone who isn't in a project doesn't see it, and their keys and apps there stop working. Removing someone from a project, or making them its viewer, revokes their own keys and apps in it; its shared keys stay. If an admin of the organisation becomes a developer, their keys in projects they weren't added to pause, and work again if they're added.
- **Limits.** A project's admins can give it limits of its own under **Limits**: requests a minute, burst, requests at once and data a day. Each is at most the plan's, and they apply as well as the organisation's, never instead: every project's limits may add up to more than the plan. The default project can have them too. A refusal by a project's own limit says so ([`rate_limited`](/docs/errors#rate_limited) with `"limit": "project"`), and the [rate-limit headers](/docs/plans#pace-yourself) show it. If the plan is lowered below a project's limit, the plan's applies.
- **Restrictions.** A project's admins can also narrow what its keys and apps may do, under **Restrictions**: the kinds of request (REST API, MCP, bulk releases), the jurisdictions (requests about others are refused with [`outside_project`](/docs/errors#outside_project), not answered at the Starter rate), not naming withdrawn records to AI tools, and a smaller largest part returned. None can give more than the plan. A refused kind of request is [`project_class_excluded`](/docs/errors#project_class_excluded), and AI tools can only be connected to projects that allow MCP.
- **Archiving** a project stops all its keys and connected apps at their next request. Their usage stays in your reports. An archived project can't be used again, and the default project can't be archived (rename it instead). Archiving asks for a sign-in within the last 10 minutes, and a second factor where one is needed.

### Restricting a key

When you create a key you can restrict it to **REST API only** or **MCP only**, and to up to 10 networks it may be used from (addresses or ranges such as `203.0.113.0/24`). A request of the other kind is refused with [`key_class_excluded`](/docs/errors#key_class_excluded), and one from elsewhere with [`network_not_allowed`](/docs/errors#network_not_allowed). A key's restrictions are kept when it is rotated and can't be widened: create a new key instead. [Get the calling key](/docs/api/get-key) shows them (`classes`, `networks`).

### Managing an organisation from your own tools

An owner can make **admin keys** (`oa_admin_…`) for the [management API](/docs/management-api), which manages projects, their members, service keys and connected apps. An admin key can't read the law.

### Keeping keys safe

- Keep keys in environment variables or a secret store, never in source code.
- Send keys only in the `Authorization` header. A key in the address is refused with [`credential_not_accepted`](/docs/errors#credential_not_accepted), because addresses are kept in browser history, proxies and your own logs.
- Never use a key in a web page. The API's data routes don't allow calls from other websites (no CORS), so a key in browser code wouldn't work anyway; call the API from your server.
- Revoke a key you think was exposed, and create a new one.

## Privacy of your requests

What you send the API and MCP, such as search words, questions, citations and the records you ask for, is used only to answer that request. The API and MCP keep no request logs, and an error never records what was sent. Your organisation's usage counts requests and bytes per key or app, never what they asked. On the website, request logs never keep an address's query string, such as the words of a search, and every answer sends `Referrer-Policy: strict-origin-when-cross-origin`, so a page's full address never reaches the sites it links to.

Even so, send only what a search needs, and leave out names or other details that identify a client: ask about the law, not the case. The [acceptable use policy](/acceptable-use) asks this too. The [privacy notice](/privacy) says what else is kept, and for how long.

## Connected apps

AI tools such as Claude, Claude Code, Codex and Antigravity don't use keys. When you add Open Alvary to one, it sends you to sign in and approve it for one of your organisations; it then holds an access token for that organisation only. See [Connect AI tools](/docs/ai-tools).

Owners, admins and members can connect apps. **Connected apps** in the console lists them; disconnecting one stops it at its next request. An app connects to one of your organisations, and one of its projects, at a time: approving it for another organisation or project moves it there, and its earlier connection ends. An app can only read the corpus (the scope `corpus:read`). It can't see your keys, change anything or act for another organisation.

### For tool builders

The API and the MCP server follow the MCP authorization specification, built on OAuth 2.1. A request without a credential is answered `401` with a `WWW-Authenticate` header naming the resource's metadata:

```http
WWW-Authenticate: Bearer resource_metadata="https://api.open.alvary.ai/.well-known/oauth-protected-resource/mcp", scope="corpus:read"
```

That document names the authorisation server; tokens must be issued for the exact resource, `https://api.open.alvary.ai/mcp` or `https://api.open.alvary.ai/api/v1`, with the scope `corpus:read`. Tokens for one resource are refused by the other.

## Roles

Each person has a role in each organisation they belong to.

| Role | Can |
|---|---|
| Owner | Everything an admin can, plus request plans, end access, transfer ownership and delete the organisation |
| Admin | Invite and remove members, create, rename and archive projects, create shared keys, revoke any key or app, read the audit log |
| Member | Create personal keys and connect apps |
| Viewer | See the organisation's access and usage |

Invite people under **Members** ([pictures](/docs/console#members)).

## Second factor

Owners and admins of an organisation with a paid or approved plan, and a project's admins there for the project's shared keys, confirm a second factor (Touch ID, a security key or an authenticator app) before creating keys, connecting apps and other sensitive changes. On the free Starter plan it's recommended.

- **Creating or rotating a key** never asks you to sign in again. Where a second factor is needed, it is asked once in your session.
- **Changing a member's role, removing a member, transferring ownership, ending access, archiving a project, exporting or deleting the organisation**, and adding a webhook endpoint or rotating its secret, ask for a sign-in within the last 10 minutes, and, where a second factor is needed, one within the same 10 minutes. Downloading or deleting your own data, and removing a sign-in method, ask for a recent sign-in too. Set one up under **Security and profile** in the console ([pictures](/docs/console#security)); keep the recovery code it shows.
