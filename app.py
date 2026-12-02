"""Streamlit presentation of QueryMind's public orchestration state."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from typing import Any

import streamlit as st
from dotenv import load_dotenv

from src.agents.conversation import standalone_question
from src.config import PROJECT_ROOT, load_settings, resolve_path
from src.llm import get_provider
from src.orchestrator import run_querymind
from src.schema.build_graph import build_schema_graph
from src.schema.graph_view import graph_dot, tables_read
from src.schema.context import render_schema
from src.state import AgentState


def discover_databases(configured: Path, spider_root: Path) -> dict[str, Path]:
    """Discover local Spider SQLite files without reading gold evaluation data."""
    choices = {"Configured database / " + configured.stem: configured.resolve()}
    roots = [(name, spider_root / name) for name in ("database", "test_database")]
    if spider_root.name in {"database", "test_database"}:
        roots = [(spider_root.name, spider_root)]
    for split, root in roots:
        if root.is_dir():
            for path in sorted(root.glob("*/*.sqlite")):
                if path.is_file():
                    choices[f"Spider / {split} / {path.stem}"] = path.resolve()
    return choices


def _database_browser() -> Path:
    settings = load_settings()
    root = resolve_path(os.environ.get("SPIDER_DATA_ROOT") or "data/spider_data")
    choices = discover_databases(settings.database.path, root)
    labels = list(choices)
    # Prefer the Spider label if the configured path is part of the dataset.
    default = next((i for i, label in enumerate(labels[1:], 1)
                    if choices[label] == settings.database.path.resolve()), 0)
    with st.sidebar:
        st.header("Database explorer")
        label = st.selectbox("Database", labels, index=default, key="querymind_database")
        selected = choices[label]
        st.caption(f"{len(choices) - 1} Spider database files available")
        if st.session_state.get("querymind_active_database") != str(selected):
            st.session_state.pop("querymind_turns", None)
            st.session_state["querymind_active_database"] = str(selected)
        try:
            graph = build_schema_graph(selected)
            tables = [table["name"] for table in graph["tables"]]
            table = st.selectbox("Browse table", ["All tables", *tables], key=f"querymind_table_{selected}")
            st.caption(f"{len(tables)} tables · Questions can join tables within this database.")
            with st.expander("Table schema"):
                st.text(render_schema(graph, tables if table == "All tables" else [table]))
            st.caption("Table selection browses the schema. Queries can use any table in the selected database.")
        except (FileNotFoundError, ValueError, sqlite3.Error) as exc:
            st.warning(f"Cannot inspect this database: {exc}")
        if len(choices) == 1:
            st.info("No Spider files found. Set SPIDER_DATA_ROOT to your local Spider 1.0 dataset folder.")
    return selected


def main() -> None:
    """Chat about one database; the Inspect tab explains any answer in the chat."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    st.set_page_config(page_title="QueryMind", page_icon="🔎", layout="wide")
    st.title("QueryMind")
    database_path = _database_browser()
    turns: list[dict[str, Any]] = st.session_state.setdefault("querymind_turns", [])
    with st.sidebar:
        if st.button("Clear chat", key="querymind_clear", disabled=not turns):
            turns.clear()
            st.rerun()
    st.caption("Selected database: " + database_path.stem)

    # At page level, Streamlit pins the input to the bottom below both tabs.
    question = st.chat_input("Ask about the selected database…", key="querymind_question")
    chat, inspect_tab = st.tabs(["Chat", "Inspect"])
    with chat:
        if not turns and not question:
            st.info("Ask a question to start. You can ask follow-ups!!")
        for turn in turns:
            _render_turn(turn)
        if question and question.strip():
            _ask(question.strip(), turns, database_path)
        elif question:
            st.warning("Enter a business question.")
    with inspect_tab:
        _render_inspect(turns)


def _ask(question: str, turns: list[dict[str, Any]], database_path: Path) -> None:
    """Run one message, add it to the chat and redraw."""
    with st.chat_message("user"):
        st.write(_plain(question))
    turn: dict[str, Any] = {"question": question, "db_path": database_path}
    with st.chat_message("assistant"):
        try:
            with st.spinner("Running QueryMind…"):
                settings = load_settings()
                resolved = question
                if turns:
                    resolved = standalone_question(question, _history(turns), get_provider(settings.model.provider))
                turn["resolved"] = resolved
                turn["state"] = run_querymind(resolved, schema_mode=settings.schema.default_mode,
                                              db_path=database_path)
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            turn["error"] = f"QueryMind could not run: {exc}"
    turns.append(turn)
    st.session_state["querymind_inspect"] = len(turns) - 1
    # Redraw from history so no spinner slot leaves a stale copy of the reply.
    st.rerun()


def _history(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reduce finished turns to what follow-up resolution needs."""
    history = []
    for turn in turns:
        state = turn.get("state")
        if state is not None:
            history.append({
                "question": turn["resolved"], "answer": state.get("final_answer"),
                "sql": state.get("optimized_sql") or state.get("sql"),
            })
    return history


def _render_turn(turn: dict[str, Any]) -> None:
    with st.chat_message("user"):
        st.write(_plain(turn["question"]))
    with st.chat_message("assistant"):
        _render_reply(turn)


def _render_reply(turn: dict[str, Any]) -> None:
    """Show the answer, with the evidence left to the Inspect tab."""
    if turn.get("error"):
        st.error(turn["error"])
        return
    state = turn["state"]
    if turn["resolved"] != turn["question"]:
        st.caption(_plain("Understood as: " + turn["resolved"]))
    _render_answer(state)
    rows = state.get("rows", [])
    # A single value is already stated in the answer.
    if len(rows) > 1 or (rows and len(state.get("columns", [])) > 1):
        _render_table(state)
    for warning in state.get("result_warnings", []):
        st.warning(_plain(warning))


def _render_inspect(turns: list[dict[str, Any]]) -> None:
    """Show SQL, assumptions, checks and trace for a chosen question."""
    if not turns:
        st.info("Ask a question in the chat, then inspect how it was answered here.")
        return
    index = st.selectbox(
        "Question to inspect", range(len(turns)), key="querymind_inspect",
        format_func=lambda i: f"{i + 1}. {turns[i]['question']}",
    )
    turn = turns[index]
    if turn.get("error"):
        st.error(turn["error"])
    else:
        _render_details(turn["state"], turn["db_path"])


def _plain(text: str) -> str:
    """Escape dollar signs so Streamlit markdown shows amounts instead of LaTeX math."""
    return str(text).replace("$", "\\$")


def _is_refused(state: AgentState) -> bool:
    return state.get("status") == "refused" or state.get("answerable") is False


def _render_answer(state: AgentState) -> None:
    if _is_refused(state):
        st.warning("QueryMind cannot reliably answer this question.")
        missing = state.get("missing_fields", [])
        if missing:
            title = "Missing field" if len(missing) == 1 else "Missing fields"
            st.write(_plain(f"{title}: " + ", ".join(missing)))
        reason = state.get("semantic_reason") or state.get("error") or state.get("final_answer")
        st.write(_plain("Reason: " + (reason or "The pipeline did not provide a reliable answer.")))
    else:
        st.write(_plain(state.get("final_answer") or "No answer was produced."))
    if state.get("error"):
        st.error(str(state["error"]))


def _render_table(state: AgentState) -> None:
    columns, rows = state.get("columns", []), state.get("rows", [])
    if columns:
        # Numeric source columns retain positional data, including duplicate SQL
        # column labels; column_config supplies the labels for presentation.
        st.dataframe(
            {str(index): [row[index] for row in rows] for index in range(len(columns))},
            column_config={str(index): name for index, name in enumerate(columns)},
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("No result table is available.")


def _render_graph(state: AgentState, database_path: Path) -> None:
    """Draw the tables found for the question; no model or Neo4j call."""
    metrics = state.get("metrics", {})
    tables = metrics.get("retrieved_tables") or []
    if not tables:
        st.write("No table graph is available.")
        return
    sql = state.get("optimized_sql") or state.get("sql") or ""
    used = tables_read(sql, database_path)
    backend = (metrics.get("retrieval") or {}).get("backend")
    source = {
        "neo4j": "Found with the Neo4j graph.",
        "flat_fallback": "Neo4j was unavailable, so all tables were sent.",
        "flat": "Flat mode: all tables were sent.",
    }.get(backend, "")
    st.caption(_plain(f"{source} {len(tables)} tables found, {len(used)} used by the SQL.".strip()))
    st.graphviz_chart(graph_dot(
        tables, metrics.get("retrieved_links") or [], metrics.get("retrieved_seed_tables") or [], used,
    ), use_container_width=True)
    st.caption("Green: used by the SQL. Thick border: matched words in the question. "
               "Arrow: a column that points to another table."
               + (" Dashed: added by the retry with all tables." if set(used) - set(tables) else ""))


def _render_details(state: AgentState, database_path: Path) -> None:
    """Display the shared state without generating answers or running checks."""
    if state.get("question"):
        st.caption(_plain("Question: " + state["question"]))
    st.subheader("Generated SQL")
    sql = state.get("optimized_sql") or state.get("sql")
    if sql:
        st.code(sql, language="sql", wrap_lines=True)
    else:
        st.write("No SQL was generated.")

    st.subheader("Table Graph")
    _render_graph(state, database_path)

    st.subheader("Assumptions")
    assumptions = state.get("assumptions", [])
    st.write(_plain("\n".join(f"- {item}" for item in assumptions)) if assumptions else "None")

    st.subheader("Verification")
    st.caption(f"Run status: {state.get('status', 'unknown')}")
    for title, node, field in (
        ("SQL safe", "safety_verifier", "safety_ok"),
        ("Syntax valid", "syntax_verifier", "syntax_ok"),
        ("Semantic verification", "semantic_verifier", "semantic_ok"),
        ("Result sanity", "result_verifier", "result_ok"),
    ):
        label = _verification_label(state, node, field)
        st.write(f"✓ {title}" if label == "passed" else f"— {title}: {label}")
    optimizer = _optimizer_label(state)
    st.write("✓ Optimizer preserved result" if optimizer == "passed" else f"— Optimizer: {optimizer}")
    if not _is_refused(state) and state.get("semantic_reason"):
        st.caption(_plain(state["semantic_reason"]))
    for warning in state.get("result_warnings", []):
        st.warning(str(warning))
    for event in state.get("trace", []):
        if event.get("status") in {"warning", "placeholder", "skipped", "fallback"}:
            st.caption(f"{event.get('node', 'component')}: {event.get('reason') or event['status']}")

    st.subheader("Result")
    _render_table(state)

    st.subheader("Agent Trace")
    trace = state.get("trace", [])
    st.write(_trace_path(state) if trace else "No execution trace is available.")
    with st.expander("View Agent Trace"):
        st.json(trace)


def _verification_label(state: AgentState, node: str, field: str) -> str:
    """Keep disabled, placeholder, and absent checks distinct from passes."""
    events = [event for event in state.get("trace", []) if event.get("node") == node]
    if not events:
        return "not run"
    status = events[-1].get("status")
    if status == "skipped":
        return "disabled"
    if status == "placeholder":
        return "starter checks only"
    if status in {"fail", "error"}:
        return "failed"
    if status not in {"pass", "success"}:
        return "not verified"
    value = state.get(field)
    return "passed" if value is True else "failed" if value is False else "not run"


def _optimizer_label(state: AgentState) -> str:
    """Only report preservation when explicit equality evidence is recorded."""
    events = [event for event in state.get("trace", []) if event.get("node") == "optimizer"]
    if not events:
        return "not run"
    status = events[-1].get("status")
    if status == "skipped":
        return "disabled"
    if status == "placeholder":
        return "starter checks only"
    if status in {"fail", "error"}:
        return "failed"
    if status not in {"pass", "success"}:
        return "not verified"
    final_sql = state.get("optimized_sql") or state.get("sql")
    if state.get("original_sql") and final_sql == state["original_sql"]:
        return "SQL unchanged"
    # Extra JSON-safe metrics/event metadata lets future optimizers supply this
    # evidence without changing the public AgentState or the UI entry point.
    evidence = state.get("metrics", {}).get("optimizer_result_equal")
    if evidence is None:
        evidence = events[-1].get("results_equal")
    if evidence is True:
        return "passed"
    if evidence is False:
        return "result preservation failed"
    return "result preservation not recorded"


def _trace_path(state: AgentState) -> str:
    labels = {
        "schema_retriever": "Schema", "sql_generator": "Generate",
        "safety_verifier": "Safety", "syntax_verifier": "Syntax",
        "semantic_verifier": "Semantic verify", "optimizer": "Optimize",
        "executor": "Execute", "result_verifier": "Result verify",
        "response_generator": "Respond", "repair": "Repair",
    }
    stages = []
    for event in state.get("trace", []):
        stage = labels.get(event.get("node"), event.get("node", "Unknown"))
        if event.get("status") == "skipped":
            stage += " (disabled)"
        stages.append(stage)
    return " → ".join(stages)


if __name__ == "__main__":
    main()
