// Which version of the terms, acceptable use policy and privacy notice is in force, and the published one that
// takes its place: the same as accounts/policies.py (tests/test_policies.py). The new version can be read at
// /terms/next and so on from its release; on TAKES_EFFECT (UTC) it takes over /terms by itself.
export const IN_FORCE = "2026-12-06";
export const NEW_VERSION = "2026-12-31";
export const TAKES_EFFECT = "2027-02-08";

export const newInForce = () => new Date().toISOString().slice(0, 10) >= TAKES_EFFECT;

export const onDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

// Where the new version's text is: its own address until it is in force.
export const newPath = (path: string) => (newInForce() ? path : `${path}/next`);
