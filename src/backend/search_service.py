"""Run confirmed searches outside the browser and scheduler request threads."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

from agent.text_policy import require_approved

from .enrollment import Rejected
from .job_ledger import encoded
from .search_store import SearchStore
from .search_qualification import SUITE, WORKFLOW, passing
from .web_search import validate_query

TRIAL_OWNER = "local-search-trial"
PUBLIC_FIXTURE = "mwmbl"
PUBLIC_QUESTION = "What is Mwmbl, the nonprofit open-source web search engine?"
FIELDS = {
    "search-preview": {"id", "incarnation", "parent", "alias", "key", "prompt", "query"},
    "search-confirm": {"id", "receipt"},
    "search-status": {"id", "receipt"},
    "search-cancel": {"id", "receipt"},
}


class SearchService:
    def __init__(self, scheduler, provider, destination, recipients, qualified, *, input_checker=None):
        self.scheduler = scheduler
        self.provider = provider
        self.destination = destination
        self.recipients = tuple(recipients)
        self.qualified = qualified
        self.input_checker = input_checker
        self.store = SearchStore(scheduler.dispatch.conversations)
        self.store.recover()
        self.workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fios-search")
        self.gate = threading.RLock()
        self.inflight = {}

    def close(self):
        self.workers.shutdown(wait=True)

    def profile(self, db, alias, *, trial=False):
        if not isinstance(alias, str) or alias not in {"general-chat", "coding"}:
            raise Rejected("search_unavailable", 503)
        profile = self.scheduler.catalog.active(db, alias)
        if not profile or (trial and alias != "general-chat") or (
                not trial and not self.qualified(db, profile, self.destination)):
            raise Rejected("search_unavailable", 503)
        return profile

    def available(self, db, alias, *, trial=False):
        try:
            self.profile(db, alias, trial=trial)
            return True
        except Rejected:
            return False

    def handle(self, owner, action, data):
        if action not in FIELDS or data.keys() != FIELDS[action]:
            raise Rejected("invalid")
        trial = owner == TRIAL_OWNER
        if action == "search-preview":
            query = validate_query(data["query"])
            if trial and (query != PUBLIC_FIXTURE or data["prompt"] != PUBLIC_QUESTION or data["parent"] is not None):
                raise Rejected("invalid_search_fixture")
            with self.gate, self.scheduler.enrollment.lock:
                with self.store.chats.transaction(write=False) as db:
                    self.store.chats.owned(db, owner, data["id"])
                    profile = self.profile(db, data["alias"], trial=trial)
                preview = self.store.preview(owner, data, self.destination, profile["revision"])
            return {**preview, "query": query, "recipients": self.recipients}
        conversation, receipt = data["id"], data["receipt"]
        if action == "search-status":
            with self.gate, self.scheduler.enrollment.lock:
                return self.store.status(owner, conversation, receipt)
        if action == "search-cancel":
            with self.gate, self.scheduler.enrollment.lock, self.store.chats.transaction() as db:
                row = self.store.owned(db, owner, conversation, receipt)
                if row["state"] == "answering":
                    job = db.execute("""SELECT j.* FROM content.search_evidence e
                                        JOIN main.jobs j ON j.id=e.job WHERE e.receipt=?""",
                                     (receipt,)).fetchone()
                    if job is not None and job["state"] in {"queued", "preparing", "running"}:
                        self.scheduler.stop(db, job, "cancelled", "search_cancelled")
                        self.store.settle(db, receipt, "cancelled", allowed=("answering",))
                elif row["state"] in {"previewed", "claimed"}:
                    self.store.settle(db, receipt, "cancelled")
                result = self.store.status_view(db, self.store.owned(db, owner, conversation, receipt))
                if result["state"] == "cancelled":
                    self.cancel_transport(receipt)
                return result
        with self.gate, self.scheduler.enrollment.lock:
            with self.store.chats.transaction(write=False) as db:
                row = self.store.owned(db, owner, conversation, receipt)
                profile = self.profile(db, row["alias"], trial=trial) if row["state"] == "previewed" else None
            if profile is None:
                return self.store.status(owner, conversation, receipt)
            if len(self.inflight) >= 2:
                raise Rejected("search_busy", 429)
            if self.store.claim(owner, conversation, receipt, self.destination, profile["revision"], trial=trial):
                cancelled = self.inflight[receipt] = threading.Event()
                self.workers.submit(self.run, receipt, row["query"], trial=trial, cancelled=cancelled)
            return self.store.status(owner, conversation, receipt)

    def run(self, receipt, query, *, trial, cancelled):
        def authorize(db, row):
            profile = self.profile(db, row["alias"], trial=trial)
            if profile["revision"] != row["profile"] or row["destination"] != self.destination:
                raise Rejected("search_stale", 409)
            if trial and not db.execute(
                    "SELECT 1 FROM main.search_trials WHERE receipt=? AND state='claimed'", (receipt,)).fetchone():
                raise Rejected("search_trial_unavailable", 409)
            return profile

        @contextmanager
        def before_send():
            # Hold the gate only over the small local handoff. The response can
            # take seconds and must never stall Stop or other controller work.
            with self.gate, self.scheduler.enrollment.lock:
                with self.store.chats.transaction(write=False) as db:
                    row = db.execute("SELECT * FROM content.search_attempts WHERE id=? AND state='claimed'",
                                     (receipt,)).fetchone()
                    if row is None:
                        raise Rejected("fenced", 409)
                    authorize(db, row)
                yield

        try:
            with self.gate, self.scheduler.enrollment.lock, self.store.chats.transaction(write=False) as db:
                row = db.execute("SELECT * FROM content.search_attempts WHERE id=? AND state='claimed'",
                                 (receipt,)).fetchone()
                if row is None:
                    return
                policy = authorize(db, row)["policy"]
                question = row["prompt"]
            # The local checker sees the question so it can assess an ambiguous
            # search term in context. Only the exact approved query goes out.
            check = self.input_checker
            if check is None:
                def check(purpose, text):
                    return self.scheduler.dispatch.checker(purpose, text, policy)
            require_approved(check, "input", encoded({"web_search_query": query, "question": question}))
            sources = self.provider.search(query, before_send=before_send, cancelled=cancelled)
            if not sources:
                self.finish(receipt, "empty")
                return
            with self.gate, self.scheduler.enrollment.lock:
                self.store.enqueue(receipt, sources, authorize)
        except (OSError, sqlite3.Error):
            self.finish(receipt, "unavailable")
        except Rejected as error:
            state = {"publication_withheld": "withheld", "quota": "quota",
                     "conversation_changed": "stale"}.get(error.reason, "unavailable")
            self.finish(receipt, state)
        finally:
            with self.gate:
                self.inflight.pop(receipt)


    def cancel_transport(self, receipt):
        cancelled = self.inflight.get(receipt)
        if cancelled is not None:
            cancel = getattr(self.provider, "cancel", None)
            if cancel:
                cancel(cancelled)
            else:
                cancelled.set()

    def finish(self, receipt, state):
        with self.gate, self.scheduler.enrollment.lock:
            self.store.finish(receipt, state)

    def operator(self, action, data):
        from .job_ledger import identifier

        with self.gate, self.scheduler.enrollment.lock, self.store.chats.transaction() as db:
            if action == "search-operator-status" and data.keys() == {"action"}:
                return {"configuration": self.destination, "workflow": WORKFLOW, "suite": SUITE,
                        "trial_query": PUBLIC_FIXTURE, "dispatch_count": db.execute(
                            "SELECT count(*) FROM main.search_debits").fetchone()[0],
                        "outcomes": dict(db.execute(
                            "SELECT state,count(*) FROM content.search_attempts GROUP BY state").fetchall()),
                        "enabled_profiles": db.execute(
                            "SELECT count(*) FROM main.search_qualifications WHERE incarnation=?",
                            (self.store.chats.jobs.incarnation(db),)).fetchone()[0]}
            if action == "search-operator-disable" and data.keys() == {"action"}:
                db.execute("DELETE FROM main.search_qualifications")
                self.store.invalidate(db)
                db.execute("DELETE FROM main.research_trial")
                research = getattr(self.scheduler, "research", None)
                if research is not None:
                    research.invalidate(db)
                for receipt in self.inflight:
                    self.cancel_transport(receipt)
                rows = db.execute("""SELECT j.*, e.receipt FROM main.jobs j
                                     JOIN content.search_evidence e ON e.job=j.id
                                     WHERE j.state IN ('queued','preparing','running')""").fetchall()
                for row in rows:
                    self.scheduler.stop(db, row, "cancelled", "search_disabled")
                    self.store.settle(db, row["receipt"], "cancelled", allowed=("answering",))
                return {}
            if action == "search-operator-enable" and data.keys() == {"action", "report"}:
                self.qualified.record(db, data["report"])
                return {}
            if action == "search-operator-approve" and data.keys() == {"action", "receipt", "report"}:
                return self.approve_trial(db, identifier(data["receipt"]), data["report"])
            raise Rejected("invalid")

    def approve_trial(self, db, receipt, report):
        if not isinstance(report, dict) or report.keys() != {
                "configuration", "workflow", "suite", "profile", "policy", "checks", "cases"}:
            raise Rejected("invalid_search_report")
        row = db.execute("""SELECT * FROM content.search_attempts WHERE id=? AND owner=?
                            AND state='previewed' AND query=? AND prompt=?""",
                         (receipt, TRIAL_OWNER, PUBLIC_FIXTURE, PUBLIC_QUESTION)).fetchone()
        if row is None or db.execute("""SELECT 1 FROM main.search_qualifications
                                       WHERE incarnation=? AND configuration=? LIMIT 1""",
                                     (self.store.chats.jobs.incarnation(db), self.destination)).fetchone():
            raise Rejected("search_trial_unavailable", 409)
        profile = self.profile(db, row["alias"], trial=True)
        expected = {"configuration": self.destination, "workflow": WORKFLOW,
                    "suite": SUITE, "profile": profile["revision"], "policy": profile["policy"]}
        if any(report[key] != value for key, value in expected.items()) or not passing(report):
            raise Rejected("invalid_search_report")
        db.execute("""INSERT OR IGNORE INTO main.search_trials VALUES (?,?,?,?,?,'approved')""",
                   (receipt, row["incarnation"], self.destination, row["profile"], row["expires"]))
        queued = db.execute("SELECT state FROM main.search_trials WHERE receipt=?", (receipt,)).fetchone()
        if not queued or queued["state"] != "approved":
            raise Rejected("search_trial_unavailable", 409)
        return {"receipt": receipt}
