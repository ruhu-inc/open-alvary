# Open Alvary

Open, rights-aware legal-data infrastructure for African jurisdictions: laws and judgments as
structured, versioned public data, for people and machines.

- Website and documentation: https://open.alvary.ai
- Catalogue: Nigerian records are public now. Other jurisdictions are added as their sources are verified.
- Text is published only after a rights review and a person's approval. Nothing in this repository is
  legal text from a source, and the corpus is not kept here.

## What is here

| Folder | What it holds |
|---|---|
| `api/`, `accounts/` | the public service: website data, keyed REST, MCP, the developer console |
| `web/` | the website and its documentation |
| `workbench/` | the tool people use to review and approve documents |
| `ingestion/` | the readers that turn official files into review documents |
| `retrieval/`, `evaluations/`, `benchmarks/` | search and how it is measured |
| `rights/`, `migrations/`, `schema/`, `operations/` | the rights gate, the database and publishing |
| `deployment/`, `scripts/` | how it is built and run |
| `tests/` | the tests; the legal text in them is invented |

## OpenAlvaryBench

[OpenAlvaryBench](benchmarks/open-alvary-bench/) evaluates how legal AI agents handle changes in law
and evidence. Its first research study, [After the Update](benchmarks/open-alvary-bench/after-the-update/),
includes a runnable Nigerian ATM fee demonstration.

## Law check with Gemini Nano on your computer

[Law check](https://open.alvary.ai/agents/) checks quoted words against the published text and returns a
signed receipt. Its Ask AI answers plain questions, through Firebase AI Logic in two modes:

- **A reader's own questions:** in Chrome on a desktop computer, with no key, Gemini Nano on their own
  computer (`ONLY_ON_DEVICE`); no prompt goes to a cloud model. Readers can instead connect their own AI
  provider, which then receives the questions they ask it.
- **The page's preset examples:** hybrid inference (`PREFER_ON_DEVICE`). Gemini Nano answers where it runs;
  on phones and other browsers, Gemini Flash-Lite answers in Google's cloud on the site's free Firebase
  project, only after the reader agrees, behind Firebase App Check (reCAPTCHA Enterprise, enforced), and
  not where Google's free tier may not serve the visitor (the EEA, the UK and Switzerland).

In every case Open Alvary receives the question, or search words drawn from it, to search the law, and
each quotation to check it.

A small model invents laws when it answers from memory, so it is never asked to. The site's search finds
the sections, Gemini Nano explains only those and names the exact words it relies on, and every quotation
is checked against the published text before the reader sees the answer.

| File | What it does |
|---|---|
| [`web/public/agents/runtime/device-model.js`](web/public/agents/runtime/device-model.js) | Firebase AI Logic: `getGenerativeModel` in `ONLY_ON_DEVICE` and `PREFER_ON_DEVICE` modes, App Check, the one-time download, JSON answers |
| [`web/public/agents/runtime/device-pipeline.js`](web/public/agents/runtime/device-pipeline.js) | find, explain, check: one answer on the device |
| [`web/public/agents/site.js`](web/public/agents/site.js), [`runtime/engine.js`](web/public/agents/runtime/engine.js) | the choice in the AI key dialog, the consent for a cloud example, and the route that runs a turn |
| [`api/law_check.py`](api/law_check.py) | `/agents/cloud-example`: whether the visitor's region may use the cloud examples |
| [`web/public/agents/vendor/`](web/public/agents/vendor/) | the Firebase library, bundled and served by the site |
| [`tests/browser/specs/law-check-on-device.spec.js`](tests/browser/specs/law-check-on-device.spec.js) | browser tests with stand-ins for Chrome's on-device model and the Firebase library |

Open Alvary has been public since October 2026; Law check was built from 23 November 2026, and Firebase
AI Logic was added on 28–29 November 2026 (see the commit history).

The Firebase web settings in `web/public/agents/agent-manifest.json`, including its API key, are public by
design: the page must send them, and Firebase App Check, enforced, refuses requests that do not come from
the page.

## Working on it

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.lock -r deployment/ingestion-jobs.requirements.lock && pip install --no-deps -e .
pytest -q --fast
```

The PostgreSQL tests need a database with `pgvector`: set `TEST_DATABASE_URL` and run `pytest -q -m postgres`.

## Licences and contact

Software: MIT ([LICENSE](LICENSE)), for the software and project documentation only; it excludes corpus data,
source legal texts, third-party publications, permissions and trademarks. Catalogue metadata:
[DATA-LICENSE.md](DATA-LICENSE.md). The licences do not cover linked legal texts. Contributions: [CONTRIBUTING.md](CONTRIBUTING.md). Security: [SECURITY.md](SECURITY.md).
Maintained by Ruhu, Inc.: hello@ruhu.ai.
