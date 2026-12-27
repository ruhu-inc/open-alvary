// Run the built console against a scripted account. A rename must preserve the
// exact kinds saved before treatment announcements were retired.
import { expect, test } from "@playwright/test";

const site = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;

test("renaming an older monitor keeps its original change types", async ({ page }) => {
  await openMonitor(page, previous);
  const body = await rename(page);
  expect(body.filters.type).toEqual(previous);
  await page.getByRole("button", { name: "New monitor" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "Treatment" })).toHaveCount(0);
});

test("clearing every visible kind restores the default selection", async ({ page }) => {
  await openMonitor(page, previous);
  const kinds = page.getByRole("group", { name: "Kinds of change" });
  const checked = kinds.getByRole("checkbox", { checked: true });
  await expect(checked).toHaveCount(10);
  for (let i = 0; i < 10; i++) await checked.first().click();
  await expect(checked).toHaveCount(0);
  await expectKinds(page, []);
});

test("keeping just one visible kind drops the reserved kinds", async ({ page }) => {
  await openMonitor(page, previous);
  const kinds = page.getByRole("group", { name: "Kinds of change" });
  const selected = kinds.getByRole("checkbox", { checked: true });
  await expect(selected).toHaveCount(10);
  for (let i = 0; i < 9; i++) await selected.last().click();
  await expect(kinds.getByRole("checkbox", { name: "Added" })).toBeChecked();
  await expectKinds(page, ["catalogue_added"]);
});

test("the default kinds alone are a valid saved filter", async ({ page }) => {
  await openMonitor(page, defaults, []);
  await expectKinds(page, defaults);
});

test("a references-only monitor stays references-only on rename", async ({ page }) => {
  await openMonitor(page, ["reference_recorded"]);
  await expectKinds(page, ["reference_recorded"]);
});

test("opting into references on an ordinary monitor keeps the defaults", async ({ page }) => {
  await openMonitor(page, defaults);
  await page.getByRole("checkbox", { name: /Reviewed references/ }).check();
  await expectKinds(page, [...defaults, "reference_recorded"]);
});

test("removing only the retired kind leaves the other saved kinds intact", async ({ page }) => {
  await openMonitor(page, previous);
  const retired = page.getByRole("checkbox", { name: "Treatment" });
  await expect(retired).toBeChecked();
  await retired.click();
  await expect(retired).toHaveCount(0);
  await expect(page.getByText(/Treatment is retired/)).toHaveCount(0);
  await expectKinds(page, defaults);
});

async function expectKinds(page, expected) {
  const preview = page.getByRole("button", { name: "Preview recent changes" });
  await expect(preview).toBeEnabled();
  const request = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/watches/preview"));
  await preview.click();
  expect((await request).postDataJSON().filters.type).toEqual(expected);
  expect((await rename(page)).filters.type).toEqual(expected);
}

async function rename(page) {
  await page.locator("#watch-name").fill("Renamed");
  const save = page.getByRole("button", { name: "Save monitor" });
  await expect(save).toBeEnabled();
  const patch = page.waitForRequest((r) => r.method() === "PATCH" && r.url().endsWith("/watches/original"));
  await save.click();
  const body = (await patch).postDataJSON();
  expect(body.name).toBe("Renamed");
  return body;
}

const defaults = [
  "catalogue_added", "coverage_changed", "legal_effect_recorded", "membership_recorded",
  "metadata_corrected", "proposal_recorded", "rights_changed", "source_publication_observed",
  "suspension_recorded", "text_version_published", "withdrawal",
];
const previous = [...defaults, "treatment_recorded"].sort();

for (const [label, saved] of [
  ["previous defaults", previous],
  ["Treatment alone", ["treatment_recorded"]],
]) {
  test(`a monitor with ${label} can be renamed without offering a retired preview`, async ({ page }) => {
    const previews = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/watches/preview")) previews.push(request.url());
    });
    await openMonitor(page, saved);
    const preview = page.getByRole("button", { name: "Preview recent changes" });
    await expect(preview).toBeDisabled();
    await expect(preview).toHaveAccessibleDescription(/Treatment is retired.*can rename.*Preview is unavailable/);
    await expect(page.getByText(/Treatment is retired/)).toBeVisible();
    expect((await rename(page)).filters.type).toEqual(saved);
    expect(previews).toEqual([]);
  });
}

test("the list distinguishes references alone, default changes and specific kinds", async ({ page }) => {
  await listMonitors(page, [
    { id: "references", name: "Citations", type: ["reference_recorded"] },
    { id: "both", name: "All news", type: [...defaults, "reference_recorded"].sort() },
    { id: "custom", name: "Selected", type: ["metadata_corrected", "reference_recorded"] },
    { id: "ordinary", name: "Ordinary", type: defaults },
  ]);
  const row = (name) => page.getByRole("row").filter({
    has: page.getByRole("button", { name: `Edit ${name}`, exact: true }),
  });
  await expect(row("Citations")).toContainText("Nigeria · Reviewed references only · started");
  await expect(row("All news")).toContainText("Nigeria · All default changes and reviewed references · started");
  await expect(row("Selected")).toContainText("Nigeria · Corrected · Reviewed references · started");
  await expect(row("Ordinary")).toContainText("Nigeria · started");
});

async function openMonitor(page, saved, jurisdiction = ["ng"]) {
  await listMonitors(page, [{ id: "original", name: "Nigeria", type: saved, jurisdiction }]);
  await page.getByRole("button", { name: "Edit Nigeria" }).click();
}

test("inbox shows the reference qualification once and keeps other notes", async ({ page }) => {
  const note = "No assessment of judicial treatment.";
  const items = ["A reference was recorded. " + note, "A reference was recorded."].map((summary, id) => ({
    id: String(id), watch: { name: "Citations" }, read: true,
    event: {
      event_type: "reference_recorded", committed_at: "2026-12-01T00:00:00Z", summary,
      card: { lines: [{ label: "Related title", value: "Register" }], dates: [], notes: [note, "Source available."] },
    },
  }));
  await listMonitors(page, [], items);
  await page.getByRole("tab", { name: /Inbox/ }).click();
  const rows = page.locator(".inbox > li");
  await expect(rows).toHaveCount(2);
  for (const row of await rows.all()) {
    expect((await row.innerText()).split(note)).toHaveLength(2);
    await expect(row).toContainText("Register");
    await expect(row).toContainText("Source available.");
  }
});

async function listMonitors(page, selections, items = []) {
  const watches = selections.map(({ id, name, type, jurisdiction = ["ng"] }) => ({
    id, name, mine: true, visibility: "private", state: "active",
    email: "weekly", revision: 1, activated_at: "2026-12-01T00:00:00Z",
    filters: { jurisdiction, type, class: [], work: [], language: [], q: null },
  }));
  const access = { state: "active", tier: { id: "developer", name: "Developer", includes: ["api"] }, scope: { all: true } };
  const replies = {
    me: {
      person: { id: "person", display_name: "Amina", email: "amina@example.org", second_factor: "off" },
      csrf: "fixture", organisations: [{ id: "demo", name: "Example", role: "owner", state: "active", access }],
      policies: { current: {}, pending: [], paths: {} }, invitations: [],
    },
    projects: { projects: [] },
    preview: { events: [], coverage: { wording: "No matches." }, issuers: [] },
    watches: { watches, limits: { watches: 10, used: watches.length, digest: "daily", shared: true }, default_kinds: defaults },
    "watch-packs": { packs: [] },
    inbox: { items, coverage: { status: [], not_covered: [], wording: "" } },
    "change-coverage": { jurisdictions: [{ id: "ng", name: "Nigeria", works: 1 }] },
  };
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname === "/console/monitor") {
      const response = await route.fetch({ url: site + "/console.html" });
      return route.fulfill({ response });
    }
    if (url.pathname.startsWith("/console/api/") || url.pathname.startsWith("/site/")) {
      return route.fulfill({ json: replies[url.pathname.split("/").at(-1)] ?? {} });
    }
    return route.continue();
  });

  await page.goto(site + "/console/monitor");
  await page.getByRole("tab", { name: /Your monitors/ }).click();
}

test("on a phone each monitor is a card that fits, under a bar no taller than itself", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 1200 });
  const name = "Electricity tariffs and grid connection orders";
  await listMonitors(page, [{ id: "one", name, type: defaults }]);
  const card = page.locator(".monitors-table tbody tr");
  await expect(card).toContainText(name);
  const fits = await page.evaluate(() => {
    const wide = [...document.querySelectorAll(".monitors-table, .monitors-table td")].filter((n) => n.scrollWidth > n.clientWidth + 1);
    const side = document.querySelector(".side");
    return {
      wide: wide.length, page: document.documentElement.scrollWidth <= innerWidth,
      band: side.getBoundingClientRect().height - side.querySelector(".side-top").getBoundingClientRect().height,
    };
  });
  expect(fits.wide).toBe(0);
  expect(fits.page).toBe(true);
  expect(fits.band).toBeLessThanOrEqual(2);
  for (const action of ["Edit", "Pause", "Delete"]) await expect(card.getByRole("button", { name: action })).toBeInViewport();
  await card.screenshot({ path: test.info().outputPath("monitor-card.png") });
  await page.screenshot({ path: test.info().outputPath("monitors-375.png") });
});
