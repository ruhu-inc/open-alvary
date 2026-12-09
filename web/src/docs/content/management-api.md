---
title: Management API
description: Manage an organisation's projects, keys and connected apps from your own tools, with an admin key.
---

The management API lets your own tools do what the console's **Projects**, **API keys** and **Connected apps** pages do. For example, a deployment script can make a project and a service key for each new environment, or a security tool can revoke a leaked key the moment it is found.

It needs an **admin key**, which belongs to the organisation. An admin key can't read the law: send an API key to read it.

## Admin keys

An owner makes admin keys in the console, under **Admin keys**, confirming with their second factor. The secret is shown once and starts `oa_admin_`.

- An organisation can have up to 5 admin keys working at once. Each lasts at most 90 days.
- Owners and admins see the organisation's admin keys and can revoke any of them. It stops working at its next request.
- An admin key belongs to the organisation, not to the owner who made it: it keeps working if they leave.
- Everything an admin key does is recorded in the organisation's audit log under its name. Keys it makes show "Admin key: *its name*" as their creator.
- An admin key can't invite people, change anyone's role in the organisation, change the plan or billing, make personal keys, connect apps or make other admin keys.

Keep admin keys in a secret store, as you would a password. If one leaks, revoke it in the console.

## Calling the API

Send the admin key as a bearer token. Every route is under the organisation's ID, which the console shows on the **Admin keys** page.

```bash
curl https://api.open.alvary.ai/api/v1/organisations/$ORGANISATION/projects \
  -H "Authorization: Bearer $OPEN_ALVARY_ADMIN_KEY"
```

An admin key works only for its own organisation. Any other organisation's ID is answered `404 not_found`.

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/api/v1/organisations/{id}` | The organisation: name, kind, state and plan |
| GET | `/api/v1/organisations/{id}/members` | Its members: names and roles, to add them to projects (no email addresses) |
| GET | `/api/v1/organisations/{id}/projects` | Its projects, with their limits and restrictions |
| POST | `/api/v1/organisations/{id}/projects` | Make a project: `{"name": "Production"}` |
| PATCH | `/api/v1/organisations/{id}/projects/{project}` | Rename it: `{"name": …, "revision": …}` |
| POST | `/api/v1/organisations/{id}/projects/{project}/archive` | Archive it: `{"revision": …}`. Its keys and apps stop at once |
| PUT | `/api/v1/organisations/{id}/projects/{project}/limits` | Set its own limits: `{"caps": {…}, "revision": …}` |
| PUT | `/api/v1/organisations/{id}/projects/{project}/restrictions` | Set its restrictions: `{"restrictions": {…}, "revision": …}` |
| GET | `/api/v1/organisations/{id}/projects/{project}/members` | Who has a role in it |
| PUT | `/api/v1/organisations/{id}/projects/{project}/members/{member}` | Add a member or change their role: `{"role": "developer"}` |
| DELETE | `/api/v1/organisations/{id}/projects/{project}/members/{member}` | Remove them from the project |
| GET | `/api/v1/organisations/{id}/keys?project=…` | The API keys, never their secrets |
| POST | `/api/v1/organisations/{id}/keys` | Make a service key: `{"name": …, "project_id": …, "days": 90}`. Optional `classes` and `networks`, as in the console |
| POST | `/api/v1/organisations/{id}/keys/{key}/rotate` | Rotate a key: `{"overlap_hours": 24}` (0 to 24) |
| POST | `/api/v1/organisations/{id}/keys/{key}/revoke` | Revoke a key |
| GET | `/api/v1/organisations/{id}/clients?project=…` | Connected apps |
| POST | `/api/v1/organisations/{id}/clients/{grant}/revoke` | Revoke a connected app |
| GET | `/api/v1/organisations/{id}/usage?days=30&project=…` | Requests and data by day, project and kind |

A new key's secret is in the answer to the request that made it, and nowhere else. Changes to a project send the `revision` you read, so two tools can't overwrite each other: a stale one is answered `409 revision_conflict`. Limits and restrictions follow the same rules as in the console (see [Projects](/docs/authentication#projects)).

## Errors

Errors are JSON in the console's shape, `{"error": {"code", "message", "request_id"}}`, not the problem details of the REST API.

| Status | Code | Meaning |
| --- | --- | --- |
| 401 | `credential_required` | No admin key was sent |
| 401 | `invalid_credentials` | The admin key is wrong, revoked or expired |
| 403 | `admin_key_required` | An API key was sent; managing needs an admin key |
| 403 | `organisation_inactive` | The organisation is suspended or deleted |
| 403 | `role_forbidden` | An admin key can't do this, such as making a personal key |
| 404 | `not_found` | No such organisation for this key, or no such project, key or app |
| 429 | `too_many_failed_keys` | Too many wrong keys from your network: wait a minute (`Retry-After`) |

An admin key sent to the API that reads the law is refused with [`admin_key_not_for_reading`](/docs/errors#admin_key_not_for_reading).
