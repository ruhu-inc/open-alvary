// Run the built console against a scripted account. A rename must preserve the
// exact kinds saved before treatment announcements were retired.
import { expect, test } from "@playwright/test";

const site = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;

test("renaming an older monitor keeps its original change types", async ({ page }) => {
  const defaults = [
    "catalogue_added", "coverage_changed", "legal_effect_recorded", "membership_recorded",
    "metadata_corrected", "proposal_recorded", "rights_changed", "source_publication_observed",
    "suspension_recorded", "text_version_published", "withdrawal",
  ];
  const saved = [...defaults, "treatment_recorded"].sort();
  const monitor = {
    id: "original", name: "Nigeria", mine: true, visibility: "private", state: "active",
    email: "weekly", revision: 1, activated_at: "2026-12-01T00:00:00Z",
    filters: { jurisdiction: ["ng"], type: saved, class: [], work: [], language: [], q: null },
  };
  const access = { state: "active", tier: { id: "developer", name: "Developer", includes: ["api"] }, scope: { all: true } };
  const replies = {
    me: {
      person: { id: "person", display_name: "Amina", email: "amina@example.org", second_factor: "off" },
      csrf: "fixture", organisations: [{ id: "demo", name: "Example", role: "owner", state: "active", access }],
      policies: { current: {}, pending: [], paths: {} }, invitations: [],
    },
    projects: { projects: [] },
    watches: { watches: [monitor], limits: { watches: 10, used: 1, digest: "daily", shared: true }, default_kinds: defaults },
    "watch-packs": { packs: [] },
    inbox: { items: [], coverage: { status: [], not_covered: [], wording: "" } },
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
  await page.getByRole("button", { name: "Edit Nigeria" }).click();
  await page.locator("#watch-name").fill("Renamed");
  const patch = page.waitForRequest((r) => r.method() === "PATCH" && r.url().endsWith("/watches/original"));
  await page.getByRole("button", { name: "Save monitor" }).click();
  const body = (await patch).postDataJSON();
  expect(body.name).toBe("Renamed");
  expect(body.filters.type).toEqual(saved);
  await page.getByRole("button", { name: "New monitor" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "Treatment" })).toHaveCount(0);
});
