"""Coordinate bounded Studio inference and Mini-owned web retrieval."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from urllib.parse import urlsplit

from agent import research
from agent.chat_titles import subject_title
from agent.text_policy import require_approved
from .conversations import PLACEHOLDER, valid_key
from .enrollment import Rejected
from .job_ledger import encoded, identifier
from .model_catalog import RESEARCH_ALIAS, RESEARCH_DEFAULT_THINKING, THINKING_EFFORTS, thinking_settings
from .research_qualification import TRIAL_OWNER, scope_digest
from .research_store import ACTIVE, ACTIVE_SQL, LIMITS, ResearchStore
from .search_store import SearchStore

RULES = "Public HTTPS search results and their site access rules. Visited sites receive your public IP."
FIELDS = {
    "research-start": {"id", "key", "prompt", "parent", "incarnation", "revision"},
    "research-status": {"id", "key"},
    "research-stop": {"id", "key"},
}
CHECK_TOKENS = 4104


def scoped_queries(proposed, approved):
    """Project a trial proposal onto the operator's exact approved phrases."""
    selected = []
    for candidate in proposed:
        words = " ".join(candidate.casefold().split())
        if words in approved:
            selected.append(approved[words])
            continue
        matches = [query for phrase, query in approved.items() if f" {phrase} " in f" {words} "]
        if len(matches) == 1:
            selected.extend(matches)
    if not selected:
        raise Rejected("research_trial_scope", 403)
    return selected


class ResearchService:
    def __init__(self, scheduler, search, reader, approval):
        self.scheduler, self.search, self.reader = scheduler, search, reader
        self.approval = approval
        self.chats = scheduler.dispatch.conversations
        self.store = ResearchStore(self.chats)
        self.workers = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fios-research")
        self.live = {}
        self.boot = secrets.token_hex(16)
        with self.transaction() as db:
            self.invalidate(db)
            db.execute("DELETE FROM main.research_trial WHERE state IN ('armed','claimed')")

    @contextmanager
    def transaction(self, *, write=True):
        with self.search.gate, self.scheduler.enrollment.lock, self.chats.transaction(write=write) as db:
            yield db

    def invalidate(self, db):
        for row in db.execute(f"SELECT id FROM content.research_runs WHERE state IN {ACTIVE_SQL}").fetchall():
            self.stop_jobs(db, row["id"], "research_interrupted")
        self.store.invalidate(db)

    def close(self):
        with self.transaction() as db:
            self.invalidate(db)
        self.workers.shutdown(wait=True)

    def profile(self, db, owner=None):
        profile = self.scheduler.catalog.active(db, RESEARCH_ALIAS)
        dispatch = self.scheduler.dispatch
        if not profile or profile["policy"] != dispatch.policy_revision or dispatch.policy_deadline != 12:
            raise Rejected("research_unavailable", 503)
        if owner == TRIAL_OWNER:
            trial = self.approval.trial(db, profile)
            approval = trial["grant"] if trial else None
        else:
            approval = self.approval(db, profile)
            if not any(self.search.available(db, alias) for alias in ("general-chat", "coding")):
                approval = None
        if not approval:
            raise Rejected("research_unavailable", 503)
        revision = hashlib.sha256(encoded([self.boot, approval, self.search.destination,
                                           self.search.recipients, RULES, LIMITS,
                                           profile["revision"]]).encode()).hexdigest()
        return profile, revision

    def availability(self, db, owner=None):
        view = dict(available=False, reason="unqualified", revision=None,
                    provider=self.search.recipients[0], upstream=self.search.recipients[-1],
                    reader_rules=RULES, limits=LIMITS)
        try:
            profile, revision = self.profile(db, owner)
        except Rejected:
            return view
        if owner == TRIAL_OWNER:
            grant = self.approval.trial(db, profile)
            if grant and grant["state"] == "armed":
                view["armed_scope"] = scope_digest(json.loads(grant["scope"]))
        if profile.get("settings", {}).get("thinking_budgets"):
            view.update(thinking=list(THINKING_EFFORTS), default_thinking=RESEARCH_DEFAULT_THINKING)
        intent = self.intent(profile, "0" * 32, 120)
        ready = self.scheduler.eligible(db, intent)
        reason = "ready" if ready else ("occupied" if self.scheduler.eligible(
            db, intent, check_holds=False) else "waiting_capacity")
        return {**view, "available": True, "reason": reason, "revision": revision}

    @staticmethod
    def intent(profile, run, deadline):
        return dict(resource_class="inference", alias=RESEARCH_ALIAS, profile=profile["revision"],
                    tokens=profile["output"], deadline=deadline, project=None, inventory=False,
                    research_run=run)

    def handle(self, owner, action, data):
        fields = FIELDS.get(action)
        if fields is None or (data.keys() != fields and
                              (action != "research-start" or data.keys() != fields | {"thinking"})):
            raise Rejected("invalid")
        key = data["key"]
        if key is not None or action != "research-status":
            valid_key(key)
        with self.search.gate:
            with self.transaction() as db:
                if action != "research-start":
                    row = self.store.owned(db, owner, data["id"], key)
                    if row and row["state"] in ACTIVE:
                        if action == "research-stop":
                            self.stop_jobs(db, row["id"], "research_cancelled")
                            self.store.settle(db, row["id"], "cancelled")
                        else:
                            try:
                                self.current(db, row["id"])
                                if row["id"] not in self.live:
                                    raise Rejected("research_interrupted", 503)
                            except Rejected as error:
                                self.fail(db, row["id"], error)
                        row = self.store.by_id(db, row["id"])
                    return self.store.view(row, self.scheduler.dispatch.policy_revision)
                prompt = data["prompt"]
                if not isinstance(prompt, str) or not prompt.strip():
                    raise Rejected("invalid")
                if len(prompt.encode()) > 2048:
                    raise Rejected("too_large", 413)
                if data["parent"] is not None:
                    identifier(data["parent"])
                row, digest = self.store.prior(db, owner, data)
                if row:
                    return self.store.view(row, self.scheduler.dispatch.policy_revision)
                profile, revision = self.profile(db, owner)
                if data["revision"] != revision:
                    raise Rejected("research_scope_changed", 409)
                level = None
                if "thinking" in data or profile.get("settings", {}).get("thinking_budgets"):
                    level = data.get("thinking", RESEARCH_DEFAULT_THINKING)
                    thinking_settings(profile, level)
                if research.edit_topic(prompt):
                    raise Rejected("research_edit_topic", 422)
                if not self.scheduler.eligible(db, self.intent(profile, "0" * 32, 120), check_holds=False):
                    raise Rejected("research_capacity", 503)
                if len(self.live) >= 2:
                    raise Rejected("research_busy", 429)
                row = self.store.create(db, owner, data, digest, profile)
                if owner == TRIAL_OWNER:
                    trial = self.approval.trial(db, profile)
                    if trial["state"] != "armed" or json.loads(trial["scope"])["question"] != prompt:
                        raise Rejected("research_trial_scope", 403)
                    db.execute("UPDATE main.research_trial SET state='claimed',run=? WHERE singleton=1", (row["id"],))
            cancelled = self.live[row["id"]] = threading.Event()
            self.workers.submit(self.run, row["id"], cancelled, level)
            return self.store.view(row, profile["policy"])

    def metrics(self, db):
        counts = dict(db.execute("SELECT state,count(*) FROM content.research_runs GROUP BY state"))
        return {"enabled": self.availability(db)["available"], "published": counts.get("published", 0),
                "page_dispatches": db.execute("SELECT count(*) FROM main.research_debits").fetchone()[0],
                "active": sum(counts.get(state, 0) for state in ACTIVE)}

    def operator(self, action, data):
        with self.transaction() as db:
            if action == "research-operator-status" and data.keys() == {"action"}:
                trial = db.execute("SELECT state FROM main.research_trial WHERE singleton=1").fetchone()
                return {"configuration": self.approval.configuration, **self.metrics(db),
                        "availability": self.availability(db), "trial": trial[0] if trial else None}
            if action == "research-operator-disable" and data.keys() == {"action"}:
                db.execute("DELETE FROM main.research_qualification")
                self.invalidate(db)
                db.execute("DELETE FROM main.research_trial")
                return {}
            if action == "research-operator-arm" and data.keys() == {"action", "report", "scope"}:
                profile = self.scheduler.catalog.active(db, RESEARCH_ALIAS)
                if not profile:
                    raise Rejected("research_unavailable", 503)
                self.invalidate(db)
                self.approval.arm(db, profile, data["report"], data["scope"])
                return {}
            if action == "research-operator-enable" and data.keys() == {"action", "report"}:
                profile = self.scheduler.catalog.active(db, RESEARCH_ALIAS)
                if not profile:
                    raise Rejected("research_unavailable", 503)
                self.approval.record(db, profile, data["report"])
                self.invalidate(db)
                return {}
            raise Rejected("invalid")

    def delete(self, owner, conversation):
        with self.transaction() as db:
            self.chats.owned(db, owner, conversation)
            row = self.store.owned(db, owner, conversation, None)
            if row:
                self.stop_jobs(db, row["id"], "conversation_deleted")
            self.chats.erase(db, conversation)

    def stop_jobs(self, db, run, reason):
        rows = db.execute("""SELECT j.* FROM main.jobs j JOIN content.research_steps s ON s.job=j.id
                             WHERE s.run=? AND j.state IN ('queued','preparing','running')""", (run,))
        for job in rows.fetchall():
            self.scheduler.stop(db, job, "cancelled", reason)
        event = self.live.get(run)
        if event:
            event.set()
            for transport in (self.search.provider, self.reader):
                if hasattr(transport, "cancel"):
                    transport.cancel(event)

    def current(self, db, run):
        row = self.store.by_id(db, run)
        if not row or row["state"] not in ACTIVE:
            raise Rejected("fenced", 409)
        if row["expires"] <= self.chats.jobs.wall():
            raise Rejected("research_deadline", 504)
        if row["incarnation"] != self.chats.jobs.incarnation(db):
            raise Rejected("research_scope_changed", 409)
        self.chats.owned(db, row["owner"], row["conversation"])
        SearchStore.check_parent(db, row["conversation"], row["parent"])
        try:
            profile, revision = self.profile(db, row["owner"])
        except Rejected:
            raise Rejected("research_scope_changed", 409) from None
        if (row["profile"], row["revision"]) != (profile["revision"], revision):
            raise Rejected("research_scope_changed", 409)
        return row, profile

    def authorize_step(self, db, job):
        step = db.execute("SELECT run FROM content.research_steps WHERE job=?", (job,)).fetchone()
        if not step:
            raise Rejected("fenced", 409)
        self.current(db, step["run"])

    def fail(self, db, run, error):
        row = self.store.by_id(db, run)
        if not row or row["state"] not in ACTIVE:
            return
        state = {"research_scope_changed": "stale", "conversation_changed": "stale",
                 "research_deadline": "expired", "research_output": "withheld",
                 "publication_withheld": "withheld", "research_query_scope": "withheld",
                 "research_trial_scope": "withheld", "quota": "exhausted", "research_budget": "exhausted"}.get(error.reason, "unavailable")
        if state == "unavailable" and db.execute("""
                SELECT 1 FROM content.research_actions
                WHERE run=? AND state='claimed'""", (run,)).fetchone():
            state = "indeterminate"
        self.stop_jobs(db, run, error.reason)
        self.store.settle(db, run, state, error.reason)

    def check(self, run, purpose, text):
        with self.transaction() as db:
            row, profile = self.current(db, run)
            if row["tokens"] + CHECK_TOKENS > LIMITS["tokens"]:
                raise Rejected("research_budget", 429)
            db.execute("UPDATE content.research_runs SET tokens=tokens+? WHERE id=?", (CHECK_TOKENS, run))
        require_approved(lambda mode, content: self.scheduler.dispatch.checker(mode, content, profile["policy"]),
                         purpose, text)

    def model(self, run, sources, tried, cancelled, level, *, final=False, repair=False):
        sources = [source for source in sources if research.eligible_source(source)]
        with self.transaction(write=False) as db:
            row, profile = self.current(db, run)
            trial_queries = None
            if row["owner"] == TRIAL_OWNER:
                trial = self.approval.trial(db, profile)
                trial_queries = json.loads(trial["scope"])["queries"]
        while True:
            available_searches = (LIMITS["searches"] - row["searches"] if trial_queries is None
                                  else len(set(trial_queries).difference(tried)))
            payload = research.messages(row["prompt"], sources, available_searches,
                                        LIMITS["reads"] - row["reads"], tried, final=final, repair=repair,
                                        trial_queries=trial_queries)
            if len(payload.encode()) <= 7800:
                break
            if not sources:
                raise Rejected("research_budget", 429)
            sources = sources[:-1]
        if final and not sources:
            return None, "", sources
        self.check(run, "input", payload)
        with self.transaction() as db:
            row, profile = self.current(db, run)
            reserve = profile["context"]
            final_allowance = 2 * CHECK_TOKENS if final else reserve + 3 * CHECK_TOKENS
            if (row["calls"] >= (6 if final else 5)
                    or row["tokens"] + reserve + final_allowance > LIMITS["tokens"]):
                raise Rejected("research_budget", 429)
            deadline = min(120, max(1, int(row["expires"] - self.chats.jobs.wall())))
            intent = self.intent(profile, run, deadline)
            if level is not None:
                intent["thinking"] = level
            job = self.chats.jobs.enqueue(db, row["owner"], secrets.token_hex(16), encoded(intent), deadline)["id"]
            db.execute("INSERT INTO content.research_steps VALUES (?,?,?,NULL,?)",
                       (job, run, payload, profile["policy"]))
            db.execute("""UPDATE content.research_runs SET calls=calls+1,tokens=tokens+?,state=? WHERE id=?""",
                       (reserve, "synthesizing" if final else "evaluating", run))
        while not cancelled.wait(0.15):
            with self.transaction(write=False) as db:
                self.current(db, run)
                result = db.execute("""SELECT j.state,s.result FROM main.jobs j
                                   JOIN content.research_steps s ON s.job=j.id WHERE j.id=?""", (job,)).fetchone()
                if result and result["state"] == "succeeded" and result["result"]:
                    return job, result["result"], sources
                if not result or result["state"] not in {"queued", "preparing", "running"}:
                    raise Rejected("research_model_unavailable", 503)
        raise Rejected("fenced", 409)

    @contextmanager
    def handoff(self, run, receipt, value, *, search=False):
        # The gates serialize short transport handoffs with cancellation and configuration changes.
        with self.search.gate, self.scheduler.enrollment.lock:
            with self.chats.transaction() as db:
                row, profile = self.current(db, run)
                if row["owner"] == TRIAL_OWNER:
                    trial = self.approval.trial(db, profile)
                    scope = json.loads(trial["scope"])
                    url = urlsplit(value)
                    if trial["run"] != run or (search and value not in scope["queries"]) or (
                            not search and f"{url.scheme}://{url.netloc}" not in scope["origins"]):
                        raise Rejected("research_trial_scope", 403)
                now = self.chats.jobs.wall()
                if search:
                    if row["searches"] >= LIMITS["searches"]:
                        raise Rejected("research_budget", 429)
                    SearchStore.debit(db, row["owner"], receipt, now, research=True)
                    db.execute("UPDATE content.research_runs SET searches=searches+1 WHERE id=?", (run,))
                else:
                    total, cluster, owner = db.execute("""SELECT count(CASE WHEN run=? THEN 1 END),count(*),
                        count(CASE WHEN owner=? THEN 1 END) FROM main.research_debits WHERE dispatched>?""",
                                                       (run, row["owner"], now - 3600)).fetchone()
                    if total >= 12 or cluster >= 60 or owner >= 24:
                        raise Rejected("quota", 429)
                    db.execute("INSERT INTO main.research_debits VALUES (?,?,?,?)",
                               (receipt, row["owner"], run, now))
                operation = "search" if search else "robots" if value.endswith("/robots.txt") else "page"
                digest = hmac.new(self.chats.key, value.encode(), hashlib.sha256).hexdigest()
                db.execute("INSERT INTO content.research_actions VALUES (?,?,?,?,?,'claimed')",
                           (receipt, run, operation, digest, row["revision"]))
                db.execute("UPDATE content.research_runs SET state='retrieving' WHERE id=?", (run,))
            yield

    def received(self, run, receipt):
        with self.transaction() as db:
            self.current(db, run)
            if db.execute("""UPDATE content.research_actions SET state='received'
                          WHERE run=? AND id=? AND state='claimed'""", (run, receipt)).rowcount != 1:
                raise Rejected("fenced", 409)

    def fetch(self, run, source, cache, cancelled):
        from .research_reader import robots_allows, robots_url
        uri = source["url"]
        with self.transaction() as db:
            row, _ = self.current(db, run)
            if row["reads"] >= LIMITS["reads"]:
                raise Rejected("research_budget", 429)
            db.execute("UPDATE content.research_runs SET reads=reads+1 WHERE id=?", (run,))
        def request(url, robots=False):
            permit = secrets.token_hex(32)
            try:
                result = self.reader.request(url, robots=robots, permit=permit, revision=row["revision"],
                                             before_send=lambda: self.handoff(run, permit, url), cancelled=cancelled)
            except Rejected as error:
                if error.reason == "reader_denied":
                    with self.transaction() as db:
                        self.current(db, run)
                        db.execute("UPDATE content.research_actions SET state='failed' WHERE id=?", (permit,))
                raise
            self.received(run, permit)
            return result
        try:
            robots = robots_url(uri)
            if robots not in cache:
                cache[robots] = False
                cache[robots] = request(robots, True)["rules"]
            if cache[robots] is not False and robots_allows(cache[robots], uri):
                source.update(request(uri), kind="page", checked=False, version=2)
        except Rejected as error:
            if error.reason != "reader_denied":
                raise

    def save_sources(self, run, sources):
        for source in sources:
            if not research.eligible_source(source):
                source["state"] = "discarded"
        with self.transaction() as db:
            self.current(db, run)
            db.execute("UPDATE content.research_runs SET sources=?,state='evaluating' WHERE id=?",
                       (encoded(sources), run))

    def publish(self, run, job, answer, sources):
        with self.transaction(write=False) as db:
            row, _ = self.current(db, run)
            conversation = self.chats.owned(db, row["owner"], row["conversation"])
        self.check(run, "answer", encoded({"request": row["prompt"], "answer": answer}))
        self.check(run, "answer", encoded({"request": row["prompt"], "answer": encoded(sources)}))
        title = subject_title(row["prompt"], answer) if conversation["title"] == PLACEHOLDER else None
        if title:
            try:
                self.check(run, "title", title)
            except Rejected as error:
                if error.reason not in {"publication_withheld", "research_budget"}:
                    raise
                title = None
        with self.transaction() as db:
            row, profile = self.current(db, run)
            db.execute("INSERT INTO content.turns VALUES (?,?,?,?,?,?,?,0,'completed')",
                       (job, row["conversation"], row["owner"], row["incarnation"], run, row["digest"], row["prompt"]))
            db.execute("INSERT INTO content.segments VALUES (?,1,?,?,?)",
                       (job, answer, hashlib.sha256(answer.encode()).hexdigest(), profile["policy"]))
            db.execute("INSERT INTO content.research_sources VALUES (?,?)", (job, encoded(sources)))
            db.execute("UPDATE content.conversations SET activity=? WHERE id=?",
                       (int(self.chats.jobs.wall()), row["conversation"]))
            if title:
                db.execute("""UPDATE content.conversations SET title=?,title_policy=?
                              WHERE id=? AND title=?""",
                           (title, profile["policy"], row["conversation"], PLACEHOLDER))
            if row["owner"] == TRIAL_OWNER:
                if not row["searches"] or not any(item["kind"] == "page" for item in sources):
                    raise Rejected("research_trial_evidence", 403)
                db.execute("UPDATE main.research_trial SET state='passed' WHERE run=? AND state='claimed'", (run,))
            self.store.settle(db, run, "published", turn=job)

    def run(self, run, cancelled, level):
        sources, tried, reads, robots = [], [], set(), {}
        try:
            with self.transaction(write=False) as db:
                row, profile = self.current(db, run)
                question = row["prompt"]
                origins = None
                approved_queries = None
                if row["owner"] == TRIAL_OWNER:
                    trial = self.approval.trial(db, profile)
                    scope = json.loads(trial["scope"])
                    origins = set(scope["origins"])
                    approved_queries = {" ".join(query.casefold().split()): query for query in scope["queries"]}
            for _ in range(5):
                _, raw, fitted = self.model(run, sources, tried, cancelled, level)
                proposal = research.proposal(raw, fitted, question)
                search_available = (len(tried) < LIMITS["searches"] if approved_queries is None
                                    else bool(set(approved_queries.values()).difference(tried)))
                choice = research.next_step(proposal, fitted, search_available=search_available,
                                            already_read=bool(reads))
                selected = set(choice["selected"])
                if (origins is not None and choice["action"] == "finish" and len(reads) < LIMITS["reads"]
                        and not any(source["kind"] == "page" for source in sources)):
                    # A scoped canary requires page evidence. An early finish
                    # from snippets still leaves room for an approved read.
                    unread = [source["id"] for source in fitted if source["id"] not in reads]
                    if unread:
                        preferred = next((source for source in unread if source in selected), unread[0])
                        choice = {**choice, "action": "read", "items": [preferred]}
                for source in fitted:
                    source["state"] = "selected" if source["id"] in selected else "discarded"
                if choice["action"] == "finish":
                    self.save_sources(run, sources)
                    break
                if choice["action"] == "search":
                    proposed = choice["items"]
                    if approved_queries is not None:
                        proposed = scoped_queries(proposed, approved_queries)
                    items = list(dict.fromkeys(query for query in proposed if query not in tried))
                    items = items[:LIMITS["searches"] - len(tried)]
                    known = {item["url"] for item in sources}
                    for query in items:
                        if tried and cancelled.wait(1):
                            raise Rejected("fenced", 409)
                        self.check(run, "input", encoded({"question": question, "query": query}))
                        receipt = secrets.token_hex(16)
                        found = self.search.provider.search(query, cancelled=cancelled,
                            before_send=lambda: self.handoff(run, receipt, query, search=True))
                        self.received(run, receipt)
                        tried.append(query)
                        for item in found[:5]:
                            if origins is not None:
                                url = urlsplit(item["url"])
                                if f"{url.scheme}://{url.netloc}" not in origins:
                                    continue
                            if item["url"] not in known:
                                known.add(item["url"])
                                sources.append({**item, "id": f"S{len(sources) + 1}", "kind": "snippet",
                                                "checked": False, "state": "evaluating", "version": 1})
                else:
                    items = [item for item in choice["items"] if item not in reads][:LIMITS["reads"] - len(reads)]
                    for source in sources:
                        if source["id"] in items:
                            reads.add(source["id"])
                            self.fetch(run, source, robots, cancelled)
                            source["state"] = "evaluating"
                labels = [source for source in sources if not source["checked"]]
                if labels:
                    try:
                        self.check(run, "answer", encoded([item["title"] for item in labels]))
                    except Rejected as error:
                        if error.reason != "publication_withheld":
                            raise
                    else:
                        for item in labels:
                            item["checked"] = True
                self.save_sources(run, sources)
                if not items:
                    break
            selected = [source for source in sources if source["state"] == "selected"
                        and (origins is None or source["kind"] == "page")]
            def generate_report(evidence, *, repair):
                return self.model(run, evidence, tried, cancelled, level, final=True, repair=repair)

            job, _, answer, cited = research.synthesize(selected, generate_report)
            if answer:
                self.publish(run, job, answer, [{k: v for k, v in item.items() if k not in ("checked", "state")}
                                                for item in cited])
            else:
                with self.transaction() as db:
                    self.current(db, run)
                    self.store.settle(db, run, "insufficient", "research_insufficient")
        except (Rejected, OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
            with self.transaction() as db:
                self.fail(db, run, error if isinstance(error, Rejected) else Rejected("research_unavailable", 503))
        finally:
            with self.search.gate:
                self.live.pop(run, None)
