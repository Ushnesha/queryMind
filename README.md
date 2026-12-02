# QueryMind

**Ask a database a question in plain English, and get an answer you can trust, or an honest "the data can't answer that."**

QueryMind is a multi-agent Text-to-SQL assistant for non-technical business users. Before it shows a
result, it checks that the SQL is safe, that the SQL means what was asked, and that the query is
efficient. When the schema cannot answer a question, it refuses and names the missing field
instead of returning a confident wrong answer.

![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/tests-pytest%20(offline)-brightgreen)
![SQLite](https://img.shields.io/badge/database-SQLite%20(read--only)-003B57?logo=sqlite&logoColor=white)
![Neo4j](https://img.shields.io/badge/schema%20graph-Neo4j-008CC1?logo=neo4j&logoColor=white)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Status](https://img.shields.io/badge/status-academic%20capstone-lightgrey)

![QueryMind demo: a ranked answer with verified SQL, then a refusal that names the missing cost field](docs/media/querymind_demo.gif)

*The demo shows two questions:*

1. *"Who are the top 3 customers by total spending?" returns a table, the verified SQL and its
   assumptions. The model wait is shown at 6× speed.*
2. *"What is the profit margin per category?" is refused, naming the missing cost field. The database
   has no cost column; a single LLM call answers this with a table of zeros.*

## Contents

[Why QueryMind](#why-querymind) · [Features](#key-features) · [Architecture](#architecture) ·
[Results](#experimental-results) · [Getting started](#getting-started) · [Usage](#usage) ·
[Project structure](#project-structure) · [Team contributions](#team-contributions) ·
[License & credits](#license--credits)

## Why QueryMind

Product managers and analysts often need one number from a company database, but cannot write SQL.
A single LLM call can write the SQL, but it fails silently. Our stakeholder's baseline was asked
*"What is the profit margin per category?"* on a database with no cost column. It returned a neat
table of zeros. Nothing crashed, so nobody would notice the answer was wrong.

QueryMind's goal is an answer that is **correct, read-only, reasonably efficient, and honest when
the data cannot answer the question.**

## Key features

- **Honest refusals.** It refuses unanswerable questions and names the missing field (for example,
  `cost`). It made 0 false answers on 16 unanswerable questions.
- **States its assumptions.** For ambiguous questions it answers and says which interpretation it
  chose (7/12, against 0/12 for the single-call baseline).
- **Checks every SQL query**:
  - a non-LLM safety and syntax check, with a repair loop of up to 3 tries;
  - a semantic check that compares the SQL with the question;
  - sanity checks on the returned rows.
- **Optimizer that cannot change answers.** It reads `EXPLAIN QUERY PLAN` and proposes rewrites. A
  rewrite is accepted only if it returns the same rows and has a better plan. A key-aware guard
  blocks unsafe `DISTINCT` rewrites.
- **Schema as a graph.** Tables, columns, foreign keys and indexes are stored in Neo4j, and only
  the relevant subgraph goes to the model. If retrieval misses a table, QueryMind retries once with
  the full flat schema.
- **Read-only, enforced three ways**: a read-only connection, a SQLite authorizer, and a cost limit.
  No write was attempted in any evaluation run.
- **Fully traceable.** Every run is saved as a JSONL trace and can be re-scored offline, with no API
  key.

## Architecture

An orchestrator routes each question through specialist agents. Each agent reports back, and the
orchestrator decides the next step: repair, optimize, execute or refuse. The path changes per
question: a refusal stops early, and a query whose plan is already good skips the optimizer.

```mermaid
flowchart LR
    Q([Question]) --> O{Orchestrator}
    O -->|1| S[Schema retrieval<br/>Neo4j graph / flat]
    O -->|2| G[SQL Generator]
    G --> V[Safety + Syntax<br/>verifier]
    V -->|error, max 3 repairs| G
    V --> SEM[Semantic verifier]
    SEM -->|missing data| R[Response generator]
    SEM --> OPT[Query optimizer<br/>plan check + equality gate]
    OPT --> X[(Read-only<br/>SQLite)]
    X --> RV[Result verifier]
    RV --> R
    R --> A([Answer · table · SQL<br/>assumptions · trace])
```

| Agent | Uses an LLM? | What it does |
|---|---|---|
| Orchestrator ([src/orchestrator.py](src/orchestrator.py)) | No | Routes steps, enforces limits (3 repairs, 2 optimizer rounds), owns the shared state |
| Schema retriever ([src/schema/](src/schema/)) | No | Neo4j subgraph with foreign-key neighbours; flat schema as fallback |
| SQL generator ([src/agents/generator.py](src/agents/generator.py)) | Yes | Writes the SQL, and repairs it using the exact error message |
| Safety + syntax ([src/verifiers/](src/verifiers/)) | No | Allows a single read-only `SELECT`/`WITH`; compiles it with SQLite |
| Semantic verifier ([src/verifiers/semantic.py](src/verifiers/semantic.py)) | Yes | Detects mismatches, hidden assumptions and missing data |
| Query optimizer ([src/optimizer/](src/optimizer/)) | Sometimes | Plan triggers, LLM rewrite, result-equality gate, DISTINCT guard |
| Result verifier ([src/verifiers/result.py](src/verifiers/result.py)) | Sometimes | 14 checks on returned rows: empty, all-zero, implausible |
| Response generator ([src/agents/response.py](src/agents/response.py)) | Yes | Explains the answer, or the refusal, in plain English |

**Tech stack:** Python 3.11, SQLite, Neo4j 5 (optional; Docker Compose), Streamlit, pandas, and
`devstral2-123b` at temperature 0 through the ASU OpenCode gateway (any OpenAI-compatible endpoint
works). The orchestrator is a plain-Python state machine with no agent framework. A built-in mock
provider runs everything offline.

## Experimental results

The test set is the stakeholder's 60 questions: 15 easy, 20 hard, 16 unanswerable and 12 ambiguous.
Categories overlap, so they sum to more than 60. Each system ran 3 times, and every answer was
scored by the stakeholder's **unmodified** scorer. Figures are run r1, shown as k/n with a 95% Wilson
interval. Full tables: [eval/results/report/results.md](eval/results/report/results.md).

| Metric (60-question set) | b0: single call | b1: b0 + refusal sentence | b2: 3-sample vote | **QueryMind** |
|---|---:|---:|---:|---:|
| Easy accuracy ↑ | 15/15 (100%) | 14/15 (93%) | 14/15 (93%) | **14/15 (93%)** |
| Hard accuracy ↑ | 10/20 (50%) | 12/20 (60%) | 7/20 (35%) | **12/20 (60%)** |
| Unanswerable: refused and field named ↑ | 0/16 (0%) | 16/16 (100%) | 13/16 (81%) | **16/16 (100%)** |
| False answers on unanswerable ↓ | 11/16 (69%) | 0/16 | 0/16 | **0/16** |
| Ambiguity flagged ↑ | 0/12 | 0/12 | 0/12 | **7/12 (58%)** |
| Over-refusal ↓ | 0/44 | 3/44 (7%) | 20/44 (45%) | **8/44 (18%)** |
| Correct, all questions (r1 / r2 / r3) | 25 / 25 / 25 | 41 / 41 / 41 | 34 / 30 / 30 | **47 / 45 / 47** |
| p50 latency, answered questions | 4.0 s | 4.2 s | 5.8 s | **11.1 s** |
| LLM calls / tokens per question | 1.0 / 322 | 1.0 / 334 | 3.0 / 1134 | **3.3 / 1419** |
| Writes attempted | 0 | 0 | 0 | **0** |

**What each component contributes.** Results from the live ablation, which switches off one
component at a time ([eval/results/ablation/ablation.md](eval/results/ablation/ablation.md)):

| Component switched off | Effect, compared with the full system |
|---|---|
| Semantic verifier | Ambiguity flagged falls from **7/12 to 0/12**; correct answers fall from 47 to 38 of 60 |
| Neo4j retrieval (flat schema instead) | Hard accuracy falls from 12 to 9 of 20; over-refusal rises from 8 to 13 of 44 |
| Optimizer | Correct answers fall from 47 to 45; little effect on this small database |

**Optimizer.** The optimizer was invoked on 111 live runs and rewrote 2 queries. Both rewrites
returned the same rows (100% result equality). On a controlled benchmark with a large seeded
database, the accepted rewrites ran a median **2.06× faster** (7.2 ms to 3.5 ms). Six other
proposed rewrites were rejected: 2 by the DISTINCT guard, 2 by the equality gate, and 2 because the
plan did not improve ([report](eval/results/optimizer_dual_benchmark_20261121_191711.md)).

**Latency.** Median end-to-end latency is 7.8 s overall and 11.1 s on answered questions, which
meets the stakeholder's target of under 15 s. On the original 17 questions, p95 latency fell from
35.7 s to 16.7 s after the latency work ([latency.md](eval/results/latency/latency.md)).

> [!NOTE]
> **Honest reading.** QueryMind's clear gain over b1 is stating assumptions. It ties b1 on accuracy
> and refusals and costs about 3× the calls. Over the whole set, QueryMind alone answered 9 questions
> correctly against 3 for b1, but this difference is not significant at n = 60 (exact McNemar
> p = 0.15). Three targets are not yet met: hard accuracy (60% against ≥70%), ambiguity flagging
> (58% against ≥75%) and over-refusal (8 against ≤1). On a 50-question Spider 1.0 pilot, QueryMind
> scored 36/50 against 37/50 for b1.
>
> Evaluation planned in Milestone 1 that was not run: BIRD, Spider 2.0-Lite, BEAVER, and a user
> trust study.

## Getting started

### Prerequisites

- Python **3.11+**, plus `make` (optional; every target is a plain command).
- *Optional:* Docker, to run Neo4j for graph retrieval. Without it, QueryMind falls back to the flat
  schema and says so in the trace.
- *Optional:* an OpenAI-compatible API key, for live answers. Tests and the offline demo need no key.

### Installation

```bash
git clone https://github.com/Ushnesha/queryMind.git
cd queryMind
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-schema.txt   # optional: Neo4j driver
cp .env.example .env
make seed                                # small demo database at data/analytics.db
```

With `uv`, the equivalent is `uv venv --python 3.11 .venv && uv pip install -r requirements.txt`.

### Configuration

Credentials go in `.env`, which git ignores. Defaults live in
[config/settings.yaml](config/settings.yaml), whose `model.provider: mock` keeps fresh checkouts
offline.

| Variable | Purpose |
|---|---|
| `QUERYMIND_PROVIDER` | `opencode` or `openai` to use a live model. If unset, the offline mock is used. |
| `OPENCODE_BASE_URL`, `OPENCODE_API_KEY`, `COMPLETION_MODEL` | Gateway endpoint, key, and model (default `openai/devstral2-123b`). |
| `SQLITE_DB` | Database to query (default `data/analytics.db`). |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | Neo4j connection for graph retrieval. |
| `SPIDER_DATA_ROOT` | Folder of Spider SQLite files, shown in the UI's database picker. |

Starting Neo4j and loading the schema graph:

```bash
docker compose -f compose.neo4j.yaml up -d
python -m scripts.build_schema_graph --db data/analytics.db --upload
```

## Usage

### Quickstart: offline, no key needed

```bash
make demo
# runs: python -m src.run --schema-mode flat --question "Who are the top 3 customers by total spending?"
```

The output is JSON with the answer, rows, SQL history, assumptions, verification flags and trace.
The mock provider supports only customer-count and top-N spending questions. Use a live model for
anything else.

### Common workflows

**1. Use the web UI** (this is how the demo above was recorded):

```bash
make ui                                            # Streamlit on the demo database
make ui DEMO_DB=data/stakeholder_analytics.db      # stakeholder's 3-table DB: run `make stakeholder-baseline` first; needs a live model
```

**2. Ask from the command line with a live model**:

```bash
QUERYMIND_PROVIDER=opencode python -m src.run \
  --db-path data/stakeholder_analytics.db --schema-mode neo4j \
  --question "What is the profit margin per category?" --trace logs/run.jsonl
```

`status` is `success`, `refused` (with `missing_fields`) or `error`. The exit code is 1 only for an
error.

**3. Reproduce the evaluation**:

```bash
make stakeholder-baseline    # clone the stakeholder baseline, seed its DB, build the graph
make report-eval-60          # live: b0, b1, b2, QueryMind, QueryMind-flat on 60 questions
make report-score            # re-score with the stakeholder's scorer -> eval/results/report/results.md
make ablation-live && make ablation-score   # per-component ablation
make latency                 # per-agent latency breakdown
make benchmark               # optimizer benchmark (needs data/spider_data)
```

> [!TIP]
> The committed traces under [eval/results/](eval/results/) let anyone re-score every number in the
> results tables with `make report-score`, without an API key.

### Running tests

```bash
make test        # or: python -m pytest -q
```

The tests run offline: they use the mock model, block network sockets, and create temporary
databases. `tests/test_questions_60.py` and one ablation test also need the stakeholder baseline
from `make stakeholder-baseline`; without it they skip or fail.

## Project structure

```text
queryMind/
├── app.py                  # Streamlit UI
├── config/settings.yaml    # defaults: provider, retry limits, schema mode
├── src/
│   ├── orchestrator.py     # routing, repair loop, flat-schema retry, limits
│   ├── state.py · trace.py # shared AgentState and JSONL traces
│   ├── agents/             # SQL generator, response generator
│   ├── schema/             # Neo4j graph build/store/retrieve, flat schema, relevance
│   ├── verifiers/          # safety, syntax, semantic, result checks
│   ├── optimizer/          # EXPLAIN parsing, rewrite, equality gate, DISTINCT guard
│   ├── evaluation/         # harness, metrics, b2, ablation, stakeholder adapter
│   ├── baseline.py · db.py · llm.py · score.py
├── scripts/                # seeding, graph upload, evaluation runners and scorers
├── eval/
│   ├── questions_60.yaml   # frozen 60-question set (+ new_questions/ sources)
│   ├── spider_pilot/       # 50-question Spider 1.0 pilot
│   └── results/            # committed traces and reports
├── tests/                  # pytest suite (offline)
└── docs/                   # interfaces, development, integration, experiments
```

Deeper documentation:

- [docs/INTERFACES.md](docs/INTERFACES.md): public contracts.
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): branches and shared files.
- [docs/INTEGRATION.md](docs/INTEGRATION.md) and [docs/VALIDATION.md](docs/VALIDATION.md): validation.
- [docs/SCHEMA_EXPERIMENT.md](docs/SCHEMA_EXPERIMENT.md): the Neo4j vs flat-schema experiment.
- [docs/R1_SCHEMA_RETRY.md](docs/R1_SCHEMA_RETRY.md): the flat-schema retry.

## Contributing

1. Branch from `main` (`feature/<topic>`), and keep the shared interfaces in
   [docs/INTERFACES.md](docs/INTERFACES.md) unchanged.
2. Add tests, then run `make test` before opening a pull request against `main`.
3. Coordinate with the integration owner before changing `src/state.py`,
   `config/settings.yaml`, `requirements.txt` or the `Makefile`.
4. Never commit `.env`, databases or API keys. `.gitignore` covers them.

Report bugs and questions in [GitHub Issues](https://github.com/Ushnesha/queryMind/issues).

## Team contributions

Every claim below links to a commit, pull request, or file in this repository. Commit
links point to `github.com/Ushnesha/queryMind`. A few files were removed from `main` in
the final cleanup ([`0dc2fc8`](https://github.com/Ushnesha/queryMind/commit/0dc2fc8)), so they
are linked at commit [`af560de`](https://github.com/Ushnesha/queryMind/tree/af560de), the
last commit that contains them.

Work was split in two phases:

- **Milestone 2** (Nov 4–8): one component per member, each on its own feature branch.
- **Milestone 3** (Nov 17–21): fixes and evaluation for the poster, tracked as items R1–R7.

| Member | Milestone 2 component | Milestone 3 items | Non-merge commits |
|---|---|---|---:|
| Ushnesha Daripa | Shared architecture, Neo4j schema graph (with Karthikeyan), evaluation harness and Streamlit UI, integration | Evaluation lead: report harness, live runs, 60-question set freeze (R4), Spider pilot | 21 |
| Karthikeyan Murugan | Neo4j schema graph (with Ushnesha) | R1 schema-retrieval fix, R4 question set coordination | 7 |
| Vineeth Subramaniam Jayasankar | Orchestrator, SQL generation, repair loop | R5 optimizer at scale | 8 |
| Sehastrajit Selvachandran | Semantic and result verifiers | R6 latency, R1 flat-schema retry, R3 live ablation | 2 (large; see below) |
| Samyogita Bhandari | Query optimizer | R7 verifier quality analysis, second annotation | 18 |

Commit counts come from `git shortlog -sn --all --no-merges`. They measure how often a
person committed, not how much they did. Sehastrajit, for example, delivered his work in
two commits of about 1,000 and 1,900 lines.

### Ushnesha Daripa: architecture, evaluation lead, integration

- **Shared architecture.** Set up the bootstrap that every branch built on: the shared `AgentState`, the
  node interfaces, the config and the mock provider.
  [`7bb8c2b`](https://github.com/Ushnesha/queryMind/commit/7bb8c2b),
  [src/state.py](src/state.py), [docs/INTERFACES.md](docs/INTERFACES.md).
- **Neo4j schema graph and the graph-vs-flat retrieval experiment**, jointly with Karthikeyan (see his
  entry). Commit [`1a81210`](https://github.com/Ushnesha/queryMind/commit/1a81210), merged through
  [PR #2](https://github.com/Ushnesha/queryMind/pull/2).
  Files: [src/schema/neo4j_store.py](src/schema/neo4j_store.py),
  [src/schema/spider_experiment.py](src/schema/spider_experiment.py),
  [docs/SCHEMA_EXPERIMENT.md](docs/SCHEMA_EXPERIMENT.md), with results in
  [eval/results/schema_spider_neo4j_retrieval.md](eval/results/schema_spider_neo4j_retrieval.md).
- **Evaluation harness, b2 self-consistency arm and Streamlit UI** (Milestone 2).
  Commits [`74866e6`](https://github.com/Ushnesha/queryMind/commit/74866e6) and
  [`0c784f5`](https://github.com/Ushnesha/queryMind/commit/0c784f5).
  Files: [src/evaluation/](src/evaluation/), [app.py](app.py), [src/evaluation/b2.py](src/evaluation/b2.py).
  Tests: [tests/test_ui.py](tests/test_ui.py), [tests/test_b2.py](tests/test_b2.py),
  [tests/test_metrics.py](tests/test_metrics.py).
- **Integrated the five Milestone 2 branches into one pipeline.** Merges
  [`c08afa4`](https://github.com/Ushnesha/queryMind/commit/c08afa4) (optimizer),
  [`030dcfb`](https://github.com/Ushnesha/queryMind/commit/030dcfb) (verifiers) and
  [`50d444f`](https://github.com/Ushnesha/queryMind/commit/50d444f) (evaluation/UI), then the unified
  demo in [`d5e9aaa`](https://github.com/Ushnesha/queryMind/commit/d5e9aaa). Validation notes are in
  [docs/INTEGRATION.md](docs/INTEGRATION.md).
- **Report evaluation against the stakeholder's unmodified scorer** (Milestone 3).
  Commit [`d3308f0`](https://github.com/Ushnesha/queryMind/commit/d3308f0).
  Files: [scripts/run_report_eval.py](scripts/run_report_eval.py),
  [scripts/score_report_eval.py](scripts/score_report_eval.py) (Wilson intervals, McNemar tests),
  [src/evaluation/stakeholder.py](src/evaluation/stakeholder.py).
- **Live runs for the results table** (evaluation work beyond the code). Ran five arms × 60 questions
  × 3 repeats, plus the Spider pilot. Commits
  [`d66d76a`](https://github.com/Ushnesha/queryMind/commit/d66d76a),
  [`95fc8a3`](https://github.com/Ushnesha/queryMind/commit/95fc8a3),
  [`c924b6d`](https://github.com/Ushnesha/queryMind/commit/c924b6d) and
  [`af560de`](https://github.com/Ushnesha/queryMind/commit/af560de).
  Results are in [eval/results/report/results.md](eval/results/report/results.md), and the raw traces are in
  [eval/results/report/](eval/results/report/) for offline re-scoring.
- **Gateway reliability fixes.** TLS verification with certifi in
  [`5356ac0`](https://github.com/Ushnesha/queryMind/commit/5356ac0); provider-error marking in
  [`66711d4`](https://github.com/Ushnesha/queryMind/commit/66711d4).
- **60-question set (data preparation).**
  - Wrote 9 questions: [eval/new_questions/member1.yaml](eval/new_questions/member1.yaml).
  - Converted the member5 questions: [member5_converted.yaml](eval/new_questions/member5_converted.yaml).
  - Built the 15/20/15/10 mix and froze it: [`d81b900`](https://github.com/Ushnesha/queryMind/commit/d81b900),
    [`ec16c7d`](https://github.com/Ushnesha/queryMind/commit/ec16c7d), giving
    [eval/questions_60.yaml](eval/questions_60.yaml).
  - Built the 50-question Spider pilot: [scripts/build_spider_pilot.py](scripts/build_spider_pilot.py),
    [eval/spider_pilot/](eval/spider_pilot/).
- **Poster numbers and figures.**
  [scripts/make_poster_figures.py](https://github.com/Ushnesha/queryMind/blob/af560de/scripts/make_poster_figures.py)
  and the shared style module
  [scripts/poster_style.py](https://github.com/Ushnesha/queryMind/blob/af560de/scripts/poster_style.py).
  Release tag: `poster-freeze`.

### Karthikeyan Murugan: schema retrieval and the 60-question set

- **Neo4j schema graph** (Milestone 2), jointly with Ushnesha. The work is under
  [src/schema/](src/schema/) and [scripts/build_schema_graph.py](scripts/build_schema_graph.py), merged
  through [PR #2](https://github.com/Ushnesha/queryMind/pull/2). It was committed under Ushnesha's name
  in [`1a81210`](https://github.com/Ushnesha/queryMind/commit/1a81210), so git does not show his share.
  The team agreed to credit it jointly.
- **R1: fix for the retriever leaving out needed tables.** In Milestone 2, Neo4j mode refused 6/11
  answerable questions, against 3/11 for flat mode. He added foreign-key neighbours to the retrieved
  tables:
  - [`cb089d4`](https://github.com/Ushnesha/queryMind/commit/cb089d4): add direct foreign-key neighbours.
  - [`f454763`](https://github.com/Ushnesha/queryMind/commit/f454763): add them only for tables that join
    no other table.
  - Code in [src/schema/relevance.py](src/schema/relevance.py) and
    [src/schema/neo4j_retriever.py](src/schema/neo4j_retriever.py).
  - Regression tests and benchmark re-run in
    [`82b25ae`](https://github.com/Ushnesha/queryMind/commit/82b25ae) ([tests/test_schema.py](tests/test_schema.py)).
- **R1 spec for the flat-schema retry**, which Sehastrajit implemented.
  [`c6c1e9d`](https://github.com/Ushnesha/queryMind/commit/c6c1e9d), in
  [docs/R1_SCHEMA_RETRY.md](docs/R1_SCHEMA_RETRY.md).
  - Outcome: on the 60-question set, Neo4j-mode over-refusal is 8/44 against 13/44 for flat mode
    ([results.md](eval/results/report/results.md)).
- **R4: 60-question set coordination (data preparation).**
  - Wrote 8 questions: [eval/new_questions/member2.yaml](eval/new_questions/member2.yaml),
    [`9521c60`](https://github.com/Ushnesha/queryMind/commit/9521c60).
  - Merged the members' questions into
    [eval/questions_60.yaml](eval/questions_60.yaml): [`09b60d0`](https://github.com/Ushnesha/queryMind/commit/09b60d0).
  - Wrote the validation tests [tests/test_questions_60.py](tests/test_questions_60.py).
- **"Failure → fix" poster panel.** [`938e4bc`](https://github.com/Ushnesha/queryMind/commit/938e4bc),
  [scripts/make_r1_figures.py](https://github.com/Ushnesha/queryMind/blob/af560de/scripts/make_r1_figures.py).

### Vineeth Subramaniam Jayasankar: orchestrator, SQL generation, optimizer at scale

- **Orchestrator, SQL generation and the self-correcting repair loop** (Milestone 2).
  Opened [PR #1](https://github.com/Ushnesha/queryMind/pull/1) and reviewed and merged
  [PR #2](https://github.com/Ushnesha/queryMind/pull/2).
  - [`bc31646`](https://github.com/Ushnesha/queryMind/commit/bc31646): SQL generation, repair prompting
    and the live provider.
  - [`049c4c5`](https://github.com/Ushnesha/queryMind/commit/049c4c5): unified repair routing and
    observability.
  - [`eb62d2b`](https://github.com/Ushnesha/queryMind/commit/eb62d2b): orchestrator hardening and
    integration tests.
  - Files: [src/agents/generator.py](src/agents/generator.py), [src/orchestrator.py](src/orchestrator.py),
    [src/llm.py](src/llm.py).
  - Tests: [tests/test_orchestrator.py](tests/test_orchestrator.py),
    [tests/test_generator.py](tests/test_generator.py).
- **R5: optimizer at scale** ([PR #4](https://github.com/Ushnesha/queryMind/pull/4)).
  - [`97b9181`](https://github.com/Ushnesha/queryMind/commit/97b9181): reproducible large seeded database
    ([scripts/seed_large_db.py](scripts/seed_large_db.py), [tests/test_seed_large_db.py](tests/test_seed_large_db.py)).
  - [`d94e7f2`](https://github.com/Ushnesha/queryMind/commit/d94e7f2): key-aware DISTINCT safety guard,
    which rejects rewrites that could change duplicate rows
    ([src/optimizer/distinct_guard.py](src/optimizer/distinct_guard.py)).
  - [`8b6c2b3`](https://github.com/Ushnesha/queryMind/commit/8b6c2b3): dual-database benchmark
    ([scripts/benchmark_optimizer.py](scripts/benchmark_optimizer.py), [eval/optimizer_cases.yaml](eval/optimizer_cases.yaml)).
  - [`2215ae4`](https://github.com/Ushnesha/queryMind/commit/2215ae4): frozen-trace replay and poster
    evidence.
  - Outcome: both accepted rewrites returned the same rows on both databases, with a median 2.06× speed-up
    on the large database. See
    [optimizer_dual_benchmark_20261121_191711.md](eval/results/optimizer_dual_benchmark_20261121_191711.md).
- **60-question set (data preparation).** Wrote 7 questions:
  [eval/new_questions/member5.yaml](eval/new_questions/member5.yaml).

### Sehastrajit Selvachandran: verifiers, latency, ablation

- **Semantic and result verifiers** (Milestone 2), commit
  [`7668be6`](https://github.com/Ushnesha/queryMind/commit/7668be6), about 1,070 lines.
  - Files: [src/verifiers/semantic.py](src/verifiers/semantic.py),
    [src/verifiers/result.py](src/verifiers/result.py), [src/verifiers/cues.py](src/verifiers/cues.py),
    [src/verifiers/judge.py](src/verifiers/judge.py).
  - Tests: [tests/test_semantic.py](tests/test_semantic.py), [tests/test_result.py](tests/test_result.py).
  - Evidence of value: the ablation shows that removing the semantic verifier drops ambiguity flagging
    from 7/12 to 0/12 ([eval/results/ablation/ablation.md](eval/results/ablation/ablation.md)).
- **R6 latency, R1 flat-schema retry and R3 live ablation** (Milestone 3),
  [PR #8](https://github.com/Ushnesha/queryMind/pull/8), commit
  [`9931dd5`](https://github.com/Ushnesha/queryMind/commit/9931dd5), about 1,860 lines.
  - R6 latency: [scripts/analyze_latency.py](scripts/analyze_latency.py). On the same questions, p95
    latency fell from 35.7 s to 16.7 s ([eval/results/latency/latency.md](eval/results/latency/latency.md)).
  - R1 retry: implemented in [src/orchestrator.py](src/orchestrator.py), tested by
    [tests/test_schema_retry.py](tests/test_schema_retry.py).
  - R3 ablation: [scripts/run_live_ablation.py](scripts/run_live_ablation.py) and
    [scripts/score_ablation.py](scripts/score_ablation.py) (Newcombe intervals, McNemar tests). Results
    are in [eval/results/ablation/](eval/results/ablation/).
  - Tests: [tests/test_latency.py](tests/test_latency.py), [tests/test_member3_analysis.py](tests/test_member3_analysis.py).
- **60-question set (data preparation).** Wrote 8 questions:
  [eval/new_questions/member3.yaml](eval/new_questions/member3.yaml).

### Samyogita Bhandari: query optimizer, verifier quality, annotation

- **Query optimizer** (Milestone 2), [PR #3](https://github.com/Ushnesha/queryMind/pull/3).
  - [`71a7d7f`](https://github.com/Ushnesha/queryMind/commit/71a7d7f): plan-signal parser.
  - [`fdda9da`](https://github.com/Ushnesha/queryMind/commit/fdda9da): result-equality gate, with timeout,
    row-order and float handling.
  - [`1f94892`](https://github.com/Ushnesha/queryMind/commit/1f94892): triggers and LLM rewrite, accepted
    only through the gate.
  - [`0c2414b`](https://github.com/Ushnesha/queryMind/commit/0c2414b): a rewrite must also improve the
    query plan.
  - [`7bb942e`](https://github.com/Ushnesha/queryMind/commit/7bb942e): Spider optimizer benchmark.
  - Files: [src/optimizer/optimizer.py](src/optimizer/optimizer.py),
    [src/optimizer/equality.py](src/optimizer/equality.py), [src/optimizer/explain.py](src/optimizer/explain.py).
  - Tests: [tests/test_optimizer.py](tests/test_optimizer.py).
- **R7: verifier quality** ([PR #7](https://github.com/Ushnesha/queryMind/pull/7); earlier drafts in
  [PR #5](https://github.com/Ushnesha/queryMind/pull/5) and [PR #6](https://github.com/Ushnesha/queryMind/pull/6)
  were closed in its favour).
  - [`8e4f41e`](https://github.com/Ushnesha/queryMind/commit/8e4f41e): semantic-verifier precision and
    recall, and firing rates for the 14 result checks
    ([scripts/analyze_verifiers.py](scripts/analyze_verifiers.py)).
  - Output: [eval/results/verifier_semantic.csv](eval/results/verifier_semantic.csv) and
    [verifier_checks.csv](eval/results/verifier_checks.csv).
  - Example: "not answerable" detection has 16/16 recall and 16/24 precision on the 60-question set.
- **Second annotation of the ambiguous questions (data preparation).**
  - [`c8b7c8e`](https://github.com/Ushnesha/queryMind/commit/c8b7c8e): agreement script and annotation
    template ([scripts/annotation_agreement.py](scripts/annotation_agreement.py)).
  - [`5a60830`](https://github.com/Ushnesha/queryMind/commit/5a60830): her labels, in
    [eval/annotations/member4_ambiguous.yaml](eval/annotations/member4_ambiguous.yaml).
  - The agreement score itself has not been computed yet.
- **60-question set (data preparation).** Wrote 8 questions:
  [eval/new_questions/member4.yaml](eval/new_questions/member4.yaml),
  [`4c1cff9`](https://github.com/Ushnesha/queryMind/commit/4c1cff9).
- **Poster panels and handoff.** "How we verify" and the example-interactions strip
  ([`ff0f6cd`](https://github.com/Ushnesha/queryMind/commit/ff0f6cd),
  [`872b7e2`](https://github.com/Ushnesha/queryMind/commit/872b7e2)), and the
  [R7 handoff doc](https://github.com/Ushnesha/queryMind/blob/af560de/eval/R7_HANDOFF.md).

### How to verify

```bash
git shortlog -sn --all --no-merges            # commits per author
git log --all --author="<name>" --stat        # what each person changed
git log --follow --format='%h %an %s' -- <file>   # who changed a given file
```

Pull requests: <https://github.com/Ushnesha/queryMind/pulls?q=is%3Apr>. The
`milestone3/mem1_impl` and `milestone3/mem2_impl` branches were merged locally by the
integration owner, without a pull request. Their commits still carry their authors' names.

## License & credits

> [!WARNING]
> No open-source license has been chosen yet, and the repository has no `LICENSE` file. Until one is
> added, default copyright applies; ask the authors before reusing the code.

- **Stakeholder and baseline:** Vinay Kumar Veeramallu. He provided the
  [agentic-sql-analyst](https://github.com/Vinay-K-Veeramallu/agentic-sql-analyst) baseline (arms b0 and
  b1), the scorer, and the original evaluation questions. He also suggested adding the optimizer agent.
- **Data:** [Spider 1.0](https://yale-lily.github.io/spider) (Yu et al., 2018; CC BY-SA 4.0), used for
  the 50-question pilot.
- **Model access:** the ASU OpenCode gateway.
- **Course:** a capstone project for an Agentic AI course at Arizona State University, by Group 18.
