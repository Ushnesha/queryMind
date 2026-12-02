"""Draw the retrieved schema graph and mark the tables a query reads."""

from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any, Iterable, Mapping

from src.db import connect_readonly, validate_readonly


def tables_read(sql: str, db_path: str | Path) -> list[str]:
    """Return the tables SQLite would read for ``sql``, without running it.

    SQLite itself reports them while preparing EXPLAIN, so aliases, CTEs and
    subqueries need no parsing. Invalid or unsafe SQL returns an empty list.
    """
    found: set[str] = set()

    def record(action: int, table: str | None, *_: Any) -> int:
        if action == sqlite3.SQLITE_READ and table:
            found.add(table)
        return sqlite3.SQLITE_OK

    try:
        guarded = validate_readonly(sql)
        with closing(connect_readonly(db_path)) as connection:
            names = {row[0].lower(): row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            connection.set_authorizer(record)
            connection.execute("EXPLAIN " + guarded).fetchall()
    except (ValueError, sqlite3.Error, OSError):
        return []
    return sorted(names[name.lower()] for name in found if name.lower() in names)


def _quote(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def graph_dot(
    tables: Iterable[str], links: Iterable[Mapping[str, str]],
    seeds: Iterable[str] = (), used: Iterable[str] = (),
) -> str:
    """Return Graphviz DOT: green = read by the SQL, bold border = matched the question."""
    seed_set, used_set = set(seeds), set(used)
    retrieved = list(dict.fromkeys(tables))
    lines = ["digraph {", "rankdir=LR; bgcolor=transparent;",
             'node [shape=box style="rounded,filled" fontname="sans-serif" fontcolor="#111827" color="#6b7280"];',
             'edge [color="#6b7280" fontcolor="#6b7280" fontname="sans-serif" fontsize=10];']
    for name in [*retrieved, *sorted(used_set - set(retrieved))]:
        fill = "#86efac" if name in used_set else "#e5e7eb"
        width = 3 if name in seed_set else 1
        # Read by the SQL but not retrieved: the flat-schema retry supplied it.
        style = ' style="rounded,filled,dashed"' if name not in retrieved else ""
        lines.append(f'{_quote(name)} [fillcolor="{fill}" penwidth={width}{style}];')
    for source, target, label in dict.fromkeys(
        (link["from_table"], link["to_table"], f"{link['from_column']} → {link['to_column']}") for link in links
    ):
        lines.append(f"{_quote(source)} -> {_quote(target)} [label={_quote(label)}];")
    return "\n".join([*lines, "}"])
