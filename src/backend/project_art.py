"""Owner-scoped private art brief preparation."""

from hashlib import sha256
import json

from agent.campaign_art import options, prepare_brief

from .enrollment import Rejected

ACTIONS = {
    "art-options": {"project", "edition"},
    "art-player-source": {"project", "entry"},
    "art-prepare": {"project", "edition", "style", "ratio", "brief", "subjects"},
}
_PREPARE_OPTIONS = {"resolution", "setting"}


def player_source(db, project, entry, policy, incarnation):
    from .project_handouts import visible
    from .job_ledger import identifier

    entry = identifier(entry)
    row = db.execute("""
        SELECT e.head,v.title,v.body FROM content.project_entries e
        JOIN content.project_revisions v ON v.id=e.head WHERE e.project=? AND e.id=?
    """, (project, entry)).fetchone()
    receipt = row and policy and visible(db, project, entry, row["head"], policy, incarnation)
    if not receipt:
        raise Rejected("stale_edition", 409)
    return {"source": [entry, row["head"], receipt], "title": row["title"]}


def preview(projects, owner, action, data, *, policy=None, chat=False):
    expected = ACTIONS[action]
    optional = _PREPARE_OPTIONS | {"player"} if action == "art-prepare" else set()
    if not expected <= data.keys() <= expected | optional:
        raise Rejected("invalid")
    with projects.chats.transaction(write=False) as db:
        if chat:
            if action == "art-player-source" or "player" in data:
                raise Rejected("invalid")
            project = projects.chats.owned(db, owner, data["project"])
        else:
            project = projects.owned(db, owner, data["project"])
            if project["kind"] not in ("campaign", "general"):
                raise Rejected("unknown_project", 404)
        incarnation = projects.chats.jobs.incarnation(db)
        if action == "art-player-source":
            return player_source(db, project["id"], data["entry"], policy, incarnation)
        effective = data.get("brief")
        if "player" in data:
            if policy is None or not isinstance(effective, str):
                raise Rejected("invalid_art_brief")
            player = player_fields(data["player"])
            context = []
            for entry, revision, receipt in player["sources"]:
                current = player_source(db, project["id"], entry, policy, incarnation)
                if current["source"] != [entry, revision, receipt]:
                    raise Rejected("stale_edition", 409)
                row = db.execute("SELECT title,body FROM content.project_revisions WHERE id=?",
                                 (revision,)).fetchone()
                context.append(f'{row["title"]}: {row["body"][:600]}')
            if context:
                effective += "\nPlayer-approved context:\n" + "\n".join(context)
    try:
        if action == "art-options":
            return options(data["edition"])
        if "setting" in data and not isinstance(data["setting"], str):
            raise ValueError("Invalid art setting")
        return prepare_brief(data["edition"], data["style"], data["ratio"], effective, data["subjects"],
                             resolution=data.get("resolution", "medium"), setting=data.get("setting"))
    except (TypeError, ValueError):
        raise Rejected("invalid_art_brief") from None


def player_fields(player):
    from .job_ledger import identifier

    if (not isinstance(player, dict) or player.keys() != {"description", "sources"}
            or not isinstance(player["description"], str) or not 1 <= len(player["description"].strip().encode()) <= 512
            or "\0" in player["description"] or not isinstance(player["sources"], list)
            or len(player["sources"]) > 8):
        raise Rejected("invalid_art_brief")
    sources = []
    for source in player["sources"]:
        if (not isinstance(source, list) or len(source) != 3 or type(source[1]) is not int
                or not 0 < source[1] < 2**63):
            raise Rejected("invalid_art_brief")
        sources.append([identifier(source[0]), source[1], identifier(source[2])])
    return {"description": player["description"].strip(), "sources": sources}


RESOURCE = "campaign_art"
ART_JOB_OPERATIONS = ("art-input", "art-begin", "art-fail", "art-reference-bind", "art-composition-bind",
                      "art-composition-finish")
ART_ACTIONS = {"art-submit", "art-status", "art-stop", "art-image", "art-history",
               "art-approve", "art-withdraw", "art-player-image"} | {
                   "art-illustrate", "art-illustration-status", "art-illustration-preview",
                   "art-illustration-download", "art-illustration-approve", "art-illustration-withdraw",
                   "art-illustration-open"}
HEADROOM = 32 * 1024**3


class ArtService:
    """Tie a private campaign request to the cluster's standard job ledger."""

    def __init__(self, scheduler, qualification, peaks, *, likeness_slots=(), swap_slots=(), composition_renderers=None):
        from .art_storage import ArtStorage
        from .art_transfer import ArtMedia
        from .projects import ProjectStore

        if peaks.keys() != qualification.profiles.keys() or any(
                type(peak) is not int or peak < 1 for peak in peaks.values()):
            raise ValueError("Expected measured peak memory for each deployed art profile")
        self.scheduler = scheduler
        self.renderer = None
        # Each Studio's independent report names the Mini compositor it reviewed.
        self.composition_renderers = dict(composition_renderers or {})
        self.qualification = qualification
        self.peaks = dict(peaks)
        self.likeness_slots = frozenset(likeness_slots)
        self.swap_slots = frozenset(swap_slots)
        self.store = scheduler.dispatch.conversations
        self.storage = ArtStorage(ProjectStore(self.store))
        scheduler.art_media = ArtMedia(scheduler, self.validate_worker, self.settle_worker)

    def player_current(self, db, project, metadata):
        from .project_handouts import visible

        composition = metadata.get("composition")
        if composition is not None:
            from .project_illustrations import composition_current

            return composition_current(self, db, project, composition)
        source = metadata.get("player")
        if source is None:
            return metadata.get("audience") == "gm"
        policy = self.scheduler.dispatch.policy_revision
        incarnation = self.scheduler.jobs.incarnation(db)
        if policy is None or source["policy"] != policy:
            return False
        return all(visible(db, project, entry, revision, policy, incarnation, expected=receipt)
                   for entry, revision, receipt in source["sources"])

    def current(self, db, intent):
        art = intent["art"]
        row = db.execute("""
                SELECT metadata FROM content.project_art_requests
                WHERE id=? AND project=? AND incarnation=? AND state IN ('queued','running','checking')
            """, (art["request"], art["project"], self.scheduler.jobs.incarnation(db))).fetchone()
        return (row is not None and self.current_decision(db, intent)
                and self.player_current(db, art["project"], json.loads(row["metadata"])))

    def specialist(self, db, intent):
        mode = intent["art"].get("specialist")
        service = self.scheduler.specialists
        if mode and service:
            return service.active(db, mode, intent["art"]["slot"])
        return None

    def current_decision(self, db, intent):
        art = intent["art"]
        if "specialist" in art:
            active = self.specialist(db, intent)
            return bool(active and (active[0]["profile"], active[1]) == (intent["profile"], art["sequence"]))
        return self.qualification.active(db, art["slot"]) == (intent["profile"], art["sequence"])

    def fit(self, db, intent, slot, capacity, *, preparing):
        if slot != intent["art"]["slot"] or not capacity or not self.current(db, intent):
            return False
        specialist = self.specialist(db, intent)
        required = specialist[0]["peak_bytes"] if specialist else self.peaks[slot]
        reserve = required if preparing else 0
        field = "specialist_art_revision" if specialist else "art_revision"
        return (capacity.get(field) == intent["profile"] and capacity["pressure"] == "normal"
                and capacity["available"] >= HEADROOM + reserve)

    def placements(self, *, likeness=False, swap=False):
        if swap:
            return self.swap_slots
        return self.likeness_slots if likeness else self.peaks

    def available(self, *, likeness=False, swap=False):
        with self.store.transaction(write=False) as db:
            specialist = self.scheduler.specialists
            mode = "portraits" if likeness else "scenes"
            if not swap and specialist and any(specialist.choices(db, mode)):
                return self.scheduler.jobs.incarnation(db)
            if any(self.qualification.active(db, slot) for slot in self.placements(likeness=likeness, swap=swap)):
                return self.scheduler.jobs.incarnation(db)
        return None

    def result_state(self, db, row, job):
        if row["state"] != "ready":
            return row["state"]
        intent = json.loads(job["intent"])
        art = intent["art"]
        if (not self.current_decision(db, intent)
                or not self.player_current(db, art["project"], json.loads(row["metadata"]))):
            return "stale"
        return "ready" if job["state"] == "succeeded" else "checking"

    def handle(self, owner, action, data, *, chat=False, thread=None):
        from .conversations import valid_key
        from .job_ledger import encoded, identifier

        scheduler = self.scheduler
        if chat and (action not in {"art-submit", "art-history", "art-status", "art-stop", "art-image"}
                     or data.keys() & {"reference", "swap", "player"}):
            raise Rejected("invalid")
        if action == "art-illustrate" or action.startswith("art-illustration-"):
            from .project_illustrations import handle

            return handle(self, owner, action, data)
        if action == "art-submit":
            keys = ACTIONS["art-prepare"] | {"resolution", "key", "incarnation", "seed"}
            if not keys <= data.keys() <= keys | {"reference", "setting", "swap", "player"}:
                raise Rejected("invalid")
            reference = data.get("reference")
            if "reference" in data and (not isinstance(reference, dict)
                    or reference.keys() != {"reference", "digest"}):
                raise Rejected("invalid")
            swap = data.get("swap")
            if "swap" in data:
                from agent.head_swap import pixel_box, region

                if (reference is None or not isinstance(swap, dict)
                        or swap.keys() != {"character", "size", "mode", "portrait_box", "target_box", "consent"}
                        or swap["consent"] is not True
                        or not isinstance(swap["character"], dict)
                        or swap["character"].keys() != {"reference", "digest"}
                        or swap["character"]["reference"] == reference["reference"]
                        or swap["mode"] not in ("face", "head")
                        or not isinstance(swap["size"], list) or len(swap["size"]) != 2
                        or any(type(n) is not int or not 1 <= n <= 1024 for n in swap["size"])):
                    raise Rejected("invalid_art_edit")
                try:
                    region(swap["portrait_box"])
                    pixel_box(swap["target_box"], swap["size"])
                except ValueError:
                    raise Rejected("invalid_art_edit") from None
            if type(data["seed"]) is not int or not 0 <= data["seed"] < 2**32:
                raise Rejected("invalid")
            brief_fields = ACTIONS["art-prepare"] | _PREPARE_OPTIONS
            brief = preview(self.storage.projects, owner, "art-prepare",
                            {key: data[key] for key in data.keys() & (brief_fields | {"player"})},
                            policy=scheduler.dispatch.policy_revision, chat=chat)
            with scheduler.enrollment.lock, self.store.transaction() as db:
                incarnation = scheduler.jobs.incarnation(db)
                if data["incarnation"] != incarnation:
                    raise Rejected("ledger_changed", 409)
                project = identifier(data["project"])
                # Private text and references never enter the job ledger.
                payload = {**brief, "style": data["style"], "seed": data["seed"], "audience": "gm"}
                if reference is not None:
                    payload["reference"] = {**reference}
                if swap is not None:
                    payload.update(swap=swap, size=swap["size"], brief=data["brief"].strip())
                if "player" in data:
                    if reference is not None:
                        raise Rejected("invalid_art_brief")
                    payload.update(audience="player", player={**player_fields(data["player"]),
                                   "policy": scheduler.dispatch.policy_revision})
                    if not self.player_current(db, project, payload):
                        raise Rejected("stale_edition", 409)
                key = valid_key(data["key"])
                # Store authored settings privately so a reopened edition can be
                # regenerated with its original controls. Old receipts predate this field.
                prior_settings = db.execute("""
                    SELECT metadata FROM content.project_art_requests
                    WHERE project=? AND incarnation=? AND intention=?
                """, (project, incarnation, key)).fetchone()
                if prior_settings is None or "inputs" in json.loads(prior_settings["metadata"]):
                    payload["inputs"] = {field: data[field] for field in data.keys() & brief_fields
                                         if field != "project"}
                if thread is not None:
                    self.store.owned(db, owner, thread)
                    bound = db.execute("SELECT project FROM content.workspace_projects WHERE conversation=?",
                                       (thread,)).fetchone()
                    if (bound[0] if bound and not chat else thread) != project:
                        raise Rejected("unknown_conversation", 404)
                request, state = self.storage.reserve(db, owner, project, key, payload, chat=chat)
                if thread is not None:
                    db.execute("INSERT OR IGNORE INTO content.workspace_art VALUES (?,?)", (request, thread))
                    if not db.execute("SELECT 1 FROM content.workspace_art WHERE request=? AND conversation=?",
                                      (request, thread)).fetchone():
                        raise Rejected("conflict", 409)
                scope = "art:" + request
                prior = db.execute("SELECT id FROM jobs WHERE owner=? AND request_key=?", (owner, scope)).fetchone()
                if prior:
                    return {"request": request, "job": prior["id"], "state": state}
                if reference is not None:
                    if scheduler.art_references is None:
                        raise Rejected("art_unavailable", 503)
                    portrait_size = scheduler.art_references.verify(
                        db, owner, project, reference["reference"], reference["digest"])
                if swap is not None:
                    try:
                        pixel_box(swap["portrait_box"], portrait_size)
                    except ValueError:
                        raise Rejected("invalid_art_edit") from None
                    source = swap["character"]
                    actual = scheduler.art_references.verify(db, owner, project, source["reference"], source["digest"])
                    if list(actual) != swap["size"]:
                        raise Rejected("invalid_art_edit")
                placements = self.placements(likeness=reference is not None, swap=swap is not None)
                choices = []
                for slot in sorted(placements):
                    active = self.qualification.active(db, slot)
                    if active:
                        choices.append((slot, *active, self.peaks[slot], None))
                if scheduler.specialists and swap is None and "player" not in data:
                    from agent.campaign_art import dnd_scene

                    if reference:
                        mode = "portraits"
                    elif dnd_scene(data["brief"]) or (
                            not chat and self.storage.projects.owned(db, owner, project)["kind"] == "campaign"):
                        mode = "scenes"
                    else:
                        mode = None
                    if mode:
                        specialty = [(slot, review["profile"], seq, review["peak_bytes"], mode)
                                     for slot, review, seq in scheduler.specialists.choices(db, mode)]
                        choices = specialty or choices
                if not choices:
                    raise Rejected("art_unavailable", 503)

                def capacity_rank(candidate):
                    slot, profile, _, peak, mode = candidate
                    cap = scheduler.fresh(slot)
                    field = "specialist_art_revision" if mode else "art_revision"
                    ready = (cap is not None and cap.get(field) == profile
                             and cap["pressure"] == "normal" and cap["available"] >= HEADROOM + peak)
                    held = db.execute("SELECT 1 FROM holds WHERE slot=?", (slot,)).fetchone() is not None
                    return not (ready and not held), not ready, slot

                slot, profile, sequence, _, mode = min(choices, key=capacity_rank)
                art = dict(slot=slot, sequence=sequence, request=request, project=project)
                if mode:
                    art["specialist"] = mode
                intent = dict(resource_class=RESOURCE, profile=profile, tokens=1, deadline=300, art=art)
                job = scheduler.jobs.enqueue(db, owner, scope, encoded(intent), 300)
                return {"request": request, "job": job["id"], "state": state}
        if action == "art-history":
            if not {"project"} <= data.keys() <= {"project", "before"}:
                raise Rejected("invalid")
            before = data.get("before", 2**63 - 1)
            if type(before) is not int or not 0 < before < 2**63:
                raise Rejected("invalid")
            with self.store.transaction(write=False) as db:
                if chat:
                    self.store.owned(db, owner, data["project"])
                elif self.storage.projects.owned(db, owner, data["project"])["kind"] not in ("campaign", "general"):
                    raise Rejected("unknown_project", 404)
                rows = db.execute("""
                    SELECT r.id,r.rowid AS position,r.state,r.metadata,j.intent,j.state AS job_state
                    FROM content.project_art_requests r JOIN jobs j ON j.request_key='art:' || r.id
                    WHERE r.project=? AND r.incarnation=? AND j.owner=? AND r.rowid < ?
                      AND (? IS NULL OR EXISTS (SELECT 1 FROM content.workspace_art w
                                               WHERE w.request=r.id AND w.conversation=?))
                      AND json_type(r.metadata,'$.composition') IS NULL
                    ORDER BY r.rowid DESC LIMIT 51
                """, (data["project"], scheduler.jobs.incarnation(db), owner, before, thread, thread)).fetchall()
                return {"items": [{"request": r["id"], "state": self.result_state(
                    db, r, {"intent": r["intent"], "state": r["job_state"]})} for r in rows[:50]],
                        "before": rows[49]["position"] if len(rows) > 50 else None}
        if (action not in {"art-image", "art-player-image", "art-approve", "art-withdraw", "art-status", "art-stop"}
                or data.keys() != ({"project", "request", "preview"} if action in ("art-approve", "art-withdraw")
                                   else {"project", "request"})):
            raise Rejected("invalid")
        project, request = data["project"], data["request"]
        with scheduler.enrollment.lock, self.store.transaction() as db:
            if chat:
                self.store.owned(db, owner, project)
            else:
                self.storage.projects.owned(db, owner, project)
            if thread is not None:
                self.store.owned(db, owner, thread)
                if not db.execute("SELECT 1 FROM content.workspace_art WHERE request=? AND conversation=?",
                                  (request, thread)).fetchone():
                    raise Rejected("unknown_request", 404)
            row = self.storage.scoped(db, owner, project, request)
            job = db.execute("SELECT * FROM jobs WHERE owner=? AND request_key=?",
                             (owner, "art:" + request)).fetchone()
            if job is None:
                raise Rejected("unknown_request", 404)
            if action == "art-stop" and job["state"] in ("queued", "preparing", "running"):
                scheduler.stop(db, job, "cancelled", "operator_cancelled")
                self.storage.advance(db, owner, project, request, "cancelled")
                return {"state": "cancelled"}
            state = self.result_state(db, row, job)
            metadata = json.loads(row["metadata"])
            player = metadata.get("player")
            if state != "ready":
                if action != "art-status" and action != "art-stop":
                    raise Rejected("art_not_available", 404)
                return {"state": state, "reason": job["reason"]}
            edition = db.execute("SELECT * FROM content.project_art_editions WHERE id=?", (request,)).fetchone()
            if (not edition or str(json.loads(job["intent"])["art"]["sequence"]) != edition["decision"]
                    or sha256(edition["png"]).hexdigest() != edition["digest"]):
                raise Rejected("art_not_available", 404)
            token = self.storage.projects.fingerprint(
                [project, request, row["incarnation"], edition["decision"], edition["digest"], player]).hex()
            approved = db.execute("SELECT token FROM content.project_art_approvals WHERE id=?",
                                  (request,)).fetchone()
            publication = player is not None and approved is not None and approved["token"] == token
            if action in ("art-approve", "art-withdraw"):
                if player is None or data["preview"] != token:
                    raise Rejected("stale_edition", 409)
                if action == "art-withdraw":
                    db.execute("INSERT INTO content.project_art_approvals VALUES (?,'') "
                               "ON CONFLICT(id) DO UPDATE SET token=''", (request,))
                elif approved is not None and not publication:
                    raise Rejected("stale_edition", 409)
                elif not publication:
                    db.execute("INSERT INTO content.project_art_approvals VALUES (?,?)", (request, token))
                return {"approved": action == "art-approve"}
            if player is not None and approved is not None and approved["token"] == "":
                if action == "art-status":
                    return {"state": "withdrawn", "reason": "withdrawn"}
                raise Rejected("art_not_available", 404)
            if action in ("art-image", "art-player-image"):
                if action == "art-player-image" and not publication:
                    raise Rejected("art_not_available", 404)
                return edition["png"]
            result = {"state": state, "reason": job["reason"], "seed": metadata["seed"],
                      "size": metadata["size"], "settings": metadata.get("inputs"),
                      "needs_reference": "reference" in metadata or player is not None}
            if player is not None:
                result.update(description=player["description"], preview=token, approved=publication)
            return result

    def validate_worker(self, db, slot, row, grant):
        import json

        intent = json.loads(row["intent"])
        if (intent["resource_class"] != RESOURCE or grant.stage not in ("generated-art", "reference-edit", "composition-check")
                or grant.project != intent["art"]["project"] or str(intent["art"]["sequence"]) != grant.decision
                or not self.fit(db, intent, slot, self.scheduler.fresh(slot), preparing=False)):
            raise Rejected("fenced", 409)

    def settle_worker(self, db, slot, grant, png):
        import json
        from hashlib import sha256

        scheduler = self.scheduler
        row = db.execute("SELECT * FROM jobs WHERE id=?", (grant.job,)).fetchone()
        art = json.loads(row["intent"])["art"]
        self.storage.settle(db, row["owner"], art["project"], art["request"], png=png,
                            decision=grant.decision, checked_digest=sha256(png).hexdigest())
        scheduler.stop(db, row, "succeeded", "completed")

    def transfer(self, operation, slot, session, data, authorize_peer):
        import base64
        import json
        from hashlib import sha256

        from .art_transfer import ART_META_CHUNK, ArtGrant, ArtTransfer
        from .job_ledger import integer

        fields = {"job", "generation", "grant", "epoch"}
        if operation == "art-input":
            fields.add("offset")
        elif operation == "art-begin":
            fields.update(("length", "digest"))
        elif operation == "art-fail":
            fields.add("result")
        elif operation == "art-composition-finish":
            fields.add("digest")
        if operation == "art-reference-bind" and "role" in data:
            if data["role"] != "character":
                raise Rejected("invalid")
            fields.add("role")
        if data.keys() != fields:
            raise Rejected("invalid")
        scheduler = self.scheduler
        # Binding a private portrait uses its own read transaction. Recheck
        # the live lease again in the media service before claiming the image.
        if operation == "art-reference-bind":
            with scheduler.enrollment.lock:
                with self.store.transaction(write=False) as db:
                    authorize_peer()
                    row = scheduler.authorize_slot(db, slot, session, data)
                    intent = json.loads(row["intent"])
                    if intent["resource_class"] != RESOURCE:
                        raise Rejected("fenced", 409)
                    art = intent["art"]
                    current = self.storage.scoped(db, row["owner"], art["project"], art["request"])
                    metadata = json.loads(current["metadata"])
                    reference = (metadata.get("swap", {}).get("character") if data.get("role") == "character"
                                 else metadata.get("reference"))
                    if not reference or current["state"] != "running":
                        raise Rejected("unknown_reference", 404)
                    grant = ArtGrant(session, art["project"], row["id"], data["grant"], "reference-edit",
                                     str(art["sequence"]))
                return scheduler.art_media.bind_reference(slot, grant, data, reference["reference"],
                                                          reference["digest"])
        with scheduler.enrollment.lock, self.store.transaction() as db:
            authorize_peer()
            row = scheduler.authorize_slot(db, slot, session, data)
            intent = json.loads(row["intent"])
            if intent["resource_class"] != RESOURCE:
                raise Rejected("fenced", 409)
            art = intent["art"]
            grant = ArtGrant(session, art["project"], row["id"], data["grant"], "generated-art",
                             str(art["sequence"]))
            self.validate_worker(db, slot, row, grant)
            owner, project, request = row["owner"], art["project"], art["request"]
            if operation == "art-input":
                self.storage.advance(db, owner, project, request, "running")
                state = self.storage.scoped(db, owner, project, request)
                raw = state["metadata"].encode()
                offset = integer(data["offset"], 0, len(raw) - 1)
                end = min(offset + ART_META_CHUNK, len(raw))
                return {"data": base64.b64encode(raw[offset:end]).decode(),
                        "offset": end, "complete": end == len(raw), "digest": sha256(raw).hexdigest()}
            if operation in ("art-composition-bind", "art-composition-finish"):
                from .project_illustrations import worker_step

                return worker_step(self, db, slot, row, grant, operation, data)
            if operation == "art-begin":
                if "composition" in json.loads(self.storage.scoped(db, owner, project, request)["metadata"]):
                    raise Rejected("invalid_media")
                transfer = ArtTransfer(grant, data["length"], data["digest"])
                self.storage.advance(db, owner, project, request, "checking")
                scheduler.art_media.open(slot, transfer)
                return {"accepted": True}
            if data["result"] not in ("withheld", "failed"):
                raise Rejected("invalid")
            self.storage.advance(db, owner, project, request, data["result"])
            outcome = "denied" if data["result"] == "withheld" else "failed"
            scheduler.stop(db, row, outcome, "publication_withheld" if outcome == "denied" else "worker_failed")
            return {"accepted": True}
