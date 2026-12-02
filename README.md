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
the final cleanup ([`2768501`](https://github.com/Ushnesha/queryMind/commit/2768501)), so they
are linked at commit [`91dedac`](https://github.com/Ushnesha/queryMind/tree/91dedac), the
last commit that contains them.

| Student | GitHub username | Specific contributions | Supporting evidence |
|---|---|---|---|
| Ushnesha Daripa | [@Ushnesha](https://github.com/Ushnesha) | **Components:**<br>• shared architecture (`AgentState`, interfaces, mock provider)<br>• Neo4j schema graph and graph-vs-flat experiment (with Karthikeyan)<br>• evaluation harness, b2 arm and Streamlit UI<br>• integration of all five Milestone 2 branches<br>**Experiments (evaluation lead):**<br>• report runner and scorer adapter<br>• live runs: 5 systems × 60 questions × 3 repeats, plus the Spider pilot<br>**Data:**<br>• 9 questions<br>• built and froze the 60-question set and the 50-question Spider pilot | **Commits:**<br>[`7bb8c2b`](https://github.com/Ushnesha/queryMind/commit/7bb8c2b), [`1a81210`](https://github.com/Ushnesha/queryMind/commit/1a81210), [`0c784f5`](https://github.com/Ushnesha/queryMind/commit/0c784f5), [`89a285f`](https://github.com/Ushnesha/queryMind/commit/89a285f), [`fb3314b`](https://github.com/Ushnesha/queryMind/commit/fb3314b), [`e460e5c`](https://github.com/Ushnesha/queryMind/commit/e460e5c), [`384ffb7`](https://github.com/Ushnesha/queryMind/commit/384ffb7), [`1c4fb55`](https://github.com/Ushnesha/queryMind/commit/1c4fb55), [`bf2f47c`](https://github.com/Ushnesha/queryMind/commit/bf2f47c), [`5dd3544`](https://github.com/Ushnesha/queryMind/commit/5dd3544)<br>**PR:** [#2](https://github.com/Ushnesha/queryMind/pull/2)<br>**Files:** [src/state.py](src/state.py), [src/evaluation/](src/evaluation/), [app.py](app.py), [scripts/run_report_eval.py](scripts/run_report_eval.py), [eval/questions_60.yaml](eval/questions_60.yaml), [eval/new_questions/member1.yaml](eval/new_questions/member1.yaml), [eval/spider_pilot/](eval/spider_pilot/)<br>**Results:** [results.md](eval/results/report/results.md) |
| Karthikeyan Murugan | [@karthikkatu](https://github.com/karthikkatu) | **Components:**<br>• Neo4j schema graph (with Ushnesha)<br>• R1 retrieval fix: adds foreign-key neighbours, so needed tables are no longer missed<br>• R1 flat-schema retry spec<br>**Data:**<br>• R4 coordination: merged all members' questions into the 60-question set<br>• 8 questions<br>• set validation tests<br>**Poster:** "Failure → fix" panel | **Commits:**<br>[`5a28063`](https://github.com/Ushnesha/queryMind/commit/5a28063), [`d412f76`](https://github.com/Ushnesha/queryMind/commit/d412f76), [`61cce79`](https://github.com/Ushnesha/queryMind/commit/61cce79), [`ed7f7ba`](https://github.com/Ushnesha/queryMind/commit/ed7f7ba), [`bd269e2`](https://github.com/Ushnesha/queryMind/commit/bd269e2), [`0fcd925`](https://github.com/Ushnesha/queryMind/commit/0fcd925), [`876143d`](https://github.com/Ushnesha/queryMind/commit/876143d)<br>**PR:** [#2](https://github.com/Ushnesha/queryMind/pull/2)<br>**Files:** [src/schema/relevance.py](src/schema/relevance.py), [src/schema/neo4j_retriever.py](src/schema/neo4j_retriever.py), [docs/R1_SCHEMA_RETRY.md](docs/R1_SCHEMA_RETRY.md), [eval/new_questions/member2.yaml](eval/new_questions/member2.yaml), [tests/test_questions_60.py](tests/test_questions_60.py) |
| Vineeth Subramaniam Jayasankar | [@vineeth-utd](https://github.com/vineeth-utd) | **Components:**<br>• orchestrator, SQL generator, repair loop and live LLM provider<br>• R5 optimizer at scale: large seeded database generator, key-aware DISTINCT guard, dual-database benchmark<br>**Experiments:**<br>• optimizer benchmark: both accepted rewrites returned the same rows, median 2.06× faster<br>**Data:** 7 questions | **Commits:**<br>[`bc31646`](https://github.com/Ushnesha/queryMind/commit/bc31646), [`049c4c5`](https://github.com/Ushnesha/queryMind/commit/049c4c5), [`eb62d2b`](https://github.com/Ushnesha/queryMind/commit/eb62d2b), [`111f2a0`](https://github.com/Ushnesha/queryMind/commit/111f2a0), [`48705a9`](https://github.com/Ushnesha/queryMind/commit/48705a9), [`90fb7ae`](https://github.com/Ushnesha/queryMind/commit/90fb7ae), [`698aa7a`](https://github.com/Ushnesha/queryMind/commit/698aa7a)<br>**PRs:** [#1](https://github.com/Ushnesha/queryMind/pull/1), [#4](https://github.com/Ushnesha/queryMind/pull/4)<br>**Files:** [src/orchestrator.py](src/orchestrator.py), [src/agents/generator.py](src/agents/generator.py), [src/optimizer/distinct_guard.py](src/optimizer/distinct_guard.py), [scripts/seed_large_db.py](scripts/seed_large_db.py), [scripts/benchmark_optimizer.py](scripts/benchmark_optimizer.py), [eval/new_questions/member5.yaml](eval/new_questions/member5.yaml)<br>**Results:** [optimizer benchmark](eval/results/optimizer_dual_benchmark_20261121_191711.md) |
| Sehastrajit Selvachandran | [@Sehastrajit-S](https://github.com/Sehastrajit-S) | **Components:**<br>• semantic verifier<br>• result verifier, with its result-sanity checks<br>• R1 flat-schema retry in the orchestrator<br>**Experiments:**<br>• R6 latency: p95 fell from 35.7 s to 16.7 s<br>• R3 live per-component ablation<br>**Data:** 8 questions | **Commits:**<br>[`3cd2cc8`](https://github.com/Ushnesha/queryMind/commit/3cd2cc8), [`ecf65d7`](https://github.com/Ushnesha/queryMind/commit/ecf65d7)<br>**PR:** [#8](https://github.com/Ushnesha/queryMind/pull/8)<br>**Files:** [src/verifiers/semantic.py](src/verifiers/semantic.py), [src/verifiers/result.py](src/verifiers/result.py), [scripts/analyze_latency.py](scripts/analyze_latency.py), [scripts/run_live_ablation.py](scripts/run_live_ablation.py), [eval/new_questions/member3.yaml](eval/new_questions/member3.yaml)<br>**Results:** [latency.md](eval/results/latency/latency.md), [ablation.md](eval/results/ablation/ablation.md) |
| Samyogita Bhandari | [@atigoymas](https://github.com/atigoymas) | **Components:**<br>• query optimizer: plan parser, result-equality gate, LLM rewrite, plan-improvement rule, Spider benchmark<br>**Experiments:**<br>• R7 verifier quality: semantic-verifier precision and recall, firing rates for the result checks<br>**Data:**<br>• second annotation of the ambiguous questions<br>• 8 questions<br>**Poster:** "How we verify" panel and example interactions | **Commits:**<br>[`71a7d7f`](https://github.com/Ushnesha/queryMind/commit/71a7d7f), [`fdda9da`](https://github.com/Ushnesha/queryMind/commit/fdda9da), [`1f94892`](https://github.com/Ushnesha/queryMind/commit/1f94892), [`39b503e`](https://github.com/Ushnesha/queryMind/commit/39b503e), [`d038fcf`](https://github.com/Ushnesha/queryMind/commit/d038fcf), [`bbe3e4a`](https://github.com/Ushnesha/queryMind/commit/bbe3e4a), [`3869b4c`](https://github.com/Ushnesha/queryMind/commit/3869b4c), [`3e485ff`](https://github.com/Ushnesha/queryMind/commit/3e485ff), [`bb83fb3`](https://github.com/Ushnesha/queryMind/commit/bb83fb3), [`c23ec04`](https://github.com/Ushnesha/queryMind/commit/c23ec04)<br>**PRs:** [#3](https://github.com/Ushnesha/queryMind/pull/3), [#7](https://github.com/Ushnesha/queryMind/pull/7)<br>**Files:** [src/optimizer/](src/optimizer/), [scripts/analyze_verifiers.py](scripts/analyze_verifiers.py), [eval/annotations/member4_ambiguous.yaml](eval/annotations/member4_ambiguous.yaml), [eval/new_questions/member4.yaml](eval/new_questions/member4.yaml)<br>**Results:** [verifier_semantic.csv](eval/results/verifier_semantic.csv) |

The sections below give more detail and evidence for each member.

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
  [`3509674`](https://github.com/Ushnesha/queryMind/commit/3509674) (optimizer),
  [`676fdd8`](https://github.com/Ushnesha/queryMind/commit/676fdd8) (verifiers) and
  [`1fc9b8e`](https://github.com/Ushnesha/queryMind/commit/1fc9b8e) (evaluation/UI), then the unified
  demo in [`89a285f`](https://github.com/Ushnesha/queryMind/commit/89a285f). Validation notes are in
  [docs/INTEGRATION.md](docs/INTEGRATION.md).
- **Report evaluation against the stakeholder's unmodified scorer** (Milestone 3).
  Commit [`fb3314b`](https://github.com/Ushnesha/queryMind/commit/fb3314b).
  Files: [scripts/run_report_eval.py](scripts/run_report_eval.py),
  [scripts/score_report_eval.py](scripts/score_report_eval.py) (Wilson intervals, McNemar tests),
  [src/evaluation/stakeholder.py](src/evaluation/stakeholder.py).
- **Live runs for the results table** (evaluation work beyond the code). Ran five arms × 60 questions
  × 3 repeats, plus the Spider pilot. Commits
  [`e460e5c`](https://github.com/Ushnesha/queryMind/commit/e460e5c),
  [`384ffb7`](https://github.com/Ushnesha/queryMind/commit/384ffb7),
  [`1c4fb55`](https://github.com/Ushnesha/queryMind/commit/1c4fb55) and
  [`91dedac`](https://github.com/Ushnesha/queryMind/commit/91dedac).
  Results are in [eval/results/report/results.md](eval/results/report/results.md), and the raw traces are in
  [eval/results/report/](eval/results/report/) for offline re-scoring.
- **Gateway reliability fixes.** TLS verification with certifi in
  [`dbb893a`](https://github.com/Ushnesha/queryMind/commit/dbb893a); provider-error marking in
  [`41a171c`](https://github.com/Ushnesha/queryMind/commit/41a171c).
- **60-question set (data preparation).**
  - Wrote 9 questions: [eval/new_questions/member1.yaml](eval/new_questions/member1.yaml).
  - Converted the member5 questions: [member5_converted.yaml](eval/new_questions/member5_converted.yaml).
  - Built the 15/20/15/10 mix and froze it: [`bf2f47c`](https://github.com/Ushnesha/queryMind/commit/bf2f47c),
    [`5dd3544`](https://github.com/Ushnesha/queryMind/commit/5dd3544), giving
    [eval/questions_60.yaml](eval/questions_60.yaml).
  - Built the 50-question Spider pilot: [scripts/build_spider_pilot.py](scripts/build_spider_pilot.py),
    [eval/spider_pilot/](eval/spider_pilot/).
- **Poster numbers and figures.**
  [scripts/make_poster_figures.py](https://github.com/Ushnesha/queryMind/blob/91dedac/scripts/make_poster_figures.py)
  and the shared style module
  [scripts/poster_style.py](https://github.com/Ushnesha/queryMind/blob/91dedac/scripts/poster_style.py).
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
  - [`5a28063`](https://github.com/Ushnesha/queryMind/commit/5a28063): add direct foreign-key neighbours.
  - [`d412f76`](https://github.com/Ushnesha/queryMind/commit/d412f76): add them only for tables that join
    no other table.
  - Code in [src/schema/relevance.py](src/schema/relevance.py) and
    [src/schema/neo4j_retriever.py](src/schema/neo4j_retriever.py).
  - Regression tests and benchmark re-run in
    [`61cce79`](https://github.com/Ushnesha/queryMind/commit/61cce79) ([tests/test_schema.py](tests/test_schema.py)).
- **R1 spec for the flat-schema retry**, which Sehastrajit implemented.
  [`ed7f7ba`](https://github.com/Ushnesha/queryMind/commit/ed7f7ba), in
  [docs/R1_SCHEMA_RETRY.md](docs/R1_SCHEMA_RETRY.md).
  - Outcome: on the 60-question set, Neo4j-mode over-refusal is 8/44 against 13/44 for flat mode
    ([results.md](eval/results/report/results.md)).
- **R4: 60-question set coordination (data preparation).**
  - Wrote 8 questions: [eval/new_questions/member2.yaml](eval/new_questions/member2.yaml),
    [`bd269e2`](https://github.com/Ushnesha/queryMind/commit/bd269e2).
  - Merged the members' questions into
    [eval/questions_60.yaml](eval/questions_60.yaml): [`0fcd925`](https://github.com/Ushnesha/queryMind/commit/0fcd925).
  - Wrote the validation tests [tests/test_questions_60.py](tests/test_questions_60.py).
- **"Failure → fix" poster panel.** [`876143d`](https://github.com/Ushnesha/queryMind/commit/876143d),
  [scripts/make_r1_figures.py](https://github.com/Ushnesha/queryMind/blob/91dedac/scripts/make_r1_figures.py).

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
  - [`111f2a0`](https://github.com/Ushnesha/queryMind/commit/111f2a0): reproducible large seeded database
    ([scripts/seed_large_db.py](scripts/seed_large_db.py), [tests/test_seed_large_db.py](tests/test_seed_large_db.py)).
  - [`48705a9`](https://github.com/Ushnesha/queryMind/commit/48705a9): key-aware DISTINCT safety guard,
    which rejects rewrites that could change duplicate rows
    ([src/optimizer/distinct_guard.py](src/optimizer/distinct_guard.py)).
  - [`90fb7ae`](https://github.com/Ushnesha/queryMind/commit/90fb7ae): dual-database benchmark
    ([scripts/benchmark_optimizer.py](scripts/benchmark_optimizer.py), [eval/optimizer_cases.yaml](eval/optimizer_cases.yaml)).
  - [`698aa7a`](https://github.com/Ushnesha/queryMind/commit/698aa7a): frozen-trace replay and poster
    evidence.
  - Outcome: both accepted rewrites returned the same rows on both databases, with a median 2.06× speed-up
    on the large database. See
    [optimizer_dual_benchmark_20261121_191711.md](eval/results/optimizer_dual_benchmark_20261121_191711.md).
- **60-question set (data preparation).** Wrote 7 questions:
  [eval/new_questions/member5.yaml](eval/new_questions/member5.yaml).

### Sehastrajit Selvachandran: verifiers, latency, ablation

- **Semantic and result verifiers** (Milestone 2), commit
  [`3cd2cc8`](https://github.com/Ushnesha/queryMind/commit/3cd2cc8), about 1,070 lines.
  - Files: [src/verifiers/semantic.py](src/verifiers/semantic.py),
    [src/verifiers/result.py](src/verifiers/result.py), [src/verifiers/cues.py](src/verifiers/cues.py),
    [src/verifiers/judge.py](src/verifiers/judge.py).
  - Tests: [tests/test_semantic.py](tests/test_semantic.py), [tests/test_result.py](tests/test_result.py).
  - Evidence of value: the ablation shows that removing the semantic verifier drops ambiguity flagging
    from 7/12 to 0/12 ([eval/results/ablation/ablation.md](eval/results/ablation/ablation.md)).
- **R6 latency, R1 flat-schema retry and R3 live ablation** (Milestone 3),
  [PR #8](https://github.com/Ushnesha/queryMind/pull/8), commit
  [`ecf65d7`](https://github.com/Ushnesha/queryMind/commit/ecf65d7), about 1,860 lines.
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
  - [`39b503e`](https://github.com/Ushnesha/queryMind/commit/39b503e): a rewrite must also improve the
    query plan.
  - [`d038fcf`](https://github.com/Ushnesha/queryMind/commit/d038fcf): Spider optimizer benchmark.
  - Files: [src/optimizer/optimizer.py](src/optimizer/optimizer.py),
    [src/optimizer/equality.py](src/optimizer/equality.py), [src/optimizer/explain.py](src/optimizer/explain.py).
  - Tests: [tests/test_optimizer.py](tests/test_optimizer.py).
- **R7: verifier quality** ([PR #7](https://github.com/Ushnesha/queryMind/pull/7); earlier drafts in
  [PR #5](https://github.com/Ushnesha/queryMind/pull/5) and [PR #6](https://github.com/Ushnesha/queryMind/pull/6)
  were closed in its favour).
  - [`bbe3e4a`](https://github.com/Ushnesha/queryMind/commit/bbe3e4a): semantic-verifier precision and
    recall, and firing rates for the 14 result checks
    ([scripts/analyze_verifiers.py](scripts/analyze_verifiers.py)).
  - Output: [eval/results/verifier_semantic.csv](eval/results/verifier_semantic.csv) and
    [verifier_checks.csv](eval/results/verifier_checks.csv).
  - Example: "not answerable" detection has 16/16 recall and 16/24 precision on the 60-question set.
- **Second annotation of the ambiguous questions (data preparation).**
  - [`3869b4c`](https://github.com/Ushnesha/queryMind/commit/3869b4c): agreement script and annotation
    template ([scripts/annotation_agreement.py](scripts/annotation_agreement.py)).
  - [`3e485ff`](https://github.com/Ushnesha/queryMind/commit/3e485ff): her labels, in
    [eval/annotations/member4_ambiguous.yaml](eval/annotations/member4_ambiguous.yaml).
  - The agreement score itself has not been computed yet.
- **60-question set (data preparation).** Wrote 8 questions:
  [eval/new_questions/member4.yaml](eval/new_questions/member4.yaml),
  [`bb83fb3`](https://github.com/Ushnesha/queryMind/commit/bb83fb3).
- **Poster panels and handoff.** "How we verify" and the example-interactions strip
  ([`c23ec04`](https://github.com/Ushnesha/queryMind/commit/c23ec04),
  [`14b8bf0`](https://github.com/Ushnesha/queryMind/commit/14b8bf0)), and the
  [R7 handoff doc](https://github.com/Ushnesha/queryMind/blob/91dedac/eval/R7_HANDOFF.md).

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
