---
title: Console guide
description: Every page of the console, step by step, with pictures.
---

The console at [open.alvary.ai/console](/console) is where you get access, create API keys, connect AI tools such as Claude, and follow changes with monitors. The pictures show a made-up organisation, Kigali Legal Lab; the numbers in them match the steps beside each picture. Select a picture to see it full size.

## Sign in {#sign-in}

Open [the console](/console). There is no separate sign-up: the first time you sign in, your account is made.

- {1} **Continue with Google** if you have a Google account, or
- {2} **Continue with email**: we send a code to your address and you type it in.

![The console's sign-in page, with Continue with Google and Continue with email](/guide/sign-in.webp)

The first time, the console asks for a few details before you start.

- {1} Your full name, as colleagues will see it.
- {2} A name for your organisation, such as your company's. Leave it blank to use your own name. Access, keys and usage belong to an organisation; this one is yours, and you can rename it or invite colleagues later.
- {3} Agree to the [terms of service](/terms) and [acceptable use policy](/acceptable-use), and confirm you have read the [privacy notice](/privacy).
- {4} **Continue to the console**.

What best describes you, and the country you mainly work in, are optional. They are shown only as totals, never by name.

![The welcome form: full name, organisation name, two optional questions, two agreement boxes and Continue to the console](/guide/welcome.webp)

The dashboard is the starting point. It shows your plan, today's requests and what is in use.

- {1} **Create an API key** to call the API from your own code ([below](#keys)).
- {2} **Connect {{ai-hosts:or}}** to ask questions over the corpus from an AI tool ([below](#apps)).
- {3} **Read the docs**: these pages.

![The dashboard: three cards to create an API key, connect an AI tool, and read the docs](/guide/dashboard.webp)

While your plan has a free seat, owners and admins also see **Invite people** here.

Settings, your organisation's members and its plan are under your name.

- {1} Choose your name at the bottom left of the console.
- {2} **Settings** has your profile, security and preferences, and your organisation's settings. The menu also goes straight to **Members**, **Admin keys** (owners and admins) and **Plan and limits**, and has **Sign out**.

![The menu under your name: Settings, Members, Admin keys, Plan and limits, and Sign out](/guide/account-menu.webp)

## Choose a plan {#plan}

Every new organisation starts on **Starter**: free, with no card, and ready at once. It reads the law of one jurisdiction of your choice through the REST API and MCP, at 60 requests a minute. A jurisdiction is the country whose law you want to read, with its states and local law; it is not where you are based. It is Nigeria to begin with; an owner can change it with **Change jurisdiction** on this page, once a month. The other plans raise the limits and add jurisdictions ([compare plans](/docs/plans)).

Choose your name at the bottom left of the console, then **Plan and limits**.

- {1} Your current plan and its limits.
- {2} **Monthly** or **Yearly** prices.
- {3} **Upgrade** or **Request upgrade** on Pro, Small team or Team. For Enterprise, choose **Contact us**.

![Plan and limits: the current plan, Starter, and cards for Pro, Small team, Team and Enterprise](/guide/plans.webp)

**Upgrade** is there when paying online is open. Choose your jurisdictions, and monthly or yearly; read the price and the [paid plan terms](/plan-terms); then pay on Stripe's page, by card or another way it shows. Your receipt comes from Link, Stripe's service, and your bank statement shows LINK.COM* OPENALVARY. The plan starts once the payment is confirmed. **Manage billing** then has your invoices, your card, changing plan and cancelling. Only owners can do this.

When you change plan, a larger plan, or yearly billing, starts at once: we take the price of the days left on your current plan off the new one. If they are worth more than its first payment, the rest pays for your next renewals. A smaller plan, or going from yearly to monthly on the same plan, starts when the period you paid for ends.

Until paying online is open, **Request upgrade** opens a form that asks how you will use the corpus. Only owners can request a plan.

- {1} What you are building. Don't include confidential client or case details.
- {2} The jurisdictions you need most. Pro includes 1 of your choice, Small team 3 and Team 5; other jurisdictions still answer, at the Starter rate.
- {3} Roughly how many requests a day you expect.
- {4} **Send request**.

![The upgrade request form: how you will use it, jurisdiction, expected requests a day and Send request](/guide/plan-request.webp)

Your request shows as **Being reviewed**, and we reply by email. You can withdraw the request while it is open.

![The plan page with the request for Pro marked Being reviewed](/guide/plan-requested.webp)

## Create an API key {#keys}

A key lets your code call the REST API and MCP. {{ai-hosts:and}} don't need one: they sign in themselves ([below](#apps)).

> Note: A second factor protects your sign-in. Set one up under [Security](#security); it's recommended for owners and admins above all.

- {1} Open **API keys** and choose **Create key**.

![The API keys page with no keys yet and the Create key button](/guide/keys-empty.webp)

- {1} A name, so you can tell keys apart later.
- {2} **Personal** for your own scripts: it stops working if you leave the organisation or the project. **Shared, for servers** belongs to the organisation and survives people leaving (owners and admins).
- {3} When it expires. A key can read the published corpus within the organisation's access; nothing else.
- {4} **Create key**.

![The Create an API key form: name, type, expiry and Create key](/guide/key-create.webp)

- {1} **Copy** the key. This is the only time it is shown: store it in a password manager or your server's secret store. (The key in this picture is an example, not a real one.)
- {2} **I've stored it** closes the window.

![The new key, an example value, with a Copy button, a sample request and I've stored it](/guide/key-created.webp)

Then make your first request, with the key in the Authorization header ([Quickstart](/docs/quickstart)):

```bash
export OPEN_ALVARY_KEY="oa_live_..."
curl "https://api.open.alvary.ai/api/v1/search?q=constitution" \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

The list shows each key's visible part, its type, who made it, when it was made, when it expires and when it was last used. The menu (**⋯**) on each key has **Rotate**, **Revoke** and **Delete**. **Rotate** gives a new key in its place, even when you have as many keys as allowed. The old one keeps working for 24 hours, marked **Replaced**, and isn't counted meanwhile. **Revoke** stops a key at once. **Delete** takes a key off the list; one that still works is revoked first.

![The API keys list with two personal keys, and the menu on one of them open with Rotate, Revoke and Delete](/guide/keys-list.webp)

## Connect an AI tool {#apps}

AI tools that speak MCP sign in with your OpenAlvary account and read the corpus for one organisation. You approve each one, and can disconnect it any time. Open **Connected apps** and choose **Connect an app**.

![The Connected apps page with no apps yet and the Connect an app button](/guide/apps.webp)

### Claude

- {1} Choose the tab for your tool.
- {2} Copy the address, `https://api.open.alvary.ai/mcp`.

In Claude, open **Settings → Plugins → Browse plugins** (or **Customize → Connectors**), choose **Add custom connector**, paste the address and add it. Then choose **Connect**: Claude sends you to OpenAlvary to sign in and approve.

![Connect an app, Claude tab: the steps and the MCP address with a Copy button](/guide/connect-claude.webp)

### Claude Code

Add the server, then run `/mcp` in Claude Code, choose **open-alvary** and **Authenticate**. Your browser opens to approve.

```bash
claude mcp add --transport http open-alvary https://api.open.alvary.ai/mcp
```

![The Claude Code tab: the command to add the server and how to authenticate](/guide/connect-code.webp)

### Codex

Add the server and sign in; approve in the browser window that opens.

```bash
codex mcp add open-alvary --url https://api.open.alvary.ai/mcp
codex mcp login open-alvary
```

### Other tools

Other MCP clients that sign in with OAuth use the same address. Clients that take a header instead can send an API key as `Authorization: Bearer`. More in [Connect AI tools](/docs/ai-tools).

### Approve

The tool sends you to this page. The badge says who published it: **Verified publisher** means we have checked who makes the app; be careful with an **Unverified app** you didn't start yourself.

- {1} Choose the organisation it acts for.
- {2} **Approve**. You go back to the tool, and it can now search and read the corpus.

![The approval page: Claude wants to connect, a Verified publisher badge, the organisation and Approve](/guide/consent.webp)

Connected apps lists every app with who connected it, when, and when it was last used. **Disconnect** stops it at its next request; remove it in the app too, so it stops asking you to sign in.

![Connected apps listing Claude, a verified publisher, with Disconnect](/guide/apps-list.webp)

## Monitor changes {#monitor}

A monitor watches for changes to the records you care about: laws added, catalogue records corrected, texts published, records withdrawn, and reviewed memberships of regional bodies and suspensions from them. Matches arrive in an inbox in the console, and by email if you choose. Open **Monitor** and choose **New monitor**.

![The Monitor page before any monitor exists, with New monitor](/guide/monitor-empty.webp)

- {1} A name, such as "Nigeria: new and corrected laws".
- {2} Countries to follow. A country includes its states and local law.
- {3} Kinds of change: **Added**, **Corrected**, **Text published**, **Legal effect**, **Withdrawn**, **Coverage**, **Membership**, **Suspension** and **Rights**. (**Treatment** is closed: no new change of that kind is made, so a new monitor is not offered it.)
- {4} Optionally, a keyword from the title, citation or change summary.
- {5} Email: **No email, inbox only**, a **Weekly digest**, or a **Daily digest** on every plan except Starter. On Small team and above you can also share a monitor with your organisation.
- {6} **Create monitor**.

![The New monitor form with country, authority, series, change types, reviewed references, keyword and email options](/guide/monitor-new.webp)

Leave countries empty to follow every country, or kinds empty to follow every kind in that list, but choose at least one country, record, authority, series, kind or keyword: a monitor with none is refused. A monitor keeps the kinds it was saved with: a kind OpenAlvary adds later is not added to it, and you edit the monitor to add one.

**Add several** makes several monitors in one go. Tick a country as a whole, or the authorities or the series (gazettes and official journals) you want from it: each tick becomes a monitor of its own, so "this country or that authority" is two ticks. **Review** then lists exactly the monitors that would be created, leaves out any you already have, and says how many of your plan's monitors that takes and how many are left. Nothing is created until you choose **Create**, and then all of them are, or none if they do not all fit. Afterwards each is an ordinary monitor: rename, edit, pause or delete it on its own. Nothing changes them later, so an authority that appears in the list afterwards is not added for you. A change that several of your monitors match is shown once in the Inbox and in the email, with the names of the monitors that matched.

**Reviewed references** is a choice of its own under the kinds, and is off unless you tick it. With it, the monitor also tells you when a reviewer confirms that another public record cites a matching record. It says that one record refers to another, never how a court treated it. These arrive in the Inbox and in the monitor's email; the preview says so before you save. A webhook receives them only if you allow it for that monitor on the **Webhooks** page: next to the endpoint, **Reviewed references** shows whether they are sent, and **Change** opens the choice. The permission is for that monitor and that address as they are. Editing the monitor, changing the endpoint's address or detaching the monitor ends it, and you are asked again.

A monitor tells you about changes after it starts. To check your choices first, **Preview recent changes** shows what it would have matched recently.

![Preview recent changes listing a corrected catalogue record](/guide/monitor-preview.webp)

Matches arrive in the **Inbox**, newest first, with the kind of change, the date and the monitor that matched. Each links to the record; a record withdrawn because its rights record changed is shown by its ID only, with no link. Under each match is why it matched, such as its country or your keyword. Dates are in UTC, and also in the time zone of your email settings where that differs. **Monitor** and **Unread only** narrow the list, **Show older matches** goes further back (matches are kept for 400 days), and **Mark all read** clears the count. **Your monitors** lists your monitors to edit, pause or delete. The page also shows how many monitors your plan allows.

An empty inbox says why it is empty: nothing matched, your monitors are paused, or matching is running late. It also says when an email to you could not be sent.

![The Monitor inbox with one new match: a corrected record](/guide/monitor-inbox.webp)

**Pause** stops a monitor. When you **Resume** it, choose whether it continues from now or is also matched with what it missed, the last 7 days at most.

You can also start from any record on this website:

- {1} Choose **Monitor this record**, below the record's title and status. The console opens a new monitor for that record.

![A record page, the Investments and Securities Act, 2025, with Monitor this record under its title and status](/guide/record-monitor.webp)

Choose when digests arrive in **Email digests**: choose your name at the bottom left, then **Settings**, then **Preferences**.

- {1} Turn digest emails on or off. Matches always stay in your inbox. You can also ask for a short email when nothing matched, so that silence is never mistaken for a missed email.
- {2} Your time zone, the time of day, and the day for weekly digests.
- {3} **Save**.

![Preferences in Settings: the theme, and email digests with send digest emails, time zone, time, weekly day and Save](/guide/monitor-digest.webp)

Every digest email has a link to stop it, without signing in.

An email is extra: your inbox is the full record of your matches. If we can't tell whether an email reached you, we don't send it again, so that you never get it twice. The inbox says so, and holds everything that email covered.

## Webhooks {#webhooks}

On every plan except Starter, webhooks send your monitors' matches to your own HTTPS endpoint as they happen, signed so you can check each one came from OpenAlvary. Create a monitor first, then open **Webhooks** and choose **Add endpoint**. The [webhooks guide](/docs/webhooks) has the code to receive them.

![The Webhooks page with no endpoints and Add endpoint](/guide/webhooks-empty.webp)

- {1} Your endpoint's address: HTTPS on port 443, reachable from the internet. Add a description if you like, and choose the monitors it receives.
- {2} **Add endpoint**.

![The Add a webhook endpoint form: endpoint URL, description, monitors and Add endpoint](/guide/webhooks-add.webp)

Copy the signing secret: it is shown only once (the one here is an example). We then send your endpoint a challenge. To answer it, reply to that first POST, of type `endpoint.verification`, with a 2xx status and the body `{"challenge": "<the challenge>"}`. If your endpoint wasn't ready, choose **Verify** later to try again.

![The endpoint's signing secret, an example value, and how to verify the endpoint](/guide/webhooks-secret.webp)

Each endpoint has **Verify**, **Send test**, **Deliveries** (what was sent and how it answered), **Rotate secret** and **Delete**. **How to receive deliveries** on the page has sample code.

![An endpoint not yet verified, with Verify, Send test, Deliveries, Rotate secret and Delete](/guide/webhooks-list.webp)

## Usage {#usage}

**Usage** counts the requests of all your organisation's keys and apps, per day (UTC): requests and data sent today, requests refused in the last 30 days, a daily chart, and today's requests by key or app. Limits are shared by every key and app in the organisation. Choose a project in the switcher under your organisation to see only its usage, and **Download CSV** for the last 30 days, one row per day, key or app and kind of request.

![The Usage page: requests today, data sent, refused requests, a daily chart and requests by key](/guide/usage.webp)

## Projects {#projects}

Projects divide your keys, connected apps and usage, for example one for production and one for testing. Every organisation has a **Default** project. The switcher under your organisation chooses the project the other pages show, or **All projects**. Owners and admins create and archive projects under **Manage projects**, at the foot of that switcher. A new key goes into the project you choose when you create it. You see the projects you're in, with your role in each. **Members** on a project shows who is in it; its admins add people from the organisation there, change their project role, or remove them. **Admin keys** (owners and admins; choose your name at the bottom left) lists the organisation's keys for the [management API](/docs/management-api), with which your own tools manage projects, keys and connected apps. Owners make them; the secret is shown once. **Restrictions** narrows the kinds of request, jurisdictions and AI-tool settings of a project's keys and apps. **Limits** shows what applies to a project now; its admins can set lower limits of its own, and **Plan and limits** lists the projects that have them. See [Projects](/docs/authentication#projects) for the roles, the limits and what archiving does.

## Members {#members}

Invite colleagues to your organisation from **Members**: choose your name at the bottom left of the console. Each member takes a seat: Starter and Pro include 1, so they have no room for a colleague; Small team includes 3 and Team 5.

- {1} Their email address.
- {2} Their role. **Admin** manages members and shared keys; **Member** creates their own keys and connects apps; **Viewer** sees access and usage only. The **Owner** also manages access and can delete the organisation.
- {3} **Send invitation**. They accept by signing in with that address within 7 days.

![Members in Settings: the seats used, the owner, and the Invite someone form with email, role and Send invitation](/guide/members.webp)

## Security and your data {#security}

Choose your name at the bottom left of the console, then **Settings**. It opens over the page you were on, with your account's settings first and your organisation's below. **Security** has:

- {1} **Set up a second factor**: Touch ID, a security key or an authenticator app. You set it up on the sign-in page and come back. Keep the recovery code it shows.

![Security in Settings: Second factor with Set up a second factor, and sign-in methods](/guide/security.webp)

Below that you can add a sign-in method (Google or an email code), and see and end the places you are signed in. **Profile** has your name. **Preferences** has the console's theme (your device's, light or dark) and your email digests.

Under **Your data**:

- {1} **Download my data**: everything OpenAlvary holds about you.
- {2} **Delete my account**. The console first tells you what follows: your keys and connected apps stop, and an organisation where you are the only member is deleted with it.

![Your data in Settings: Download my data and Delete my account](/guide/your-data.webp)

See the [privacy notice](/privacy) for how long things are kept, and the [security page](/security) for how accounts and keys are protected.
