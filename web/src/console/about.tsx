// What best describes a person and the country they mainly work in (owner, 2026-12-05): both optional,
// asked in Welcome, once on the dashboard for those who signed up before, and changed in Profile. Shown to
// Open Alvary only as totals, never by name (accounts.traffic); kept on the person and deleted with them.

import { useId, useState } from "react";
import { api, type Me } from "./api";

export const DESCRIBES: [string, string][] = [
  ["legal_aid", "Legal aid or advice organisation"],
  ["lawyer", "Lawyer or law firm"],
  ["business", "Business"],
  ["government", "Government, parliament or court"],
  ["journalist_civil_society", "Journalist or civil society"],
  ["researcher", "Researcher or academic"],
  ["student", "Student"],
  ["developer", "Developer building a product or tool"],
  ["other", "Other"],
  ["prefer_not_to_say", "Prefer not to say"],
];

// African countries first, then the rest of the world, by their English names.
const AFRICA =
  "dz ao bj bw bf bi cv cm cf td km cg cd ci dj eg gq er sz et ga gm gh gn gw ke ls lr ly mg mw ml mr mu ma mz na ne ng rw st sn sc sl so za ss sd tz tg tn ug zm zw eh";
const REST =
  "af al ad ag ar am au at az bs bh bd bb by be bz bt bo ba br bn bg kh ca cl cn co cr hr cu cy cz dk dm do ec sv ee fj fi fr ge de gr gd gt gy ht hn hu is in id ir iq ie il it jm jp jo kz ki kw kg la lv lb li lt lu my mv mt mh mx fm md mc mn me mm nr np nl nz ni kp mk no om pk pw ps pa pg py pe ph pl pt qa ro ru kn lc vc ws sm sa rs sg sk si sb kr es lk sr se ch sy tw tj th tl to tt tr tm tv ua ae gb us uy uz vu va ve vn ye hk mo pr";

function named(codes: string): [string, string][] {
  let names: Intl.DisplayNames | null = null;
  try {
    names = new Intl.DisplayNames(["en"], { type: "region" });
  } catch {
    names = null;
  }
  return codes
    .split(" ")
    .map((code): [string, string] => [code, names?.of(code.toUpperCase()) ?? code.toUpperCase()])
    .sort((a, b) => a[1].localeCompare(b[1], "en"));
}

export type About = { describes: string; works_in: string };

export const aboutOf = (me: Me): About => ({
  describes: me.person.describes ?? "",
  works_in: me.person.works_in ?? "",
});

export function AboutFields({ value, onChange }: { value: About; onChange: (value: About) => void }) {
  const describesId = useId();
  const worksInId = useId();
  const hintId = useId();
  const [africa] = useState(() => named(AFRICA));
  const [rest] = useState(() => named(REST));
  return (
    <>
      <div className="field">
        <label htmlFor={describesId}>
          What best describes you? <span className="fine">(optional)</span>
        </label>
        <select
          id={describesId}
          aria-describedby={hintId}
          value={value.describes}
          onChange={(e) => onChange({ ...value, describes: e.target.value })}
        >
          <option value="">Choose one</option>
          {DESCRIBES.map(([code, label]) => (
            <option key={code} value={code}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor={worksInId}>
          Which country do you mainly work in? <span className="fine">(optional)</span>
        </label>
        <select
          id={worksInId}
          aria-describedby={hintId}
          value={value.works_in}
          onChange={(e) => onChange({ ...value, works_in: e.target.value })}
        >
          <option value="">Choose one</option>
          <optgroup label="Africa">
            {africa.map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </optgroup>
          <optgroup label="Rest of the world">
            {rest.map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </optgroup>
          <option value="prefer_not_to_say">Prefer not to say</option>
        </select>
        <small id={hintId}>Helps us see who Open Alvary serves. Shown only as totals, never by name.</small>
      </div>
    </>
  );
}

export const saveAbout = (value: About) =>
  api("/me/about", {
    method: "PUT",
    body: { describes: value.describes || null, works_in: value.works_in || null },
  });

const DISMISSED = "oa-about-not-now";

// Once, on the dashboard, for someone who has answered neither question. "Not now" records nothing on the
// server; this browser remembers it so the card is not shown again here.
export function AboutCard({ me, refresh }: { me: Me; refresh: () => void }) {
  const [value, setValue] = useState<About>(() => aboutOf(me));
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(DISMISSED) === me.person.id;
    } catch {
      return false;
    }
  });
  const [error, setError] = useState<unknown>(null);
  if (hidden || me.person.describes || me.person.works_in) return null;
  return (
    <form
      className="card form about-card"
      onSubmit={async (e) => {
        e.preventDefault();
        setError(null);
        try {
          await saveAbout(value);
          refresh();
        } catch (err) {
          setError(err);
        }
      }}
    >
      <h2>Tell us who you are</h2>
      <p className="fine">Optional. You can change it in Security, under Profile.</p>
      <AboutFields value={value} onChange={setValue} />
      {error ? (
        <p className="fine" role="alert">
          That could not be saved. Please try again.
        </p>
      ) : null}
      <div className="row">
        <button className="btn secondary" type="submit" disabled={!value.describes && !value.works_in}>
          Save
        </button>
        <button
          className="link"
          type="button"
          onClick={() => {
            try {
              localStorage.setItem(DISMISSED, me.person.id);
            } catch {
              // Not remembered in this browser: the card goes for now all the same.
            }
            setHidden(true);
          }}
        >
          Not now
        </button>
      </div>
    </form>
  );
}
