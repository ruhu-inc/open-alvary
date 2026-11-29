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

## Law check with Gemini Nano on your computer

[Law check](https://open.alvary.ai/agents/) checks quoted words against the published text and returns a
signed receipt. Its Ask AI answers plain questions. Readers with their own AI key use their provider; in
Chrome on a desktop computer, a reader with no key can choose Gemini Nano on their own computer, through
Firebase AI Logic in on-device mode. The question stays on the computer; only searches and quotations
reach Open Alvary.

A small model invents laws when it answers from memory, so it is never asked to. The site's search finds
the sections, Gemini Nano explains only those and names the exact words it relies on, and every quotation
is checked against the published text before the reader sees the answer.

| File | What it does |
|---|---|
| [`web/public/agents/runtime/device-model.js`](web/public/agents/runtime/device-model.js) | Firebase AI Logic: `getGenerativeModel` in `ONLY_ON_DEVICE` mode, the one-time download, JSON answers |
| [`web/public/agents/runtime/device-pipeline.js`](web/public/agents/runtime/device-pipeline.js) | find, explain, check: one answer on the device |
| [`web/public/agents/site.js`](web/public/agents/site.js), [`runtime/engine.js`](web/public/agents/runtime/engine.js) | the choice in the AI key dialog, and the route that runs a turn on the device |
| [`web/public/agents/vendor/`](web/public/agents/vendor/) | the Firebase library, bundled and served by the site |
| [`tests/browser/specs/law-check-on-device.spec.js`](tests/browser/specs/law-check-on-device.spec.js) | browser tests with a stand-in for Chrome's on-device model |

Built from 28 November 2026 on the existing Law check (public since October 2026).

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
