"""Private durable host maintenance state and bounded operator audit events."""

from decimal import Decimal, localcontext
import json
from math import ceil
import re
import secrets
from statistics import median

from .enrollment import Rejected
from .job_ledger import EXECUTORS, KEY, encoded, identifier, integer
from .operation_mailbox import COMMAND, LIFETIME, RECEIPT, sign, verify
from .orbstack_recovery import RECOVERY_SERVICES

RELEASE_VERBS = ("stage", "apply", "rollback")
REPORT_RANGES = {"1h": (300, 12), "24h": (3600, 24), "7d": (86400, 7), "30d": (86400, 30)}
REPORT_GROUPS = {"workload", "model", "user"}
WORKLOADS = {"general-chat": "Chat", "coding": "Coding", "paired-coding": "Paired coding",
             "large-moe": "Large MoE", "deep-research": "Deep Research"}
PRODUCTION_JOBS = """owner='local-operator' AND json_extract(intent,'$.resource_class')
                     IN ('inference','campaign_art','project_test','project_review')"""


class Operations:
    def __init__(self, jobs):
        self.jobs = jobs

    @staticmethod
    def installed(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE name='operation_hosts'").fetchone() is not None

    @staticmethod
    def initialize_tables(db):
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_hosts (
                host TEXT PRIMARY KEY, generation INTEGER NOT NULL,
                draining INTEGER NOT NULL CHECK(draining IN (0,1)), changed_at REAL NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operations (
                id TEXT PRIMARY KEY, incarnation TEXT NOT NULL, actor TEXT NOT NULL,
                request_key TEXT NOT NULL, request TEXT NOT NULL, host TEXT NOT NULL,
                generation INTEGER NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL,
                UNIQUE(incarnation,actor,request_key)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_events (
                position INTEGER PRIMARY KEY, operation TEXT NOT NULL REFERENCES operations(id),
                state TEXT NOT NULL, reason TEXT NOT NULL, at REAL NOT NULL
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS pending_operations ON operations(state,host)")
        db.execute("CREATE INDEX IF NOT EXISTS operation_event_history ON operation_events(operation,position)")
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_dispatch (
                operation TEXT PRIMARY KEY REFERENCES operations(id), session TEXT NOT NULL,
                issued INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_stages (
                host TEXT NOT NULL, revision TEXT NOT NULL, previous TEXT NOT NULL,
                component TEXT NOT NULL, incarnation TEXT NOT NULL,
                PRIMARY KEY(host,revision,previous)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_release_holds (
                operation TEXT NOT NULL REFERENCES operations(id), host TEXT NOT NULL UNIQUE,
                PRIMARY KEY(operation,host)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_release_confirmations (
                operation TEXT NOT NULL REFERENCES operations(id), issued INTEGER NOT NULL,
                PRIMARY KEY(operation,issued)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operations_tariffs (
                profile TEXT NOT NULL, version TEXT NOT NULL, starts INTEGER NOT NULL,
                currency TEXT NOT NULL, input TEXT NOT NULL, output TEXT NOT NULL,
                PRIMARY KEY(profile,version), UNIQUE(profile,starts)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS tariff_events (
                position INTEGER PRIMARY KEY, actor TEXT NOT NULL, profile TEXT NOT NULL,
                version TEXT NOT NULL, at REAL NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS operations_usage (
                job TEXT NOT NULL REFERENCES jobs(id), generation INTEGER NOT NULL,
                received REAL NOT NULL, pricing TEXT,
                PRIMARY KEY(job,generation)
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS operations_usage_window ON operations_usage(received)")
        db.execute("CREATE INDEX IF NOT EXISTS operations_event_window ON events(at,state)")
        Operations.initialize_samples(db)

    @staticmethod
    def initialize_samples(db):
        db.execute("""
            CREATE TABLE IF NOT EXISTS operation_samples (
                at INTEGER NOT NULL, host TEXT NOT NULL, used INTEGER, memory INTEGER,
                load REAL, cpu REAL, queued INTEGER,
                PRIMARY KEY(at,host)
            )
        """)

    @staticmethod
    def authorize(role):
        if role != "admin":
            raise Rejected("forbidden", 403)

    @staticmethod
    def view(row):
        return {key: row[key] for key in ("id", "host", "generation", "state", "reason")}

    @staticmethod
    def draining(db):
        return {row[0] for row in db.execute("SELECT host FROM operation_hosts WHERE draining=1")}

    def sample_hosts(self, at, hosts):
        with self.jobs.transaction() as db:
            queued = db.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0]
            rows = [(at, host, sample.get("memory_used_bytes"), sample.get("memory_bytes"),
                     sample.get("load_1m"), sample.get("cpu_busy_pct"), None)
                    for host, sample in hosts.items()]
            rows.append((at, "cluster", None, None, None, None, queued))
            db.executemany("INSERT OR IGNORE INTO operation_samples VALUES (?,?,?,?,?,?,?)", rows)
            db.execute("DELETE FROM operation_samples WHERE at<?", (at - 86400,))

    def host_history(self, role, period):
        self.authorize(role)
        if period not in ("1h", "24h"):
            raise Rejected("invalid")
        width, minutes = (60, 60) if period == "1h" else (900, 96)
        until = int(self.jobs.wall())
        start = until - minutes * width
        with self.jobs.transaction(write=False) as db:
            samples = [dict(row) for row in db.execute("""
                SELECT host, ? + (at-?)/? * ? AS at,
                    avg(100.0 * used/memory) AS ram, avg(load) AS load,
                    avg(cpu) AS cpu, max(queued) AS queued, count(*) AS samples
                FROM operation_samples WHERE at>=? AND at<=?
                GROUP BY host,2 ORDER BY 2,host
            """, (start, start, width, width, start, until))]
            events = [dict(row) for row in db.execute("""
                SELECT e.at,o.host,json_extract(o.request,'$.verb') AS action,e.state,e.reason
                FROM operation_events e JOIN operations o ON o.id=e.operation
                WHERE e.at>=? AND e.state IN ('succeeded','failed','failed-held','reverted','expired')
                ORDER BY e.at DESC,e.position DESC LIMIT 40
            """, (start,))]
        return dict(start=start, end=until, step=width, samples=samples, events=events)

    def maintenance(self, role):
        self.authorize(role)
        with self.jobs.transaction(write=False) as db:
            incarnation = self.jobs.incarnation(db)
            history = [dict(row) for row in db.execute("""
                SELECT o.id,o.host,o.actor,o.state,o.reason,
                    json_extract(o.request,'$.verb') AS action,
                    json_extract(o.request,'$.revision') AS revision,
                    json_extract(o.request,'$.previous') AS previous,
                    min(e.at) AS started,max(e.at) AS updated
                FROM operations o JOIN operation_events e ON o.id=e.operation
                WHERE o.incarnation=? GROUP BY o.id ORDER BY max(e.position) DESC LIMIT 30
            """, (incarnation,))]
            staged = [dict(row) for row in db.execute("""
                SELECT host,revision,previous,component FROM operation_stages
                WHERE incarnation=? ORDER BY rowid DESC LIMIT 24
            """, (incarnation,))]
            for item in history:
                item["events"] = [dict(row) for row in db.execute("""
                    SELECT state,reason,at FROM operation_events WHERE operation=?
                    ORDER BY position DESC LIMIT 12
                """, (item["id"],))][::-1]
        return dict(history=history, staged=staged)

    def usage_report(self, role, period, group):
        self.authorize(role)
        if not isinstance(period, str) or not isinstance(group, str) or period not in REPORT_RANGES or group not in REPORT_GROUPS:
            raise Rejected("invalid")
        width, count = REPORT_RANGES[period]
        end = self.jobs.wall()
        start = end - width * count
        buckets = [dict(at=start + index * width, requests=0, completed=0, failed=0) for index in range(count)]
        groups = {}
        waits, durations, replies = [], [], []
        with self.jobs.transaction(write=False) as db:
            active = db.execute(f"""
                SELECT j.state, count(*) AS total, min((SELECT max(at) FROM events
                       WHERE job=j.id AND state='queued')) AS oldest
                FROM jobs j WHERE j.state IN ('queued','preparing','running','stopping')
                AND {PRODUCTION_JOBS}
                GROUP BY j.state
            """).fetchall()
            rows = db.execute(f"""
                WITH submitted AS (
                    SELECT j.id,min(e.at) AS submitted FROM events e JOIN jobs j ON j.id=e.job
                    WHERE e.at BETWEEN ? AND ? AND e.state='queued' AND {PRODUCTION_JOBS}
                    GROUP BY j.id
                )
                SELECT s.submitted,j.state,j.usage,
                       json_extract(j.intent,'$.alias') AS alias,
                       json_extract(j.intent,'$.profile') AS model,
                       json_extract(j.intent,'$.resource_class') AS resource,
                       json_extract(j.intent,'$.mode') AS mode,
                       json_extract(j.intent,'$.research_run') AS research_run,
                       (SELECT min(at) FROM events WHERE job=j.id AND state='preparing') AS started,
                       (SELECT max(at) FROM events WHERE job=j.id
                        AND state IN ('succeeded','failed','expired','cancelled')) AS finished
                FROM submitted s JOIN jobs j ON j.id=s.id
                WHERE (SELECT min(at) FROM events WHERE job=j.id AND state='queued')>=?
            """, (start, end, start))
            for row in rows:
                workload = ("Image generation" if row["resource"] == "campaign_art" else
                            "Code tools" if row["resource"] in ("project_test", "project_review") else
                            "Project drafts" if row["mode"] in ("session", "campaign", "handout", "one-shot") else
                            "Research jobs" if row["research_run"]
                            else WORKLOADS.get(row["alias"], "Inference"))
                if group == "workload":
                    label = workload
                elif group == "model":
                    label = (workload + " · " + row["model"][:12]) if row["model"] else workload
                else:
                    label = "Local operator"
                totals = groups.setdefault(label, dict(label=label, requests=0, completed=0, failed=0,
                                                       measured=0, estimated=0, unknown=0))
                bucket = buckets[min(count - 1, max(0, int((row["submitted"] - start) // width)))]
                for item in (bucket, totals):
                    item["requests"] += 1
                    item["completed"] += row["state"] == "succeeded"
                    item["failed"] += row["state"] in ("failed", "expired")
                usage = json.loads(row["usage"]) if row["usage"] else {}
                for direction in ("input", "output"):
                    token = usage.get(direction, {})
                    kind = token.get("kind")
                    if kind in ("measured", "estimated"):
                        totals[kind] += token["value"]
                    else:
                        totals["unknown"] += 1
                if row["started"] is not None and row["started"] >= row["submitted"]:
                    waits.append(row["started"] - row["submitted"])
                if row["finished"] is not None and row["finished"] >= row["submitted"]:
                    duration = row["finished"] - row["submitted"]
                    durations.append(duration)
                    if row["state"] == "succeeded" and workload in ("Chat", "Coding", "Paired coding", "Large MoE"):
                        replies.append(duration)
        def timing(values):
            ordered = sorted(values)
            return dict(samples=len(ordered), p50=median(ordered) if ordered else None,
                        p95=ordered[ceil(len(ordered) * .95) - 1] if len(ordered) >= 20 else None)
        queue = next((row for row in active if row["state"] == "queued"), None)
        ranked = sorted(groups.values(), key=lambda item: (-item["requests"], item["label"]))
        if len(ranked) > 16:
            rest = ranked[15:]
            ranked[15:] = [dict(label="Other models", **{
                field: sum(row[field] for row in rest) for field in rest[0] if field != "label"})]
        return dict(start=start, end=end, step=width, buckets=buckets, groups=ranked,
                    active={row["state"]: row["total"] for row in active},
                    oldest_queued_seconds=max(0, end - queue["oldest"]) if queue and queue["oldest"] else None,
                    queue_wait=timing(waits), reply_ready=timing(replies), end_to_end=timing(durations),
                    attribution="local_operator")

    def event(self, db, operation, state, reason):
        db.execute("INSERT INTO operation_events(operation,state,reason,at) VALUES (?,?,?,?)",
                   (operation, state, reason, self.jobs.wall()))
        db.execute("DELETE FROM operation_events WHERE position <= "
                   "(SELECT max(position)-10000 FROM operation_events) AND operation NOT IN "
                   "(SELECT id FROM operations WHERE state IN ('waiting','executing','failed-held'))")

    def submit(self, role, actor, request, *, ready_at=None, unload=None, retry_state=None, session=None,
               release_enabled=False):
        self.authorize(role)
        if not isinstance(request, dict):
            raise Rejected("invalid")
        verb = request.get("verb")
        fields = {"incarnation", "key", "host", "generation", "verb"}
        if verb == "unload":
            fields.add("revision")
        if verb == "retry-dependency":
            fields.add("service")
        if verb in RELEASE_VERBS:
            fields |= {"revision", "previous"}
        if (request.keys() != fields or verb not in ("drain", "resume", "unload", "retry-dependency", *RELEASE_VERBS)
                or request["host"] not in EXECUTORS or not isinstance(request["key"], str)
                or not KEY.fullmatch(request["key"])):
            raise Rejected("invalid")
        if verb == "retry-dependency" and request["service"] not in RECOVERY_SERVICES:
            raise Rejected("invalid")
        for field in fields & {"revision", "previous"}:
            if not isinstance(request[field], str) or not re.fullmatch(r"[a-f0-9]{64}", request[field]):
                raise Rejected("invalid")
        if verb in RELEASE_VERBS and request["revision"] == request["previous"]:
            raise Rejected("invalid")
        incarnation = identifier(request["incarnation"])
        generation = integer(request["generation"], 0, 2**63 - 2)
        payload = encoded(request)
        host = request["host"]
        with self.jobs.transaction() as db:
            if self.jobs.incarnation(db) != incarnation:
                raise Rejected("stale_incarnation", 409)
            prior = db.execute("SELECT * FROM operations WHERE incarnation=? AND actor=? AND request_key=?",
                               (incarnation, actor, request["key"])).fetchone()
            if prior:
                if prior["request"] != payload:
                    raise Rejected("idempotency_conflict", 409)
                return self.view(prior)
            current = db.execute("SELECT generation,draining,changed_at FROM operation_hosts WHERE host=?", (host,)).fetchone()
            if generation != (current["generation"] if current else 0):
                raise Rejected("stale_generation", 409)
            drain = verb != "resume"
            busy = db.execute("SELECT 1 FROM holds WHERE slot=?", (host,)).fetchone()
            affected = ()
            if verb == "drain":
                if current and current["draining"]:
                    raise Rejected("already_draining", 409)
                state, reason = ("waiting", "waiting_for_cleanup") if busy else ("succeeded", "drained")
            elif verb == "retry-dependency":
                if retry_state is None:
                    raise Rejected("dependency_retry_unavailable", 503)
                if retry_state != "recovery_exhausted":
                    raise Rejected("retry_not_required", 409)
                pending = db.execute("SELECT 1 FROM operations WHERE host=? AND state='executing' "
                                     "AND reason='retry_pending'", (host,)).fetchone()
                if pending:
                    raise Rejected("retry_in_progress", 409)
                drain = bool(current and current["draining"])
                state, reason = "executing", "retry_pending"
            elif verb in RELEASE_VERBS:
                if not release_enabled:
                    raise Rejected("release_unavailable", 503)
                drain = bool(current and current["draining"])
                state, reason, affected = self.reserve_release(db, request, incarnation, draining=drain, busy=busy)
            else:
                if not current or not current["draining"]:
                    raise Rejected("not_draining", 409)
                if busy or self.jobs.restoring(db):
                    raise Rejected("waiting_for_cleanup", 409)
                if db.execute("SELECT 1 FROM operation_release_holds WHERE host=?", (host,)).fetchone():
                    raise Rejected("release_reconciliation_required", 409)
                if ready_at is None or ready_at <= current["changed_at"]:
                    raise Rejected("readiness_required", 409)
                if verb == "unload":
                    if not unload or unload[-1] != request["revision"]:
                        raise Rejected("resident_changed", 409)
                    db.execute("INSERT INTO holds(slot,session,grant,epoch,lease,kind,revision) "
                               "VALUES (?,?,?,?,?,'unload',?)", (host, *unload))
                    state, reason = "executing", "unloading"
                else:
                    state, reason = "succeeded", "resumed"
            operation = secrets.token_hex(16)
            next_generation = generation + 1
            db.execute("INSERT INTO operation_hosts VALUES (?,?,?,?) ON CONFLICT(host) DO UPDATE SET "
                       "generation=excluded.generation,draining=excluded.draining,changed_at=excluded.changed_at",
                       (host, next_generation, int(drain), self.jobs.wall()))
            db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?)",
                       (operation, incarnation, actor, request["key"], payload, host, next_generation, state, reason))
            db.executemany("INSERT INTO operation_release_holds VALUES (?,?)",
                           [(operation, target) for target in affected])
            if verb in ("retry-dependency", *RELEASE_VERBS) and session is not None:
                db.execute("INSERT INTO operation_dispatch VALUES (?,?,?)",
                           (operation, identifier(session), int(self.jobs.wall())))
            self.event(db, operation, state, reason)
            return dict(id=operation, host=host, generation=next_generation, state=state, reason=reason)

    def reserve_release(self, db, request, incarnation, *, draining, busy):
        host, verb = request["host"], request["verb"]
        if db.execute("SELECT 1 FROM operations WHERE state='executing' AND reason IN "
                      "('stage_pending','activation_pending','activation_verifying')").fetchone():
            raise Rejected("activation_in_progress", 409)
        if verb == "stage":
            return "executing", "stage_pending", ()
        stage = db.execute("SELECT component FROM operation_stages WHERE host=? AND revision=? AND previous=? "
                           "AND incarnation=?", (host, request["revision"], request["previous"], incarnation)).fetchone()
        if stage is None:
            raise Rejected("release_not_staged", 409)
        if not draining or busy or self.jobs.restoring(db):
            raise Rejected("release_requires_drained_host", 409)
        component = stage["component"]
        affected = EXECUTORS if component == "native-controller" else (
            EXECUTORS[1:] if component == "mlx-runtime" and host != "fios-core" else (host,))
        if not set(affected) <= self.draining(db):
            raise Rejected("release_requires_drained_hosts", 409)
        if any(db.execute("SELECT 1 FROM holds WHERE slot=?", (target,)).fetchone() for target in affected):
            raise Rejected("waiting_for_cleanup", 409)
        if any(db.execute("SELECT 1 FROM operation_release_holds WHERE host=?", (target,)).fetchone()
               for target in affected):
            raise Rejected("release_reconciliation_required", 409)
        return "executing", "activation_pending", affected

    def next_release(self):
        with self.jobs.transaction(write=False) as db:
            row = db.execute("SELECT o.*,h.changed_at,"
                             "(SELECT min(at) FROM operation_events e WHERE e.operation=o.id) AS created_at "
                             "FROM operations o JOIN operation_hosts h ON h.host=o.host "
                             "WHERE o.host='fios-core' AND o.state='executing' AND o.reason IN "
                             "('stage_pending','activation_pending','activation_verifying')").fetchone()
            if row is not None:
                return dict(row) | {"request": json.loads(row["request"])}
        return None

    def finish_release(self, operation, state, reason, *, staged=None, invalidate=None):
        with self.jobs.transaction() as db:
            row = db.execute("SELECT host,incarnation,state FROM operations WHERE id=?", (operation,)).fetchone()
            if row is None or row["incarnation"] != self.jobs.incarnation(db) or row["state"] != "executing":
                return
            self.release_result(db, operation, row, state, reason, staged=staged, invalidate=invalidate)

    def release_result(self, db, operation, row, state, reason, *, staged=None, invalidate=None):
        if staged:
            revision, previous, component = staged
            db.execute("INSERT OR REPLACE INTO operation_stages VALUES (?,?,?,?,?)",
                       (row["host"], revision, previous, component, row["incarnation"]))
        if invalidate:
            invalidate(db, row["host"])
        self.complete(db, operation, state, reason)
        db.execute("UPDATE operation_hosts SET changed_at=? WHERE host=? OR host IN "
                   "(SELECT host FROM operation_release_holds WHERE operation=?)",
                   (self.jobs.wall(), row["host"], operation))
        if state not in ("executing", "failed-held"):
            db.execute("DELETE FROM operation_release_holds WHERE operation=?", (operation,))

    def remote_release(self, host, session, key, receipt, *, ready_at, invalidate):
        from .release_mailbox import (COMMAND, FIELDS, RECEIPT, RELEASE_REQUEST_SECONDS,
                                      verify as verify_release)

        with self.jobs.transaction() as db:
            confirmed = verify_release(receipt, key, RECEIPT, host) if receipt is not None else None
            row = db.execute("""
                SELECT o.*, d.session, d.issued, h.changed_at FROM operations o
                JOIN operation_dispatch d ON d.operation=o.id JOIN operation_hosts h ON h.host=o.host
                WHERE o.host=? AND o.state='executing' AND o.reason IN
                      ('stage_pending','activation_pending','activation_verifying')
            """, (host,)).fetchone()
            if row is None or row["incarnation"] != self.jobs.incarnation(db):
                return {}
            op = row["id"]
            request = json.loads(row["request"])
            now = int(self.jobs.wall())
            fixed = dict(host=host, operation=op, incarnation=row["incarnation"], session=row["session"],
                         generation=row["generation"], verb=request["verb"], revision=request["revision"],
                         previous=request["previous"])
            matches = confirmed and all(confirmed[name] == value for name, value in fixed.items())
            if row["reason"] == "stage_pending":
                if matches and confirmed["phase"] == "staged" and session == row["session"]:
                    self.release_result(db, op, row, "succeeded", "release_staged",
                                        staged=(request["revision"], request["previous"], confirmed["component"]))
                    return {}
                if row["session"] != session or now >= row["issued"] + RELEASE_REQUEST_SECONDS:
                    self.release_result(db, op, row, "expired", "release_request_expired")
                    return {}
            if matches:
                phase, component = confirmed["phase"], confirmed["component"]
                if row["reason"] == "stage_pending" and phase != "failed":
                    raise Rejected("invalid_release_phase", 409)
                if row["reason"] != "stage_pending" and phase != "failed":
                    stage = db.execute("SELECT component FROM operation_stages WHERE host=? AND revision=? "
                                       "AND previous=? AND incarnation=?", (host, request["revision"],
                                                                           request["previous"], row["incarnation"])).fetchone()
                    if stage is None or component != stage[0]:
                        raise Rejected("release_component_changed", 409)
                results = {"failed": ("failed", "release_refused"), "failed-held": ("failed-held", "rollback_failed"),
                           "reverted": ("reverted", "release_reverted"), "succeeded": ("succeeded", "release_activated")}
                if phase in results:
                    if phase == "succeeded":
                        sent = db.execute("SELECT 1 FROM operation_release_confirmations WHERE operation=? AND issued=?",
                                          (op, confirmed["issued"])).fetchone()
                        if not confirmed["confirm"] or confirmed["expires"] != confirmed["issued"] + 6 or not sent:
                            raise Rejected("release_confirmation_required", 409)
                    self.release_result(db, op, row, *results[phase],
                                        invalidate=invalidate if phase == "succeeded"
                                        and component in ("native-worker", "mlx-runtime") else None)
                    return {}
                if phase == "verifying" and row["reason"] == "activation_pending":
                    self.release_result(db, op, row, "executing", "activation_verifying")
                    return {}
                if phase == "verifying" and ready_at and ready_at > row["changed_at"]:
                    db.execute("INSERT OR IGNORE INTO operation_release_confirmations VALUES (?,?)", (op, now))
                    return {"release": sign(COMMAND, {name: confirmed[name] for name in FIELDS} | dict(
                        issued=now, expires=now + 6, confirm=True), key)}
            # A replacement worker may carry back the existing journal result.
            # It cannot use its new session to start a previously pending switch.
            window = (row["issued"], row["issued"] + RELEASE_REQUEST_SECONDS) if session == row["session"] else (now - 2, now - 1)
            return {"release": sign(COMMAND, fixed | dict(issued=window[0], expires=window[1], confirm=False), key)}

    def reconcile_drains(self, db):
        # The existing hold remains the worker's authority to stop and reap.
        # Maintenance can finish only after that worker's cleanup is settled.
        rows = db.execute("SELECT id FROM operations WHERE state='waiting' "
                          "AND NOT EXISTS (SELECT 1 FROM holds WHERE slot=operations.host)").fetchall()
        for row in rows:
            operation = row["id"]
            db.execute("UPDATE operations SET state='succeeded',reason='drained' WHERE id=?", (operation,))
            self.event(db, operation, "succeeded", "drained")

    def retry_dependency(self, receipt):
        """Settle a local reset once even if acknowledgement is interrupted."""
        with self.jobs.transaction() as db:
            row = db.execute("SELECT * FROM operations WHERE host='fios-core' AND state='executing' "
                             "AND reason='retry_pending'").fetchone()
            if row is None:
                return
            requested = json.loads(row["request"])
            changed = db.execute("SELECT generation,changed_at FROM operation_hosts WHERE host=?",
                                 (row["host"],)).fetchone()
            if (self.jobs.incarnation(db) != row["incarnation"] or changed["generation"] != row["generation"]
                    or self.jobs.wall() - changed["changed_at"] > 30):
                state, reason = "expired", "retry_request_expired"
            else:
                receipt(requested["service"], operation=row["id"])
                state, reason = "succeeded", "recovery_budget_reset"
            self.complete(db, row["id"], state, reason)

    def complete(self, db, operation, state, reason):
        db.execute("UPDATE operations SET state=?,reason=? WHERE id=?", (state, reason, operation))
        self.event(db, operation, state, reason)

    def remote_retry(self, host, session, key, receipt):
        with self.jobs.transaction() as db:
            row = db.execute("""
                SELECT o.*,d.session,d.issued FROM operations o
                JOIN operation_dispatch d ON d.operation=o.id
                WHERE o.host=? AND o.state='executing' AND o.reason='retry_pending'
            """, (host,)).fetchone()
            now = int(self.jobs.wall())
            confirmed = None
            if receipt is not None:
                try:
                    confirmed = verify(receipt, key, RECEIPT, host, now)
                except Rejected as error:
                    if error.reason != "operation_expired":
                        raise
                if confirmed and (confirmed["session"] != session or confirmed["incarnation"] != self.jobs.incarnation(db)):
                    raise Rejected("stale_operation_receipt", 409)
            if row is None:
                return {}
            current = db.execute("SELECT generation FROM operation_hosts WHERE host=?", (host,)).fetchone()
            expires = row["issued"] + LIFETIME
            if (row["session"] != session or now >= expires or current[0] != row["generation"]
                    or self.jobs.incarnation(db) != row["incarnation"]):
                self.complete(db, row["id"], "expired", "retry_request_expired")
                return {}
            fields = dict(host=host, session=session, incarnation=row["incarnation"], operation=row["id"],
                          generation=row["generation"], service=json.loads(row["request"])["service"],
                          issued=row["issued"], expires=expires)
            if confirmed is None:
                return {"retry": sign(COMMAND, fields, key)}
            if confirmed == fields:
                self.complete(db, row["id"], "succeeded", "recovery_budget_reset")
                return {}
            # A recent receipt from an earlier completed operation is harmless.
            # Forward the current command so a lost response cannot starve it.
            return {"retry": sign(COMMAND, fields, key)}

    def expire_remote_retries(self):
        with self.jobs.transaction() as db:
            rows = db.execute("SELECT o.id FROM operations o JOIN operation_dispatch d ON d.operation=o.id "
                              "WHERE o.state='executing' AND o.reason='retry_pending' AND d.issued<=?",
                              (int(self.jobs.wall()) - LIFETIME,)).fetchall()
            for row in rows:
                self.complete(db, row["id"], "expired", "retry_request_expired")

    def settle_unload(self, db, slot, *, succeeded):
        row = db.execute("SELECT id FROM operations WHERE host=? AND state='executing' "
                         "AND json_extract(request,'$.verb')='unload'", (slot,)).fetchone()
        if row is None:
            return
        state, reason = ("succeeded", "unloaded") if succeeded else ("failed-held", "unload_interrupted")
        db.execute("UPDATE operations SET state=?,reason=? WHERE id=?", (state, reason, row["id"]))
        db.execute("UPDATE operation_hosts SET changed_at=? WHERE host=?", (self.jobs.wall(), slot))
        self.event(db, row["id"], state, reason)

    def import_tariffs(self, role, actor, entries):
        self.authorize(role)
        if not isinstance(entries, list) or not 1 <= len(entries) <= 32:
            raise Rejected("invalid_tariffs")
        fields = ("profile", "version", "start", "currency", "input", "output")
        validated = []
        for entry in entries:
            if not isinstance(entry, dict) or entry.keys() != set(fields):
                raise Rejected("invalid_tariffs")
            for key, expression in (("profile", r"[a-f0-9]{64}"), ("version", KEY),
                                    ("currency", r"[A-Z]{3}"), ("input", r"[0-9]{1,12}(\.[0-9]{1,18})?"),
                                    ("output", r"[0-9]{1,12}(\.[0-9]{1,18})?")):
                if not isinstance(entry[key], str) or not re.fullmatch(expression, entry[key]):
                    raise Rejected("invalid_tariffs")
            integer(entry["start"], 1, 2**53 - 1)
            validated.append(tuple(entry[key] for key in fields))
        installed = 0
        with self.jobs.transaction() as db:
            now = self.jobs.wall()
            for values in validated:
                profile, version, starts, *_ = values
                prior = db.execute("SELECT * FROM operations_tariffs WHERE profile=? AND version=?",
                                   (profile, version)).fetchone()
                if prior:
                    if tuple(prior) != values:
                        raise Rejected("tariff_conflict", 409)
                    continue
                newer = db.execute("SELECT 1 FROM operations_tariffs WHERE profile=? AND starts>=?",
                                   (profile, starts)).fetchone()
                if newer or starts < now:
                    raise Rejected("tariff_effective_time", 409)
                db.execute("INSERT INTO operations_tariffs VALUES (?,?,?,?,?,?)", values)
                db.execute("INSERT INTO tariff_events(actor,profile,version,at) VALUES (?,?,?,?)",
                           (actor, profile, version, now))
                installed += 1
        return installed

    @staticmethod
    def price(db, profile, counts, now):
        tariff = db.execute("SELECT * FROM operations_tariffs WHERE profile=? AND starts<=? "
                            "ORDER BY starts DESC LIMIT 1", (profile, now)).fetchone()
        measured = {name: count["value"] for name, count in counts.items() if count["kind"] == "measured"}
        if tariff is None or not measured:
            return None
        # Bounds on the decimal rate and token count permit exact products.
        with localcontext() as context:
            context.prec = 60
            amount = sum(Decimal(tariff[name]) * value for name, value in measured.items())
        return {"amount": format(amount, "f"), "version": tariff["version"],
                "currency": tariff["currency"], "unit": "token", "partial": len(measured) != 2,
                "rates": {name: tariff[name] for name in ("input", "output")}}

    def record_usage(self, db, job, counts):
        now = self.jobs.wall()
        profile = json.loads(job["intent"])
        pricing = (self.price(db, profile["profile"], counts, now)
                   if profile["resource_class"] == "inference" else None)
        db.execute("INSERT OR IGNORE INTO operations_usage VALUES (?,?,?,?)",
                   (job["id"], job["generation"], now, encoded(pricing) if pricing is not None else None))

    @staticmethod
    def metrics(db, since):
        tokens = {direction: dict(measured=0, estimated=0, unknown_attempts=0)
                  for direction in ("input", "output")}
        costs = {}
        timings = {"first_generated_ms": [], "decode_tokens_per_second": []}
        settled = 0
        unpriced = 0
        for row in db.execute("""
            SELECT j.usage,j.intent,j.reporter,j.receipts,u.pricing
            FROM operations_usage u JOIN jobs j ON j.id=u.job AND j.generation=u.generation
            WHERE u.received>=? AND j.usage IS NOT NULL
            UNION ALL
            SELECT j.usage,j.intent,j.reporter,j.receipts,NULL
            FROM jobs j JOIN (
                SELECT DISTINCT job FROM events WHERE at>=? AND state IN ('succeeded','stopping')
            ) e ON e.job=j.id
            WHERE j.usage IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM operations_usage u WHERE u.job=j.id AND u.generation=j.generation
            )
        """, (since, since)):
            settled += 1
            counts = json.loads(row["usage"])
            for direction, count in counts.items():
                if count["kind"] == "unknown":
                    tokens[direction]["unknown_attempts"] += 1
                else:
                    tokens[direction][count["kind"]] += count["value"]
            pricing = json.loads(row["pricing"]) if row["pricing"] else None
            if not pricing or pricing["partial"]:
                unpriced += 1
            if pricing:
                profile = json.loads(row["intent"])["profile"]
                key = (profile, pricing["version"], pricing["currency"], pricing["unit"])
                with localcontext() as context:
                    context.prec = 60
                    costs[key] = costs.get(key, Decimal(0)) + Decimal(pricing["amount"])
            receipt = json.loads(row["receipts"]).get(row["reporter"], {})
            measurement = receipt.get("trial_measurement", {})
            timing = measurement.get("timing")
            if timing:
                timings["first_generated_ms"].append(timing["prefill_ms"])
                if timing["decode_ms"]:
                    rate = (measurement["completed_tokens"] - 1) * 1000 / timing["decode_ms"]
                    timings["decode_tokens_per_second"].append(round(rate, 2))
        timing_view = {name: {"median": median(values) if values else None, "samples": len(values),
                              "unknown": settled - len(values)} for name, values in timings.items()}
        return {"attempts": settled, "unpriced_attempts": unpriced, "tokens": tokens, "timings": timing_view,
                "costs": [dict(profile=p, version=v, currency=c, unit=u, amount=format(n, "f"))
                          for (p, v, c, u), n in sorted(costs.items())]}

    def snapshot(self, role, *, observations=None):
        self.authorize(role)
        with self.jobs.transaction(write=False) as db:
            now = self.jobs.wall()
            hosts = {host: dict(generation=0, draining=False, changed_at=None) for host in EXECUTORS}
            for row in db.execute("SELECT * FROM operation_hosts"):
                hosts[row["host"]] = dict(generation=row["generation"], draining=bool(row["draining"]),
                                          changed_at=row["changed_at"])
            holds = {row["slot"]: row["kind"] for row in db.execute("SELECT slot,kind FROM holds")}
            holds.update({row["host"]: "release" for row in db.execute("SELECT host FROM operation_release_holds")})
            for host, node in hosts.items():
                node.update(reservation=holds.get(host))
                if observations:
                    node.update(observations.get(host, {}))
                    ready_at = node.pop("ready_at", None)
                    node["resume_ready"] = (node["draining"] and node["reservation"] is None
                                            and not self.jobs.restoring(db)
                                            and ready_at is not None and ready_at > node["changed_at"])
                    node["dispatch_ready"] = (node.get("dispatch_ready", False)
                                              and not node["draining"] and node["reservation"] is None)
            counts = dict(db.execute("SELECT state,count(*) FROM jobs GROUP BY state").fetchall())
            errors = db.execute("SELECT count(*) FROM events WHERE at>=? AND state IN ('failed','expired')",
                                (now - 3600,)).fetchone()[0]
            return {"version": 1, "incarnation": self.jobs.incarnation(db), "observed_at": now,
                    "window_seconds": 3600, "hosts": hosts, "queued": counts.get("queued", 0),
                    "recent_errors": errors, "usage": self.metrics(db, now - 3600)}

    def lookup(self, role, operation):
        self.authorize(role)
        operation = identifier(operation)
        with self.jobs.transaction(write=False) as db:
            row = db.execute("SELECT * FROM operations WHERE id=?", (operation,)).fetchone()
            if row is None:
                raise Rejected("unknown_operation", 404)
            return self.view(row)
