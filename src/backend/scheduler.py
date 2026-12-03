"""Placement and lease transitions. Acquire enrollment authority before the job DB."""

import json
import os
from pathlib import Path
import secrets

from . import post_training
from .enrollment import Rejected, STUDIOS
from .code_service import RESOURCE as SANDBOX, RESOURCES as PROJECT_CODE, REVIEW_RESOURCE
from .inventory import active_artifact, read_node, read_services, valid_service_report
from .job_ledger import ACTIVE, PROFILES, RESIDENT, encoded, identifier, integer, usage_counts
from .model_catalog import NARRATOR_ALIAS, RESEARCH_ALIAS, RESEARCH_FLOOR
from .moe_measurements import rank_phases
from .moe_review import TrialReview
from .operations import Operations
from .project_art import RESOURCE as ART
from .pair_trial import PAIR_ONLY, digest, paired_rdma, recipe_name, recipes, transport_observation, trial_measurement

LEASE = 15
IDLE = 5 * 60
MIB = 1024**2


def installed_core_observations(root, artifact):
    if active_artifact(artifact) is None or root.name != artifact:
        return None
    config = root / "operations-observations.json"
    if not config.exists():
        return None
    data = json.loads(config.read_bytes())
    if (not isinstance(data, dict) or data.keys() != {"core_observations"}
            or not isinstance(data["core_observations"], str)):
        raise ValueError("Invalid installed operations observation configuration")
    directory = Path(data["core_observations"])
    if not directory.is_absolute():
        raise ValueError("Core observations require an absolute path")
    return directory


class Scheduler:
    def __init__(self, jobs, enrollment, *, catalog=None, trial_recipes=None, trial_hardware=False):
        self.jobs, self.enrollment = jobs, enrollment
        self.catalog = catalog
        self.trial_hardware = trial_hardware
        self.trial_recipes = recipes({} if trial_recipes is None else trial_recipes)
        self.dispatch = None
        self.code = None
        self.art_service = None
        self.art_media = None
        self.art_references = None
        self.art_qualification = None
        self.specialists = None
        self.local_session = None
        self.clock = enrollment.clock
        initial_wall, initial_elapsed = enrollment.wall(), self.clock()

        def deadline_wall():
            # A backward wall-clock adjustment cannot extend a running process's
            # deadlines. Raw wall time still validates machine timestamps.
            return max(enrollment.wall(), initial_wall + self.clock() - initial_elapsed)

        self.wall = jobs.wall = deadline_wall
        self.reviews = TrialReview(self.clock)
        self.epoch = secrets.token_hex(16)
        self.capacity = {}
        self.service_reports = {}
        self.operations_directory = None
        self.core_observations_directory = installed_core_observations(
            Path(__file__).resolve().parents[2], os.environ.get("FIOS_ACTIVE_ARTIFACT"))
        self.operations_sample_at = None
        self.recovery_budget = None
        self.operation_keys = {}
        self.release_keys = {}
        self.releases = None
        self.challenges = {}
        self.cleaned = {}
        with self.enrollment.lock, self.jobs.transaction() as db:
            self.operations = Operations(jobs) if Operations.installed(db) else None
            if self.operations:
                Operations.initialize_samples(db)
            # Persist holds, but never reuse elapsed deadlines or grants after restart.
            for row in db.execute("SELECT * FROM jobs WHERE state IN ('preparing','running')").fetchall():
                self.stop(db, row, "failed", "core_restart")
            if self.operations:
                for row in db.execute("SELECT slot FROM holds WHERE kind='unload'").fetchall():
                    self.operations.settle_unload(db, row["slot"], succeeded=False)
            db.execute("UPDATE holds SET kind='cleanup',grant=NULL,session=NULL,epoch=NULL")

    def open_local_session(self):
        """Called by the private channel after checking the Mini worker's OS identity."""
        if self.catalog is None:
            raise Rejected("scheduling_unavailable", 503)
        with self.enrollment.lock:
            self.local_session = secrets.token_hex(16)
            self.capacity.pop("fios-core", None)
            return self.local_session

    def local_capacity(self, session, data):
        with self.enrollment.lock:
            if self.local_session is None or session != self.local_session:
                raise Rejected("session", 409)
            if data.keys() != {"sequence", "sampled_at", "available_bytes", "resident_revision",
                               "memory_bytes", "pressure"}:
                raise Rejected("invalid")
            memory = integer(data["memory_bytes"], 1, 2**63 - 1)
            return self.store_capacity("fios-core", session, data, memory)

    def session(self, slot):
        if slot == "fios-core":
            return self.local_session
        return self.enrollment.sessions.get(slot, (None, 0, 0))[0]

    def fresh(self, slot):
        evidence = self.capacity.get(slot)
        if slot == "fios-core":
            if (evidence and self.local_session == evidence["session"]
                    and self.clock() <= evidence["expires"]):
                return evidence
            return None
        heartbeat, deadline = self.enrollment.observations.get(slot, (None, 0))
        session, highest, _ = self.enrollment.sessions.get(slot, (None, 0, 0))
        now = self.clock()
        if (heartbeat and highest and evidence and evidence["session"] == session
                and now <= min(deadline, evidence["expires"])):
            return evidence
        return None

    def stop(self, db, job, outcome, reason):
        held = db.execute("SELECT 1 FROM holds WHERE job=?", (job["id"],)).fetchone()
        self.jobs.transition(db, job["id"], "stopping" if held else outcome, reason,
                             outcome=outcome if held else None)
        db.execute("UPDATE holds SET kind='cleanup',grant=NULL WHERE job=?", (job["id"],))
        if outcome != "succeeded":
            self.reviews.samples.pop(job["id"], None)
        if self.code is not None:
            self.code.discard(job["id"])
        if self.art_media is not None:
            self.art_media.discard(job=job["id"])

    def sweep(self):
        """Commit fencing independently of any subsequent rejected worker request."""
        content_service = self.art_service or self.code
        transaction = content_service.store.transaction if content_service is not None else self.jobs.transaction
        with self.enrollment.lock, transaction() as db:
            now, wall = self.clock(), self.wall()
            self.reviews.purge(db)
            if self.art_references is not None:
                self.art_references.expire()
            if self.operations:
                self.operations.reconcile_drains(db)
            if self.catalog is not None:
                rows = db.execute("SELECT * FROM jobs WHERE state IN ('queued','preparing','running')")
                for row in rows.fetchall():
                    intent = json.loads(row["intent"])
                    if intent["resource_class"] == "pair_trial":
                        if not self.trial_recipe(db, intent, starting=row["state"] != "running"):
                            self.stop(db, row, "failed", "profile_unavailable")
                    elif intent["resource_class"] == "inference" and not self.inference_profile(db, intent):
                        self.stop(db, row, "failed", "profile_unavailable")
                    elif intent["resource_class"] == ART:
                        if self.art_service is None or not self.art_service.current(db, intent):
                            self.stop(db, row, "failed", "profile_or_source_changed")
                    elif intent["resource_class"] in PROJECT_CODE:
                        if self.code is None or not self.code.current(db, row["id"], intent):
                            self.stop(db, row, "failed", "profile_or_source_changed")
                expired_streams = db.execute("""
                    SELECT jobs.*, a.ticket FROM chat_attachments a
                    JOIN jobs ON jobs.id=a.job WHERE a.expires<=?
                    AND jobs.state IN ('queued','preparing','running')
                """, (wall,)).fetchall()
                for row in expired_streams:
                    reason = "stream_disconnected" if row["ticket"] else "stream_unattached"
                    self.stop(db, row, "cancelled", reason)
            for row in db.execute("SELECT * FROM jobs WHERE state='queued' AND expires<=?",
                                  (wall,)).fetchall():
                self.stop(db, row, "expired", "job_deadline")
            for hold in db.execute("SELECT * FROM holds WHERE kind IN ('job','unload')").fetchall():
                lost = self.session(hold["slot"]) != hold["session"]
                expired = now >= hold["lease"]
                if hold["kind"] == "unload":
                    if lost or expired:
                        if self.operations:
                            self.operations.settle_unload(db, hold["slot"], succeeded=False)
                        db.execute("UPDATE holds SET kind='cleanup',grant=NULL WHERE slot=?",
                                   (hold["slot"],))
                    continue
                row = db.execute("SELECT * FROM jobs WHERE id=?", (hold["job"],)).fetchone()
                done = hold["slot"] in json.loads(row["receipts"])
                if row["state"] in ACTIVE and (lost or (expired and not done) or wall >= row["expires"]):
                    outcome = "failed" if lost else "expired"
                    reason = "worker_changed" if lost else "lease_or_job_deadline"
                    self.stop(db, row, outcome, reason)

    def reconcile_operations(self):
        if self.operations and self.recovery_budget:
            self.operations.retry_dependency(self.recovery_budget.retry)
        if self.operations and self.operation_keys:
            self.operations.expire_remote_retries()
        if self.operations and self.releases:
            def ready(slot, changed_at, component):
                if component in ("native-worker", "mlx-runtime"):
                    capacity = self.admission_capacity(slot)
                    return capacity and capacity["received_wall"] > changed_at
                report = read_services(self.operations_directory, slot, int(self.enrollment.wall()))
                return (report and report["sampled_at"] > changed_at
                        and report["services"].get("management-agent") == "ready"
                        and report["services"].get("orbstack") == "ready")

            invalidate = self.catalog.invalidate_runtime_promotions if self.catalog else None
            self.releases.service(self.operations, fresh=ready, invalidate=invalidate)
        if self.operations and self.operations_directory:
            now = int(self.enrollment.wall())
            at = now // 30 * 30
            if self.operations_sample_at != at:
                core_directory = self.core_observations_directory or self.operations_directory
                core = read_node(core_directory, "fios-core", now)
                with self.enrollment.lock:
                    hosts = self.enrollment.snapshot() | {"fios-core": core}
                    self.operations.sample_hosts(at, {slot: host["observation"] for slot, host in hosts.items()
                                                       if host["state"] == "reporting"})
                self.operations_sample_at = at

    def set_capacity(self, slot, session, data):
        sample, _ = self.enrollment.observations.get(slot, (None, 0))
        if not sample or not self.enrollment.sessions[slot][1]:
            raise Rejected("missing_heartbeat", 409)
        return self.store_capacity(slot, session, data, sample["memory_bytes"])

    def store_capacity(self, slot, session, data, memory):
        seq = integer(data["sequence"], 1, 2**63 - 1)
        now, wall = self.clock(), int(self.enrollment.wall())
        sampled = integer(data["sampled_at"], max(1, wall - 30), wall + 5)
        available = integer(data["available_bytes"], 0, memory)
        revision = data["resident_revision"]
        pressure = data.get("pressure")
        if self.catalog is None:
            if revision not in (None, RESIDENT):
                raise Rejected("invalid")
        elif (pressure not in ("normal", "warning", "critical")
              or (revision is not None and (not isinstance(revision, str) or len(revision) != 64
                                             or any(char not in "0123456789abcdef" for char in revision)))):
            raise Rejected("invalid")
        prior = self.capacity.get(slot)
        same_session = prior and prior["session"] == session
        if same_session and (seq <= prior["sequence"] or sampled < prior["sampled_at"]):
            raise Rejected("stale_capacity", 409)
        same_resident = (same_session and prior["revision"] == revision
                         and now <= prior["expires"])
        large_revision = digest(data["large_revision"]) if data.get("version") in (3, 6) else None
        research_revision = digest(data["research_revision"]) if data.get("version") in (4, 5, 6) else None
        single_capable = data.get("single_capable", research_revision is None)
        if type(single_capable) is not bool:
            raise Rejected("invalid")
        sandbox = data.get("sandbox_revision")
        sandbox_ready = data.get("sandbox_ready", False)
        if sandbox is not None and (slot not in STUDIOS or type(sandbox_ready) is not bool):
            raise Rejected("invalid")
        if sandbox is None and sandbox_ready:
            raise Rejected("invalid")
        review = data.get("review_revision")
        if review is not None and slot not in STUDIOS:
            raise Rejected("invalid")
        art = data.get("art_revision")
        if art is not None and slot not in STUDIOS:
            raise Rejected("invalid")
        narrator = data.get("narrator_revision")
        specialist_art = data.get("specialist_art_revision")
        if slot not in STUDIOS and (narrator is not None or specialist_art is not None):
            raise Rejected("invalid")
        training = data.get("training_revision")
        if training is not None and (slot not in STUDIOS or pressure not in ("normal", "warning", "critical")):
            raise Rejected("invalid")
        self.capacity[slot] = dict(narrator_revision=digest(narrator) if narrator is not None else None,
                                   specialist_art_revision=digest(specialist_art) if specialist_art is not None else None,
                                   training_revision=digest(training) if training is not None else None,
                                   art_revision=digest(art) if art is not None else None,
                                   sandbox_revision=digest(sandbox) if sandbox is not None else None,
                                   review_revision=digest(review) if review is not None else None,
                                   sandbox_ready=sandbox_ready, session=session, sequence=seq, available=available,
                                   revision=revision, pressure=pressure, sampled_at=sampled, received=now,
                                   received_wall=self.wall(),
                                   pair_capable=data.get("version") in (2, 3, 5, 6), large_revision=large_revision,
                                   single_capable=single_capable, research_revision=research_revision,
                                   expires=now + 30 - max(0, wall - sampled),
                                   idle=prior["idle"] if same_resident else now)
        return {}

    def submit_trial(self, owner, data):
        name, candidate = recipe_name(data["recipe"]), digest(data["candidate"])
        approved = self.trial_recipes.get(name)
        if self.catalog is None or not approved or approved["candidate"] != candidate:
            raise Rejected("trial_unavailable", 409)
        approval = data.get("approval")
        if approval is not None and not self.trial_hardware:
            raise Rejected("large_trial_unavailable", 409)
        intent = dict(resource_class="pair_trial", profile=candidate,
                      recipe=name, review=approved, tokens=approved["tokens"],
                      hardware=self.trial_hardware)
        if approval is not None:
            intent["stage_approval"] = integer(approval, 1, 2**63 - 1)
        expected = identifier(data["incarnation"])
        key = recipe_name(data["key"])
        return self.jobs.submit_intent(
            owner, expected, key, encoded(intent), approved["deadline"],
            validate=lambda db: self.catalog.check_trial_placement(db, approved, approval))

    def trial_recipe(self, db, intent, *, starting=True):
        reviewed = self.trial_recipes.get(intent["recipe"])
        if reviewed != intent["review"] or not reviewed:
            return None
        try:
            self.catalog.check_trial_placement(db, reviewed, intent.get("stage_approval"), starting=starting)
        except Rejected:
            return None
        return reviewed

    def trial_capacity(self, slot, budget, *, preparing, large_revision=None):
        cap = self.fresh(slot)
        required = budget["floor"] + (budget["ceiling"] if preparing else 0)
        return (cap and cap["pair_capable"] and cap["pressure"] == "normal"
                and (large_revision is None or cap["large_revision"] == large_revision) and cap["available"] >= required)

    def inference_profile(self, db, intent):
        if self.catalog is None:
            return None
        # Research answers are private child results. Use the dedicated route for both directions.
        if (intent["alias"] == RESEARCH_ALIAS) != ("research_run" in intent):
            return None
        if intent["alias"] == NARRATOR_ALIAS:
            from .project_modes import DM_MODES

            if (not self.specialists or intent.get("mode") not in DM_MODES or not intent.get("project")
                    or not intent.get("narrator_slot")):
                return None
            profile = self.specialists.narrator(db, slot=intent["narrator_slot"], sequence=intent.get("qualification"))
            if (profile and profile["revision"] == intent["profile"] and profile["output"] == intent["tokens"]
                    and profile["preset"] == intent.get("preset")):
                return profile
            return None
        profile = (self.catalog.rehearsal_profile(db) if "rehearsal" in intent
                   else self.catalog.active(db, intent["alias"]))
        if "rehearsal" in intent and profile and profile["rehearsal"] != intent["rehearsal"]:
            return None
        expected_policy = (self.dispatch.expected_policy(intent["alias"], coding_api=intent.get("coding_api") is True)
                           if self.dispatch else None)
        if profile and "qualification" in intent:
            from .project_modes import decision
            current = decision(db, self.jobs, intent["mode"], intent["profile"], intent["preset"],
                               profile["policy"])
            if current != intent["qualification"]:
                return None
        if (profile and profile["revision"] == intent["profile"] and profile["output"] == intent["tokens"]
                and (expected_policy is None or expected_policy == profile["policy"])):
            coding_slot = intent.get("coding_slot")
            if coding_slot is not None:
                if (profile["alias"] != "coding" or coding_slot not in STUDIOS
                        or coding_slot not in profile["peaks"]):
                    return None
                # Narrow the immutable admission and grant checks to the selected Studio.
                return {**profile, "peaks": {coding_slot: profile["peaks"][coding_slot]}}
            return profile
        return None

    @staticmethod
    def research_fit(capacity, profile, slot, *, preparing=True):
        # The ceiling leaves headroom both before load and during worker lease renewals.
        reserve = profile["peaks"][slot] if preparing else 0
        return (slot in STUDIOS and capacity.get("research_revision") == profile["revision"]
                and capacity["available"] >= reserve + RESEARCH_FLOOR)

    def eligible(self, db, intent, *, check_holds=True):
        held = {row[0] for row in db.execute("SELECT slot FROM holds")} if check_holds else set()
        if self.operations:
            held.update(self.operations.draining(db))
            if self.operations_directory:
                held.update(slot for slot in ("fios-core", *STUDIOS) if not self.admission_capacity(slot))
        if intent["resource_class"] == post_training.RESOURCE:
            slot = intent["slot"]
            peer = next(node for node in STUDIOS if node != slot)
            peer_capacity = self.admission_capacity(peer)
            paired_training = db.execute("""
                SELECT 1 FROM holds h JOIN jobs j ON j.id=h.job WHERE h.slot=?
                AND json_extract(j.intent,'$.resource_class')=?
            """, (peer, post_training.RESOURCE)).fetchone()
            if (slot in held or intent["incarnation"] != self.jobs.incarnation(db)
                    or not peer_capacity or peer_capacity["pressure"] not in (None, "normal")
                    or paired_training or (self.operations and peer in self.operations.draining(db))):
                return []
            return [slot] if post_training.fits(intent, slot, self.admission_capacity(slot)) else []
        if intent["resource_class"] == ART:
            slot = intent["art"]["slot"]
            return [slot] if self.art_service and slot not in held and self.art_service.fit(
                db, intent, slot, self.fresh(slot), preparing=True) else []
        if intent["resource_class"] in PROJECT_CODE:
            if self.code is None:
                return []
            slot = intent["sandbox"]["slot"]
            return [slot] if slot not in held and self.code.fit(
                db, intent, self.fresh(slot), slot, preparing=True) else []
        if intent["resource_class"] == "inference":
            profile = self.inference_profile(db, intent)
            if not profile:
                return []
            fit = []
            for slot, peak in profile["peaks"].items():
                cap = self.fresh(slot)
                if (slot not in held and cap and cap["pressure"] == "normal" and cap["available"] >= peak
                        and (intent.get("coding_slot") is None
                             or cap["review_revision"] == profile["revision"])
                        and (profile["alias"] != RESEARCH_ALIAS or self.research_fit(cap, profile, slot))
                        and (profile.get("placement") != PAIR_ONLY or cap["large_revision"] == profile["revision"])
                        and (profile["alias"] != NARRATOR_ALIAS or cap["narrator_revision"] == profile["revision"])
                        and ("devices" in profile or cap["single_capable"]
                             or profile["alias"] in (RESEARCH_ALIAS, NARRATOR_ALIAS))):
                    fit.append((cap["revision"] != profile["revision"], slot))
            if "devices" in profile:
                return list(STUDIOS) if (len(fit) == len(STUDIOS)
                                         and all(self.fresh(slot)["pair_capable"] for slot in STUDIOS)) else []
            return [min(fit)[1]] if fit else []
        if intent["resource_class"] == "pair_trial":
            approved = self.trial_recipe(db, intent)
            if approved and all(slot not in held and self.trial_capacity(
                                    slot, budget, preparing=True,
                                    large_revision=intent["profile"] if "stage_approval" in intent else None)
                                for slot, budget in approved["budgets"].items()):
                return sorted(approved["budgets"])
            return []
        if self.catalog is not None:
            return []
        fit = []
        for slot in STUDIOS:
            cap = self.fresh(slot)
            if slot in held or cap is None:
                continue
            warm = cap["revision"] == RESIDENT
            demand = (64 + 32 + (0 if warm else 256)) * MIB + intent["tokens"] * 4096
            if cap["available"] >= demand:
                fit.append((not warm, slot))
        count = PROFILES[intent["profile"]]
        return [slot for _, slot in sorted(fit)[:count]] if len(fit) >= count else []

    def record_services(self, slot, session, sequence, report, receipt=None, release_receipt=None):
        if not self.operations:
            raise Rejected("operations_unavailable", 503)
        sequence = integer(sequence, 1, 2**63 - 1)
        now = int(self.enrollment.wall())
        active, highest, _ = self.enrollment.sessions.get(slot, (None, 0, 0))
        if session != active or sequence != highest or not valid_service_report(report, slot, now):
            raise Rejected("stale_services", 409)
        prior = self.service_reports.get(slot)
        if prior and prior[:2] == (session, sequence):
            if prior[2] != report:
                raise Rejected("service_report_conflict", 409)
        response = {}
        if slot in self.operation_keys:
            response = self.operations.remote_retry(slot, session, self.operation_keys[slot], receipt)
        elif receipt is not None:
            raise Rejected("forbidden", 403)
        if slot in self.release_keys:
            invalidate = self.catalog.invalidate_runtime_promotions if self.catalog else None
            services = report["services"]
            ready = self.fresh(slot)
            ready_at = (min(ready["received_wall"], report["sampled_at"]) if ready and ready["pressure"] == "normal"
                        and all(services.get(name) == "ready" for name in ("orbstack", "management-agent")) else None)
            response.update(self.operations.remote_release(slot, session, self.release_keys[slot], release_receipt,
                                                           ready_at=ready_at, invalidate=invalidate))
        elif release_receipt is not None:
            raise Rejected("forbidden", 403)
        if not prior or prior[:2] != (session, sequence):
            self.service_reports[slot] = (session, sequence, report, self.clock())
        return response

    def dependencies(self, slot):
        if slot == "fios-core":
            report = (read_services(self.operations_directory, slot, int(self.enrollment.wall()))
                      if self.operations_directory else None)
            return report["services"] if report else None
        report = self.service_reports.get(slot)
        if report and self.session(slot) == report[0] and self.clock() - report[3] < 10:
            if valid_service_report(report[2], slot, int(self.enrollment.wall())):
                return report[2]["services"]
        return None

    def admission_capacity(self, slot):
        cap = self.fresh(slot)
        if cap and self.operations_directory:
            dependencies = self.dependencies(slot)
            if (self.clock() - cap["received"] >= 10 or not dependencies
                    or any(dependencies.get(name) != "ready" for name in ("orbstack", "management-agent"))):
                return None
        return cap

    def resume_ready_at(self, slot, capacity):
        if capacity and capacity["pressure"] == "normal" and self.clock() - capacity["received"] < 10:
            return capacity["received_wall"]
        if capacity is None and slot == "fios-core" and self.dispatch is None and self.operations_directory:
            # An operations-only controller must be able to leave maintenance after its dependencies recover.
            report = read_services(self.operations_directory, slot, int(self.enrollment.wall()))
            if report:
                services = report["services"]
                if (all(services.get(name) == "ready" for name in ("orbstack", "management-agent"))
                        and services.get("preview", "ready") == "ready"):
                    return report["sampled_at"]
        return None

    def operations_status(self):
        if not self.operations:
            raise Rejected("operations_unavailable", 503)
        with self.enrollment.lock:
            observations = {}
            inventory = self.enrollment.snapshot()
            for slot in ("fios-core", *STUDIOS):
                report = self.capacity.get(slot)
                fresh = self.fresh(slot)
                ready = self.admission_capacity(slot)
                dependencies = self.dependencies(slot)
                if fresh and self.clock() - fresh["received"] >= 10:
                    fresh = None
                installed = (active_artifact(os.environ.get("FIOS_ACTIVE_ARTIFACT")) if slot == "fios-core" else
                             (inventory[slot]["observation"] or {}).get("active_artifact")
                             if inventory[slot]["state"] == "reporting" else None)
                observations[slot] = {
                    "active_artifact": installed,
                    "last_report_at": report["received_wall"] if report else None,
                    "fresh": fresh is not None,
                    "available_bytes": fresh["available"] if fresh else None,
                    "resident_revision": fresh["revision"] if fresh else None,
                    "pressure": fresh["pressure"] if fresh else None,
                    "dependencies": dependencies,
                    "retryable": ([name for name, state in dependencies.items() if state == "recovery_exhausted"]
                                  if dependencies and (slot in self.operation_keys or
                                                       (slot == "fios-core" and self.recovery_budget)) else []),
                    "dispatch_ready": ready is not None,
                    "ready_at": self.resume_ready_at(slot, ready),
                }
            result = self.operations.snapshot("admin", observations=observations)
            result["image_generation"] = bool(self.art_service and self.art_service.available())
            if getattr(self, "search", None):
                with self.jobs.transaction(write=False) as db:
                    result["search"] = {"dispatch_count": db.execute(
                        "SELECT count(*) FROM search_debits").fetchone()[0],
                        "enabled_profiles": db.execute(
                            "SELECT count(*) FROM search_qualifications WHERE incarnation=?",
                            (self.jobs.incarnation(db),)).fetchone()[0]}
            research = getattr(self, "research", None)
            if research is not None:
                with research.chats.transaction(write=False) as db:
                    result["research"] = research.metrics(db)
            return result

    def operate(self, role, actor, request):
        if not self.operations:
            raise Rejected("operations_unavailable", 503)
        with self.enrollment.lock:
            slot = request.get("host")
            capacity = self.admission_capacity(slot) if isinstance(slot, str) else None
            verb = request.get("verb")
            ready_at = self.resume_ready_at(slot, capacity) if verb == "resume" or capacity else None
            unload = None
            retry_state = None
            retry_session = None
            if capacity and ready_at is not None and verb == "unload":
                unload = (capacity["session"], secrets.token_hex(16), self.epoch,
                          self.clock() + LEASE, capacity["revision"])
            local_recovery = slot == "fios-core" and self.recovery_budget
            studio_recovery = isinstance(slot, str) and slot in self.operation_keys
            if (local_recovery or studio_recovery) and request.get("verb") == "retry-dependency":
                service = request.get("service")
                if isinstance(service, str):
                    retry_state = (self.dependencies(slot) or {}).get(service)
                    if studio_recovery:
                        retry_session = self.session(slot)
            studio_release = isinstance(slot, str) and slot in self.release_keys and self.session(slot) is not None
            if studio_release and request.get("verb") in ("stage", "apply", "rollback"):
                retry_session = self.session(slot)
            return self.operations.submit(role, actor, request, ready_at=ready_at, unload=unload,
                                          retry_state=retry_state, session=retry_session,
                                          release_enabled=studio_release
                                          or (slot == "fios-core" and self.releases is not None))

    def pair_status(self):
        """Return bounded operator diagnostics without conversation or lease identifiers."""
        self.sweep()
        with self.enrollment.lock, self.jobs.transaction(write=False) as db:
            active = self.catalog.active(db, "paired-coding") if self.catalog else None
            row = db.execute("""
                SELECT jobs.* FROM jobs
                WHERE json_extract(intent,'$.resource_class')='pair_trial'
                   OR json_extract(intent,'$.alias')='paired-coding'
                ORDER BY CASE WHEN state IN ('preparing','running','stopping') THEN 0
                              WHEN state='queued' THEN 1 ELSE 2 END, position DESC
                LIMIT 1
            """).fetchone()
            state, reason = ("unavailable", "unqualified") if not active else ("available", "ready")
            if active and not self.eligible(db, dict(resource_class="inference", alias="paired-coding",
                                                    profile=active["revision"], tokens=active["output"])):
                state, reason = "unavailable", "waiting_capacity"
            ranks = [{"slot": slot, "fresh": bool(self.fresh(slot)), "phase": "idle"} for slot in STUDIOS]
            if row:
                current, reason = row["state"], row["reason"]
                states = dict(queued="queued", preparing="preparing", running="running",
                              stopping="cleaning", failed="degraded", expired="degraded")
                state = states.get(current, state)
                holds = {entry["slot"]: entry for entry in
                         db.execute("SELECT slot,kind,ready FROM holds WHERE job=?", (row["id"],))}
                receipts = json.loads(row["receipts"])
                for rank in ranks:
                    slot = rank["slot"]
                    hold = holds.get(slot)
                    if hold:
                        rank["phase"] = "cleaning" if hold["kind"] == "cleanup" else (
                            "ready" if hold["ready"] else "reserved")
                    if slot in receipts:
                        transfers = receipts[slot].get("transport_evidence", {}).get("transfers", [])
                        if transfers:
                            rank["transport"] = ",".join(sorted({entry["transport"] for entry in transfers}))
            return dict(state=state, reason=reason, ranks=ranks)

    def describe(self, owner, *, job=None, after=0, diagnostics=False):
        """Compute queue reasons against one snapshot of evidence and holds."""
        content_service = self.art_service or self.code
        transaction = content_service.store.transaction if content_service is not None else self.jobs.transaction
        with self.enrollment.lock, transaction(write=False) as db:
            rows = ([self.jobs.owned(db, owner, job)] if job else db.execute(
                "SELECT * FROM jobs WHERE owner=? AND position>? ORDER BY position LIMIT 8",
                (owner, after)))
            views = []
            for row in rows:
                view = self.jobs.view(db, row)
                if view["state"] == "queued":
                    intent = view["intent"]
                    if self.jobs.restoring(db):
                        view["reason"] = "restore_quarantine"
                    elif self.eligible(db, intent):
                        view["reason"] = "waiting_worker_poll"
                    elif self.eligible(db, intent, check_holds=False):
                        view["reason"] = "waiting_slots"
                if diagnostics and view["intent"]["resource_class"] == "pair_trial":
                    # Receipts also store credentials for idempotent replay.
                    # The operator view only needs results and transport evidence.
                    view["ranks"] = {
                        slot: {key: receipt[key] for key in ("result", "transport_evidence", "trial_measurement",
                                                           "phase_observation", "review_output")
                               if key in receipt}
                        for slot, receipt in json.loads(row["receipts"]).items()
                    }
                views.append(view)
            return views

    def allocate(self, db, caller, *, pair_capable=False, large_capable=False, research_capable=False):
        # Only grant for the chosen slot's poll. An ineligible caller cannot move
        # the queue or create a reservation on another worker's behalf.
        rows = db.execute("SELECT * FROM jobs WHERE state='queued' AND expires>? ORDER BY position",
                          (self.wall(),)).fetchall()
        for row in rows:
            intent = json.loads(row["intent"])
            if intent["resource_class"] == "pair_trial" and not pair_capable:
                continue
            if ("stage_approval" in intent or intent.get("alias") == "large-moe") and not large_capable:
                continue
            if intent.get("alias") == RESEARCH_ALIAS and not research_capable:
                continue
            slots = self.eligible(db, intent)
            if caller not in slots or (len(slots) > 1 and intent["resource_class"] == "inference"
                                       and not pair_capable):
                # A younger job may use a different eligible slot.
                continue
            job = row["id"]
            db.execute("UPDATE jobs SET generation=generation+1,reporter=? WHERE id=?",
                       (slots[0], job))
            lease = self.clock() + LEASE
            db.executemany("INSERT INTO holds(slot,job,session,grant,epoch,lease,kind) "
                           "VALUES (?,?,?,?,?,?,'job')",
                           [(slot, job, self.session(slot), secrets.token_hex(16), self.epoch, lease)
                            for slot in slots])
            self.jobs.transition(db, job, "preparing", "reserved")
            return

    def poll(self, db, slot, session, *, pair_capable=False, large_capable=False, research_capable=False):
        hold = db.execute("SELECT * FROM holds WHERE slot=?", (slot,)).fetchone()
        cap = self.fresh(slot)
        if hold is None and cap and not self.jobs.restoring(db):
            draining = self.operations is not None and slot in self.operations.draining(db)
            mini = self.catalog.active(db, "general-chat") if slot == "fios-core" and self.catalog else None
            if mini and self.dispatch and mini["policy"] != self.dispatch.policy_revision:
                mini = None
            warm_mini = mini and cap["revision"] == mini["revision"]
            idle_expired = slot != "fios-core" and self.clock() - cap["idle"] >= IDLE
            inactive_mini = slot == "fios-core" and not warm_mini
            pressured = cap["pressure"] in ("warning", "critical")
            if cap["revision"] and (pressured or (not draining and (idle_expired or inactive_mini))):
                db.execute("INSERT INTO holds(slot,session,grant,epoch,lease,kind,revision) "
                           "VALUES (?,?,?,?,?,'unload',?)",
                           (slot, session, secrets.token_hex(16), self.epoch,
                            self.clock() + LEASE, cap["revision"]))
            elif not draining:
                self.allocate(db, slot, pair_capable=pair_capable, large_capable=large_capable,
                              research_capable=research_capable)
            hold = db.execute("SELECT * FROM holds WHERE slot=?", (slot,)).fetchone()
            if hold is None and mini and not draining and not cap["revision"] and cap["pressure"] == "normal":
                # Preload only the qualified Mini profile with fresh admission capacity.
                if self.admission_capacity(slot) and cap["available"] >= mini["peaks"][slot]:
                    return {"action": "wait", "delay": 2, "preload": mini["revision"]}
        if hold is None:
            return {"action": "wait", "delay": 2}
        if hold["kind"] == "cleanup":
            result = {"action": "stop", "challenge": self.challenge(slot, session)}
            if ((hold["job"] and self.is_sandbox(db, hold["job"]))
                    or (self.code and slot == self.code.placement["slot"] and self.jobs.restoring(db))):
                result["sandbox_cleanup"] = hold["job"] or "restore"
            return result
        if hold["kind"] == "unload":
            return {"action": "unload", "revision": hold["revision"],
                    "challenge": self.challenge(slot, session),
                    "remaining": max(0, hold["lease"] - self.clock())}
        row = db.execute("SELECT * FROM jobs WHERE id=?", (hold["job"],)).fetchone()
        if slot in json.loads(row["receipts"]):
            return {"action": "wait", "delay": 2}
        result = {"action": "start" if row["state"] == "running" else "prepare",
                  "job": row["id"], "generation": row["generation"], "grant": hold["grant"],
                "epoch": self.epoch, "profile": json.loads(row["intent"])["profile"],
                "reporter": row["reporter"] == slot,
                "remaining": max(0, min(hold["lease"] - self.clock(),
                                        row["expires"] - self.wall()))}
        intent = json.loads(row["intent"])
        if intent["resource_class"] == "pair_trial":
            approved = self.trial_recipe(db, intent, starting=row["state"] != "running")
            if not pair_capable or not approved or ("stage_approval" in intent and not large_capable):
                raise Rejected("protocol_version", 409)
            result["trial"] = dict(recipe=intent["recipe"], fixture=approved["fixture"],
                                   engine=approved["engine"], budget=approved["budgets"][slot],
                                   device=approved["devices"][slot], tokens=approved["tokens"],
                                   world_size=len(approved["budgets"]),
                                   rank=sorted(approved["budgets"]).index(slot))
            if "stage_approval" in intent:
                authority = self.catalog.stage_authority(
                    db, intent["profile"], intent["stage_approval"], approved["stage"],
                    starting=row["state"] != "running")
                result["trial"].update(placement=PAIR_ONLY, stage=approved["stage"],
                                       artifact=approved["artifact"], approval=intent["stage_approval"],
                                       staged_artifact=authority.get("probe_digest", authority["artifact"]))
                if "review" in approved:
                    result["trial"]["review"] = approved["review"]
        if intent["resource_class"] == post_training.RESOURCE:
            result["training"] = {"headroom": intent["headroom"], "seconds": intent["deadline"]}
        if intent["resource_class"] == ART:
            result["campaign_art"] = True
        if intent["resource_class"] == SANDBOX:
            result["sandbox"] = {"artifact": intent["sandbox"]["artifact"], "incarnation": self.jobs.incarnation(db)}
        elif intent["resource_class"] == REVIEW_RESOURCE:
            result["defensive_review"] = intent["sandbox"]["model"]
        if intent["resource_class"] == "inference":
            profile = self.inference_profile(db, intent)
            if "thinking" in intent:
                result["thinking"] = intent["thinking"]
            project_work = "qualification" in intent
            if profile and profile["alias"] == NARRATOR_ALIAS:
                result["narrator"] = True
            if project_work or intent.get("web_search"):
                result["project_context"] = True
            if intent.get("web_search"):
                result["search_context"] = True
            if "research_run" in intent:
                if not research_capable:
                    raise Rejected("protocol_version", 409)
                result["research_context"] = True
            if profile and "devices" in profile:
                if not pair_capable:
                    raise Rejected("protocol_version", 409)
                result["pair"] = dict(rank=STUDIOS.index(slot), device=profile["devices"][slot])
                if ((project_work or profile.get("placement") == PAIR_ONLY)
                        and result["action"] == "start" and not result["reporter"]):
                    # Wait for the reporter's checked snapshot before entering JACCL.
                    reviewed = self.dispatch is not None and db.execute(
                        "SELECT 1 FROM content.prompt_snapshots WHERE job=?", (row["id"],)).fetchone()
                    if not reviewed:
                        result["action"] = "prepare"
                if profile.get("placement") == PAIR_ONLY:
                    if not large_capable:
                        raise Rejected("protocol_version", 409)
                    result["pair"].update(placement=PAIR_ONLY, stage="full", world_size=2,
                                          artifact=profile["artifact"], staged_artifact=profile["artifact"],
                                          budget=profile["budgets"][slot])
        if self.catalog is not None:
            result["job_remaining"] = max(0, row["expires"] - self.wall())
        return result

    def challenge(self, slot, session):
        challenge = self.challenges.get(slot)
        if challenge is None or challenge["session"] != session:
            capacity = self.capacity.get(slot, {})
            challenge = dict(session=session, token=secrets.token_hex(16),
                             received=self.clock(), wall=int(self.enrollment.wall()),
                             floor=capacity.get("sequence", 0) if capacity.get("session") == session else 0)
            self.challenges[slot] = challenge
        return challenge["token"]

    @staticmethod
    def is_sandbox(db, job):
        row = db.execute("SELECT intent FROM jobs WHERE id=?", (job,)).fetchone()
        return row and json.loads(row["intent"])["resource_class"] == SANDBOX

    def cleanup(self, db, slot, session, data):
        token = identifier(data["challenge"])
        sequence = integer(data["sequence"], 1, 2**63 - 1)
        if data["disposition"] not in ("quiescent", "sandbox_quiescent"):
            raise Rejected("invalid")
        if self.cleaned.get(slot) == (session, token, sequence):
            return {}
        held = db.execute("SELECT * FROM holds WHERE slot=?", (slot,)).fetchone()
        challenge = self.challenges.get(slot)
        cap = self.fresh(slot)
        if (not held or held["kind"] not in ("cleanup", "unload")
                or not challenge or challenge["token"] != token or challenge["session"] != session
                or not cap or sequence != cap["sequence"] or sequence <= challenge["floor"]
                or cap["received"] < challenge["received"] or cap["sampled_at"] < challenge["wall"]
                or (held["kind"] == "unload" and cap["revision"] is not None)):
            raise Rejected("cleanup_required", 409)
        if ((held["job"] and self.is_sandbox(db, held["job"]))
                or (self.code and slot == self.code.placement["slot"] and self.jobs.restoring(db))):
            if data["disposition"] != "sandbox_quiescent" or not cap.get("sandbox_ready"):
                raise Rejected("cleanup_required", 409)
        db.execute("DELETE FROM holds WHERE slot=?", (slot,))
        if self.operations and held["kind"] == "unload":
            self.operations.settle_unload(db, slot, succeeded=True)
        # A restored snapshot cannot identify newer work on either slot. Admit
        # nothing until both independently establish that their executor is clean.
        if self.jobs.restoring(db) and not db.execute("SELECT 1 FROM holds").fetchone():
            db.execute("UPDATE metadata SET restoring=0")
        if held["job"] and not db.execute("SELECT 1 FROM holds WHERE job=?", (held["job"],)).fetchone():
            job = db.execute("SELECT * FROM jobs WHERE id=?", (held["job"],)).fetchone()
            if job["state"] == "stopping":
                self.jobs.transition(db, job["id"], job["outcome"], job["reason"])
        return {"clean_ack": (session, token, sequence)}

    def require_grant(self, hold, row, session, grant):
        if (not hold or hold["kind"] != "job" or hold["session"] != session
                or hold["grant"] != grant or hold["epoch"] != self.epoch
                or self.clock() >= hold["lease"] or self.wall() >= row["expires"]
                or row["state"] not in ACTIVE):
            raise Rejected("fenced", 409)

    def authorize_slot(self, db, slot, session, data):
        job = identifier(data["job"])
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        if (not row or row["state"] != "running" or data["epoch"] != self.epoch
                or integer(data["generation"], 1, 2**63 - 1) != row["generation"]
                or session != self.session(slot)):
            raise Rejected("fenced", 409)
        if row["reporter"] != slot:
            raise Rejected("fenced", 409)
        hold = db.execute("SELECT * FROM holds WHERE slot=? AND job=?", (slot, job)).fetchone()
        self.require_grant(hold, row, session, identifier(data["grant"]))
        return row

    def authorize_payload(self, db, slot, session, data):
        row = self.authorize_slot(db, slot, session, data)
        job = row["id"]
        intent = json.loads(row["intent"])
        if intent["resource_class"] != "inference":
            raise Rejected("fenced", 409)
        profile = self.inference_profile(db, intent)
        if not profile or slot not in profile["peaks"]:
            raise Rejected("fenced", 409)
        if "devices" in profile:
            peer_slot = STUDIOS[1]
            peer = db.execute("SELECT * FROM holds WHERE job=? AND slot=?", (job, peer_slot)).fetchone()
            receipt = json.loads(row["receipts"]).get(peer_slot)
            if not peer or peer["kind"] != "job" or peer["session"] != self.session(peer_slot):
                raise Rejected("fenced", 409)
            if not receipt:
                self.require_grant(peer, row, self.session(peer_slot), peer["grant"])
            elif receipt["result"] != "ok":
                raise Rejected("fenced", 409)
        return profile

    def assignment(self, db, operation, slot, session, data, *, pair_capable=False,
                   large_capable=False, research_capable=False):
        job, grant = identifier(data["job"]), identifier(data["grant"])
        generation = integer(data["generation"], 1, 2**63 - 1)
        if data["epoch"] != self.epoch:
            raise Rejected("fenced", 409)
        row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        if row is None or row["generation"] != generation:
            raise Rejected("fenced", 409)
        intent = json.loads(row["intent"])
        training = intent["resource_class"] == post_training.RESOURCE
        if training and (intent["incarnation"] != self.jobs.incarnation(db)
                         or not post_training.fits(intent, slot, self.admission_capacity(slot))):
            raise Rejected("training_unavailable", 409)
        evidence = {"training_candidate", "training_base", "training_lineage"}
        if evidence & data.keys() and (not training or operation != "finish" or data["result"] != "ok"
                or not all(post_training.valid_digest(data.get(key)) for key in evidence)):
            raise Rejected("invalid_training_candidate")
        profile = None
        if intent["resource_class"] == "inference":
            profile = self.inference_profile(db, intent)
            if not profile or slot not in profile["peaks"]:
                raise Rejected("fenced", 409)
        if profile and profile["alias"] == RESEARCH_ALIAS and not research_capable:
            raise Rejected("protocol_version", 409)
        paired = profile and "devices" in profile
        if paired and not pair_capable:
            raise Rejected("protocol_version", 409)
        trial = None
        large = "stage_approval" in intent or (profile and profile.get("placement") == PAIR_ONLY)
        if large and not large_capable:
            raise Rejected("protocol_version", 409)
        if intent["resource_class"] == "pair_trial":
            trial = self.trial_recipe(db, intent, starting=row["state"] != "running")
            if (not pair_capable or not trial or slot not in trial["budgets"]
                    or (large and not large_capable)):
                raise Rejected("fenced", 409)
        budget = (trial or profile)["budgets"][slot] if large else None
        receipts = json.loads(row["receipts"])
        hold = db.execute("SELECT * FROM holds WHERE slot=? AND job=?", (slot, job)).fetchone()
        if intent["resource_class"] == ART:
            if (operation not in ("ready", "renew") or self.art_service is None
                    or not self.art_service.fit(db, intent, slot, self.fresh(slot), preparing=operation == "ready")):
                raise Rejected("fenced", 409)
        if intent["resource_class"] in PROJECT_CODE:
            if operation not in ("ready", "renew") or self.code is None or not self.code.fit(
                    db, intent, self.fresh(slot), slot, preparing=operation == "ready"):
                raise Rejected("fenced", 409)
        settlement = None
        review = trial.get("review") if large and trial else None
        if operation == "review-append":
            if not review or row["reporter"] != slot or row["state"] != "running" or slot in receipts:
                raise Rejected("review_authority", 403)
            self.require_grant(hold, row, session, grant)
            return self.reviews.append(row, review, data["sequence"], data["data"], case=trial["case"])
        if operation == "finish":
            allowed = ("ok", "failed", "withheld") if profile else ("ok", "failed")
            if data["result"] not in allowed:
                raise Rejected("invalid")
            if "usage" in data and (trial or row["reporter"] != slot):
                raise Rejected("usage_authority", 403)
            input_limit = profile["context"] - profile["output"] if profile else None
            counts = usage_counts(data.get("usage", {}), intent["tokens"], input_limit=input_limit)
            settlement = dict(session=session, grant=grant, epoch=self.epoch,
                              result=data["result"], usage=counts)
            if training and data["result"] == "ok":
                if not evidence <= data.keys():
                    raise Rejected("invalid_training_candidate")
                settlement.update({key: data[key] for key in evidence})
            if "resident" in data:
                if (data["result"] != "ok" or not profile or paired or trial
                        or data["resident"] != profile["revision"]):
                    raise Rejected("resident_authority", 409)
                settlement["resident"] = data["resident"]
            if "trial_measurement" in data:
                if not trial and not large:
                    raise Rejected("trial_measurement_authority", 403)
                input_limit = None
                if large:
                    manifest, = db.execute("SELECT manifest FROM large_candidates WHERE revision=?",
                                           (intent["profile"],)).fetchone()
                    profile_limits = json.loads(manifest)
                    input_limit = profile_limits["context"] - profile_limits["output"]
                settlement["trial_measurement"] = trial_measurement(
                    data["trial_measurement"], ceiling=(budget or trial["budgets"][slot])["ceiling"],
                    deadline=trial["deadline"] if trial else intent["deadline"],
                    tokens=intent["tokens"], input_limit=input_limit)
            if large and data["result"] == "ok":
                if "trial_measurement" not in settlement:
                    raise Rejected("missing_trial_measurement")
                settlement["phase_observation"] = rank_phases(
                    data.get("phase_observation"), attempt=job,
                    ceiling=budget["ceiling"], deadline_ms=(trial["deadline"] if trial else intent["deadline"]) * 1000)
            elif "phase_observation" in data:
                raise Rejected("invalid_phase_evidence")
            if "failure" in data:
                allowed_failures = {"transport_unavailable"}
                if large:
                    allowed_failures.add("unsafe_rank_resources")
                project_work = "qualification" in intent
                research_work = "research_run" in intent
                if (large and trial) or project_work or research_work:
                    allowed_failures.add("context_limit")
                if (not (trial or paired or project_work or research_work) or data["result"] != "failed"
                        or data["failure"] not in allowed_failures):
                    raise Rejected("invalid_failure")
                settlement["failure"] = data["failure"]
            evidence = data.get("transport_evidence")
            pair = profile if paired else trial if trial and len(trial["budgets"]) == 2 else None
            if pair and data["result"] == "ok":
                settlement["transport_evidence"] = transport_observation(
                    evidence, candidate=intent["profile"], device=pair["devices"][slot], attempt=job)
            elif "transport_evidence" in data:
                raise Rejected("invalid_transport")
            if review and row["reporter"] == slot and data["result"] == "ok":
                prior = receipts.get(slot, {}).get("review_output")
                settlement["review_output"] = self.reviews.complete(job, data.get("review_output"), prior)
            elif "review_output" in data:
                raise Rejected("review_authority", 403)
            if slot in receipts:
                if receipts[slot] != settlement:
                    raise Rejected("conflict", 409)
                return {"accepted": True}
            if "resident" in settlement:
                capacity = self.fresh(slot)
                if (not capacity or settlement["resident"] != capacity["revision"]
                        or capacity["pressure"] != "normal"):
                    raise Rejected("resident_authority", 409)
        self.require_grant(hold, row, session, grant)
        if operation in ("ready", "renew"):
            capacity = self.fresh(slot)
            if not capacity or (profile and capacity["pressure"] != "normal"):
                raise Rejected("stale_capacity", 409)
            if trial and not self.trial_capacity(slot, trial["budgets"][slot],
                                                preparing=row["state"] == "preparing",
                                                large_revision=intent["profile"] if large else None):
                raise Rejected("stale_capacity", 409)
            if large and profile and not self.trial_capacity(slot, budget,
                    preparing=row["state"] == "preparing", large_revision=intent["profile"]):
                raise Rejected("stale_capacity", 409)
            if (profile and profile["alias"] == RESEARCH_ALIAS
                    and not self.research_fit(capacity, profile, slot, preparing=operation == "ready")):
                raise Rejected("stale_capacity", 409)
            if profile and profile["alias"] == NARRATOR_ALIAS and capacity["narrator_revision"] != profile["revision"]:
                raise Rejected("stale_capacity", 409)
            if profile and operation == "ready" and capacity["available"] < profile["peaks"][slot]:
                raise Rejected("stale_capacity", 409)
        if operation == "ready":
            db.execute("UPDATE holds SET ready=1 WHERE slot=?", (slot,))
            if (paired and (large or "qualification" in intent) and row["state"] == "running"
                    and slot != row["reporter"] and slot not in receipts):
                # The checked prompt can take longer than one lease. Await it
                # under repeated authenticated readiness and capacity checks.
                db.execute("UPDATE holds SET lease=? WHERE slot=?", (self.clock() + LEASE, slot))
            peers = db.execute("SELECT slot,ready,lease FROM holds WHERE job=?", (job,)).fetchall()
            if row["state"] == "preparing" and all(
                    peer["ready"] and self.fresh(peer["slot"]) and self.clock() < peer["lease"]
                    and (not paired or (
                        self.fresh(peer["slot"])["pair_capable"]
                        and self.fresh(peer["slot"])["pressure"] == "normal"
                        and self.fresh(peer["slot"])["available"] >= profile["peaks"][peer["slot"]]
                        and (not large or self.fresh(peer["slot"])["large_revision"] == intent["profile"])))
                    and (not trial or self.trial_capacity(peer["slot"], trial["budgets"][peer["slot"]],
                                                         preparing=True, large_revision=intent["profile"] if large else None))
                    for peer in peers):
                self.jobs.transition(db, job, "running", "all_ready")
        elif operation == "renew":
            if slot in receipts:
                raise Rejected("fenced", 409)
            db.execute("UPDATE holds SET lease=? WHERE slot=?", (self.clock() + LEASE, slot))
            return {"remaining": min(LEASE, row["expires"] - self.wall())}
        else:
            if row["state"] != "running":
                raise Rejected("not_started", 409)
            if profile and row["reporter"] == slot and settlement["result"] == "ok":
                if self.dispatch is None:
                    raise Rejected("unpublished", 409)
                if "research_run" in intent:
                    ready = self.dispatch.research_result_ready(db, job, profile["policy"])
                else:
                    ready = db.execute("SELECT 1 FROM content.segments WHERE job=? AND policy=?",
                                       (job, profile["policy"])).fetchone()
                if not ready:
                    raise Rejected("unpublished", 409)
            receipts[slot] = settlement
            db.execute("UPDATE jobs SET receipts=? WHERE id=?", (encoded(receipts), job))
            if self.operations and not training and not trial and row["reporter"] == slot:
                self.operations.record_usage(db, row, settlement["usage"])
            if not training and not trial and not paired and row["reporter"] == slot:
                db.execute("UPDATE jobs SET usage=? WHERE id=?", (encoded(settlement["usage"]), job))
            if settlement["result"] == "failed":
                self.stop(db, row, "failed", settlement.get("failure", "worker_failed"))
            elif settlement["result"] == "withheld":
                self.stop(db, row, "denied", "publication_withheld")
            elif (paired and len(receipts) == 2) or (trial and len(receipts) == len(trial["budgets"])):
                self.complete_pair_work(db, row, receipts, trial=bool(trial))
            elif training:
                self.stop(db, row, "succeeded", "training_completed")
            elif not trial and not paired and len(receipts) == (1 if profile else PROFILES[intent["profile"]]):
                self.jobs.transition(db, job, "succeeded", "completed")
                if profile:
                    self.dispatch.conversations.reconcile(db)
                if "resident" in data:
                    # A completed single-model request has no concurrent execution.
                    # Retain its verified process and start the idle clock at settlement.
                    db.execute("DELETE FROM holds WHERE slot=? AND job=?", (slot, job))
                    self.capacity[slot]["idle"] = self.clock()
                else:
                    db.execute("UPDATE holds SET kind='cleanup',grant=NULL WHERE job=?", (job,))
            return {"accepted": True}
        return {}

    def complete_pair_work(self, db, row, receipts, *, trial):
        if len(receipts) == 2 and not paired_rdma(
                *(receipts[slot]["transport_evidence"] for slot in STUDIOS)):
            self.stop(db, row, "failed", "transport_mismatch")
            return
        if trial:
            passed = all(receipt.get("trial_measurement", {}).get("fixture_passed", True)
                         for receipt in receipts.values())
            self.stop(db, row, "succeeded" if passed else "failed",
                      "trial_completed" if passed else "fixture_failed")
            return
        # The final receipt and approved content become visible in the same
        # transaction. A reporter-first result cannot settle usage by itself.
        job = row["id"]
        db.execute("UPDATE jobs SET usage=? WHERE id=?", (encoded(receipts[row["reporter"]]["usage"]), job))
        self.jobs.transition(db, job, "succeeded", "completed")
        self.dispatch.conversations.reconcile(db)
        db.execute("UPDATE holds SET kind='cleanup',grant=NULL WHERE job=?", (job,))

    def cancel(self, owner, job):
        with self.enrollment.lock:
            self.sweep()
            with self.jobs.transaction() as db:
                row = self.jobs.owned(db, owner, job)
                if row["state"] in (*ACTIVE, "queued"):
                    self.stop(db, row, "cancelled", "operator_cancelled")
                return self.jobs.view(db, self.jobs.owned(db, owner, job))
