"""Presentation contracts exercised without credentials or a Streamlit server."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from src import orchestrator


APP = Path(__file__).resolve().parents[1] / "app.py"


def test_ui_import_exposes_entry_point() -> None:
    import app

    assert callable(app.main)


def test_ui_does_not_run_an_empty_question(monkeypatch) -> None:
    def unexpected_run(*args, **kwargs):
        raise AssertionError("Should not run")

    monkeypatch.setattr(orchestrator, "run_querymind", unexpected_run)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("  ").run()
    assert not at.exception
    assert at.warning[0].value == "Enter a business question."


def test_ui_calls_public_orchestrator_and_shows_missing_field_refusal(monkeypatch) -> None:
    calls = []

    def run(question, *, schema_mode, db_path):
        calls.append((question, schema_mode))
        return {
            "question": question, "status": "refused", "answerable": False,
            "missing_fields": ["product cost"],
            "semantic_reason": "Profit margin requires product cost, which is absent.",
            "final_answer": "No reliable answer.", "trace": [],
        }

    monkeypatch.setattr(orchestrator, "run_querymind", run)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("What is the profit margin?").run()
    assert not at.exception
    assert calls == [("What is the profit margin?", "neo4j")]
    assert at.warning[0].value == "QueryMind cannot reliably answer this question."
    output = "\n".join(item.value for item in at.markdown)
    assert "Missing field: product cost" in output
    assert "Reason: Profit margin requires product cost, which is absent." in output
    assert "✓ Semantic verification" not in output


def test_ui_displays_result_sql_trace_and_retains_completed_answer(monkeypatch) -> None:
    calls = []

    def run(question, *, schema_mode, db_path):
        calls.append(question)
        return {
            "question": question, "status": "success", "answerable": True,
            "final_answer": "There are four customers.",
            "columns": ["customer_count"], "rows": [[4]],
            "sql": "SELECT COUNT(*) AS customer_count FROM customers",
            "original_sql": "SELECT COUNT(*) AS customer_count FROM customers",
            "safety_ok": True, "syntax_ok": True,
            "semantic_ok": False, "result_ok": False,
            "trace": [
                {"node": "schema_retriever", "status": "pass"},
                {"node": "safety_verifier", "status": "pass"},
                {"node": "syntax_verifier", "status": "pass"},
                {"node": "semantic_verifier", "status": "placeholder"},
                {"node": "optimizer", "status": "pass"},
                {"node": "executor", "status": "pass"},
                {"node": "result_verifier", "status": "placeholder"},
            ],
        }

    monkeypatch.setattr(orchestrator, "run_querymind", run)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("How many customers are there?").run()
    assert not at.exception
    assert at.dataframe[0].value.iloc[0, 0] == 4
    assert at.code[0].value == "SELECT COUNT(*) AS customer_count FROM customers"
    assert [item.value for item in at.subheader] == [
        "Generated SQL", "Table Graph", "Assumptions", "Verification", "Result", "Agent Trace",
    ]
    output = "\n".join(item.value for item in at.markdown)
    assert "✓ SQL safe" in output and "✓ Syntax valid" in output
    assert "Semantic verification: starter checks only" in output
    assert "Result sanity: starter checks only" in output
    assert "Optimizer: SQL unchanged" in output
    assert "Schema → Safety → Syntax → Semantic verify → Optimize → Execute → Result verify" in output
    at.run()
    assert not at.exception
    assert calls == ["How many customers are there?"]
    assert "There are four customers." in [item.value for item in at.markdown]


def test_ui_handles_public_entry_point_exception(monkeypatch) -> None:
    def run(*args, **kwargs):
        raise FileNotFoundError("Database missing; run make seed.")

    monkeypatch.setattr(orchestrator, "run_querymind", run)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("How many customers?").run()
    assert not at.exception
    assert at.error[0].value == "QueryMind could not run: Database missing; run make seed."


def test_ui_verification_labels_do_not_overstate_placeholders() -> None:
    import app

    state = {
        "semantic_ok": True,
        "syntax_ok": False,
        "trace": [
            {"node": "semantic_verifier", "status": "placeholder"},
            {"node": "syntax_verifier", "status": "skipped"},
        ],
    }
    assert app._verification_label(state, "semantic_verifier", "semantic_ok") == "starter checks only"
    assert app._verification_label(state, "syntax_verifier", "syntax_ok") == "disabled"
    assert app._verification_label({"result_ok": False, "trace": []}, "result_verifier", "result_ok") == "not run"
    assert app._verification_label(
        {"safety_ok": True, "trace": [{"node": "safety_verifier", "status": "fail"}]},
        "safety_verifier", "safety_ok",
    ) == "failed"


def test_optimizer_preservation_needs_explicit_evidence() -> None:
    import app

    state = {
        "original_sql": "SELECT 1", "sql": "SELECT 2", "optimization_applied": True,
        "trace": [{"node": "optimizer", "status": "pass"}],
    }
    assert app._optimizer_label(state) == "result preservation not recorded"
    state["metrics"] = {"optimizer_result_equal": True}
    assert app._optimizer_label(state) == "passed"
    state["metrics"]["optimizer_result_equal"] = False
    assert app._optimizer_label(state) == "result preservation failed"


def test_spider_discovery_supports_both_dataset_layouts(tmp_path):
    from app import discover_databases

    for split in ("database", "test_database"):
        path = tmp_path / split / "singers" / "singers.sqlite"
        path.parent.mkdir(parents=True)
        path.touch()
    choices = discover_databases(tmp_path / "demo.db", tmp_path)
    assert len(choices) == 3
    assert choices["Spider / database / singers"] != choices["Spider / test_database / singers"]
    assert len(discover_databases(tmp_path / "demo.db", tmp_path / "database")) == 2
    assert len(discover_databases(tmp_path / "demo.db", tmp_path / "missing")) == 1


def test_database_selection_routes_queries_and_clears_old_results(monkeypatch, tmp_path):
    import sqlite3

    paths = {}
    for name, table in (("music", "singer"), ("school", "student")):
        path = tmp_path / "database" / name / f"{name}.sqlite"
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as connection:
            connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, name TEXT)")
        paths[name] = path
    monkeypatch.setenv("SPIDER_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SQLITE_DB", str(paths["music"]))
    calls = []

    def run(question, *, schema_mode, db_path):
        calls.append(db_path)
        return {"question": question, "status": "success", "answerable": True,
                "final_answer": "There are 6 singers.", "rows": [[6]], "columns": ["count"], "trace": []}

    monkeypatch.setattr(orchestrator, "run_querymind", run)
    at = AppTest.from_file(str(APP)).run()
    assert not at.exception
    assert at.selectbox(key="querymind_database").value == "Spider / database / music"
    assert "singer" in at.sidebar.selectbox[1].options
    at.chat_input[0].set_value("How many singers are there?").run()
    assert not at.exception
    assert calls == [paths["music"]]
    assert len(at.dataframe) == 1
    at.sidebar.selectbox[1].select("singer").run()
    assert len(at.dataframe) == 1  # Browsing a table retains the answer.
    at.selectbox(key="querymind_database").select("Spider / database / school").run()
    assert not at.exception
    assert "student" in at.sidebar.selectbox[1].options and "singer" not in at.sidebar.selectbox[1].options
    assert len(at.dataframe) == 0
    assert len(at.chat_message) == 0
    at.chat_input[0].set_value("How many students are there?").run()
    assert calls == [paths["music"], paths["school"]]


def _answer(question, *, schema_mode, db_path):
    return {"question": question, "status": "success", "answerable": True,
            "final_answer": f"Answer to {question}", "sql": f"SELECT '{question}'",
            "columns": ["a", "b"], "rows": [[1, 2]], "trace": []}


def test_chat_keeps_history_and_inspects_any_turn(monkeypatch) -> None:
    monkeypatch.setattr(orchestrator, "run_querymind", _answer)
    at = AppTest.from_file(str(APP)).run()
    assert [tab.label for tab in at.tabs] == ["Chat", "Inspect"]
    at.chat_input[0].set_value("first").run()
    at.chat_input[0].set_value("second").run()
    assert not at.exception
    assert [m.name for m in at.chat_message] == ["user", "assistant"] * 2
    assert at.code[0].value == "SELECT 'second'"  # Newest by default.
    assert not at.tabs[0].code  # Chat stays free of SQL.
    at.selectbox(key="querymind_inspect").select(0).run()
    assert at.code[0].value == "SELECT 'first'"
    at.chat_input[0].set_value("third").run()
    assert at.code[0].value == "SELECT 'third'"
    at.button(key="querymind_clear").click().run()
    assert not at.exception
    assert len(at.chat_message) == 0 and len(at.code) == 0


def test_chat_runs_resolved_follow_up_and_shows_it(monkeypatch) -> None:
    from src.agents import conversation

    seen = []

    def resolve(question, turns, provider):
        seen.append([turn["question"] for turn in turns])
        return "How many car makers are there in Germany?"

    monkeypatch.setattr(orchestrator, "run_querymind", _answer)
    monkeypatch.setattr(conversation, "standalone_question", resolve)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("How many car makers are there in France?").run()
    assert seen == []  # The first message needs no context.
    at.chat_input[0].set_value("and in Germany?").run()
    assert seen == [["How many car makers are there in France?"]]
    assert "Understood as: How many car makers are there in Germany?" in [c.value for c in at.caption]
    assert at.code[0].value == "SELECT 'How many car makers are there in Germany?'"


def test_chat_continues_after_a_failed_turn(monkeypatch) -> None:
    def run(question, **kwargs):
        if question == "bad":
            raise RuntimeError("boom")
        return _answer(question, **kwargs)

    monkeypatch.setattr(orchestrator, "run_querymind", run)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("bad").run()
    at.chat_input[0].set_value("good").run()
    assert not at.exception
    assert at.error[0].value == "QueryMind could not run: boom"
    assert at.code[0].value == "SELECT 'good'"


def test_standalone_question_falls_back_safely() -> None:
    from src.agents.conversation import standalone_question
    from src.llm import MockProvider

    class Provider:
        def __init__(self, reply):
            self.reply, self.calls = reply, 0

        def generate(self, question, schema_context):
            self.calls += 1
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

    turns = [{"question": "q", "sql": "SELECT 1", "answer": "1"}]
    provider = Provider("unused")
    assert standalone_question("hi", [], provider) == "hi" and provider.calls == 0
    assert standalone_question("hi", turns, MockProvider()) == "hi"
    assert standalone_question("hi", turns, Provider('"Full question?"')) == "Full question?"
    for bad in ("", "a\nb", "x" * 501, ValueError("down")):
        assert standalone_question("hi", turns, Provider(bad)) == "hi"


def test_tables_read_uses_sqlite_and_never_trusts_bad_sql(tmp_path) -> None:
    import sqlite3
    from src.schema.graph_view import tables_read

    path = tmp_path / "cars.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript("CREATE TABLE makers (id INTEGER, country INTEGER);"
                                 "CREATE TABLE countries (id INTEGER, name TEXT); CREATE TABLE other (id INTEGER);")
    assert tables_read("SELECT COUNT(*) FROM makers", path) == ["makers"]
    assert tables_read("WITH x AS (SELECT * FROM MAKERS) SELECT * FROM x JOIN countries c ON c.id = x.country",
                       path) == ["countries", "makers"]
    for bad in ("", "NOT_ANSWERABLE:<x>", "DROP TABLE other", "SELECT * FROM missing"):
        assert tables_read(bad, path) == []


def test_graph_dot_marks_used_seed_and_retry_tables() -> None:
    from src.schema.graph_view import graph_dot

    link = {"from_table": "makers", "from_column": "country", "to_table": "countries", "to_column": "id"}
    dot = graph_dot(["makers", "countries", 'odd"name'], [link, link], ["makers"], ["makers", "extra"])
    assert '"makers" [fillcolor="#86efac" penwidth=3];' in dot
    assert '"countries" [fillcolor="#e5e7eb" penwidth=1];' in dot
    assert '"extra" [fillcolor="#86efac" penwidth=1 style="rounded,filled,dashed"];' in dot
    assert '"odd\\"name"' in dot
    assert dot.count('"makers" -> "countries"') == 1


def test_inspect_draws_the_graph(monkeypatch) -> None:
    def run(question, *, schema_mode, db_path):
        return {**_answer(question, schema_mode=schema_mode, db_path=db_path), "metrics": {
            "retrieval": {"backend": "neo4j"}, "retrieved_tables": ["makers", "countries"],
            "retrieved_links": [{"from_table": "makers", "from_column": "country",
                                 "to_table": "countries", "to_column": "id"}]}}

    monkeypatch.setattr(orchestrator, "run_querymind", run)
    at = AppTest.from_file(str(APP)).run()
    at.chat_input[0].set_value("q").run()
    assert not at.exception
    assert len(at.tabs[1].get("graphviz_chart")) == 1
    assert "Found with the Neo4j graph. 2 tables found, 0 used by the SQL." in [c.value for c in at.caption]
