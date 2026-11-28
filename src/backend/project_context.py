"""Rank the caller's already authorized Project corpus."""

from contextlib import closing
import re
import sqlite3


def search(rows, query, *, match_any=False):
    # Quote every term so user input cannot alter the FTS expression.
    terms = re.findall(r"[^\W_]+", query)[:12]
    if not terms:
        return []
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE corpus USING fts5(title,body)")
        db.executemany("INSERT INTO corpus VALUES (?,?)", ((row["title"], row["body"]) for row in rows))
        operator = " OR " if match_any else " AND "
        matches = db.execute("SELECT rowid FROM corpus WHERE corpus MATCH ? ORDER BY rank,rowid",
                             (operator.join(f'"{term}"' for term in terms),))
        return [rows[rowid - 1] for (rowid,) in matches]
