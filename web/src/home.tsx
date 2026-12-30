// The home page: a box that asks the assistant (/ask) for signed-in people, or searches the catalogue where the
// assistant is not offered; the AI tools that connect; the live totals; and how the texts are kept honest.
import { useEffect, useState } from "react";
import { ArrowRight, ArrowUpRight, Check, Clock, MessageSquareQuote, ShieldCheck } from "lucide-react";
import { type AskState, askFrom, askState } from "./ask";
import { LiveStatsBlock } from "./livestats";
import { Link, navigate } from "./site";
import { TOOLS } from "./tool-marks";
import "./home.css";

const QUESTIONS = [
  "How long does a public body have to answer an information request?",
  "Does a small company pay company income tax?",
  "Can a 17-year-old join the Nigerian Army?",
];

function AskBox({ state }: { state: AskState }) {
  const [question, setQuestion] = useState("");
  return (
    <>
      <form
        className="home-ask"
        onSubmit={(e) => {
          e.preventDefault();
          if (question.trim()) askFrom(question, state);
          else e.currentTarget.querySelector("textarea")?.focus();
        }}
      >
        <textarea
          rows={2}
          maxLength={2000}
          aria-label="Your question"
          placeholder="Ask about a law, a section, or what changed"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <div className="home-ask-row">
          <span>
            <b>Nigeria</b> first. More to come.
          </span>
          <button className="button primary" type="submit" disabled={state === "loading"}>
            {state === "ready" || state === "setup" ? "Ask" : "Sign in to ask"} <ArrowRight size={17} aria-hidden="true" />
          </button>
        </div>
      </form>
      <ul className="home-examples" aria-label="Example questions">
        {QUESTIONS.map((q) => (
          <li key={q}>
            <button type="button" disabled={state === "loading"} onClick={() => askFrom(q, state)}>
              {q} <ArrowRight size={16} aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
      <p className="home-note">
        Asking needs a free account. Reading and <Link to="/browse">searching the law</Link> does not.{" "}
        <br />
        It finds and quotes the law; it does not give legal advice.
      </p>
    </>
  );
}

function SearchBox() {
  const [q, setQ] = useState("");
  return (
    <>
      <form
        className="home-ask home-ask-search"
        onSubmit={(e) => {
          e.preventDefault();
          navigate("/browse" + (q.trim() ? "?q=" + encodeURIComponent(q.trim()) : ""));
        }}
      >
        <input
          type="search"
          aria-label="Search legal sources"
          placeholder="Search by title, citation, or keyword"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button className="button primary" type="submit">
          Search <ArrowRight size={17} aria-hidden="true" />
        </button>
      </form>
      <p className="home-note">
        Free to read and search, with or without an account. <Link to="/coverage">See coverage</Link>
      </p>
    </>
  );
}

// Section 4 of the Freedom of Information Act, 2011, as published here (ng-foi-act-2011).
function Example({ asking }: { asking: boolean }) {
  return (
    <figure className="home-art" aria-label={asking ? "An example answer" : "An example of a published law"}>
      <div className="art-grid" aria-hidden="true" />
      <div className="art-top" aria-hidden="true">
        <span>{asking ? "AN ANSWER" : "A PUBLISHED LAW"}</span>
        <span>EXAMPLE</span>
      </div>
      <div className="home-card">
        <h2>{asking ? QUESTIONS[0] : "Time to answer an information request"}</h2>
        <p>
          A public institution must respond <b>“within 7 days after the application is received”</b>
          <span className="home-cite">1</span>
        </p>
        <p>
          It must either give you the information or say in writing that it refuses<span className="home-cite">1</span>
        </p>
        <div className="home-source">
          <Link to="/sources/ng-foi-act-2011">1 · Freedom of Information Act, 2011</Link>
          <span>Section 4 · Nigeria · official copy linked</span>
        </div>
        <ul>
          {["Quotation matches the published text", "In force", "No later change recorded"].map((said) => (
            <li key={said}>
              <Check size={15} strokeWidth={2.4} aria-hidden="true" />
              {said}
            </li>
          ))}
        </ul>
      </div>
      <figcaption className="home-art-foot">
        <span className="dot" /> THE OFFICIAL COPY ALWAYS PREVAILS.
      </figcaption>
    </figure>
  );
}

// Four copies, so the row has no gap on a wide screen while it slides by one; only the first is read out.
function Tools() {
  return (
    <div className="home-marquee">
      <div className="home-track">
        {[0, 1, 2, 3].map((copy) => (
          <ul key={copy} aria-hidden={copy > 0 || undefined}>
            {TOOLS.map((tool) => (
              <li key={tool.name}>
                <svg viewBox="0 0 24 24" width="24" height="24" fill="currentColor" fillRule="evenodd" aria-hidden="true">
                  <path d={tool.mark} />
                </svg>
                {tool.name}
              </li>
            ))}
          </ul>
        ))}
      </div>
    </div>
  );
}

export function Home() {
  const [state, setState] = useState<AskState>("loading");
  useEffect(() => {
    let here = true;
    void askState().then((s) => here && setState(s));
    return () => {
      here = false;
    };
  }, []);
  const asking = state !== "off" && state !== "unreachable";
  return (
    <div className="home">
      <section className="hero" data-waiting={state === "loading" || undefined}>
        <div className="hero-copy">
          <div className="eyebrow">
            <span className="dot" /> {asking ? "REVIEWED TEXTS. CITED ANSWERS." : "REVIEWED TEXTS. OFFICIAL SOURCES."}
          </div>
          <h1>
            {asking ? "Ask" : "Search"}{" "}
            <br />
            <em>African law.</em>
          </h1>
          <p className="lead">
            {asking
              ? "Answers drawn only from legal texts reviewed against the official copy. Every quotation is checked, and every source is one click away."
              : "Legal texts reviewed against the official copy, with their status, their changes and a link to every official source."}
          </p>
          {asking ? <AskBox state={state} /> : <SearchBox />}
        </div>
        <Example asking={asking} />
      </section>
      <section className="home-works" aria-labelledby="home-works-title">
        <div className="home-works-head">
          <h2 className="eyebrow" id="home-works-title">
            WORKS WITH THE AI TOOLS YOU ALREADY USE
          </h2>
          <Link className="text-link" to="/connect">
            Connect AI tools <ArrowUpRight size={17} aria-hidden="true" />
          </Link>
        </div>
        <Tools />
      </section>
      <LiveStatsBlock />
      <section className="principles">
        <div>
          <div className="eyebrow">OPEN BY PRINCIPLE. CAREFUL BY DESIGN.</div>
          <h2>
            Useful answers start{" "}
            <br />
            with the source.
          </h2>
          <Link className="text-link" to="/governance">
            Our approach to governance <ArrowUpRight size={17} aria-hidden="true" />
          </Link>
        </div>
        <div className="principle">
          <ShieldCheck aria-hidden="true" />
          <h3>Rights before release</h3>
          <p>Every text passes a rights review and is compared with its official copy before it is published.</p>
        </div>
        <div className="principle">
          <MessageSquareQuote aria-hidden="true" />
          <h3>Every quotation checked</h3>
          <p>Quoted words are matched to the provision they cite. A quotation that does not match is marked, not hidden.</p>
        </div>
        <div className="principle">
          <Clock aria-hidden="true" />
          <h3>Current, or it says so</h3>
          <p>Each law is checked for repeal and amendment. If a later law changed it, you are told and shown where.</p>
        </div>
      </section>
      <section className="open-banner">
        <div>
          <div className="eyebrow">OPEN KNOWLEDGE. SHARED INFRASTRUCTURE.</div>
          <h2>
            A shared foundation for <em>African law.</em>
          </h2>
          <p>
            Public legal information, structured for people and machines. Built with clear rights, traceable sources, and
            access that belongs to everyone.
          </p>
        </div>
        <div className="home-mission-links">
          <Link className="button light" to="/about">
            About Open Alvary <ArrowUpRight size={17} aria-hidden="true" />
          </Link>
          <Link to="/developers">
            For developers <ArrowUpRight size={17} aria-hidden="true" />
          </Link>
        </div>
      </section>
    </div>
  );
}
