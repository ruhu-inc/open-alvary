// What a change says of itself under its summary (changes/cards.py): the provisions it lists, the
// fields it corrected, a legal effect's direction, scope and date, and the notes to read with them.
// The words come from the server, one wording for the website and the console; this only lays them out.
import type { ReactNode } from "react";

export type Card = {
  lines: { label: string; value: string; work_id?: string | null }[];
  notes: string[];
  dates: { label: string; value: string | null; kind: "instant" | "as_given" }[];
};

// An instant is shown as its UTC day; a date the source gave is shown as given, never recomputed.
export function cardDate(d: Card["dates"][number]): string {
  if (!d.value) return "";
  if (d.kind !== "instant") return d.value;
  return new Date(d.value).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function ChangeCard({
  card,
  summary,
  record,
}: {
  card?: Card | null;
  summary: string;
  // How to link a public record a line names; without it the name is plain text.
  record?: (id: string, title: string) => ReactNode;
}) {
  if (!card) return null;
  // The first date, when Open Alvary recorded the change, is shown beside the change's label.
  const dates = card.dates.slice(1).filter((d) => d.value);
  // A standalone summary can already end with the card's qualification.
  const wording = summary.trimEnd();
  const notes = card.notes.filter((note) => wording !== note && !wording.endsWith(". " + note));
  if (!card.lines.length && !notes.length && !dates.length) return null;
  return (
    <div className="change-card">
      {card.lines.length || dates.length ? (
        <dl>
          {card.lines.map((line, i) => (
            <div key={i}>
              <dt>{line.label}</dt>
              <dd>{line.work_id && record ? record(line.work_id, line.value) : line.value}</dd>
            </div>
          ))}
          {dates.map((d) => (
            <div key={d.label}>
              <dt>{d.label}</dt>
              <dd>{cardDate(d)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {notes.map((note) => (
        <p key={note} className="change-note">
          {note}
        </p>
      ))}
    </div>
  );
}
