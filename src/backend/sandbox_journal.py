"""Private durable claims for a native sandbox executor."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3

from .enrollment import Rejected, private_path
from .job_ledger import identifier, integer

SCHEMA = """
CREATE TABLE IF NOT EXISTS launches (
    operation TEXT PRIMARY KEY, incarnation TEXT NOT NULL, generation INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('reserved','cleaned'))
);
"""


class LaunchJournal:
    def __init__(self, directory):
        self.directory = Path(directory).absolute()
        private_path(self.directory, directory=True)
        self.path = self.directory / "sandboxes.sqlite"
        fd = os.open(self.path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        os.close(fd)
        private_path(self.path)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=1)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def reserve(self, operation, incarnation, generation):
        operation, incarnation = identifier(operation), identifier(incarnation)
        integer(generation, 1, 2**63 - 1)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT incarnation,generation FROM launches WHERE operation=?",
                                  (operation,)).fetchone()
            if previous is not None:
                if previous != (incarnation, generation):
                    raise Rejected("sandbox_claim_changed", 409)
                return False
            # A crash after this commit gives an uncertain disposition. A retry
            # must reconcile the original operation and can never launch it again.
            db.execute("INSERT INTO launches VALUES (?,?,?,'reserved')", (operation, incarnation, generation))
            return True

    def record_disposal(self, operation, incarnation, generation, *, absent):
        if absent is not True:
            return False
        with closing(self.connect()) as db, db:
            return db.execute("""UPDATE launches SET state='cleaned'
                                 WHERE operation=? AND incarnation=? AND generation=?""",
                              (identifier(operation), identifier(incarnation),
                               integer(generation, 1, 2**63 - 1))).rowcount == 1

    def unresolved(self):
        with closing(self.connect()) as db:
            return db.execute("""SELECT operation,incarnation,generation FROM launches
                                 WHERE state='reserved' ORDER BY operation""").fetchall()

    def uncertain(self):
        return [row[0] for row in self.unresolved()]
