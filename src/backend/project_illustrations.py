"""Compose approved player text and art, then fence the exact reviewed PNG."""

from dataclasses import replace
from hashlib import sha256
import json

from agent.art_policy import digest_for

from .art_handout_renderer import LIMIT
from .enrollment import Rejected
from .job_ledger import encoded, identifier
from .project_art import RESOURCE
from .project_handouts import visible


def current_art(service, db, project, request, *, media=False):
    fields = "e.png," if media else ""
    row = db.execute(f"""
        SELECT {fields}e.digest,e.decision,r.metadata,r.state,r.incarnation,a.token,j.intent,j.state AS job_state
        FROM content.project_art_editions e JOIN content.project_art_requests r ON r.id=e.id
        JOIN content.project_art_approvals a ON a.id=e.id JOIN jobs j ON j.request_key='art:' || e.id
        WHERE e.id=? AND r.project=? AND r.incarnation=?
    """, (request, project, service.scheduler.jobs.incarnation(db))).fetchone()
    if row is None or not row["token"] or service.result_state(
            db, row, {"intent": row["intent"], "state": row["job_state"]}) != "ready":
        raise Rejected("stale_edition", 409)
    player = json.loads(row["metadata"]).get("player")
    token = service.storage.projects.fingerprint(
        [project, request, row["incarnation"], row["decision"], row["digest"], player]).hex()
    if player is None or row["token"] != token or (media and sha256(row["png"]).hexdigest() != row["digest"]):
        raise Rejected("stale_edition", 409)
    return row


def composition_current(service, db, project, composition):
    scheduler = service.scheduler
    if service.renderer is None or service.renderer.revision != composition["renderer"]:
        return False
    if (composition["policy"] != scheduler.dispatch.policy_revision
            or not visible(db, project, composition["entry"], composition["revision"], composition["policy"],
                           scheduler.jobs.incarnation(db), expected=composition["receipt"])):
        return False
    try:
        return current_art(service, db, project, composition["art"])["token"] == composition["art_approval"]
    except Rejected:
        return False


def handle(service, owner, action, data):
    from .conversations import valid_key

    scheduler = service.scheduler
    if service.renderer is None:
        raise Rejected("art_unavailable", 503)
    if action == "art-illustration-open":
        if data.keys() != {"project", "entry"}:
            raise Rejected("invalid")
        project, entry = data["project"], identifier(data["entry"])
        with scheduler.enrollment.lock, service.store.transaction(write=False) as db:
            service.storage.projects.owned(db, owner, project)
            service.storage.projects.entry(db, project, entry)
            rows = db.execute("""
                SELECT r.id,r.incarnation,r.metadata,r.state,h.digest,h.approval,j.intent,j.state AS job_state
                FROM content.project_art_requests r JOIN content.project_illustrations h ON h.id=r.id
                JOIN jobs j ON j.request_key='art:' || r.id
                WHERE r.project=? AND r.incarnation=? AND j.owner=?
                      AND r.state='ready' AND h.approval IS NOT NULL AND h.approval != ''
                      AND json_extract(r.metadata,'$.composition.entry')=?
                ORDER BY r.rowid DESC LIMIT 20
            """, (project, scheduler.jobs.incarnation(db), owner, entry))
            for row in rows:
                metadata = json.loads(row["metadata"])
                token = service.storage.projects.fingerprint(
                    [project, row["id"], row["incarnation"], metadata, row["digest"], row["intent"]]).hex()
                if row["approval"] == token and service.result_state(
                        db, row, {"intent": row["intent"], "state": row["job_state"]}) == "ready":
                    return {"request": row["id"], "description": json.loads(metadata["context"])["description"]}
        return {"request": None}
    if action == "art-illustrate":
        if data.keys() != {"project", "entry", "art", "key", "incarnation"}:
            raise Rejected("invalid")
        project, entry, artwork = (identifier(data[key]) for key in ("project", "entry", "art"))
        key = valid_key(data["key"])
        with scheduler.enrollment.lock, service.store.transaction() as db:
            service.storage.projects.owned(db, owner, project)
            incarnation = scheduler.jobs.incarnation(db)
            if data["incarnation"] != incarnation:
                raise Rejected("ledger_changed", 409)
            prior = db.execute("SELECT id,metadata FROM content.project_art_requests "
                               "WHERE project=? AND incarnation=? AND intention=?", (project, incarnation, key)).fetchone()
            if prior:
                saved = json.loads(prior["metadata"]).get("composition", {})
                if (saved.get("entry"), saved.get("art")) != (entry, artwork):
                    raise Rejected("conflict", 409)
                return {"request": prior["id"]}
            art = current_art(service, db, project, artwork, media=True)
            metadata = json.loads(art["metadata"])
            policy = scheduler.dispatch.policy_revision
            head = service.storage.projects.entry(db, project, entry)
            receipt = visible(db, project, entry, head["head"], policy, incarnation)
            if head["kind"] != "handout" or not receipt:
                raise Rejected("stale_edition", 409)
            row = db.execute("SELECT title,body FROM content.project_revisions WHERE id=?", (head["head"],)).fetchone()
            choices = [(slot, service.qualification.active(db, slot)) for slot, digest in sorted(service.composition_renderers.items())
                       if digest == service.renderer.revision]
            available = [(slot, decision) for slot, decision in choices if decision and scheduler.fresh(slot)
                         and scheduler.fresh(slot).get("art_revision") == decision[0]]
            if not available:
                raise Rejected("art_unavailable", 503)
            slot, (profile, sequence) = available[0]
            png, context = service.renderer.render(row["title"], row["body"], metadata["player"]["description"],
                                                   art["png"], metadata["size"])
            composition = dict(entry=entry, revision=head["head"], receipt=receipt, policy=policy,
                               art=artwork, art_approval=art["token"], renderer=service.renderer.revision)
            request, _ = service.storage.reserve(db, owner, project, key, dict(
                composition=composition, audience="player", style=metadata["style"], context=context.decode()),
                media_budget=LIMIT)
            db.execute("INSERT INTO content.project_illustrations VALUES (?,?,?,NULL)",
                       (request, png, sha256(png).hexdigest()))
            intent = dict(resource_class=RESOURCE, profile=profile, tokens=1, deadline=300,
                          art=dict(slot=slot, sequence=sequence, request=request, project=project))
            scheduler.jobs.enqueue(db, owner, "art:" + request, encoded(intent), 300)
            return {"request": request}
    mutation = action in {"art-illustration-approve", "art-illustration-withdraw"}
    if data.keys() != ({"project", "request", "preview"} if mutation else {"project", "request"}):
        raise Rejected("invalid")
    project, request = data["project"], data["request"]
    with scheduler.enrollment.lock, service.store.transaction(write=mutation) as db:
        row = service.storage.scoped(db, owner, project, request)
        metadata = json.loads(row["metadata"])
        job = db.execute("SELECT * FROM jobs WHERE owner=? AND request_key=?", (owner, "art:" + request)).fetchone()
        if job is None or "composition" not in metadata:
            raise Rejected("unknown_request", 404)
        state = service.result_state(db, row, job)
        if state != "ready":
            if action == "art-illustration-status":
                return {"state": state}
            raise Rejected("art_not_available", 404)
        edition = db.execute("SELECT * FROM content.project_illustrations WHERE id=?", (request,)).fetchone()
        if edition is None or sha256(edition["png"]).hexdigest() != edition["digest"]:
            raise Rejected("art_not_available", 404)
        token = service.storage.projects.fingerprint(
            [project, request, row["incarnation"], metadata, edition["digest"], job["intent"]]).hex()
        if mutation:
            if data["preview"] != token or edition["approval"] == "":
                raise Rejected("stale_edition", 409)
            db.execute("UPDATE content.project_illustrations SET approval=? WHERE id=?",
                       (token if action.endswith("-approve") else "", request))
            return {"approved": action.endswith("-approve")}
        if edition["approval"] == "":
            if action == "art-illustration-status":
                return {"state": "withdrawn"}
            raise Rejected("art_not_available", 404)
        if action == "art-illustration-status":
            context = json.loads(metadata["context"])
            return {"state": "ready", "preview": token, "approved": edition["approval"] == token,
                    "text": "\n\n".join(context[key] for key in ("title", "clue", "description"))}
        if action == "art-illustration-preview" or edition["approval"] == token:
            return edition["png"]
        raise Rejected("art_not_available", 404)


def worker_step(service, db, slot, job, grant, operation, data):
    request = json.loads(job["intent"])["art"]["request"]
    row = service.storage.scoped(db, job["owner"], grant.project, request)
    metadata = json.loads(row["metadata"])
    if "composition" not in metadata or row["state"] != (
            "running" if operation == "art-composition-bind" else "checking"):
        raise Rejected("fenced", 409)
    edition = db.execute("SELECT * FROM content.project_illustrations WHERE id=?", (request,)).fetchone()
    if edition is None or sha256(edition["png"]).hexdigest() != edition["digest"]:
        raise Rejected("invalid_media")
    if operation == "art-composition-bind":
        service.storage.advance(db, job["owner"], grant.project, request, "checking")
        return service.scheduler.art_media.stage_input(slot, replace(grant, stage="composition-check"), edition["png"])
    expected = digest_for(metadata["style"], edition["png"], metadata["context"].encode())
    if data["digest"] != expected or slot in service.scheduler.art_media.inputs:
        raise Rejected("invalid_media")
    db.execute("UPDATE content.project_art_requests SET state='ready',charge=? WHERE id=?",
               (len(row["metadata"].encode()) + len(edition["png"]), request))
    service.scheduler.stop(db, job, "succeeded", "completed")
    return {"accepted": True}
