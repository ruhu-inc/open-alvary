// The kinds of change a monitor can tell of, as they are named in the console.
export const TYPES: [string, string][] = [
  ["catalogue_added", "Added"],
  ["metadata_corrected", "Corrected"],
  ["text_version_published", "Text published"],
  ["legal_effect_recorded", "Legal effect"],
  ["withdrawal", "Withdrawn"],
  ["coverage_changed", "Coverage"],
  ["membership_recorded", "Membership"],
  ["suspension_recorded", "Suspension"],
  ["treatment_recorded", "Treatment"],
  ["rights_changed", "Rights"],
];
// A kind no change is made of now: offered to no new monitor, and shown on one that already has it.
export const CLOSED = "treatment_recorded";
// Told only to a monitor that asks for it, and set apart from the other kinds: one record cites another.
export const REFERENCE = "reference_recorded";
export const LABEL: Record<string, string> = {
  ...Object.fromEntries(TYPES),
  [REFERENCE]: "Reference",
  source_publication_observed: "Publication observed",
  proposal_recorded: "Proposal",
};
