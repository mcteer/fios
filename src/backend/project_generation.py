"""Submit tool-free Project drafts through the existing inference ledger."""

import json
import secrets

from .enrollment import Rejected
from .job_ledger import encoded, identifier, integer
from .model_catalog import ALIASES, LARGE_ALIAS, LARGE_DEADLINE, NARRATOR_ALIAS, thinking_settings
from .project_context import search
from .project_handouts import visible
from .project_modes import DM_MODES, DM_PRESET, MODES, PRESET, decision, dm_instructions, instructions
from .projects import bounded

SCHEMA = """
CREATE TABLE IF NOT EXISTS content.project_generations (
    job TEXT PRIMARY KEY REFERENCES turns(job), conversation TEXT NOT NULL UNIQUE REFERENCES conversations(id),
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE, version INTEGER NOT NULL,
    mode TEXT NOT NULL, context TEXT NOT NULL, review TEXT
);
CREATE INDEX IF NOT EXISTS content.project_generation_scope ON project_generations(project);
"""

ACTIONS = {
    "generation-options": "project",
    "generate": "project mode alias brief required incarnation key",
    "generation-status": "project job",
    "generation-stop": "project job",
    "generation-review": "project job outcome title body key",
}


def current(db, job):
    row = db.execute("SELECT g.*,p.version AS current_version FROM content.project_generations g "
                     "JOIN content.projects p ON g.project=p.id WHERE g.job=?", (job,)).fetchone()
    if row is None:
        return None
    if row["version"] != row["current_version"]:
        raise Rejected("fenced", 409)
    context = json.loads(row["context"])
    for entry, revision in context["sources"]:
        if row["mode"] == "handout" and not visible(
                db, row["project"], entry, revision, context["policy"], context["incarnation"],
                expected=context["approvals"][entry]):
            raise Rejected("fenced", 409)
        if not db.execute("SELECT 1 FROM content.project_entries WHERE id=? AND project=? AND head=?",
                          (entry, row["project"], revision)).fetchone():
            raise Rejected("fenced", 409)
    return context


class ProjectGeneration:
    def __init__(self, projects, scheduler):
        self.projects = projects
        self.scheduler = scheduler
        self.chats = projects.chats

    def handle(self, owner, action, data, policy):
        from .conversations import valid_key

        fields = set(ACTIONS[action].split())
        keys = data.keys() - {"thread", "thinking"} if action == "generate" else data.keys()
        if keys != fields:
            raise Rejected("invalid")
        project = identifier(data["project"])
        if action == "generation-options":
            with self.chats.transaction(write=False) as db:
                item = self.projects.owned(db, owner, project)
                options = {}
                if item["kind"] in ("campaign", "general") and json.loads(item["settings"])["preset"] == PRESET:
                    for alias in ALIASES:
                        profile = self.scheduler.catalog.active(db, alias)
                        if profile and profile["policy"] == policy:
                            options[alias] = [mode for mode in MODES if decision(
                                db, self.chats.jobs, mode, profile["revision"], PRESET, policy)]
                    if self.scheduler.specialists and self.scheduler.specialists.narrator(db):
                        options[NARRATOR_ALIAS] = list(DM_MODES)
                return {"aliases": options, "incarnation": self.chats.jobs.incarnation(db)}
        if action == "generate":
            return self.submit(owner, project, data, policy)
        job = identifier(data["job"])
        if action == "generation-stop":
            with self.chats.transaction(write=False) as db:
                self.lookup(db, owner, project, job)
            return {"state": self.scheduler.cancel(owner, job)["state"]}
        with self.scheduler.enrollment.lock, self.chats.transaction(write=action == "generation-review") as db:
            run = self.lookup(db, owner, project, job)
            if action == "generation-review" and run["review"]:
                prior = json.loads(run["review"])
                if prior["key"] != valid_key(data["key"]) or prior["digest"] != self.projects.fingerprint(data).hex():
                    raise Rejected("conflict", 409)
                return {"review": prior["outcome"], "entry": prior["entry"]}
            try:
                context = current(db, job)
            except Rejected:
                if action == "generation-review":
                    raise Rejected("conflict", 409) from None
                return {"state": "stale"}
            intent = json.loads(run["intent"])
            if (run["incarnation"] != self.chats.jobs.incarnation(db)
                    or self.scheduler.inference_profile(db, intent) is None):
                if action == "generation-review":
                    raise Rejected("conflict", 409)
                return {"state": "stale"}
            state = run["state"]
            segment = db.execute("SELECT text FROM content.segments WHERE job=? AND policy=?",
                                 (job, policy)).fetchone() if state == "succeeded" else None
            if action == "generation-status":
                reason = run["reason"]
                if state == "queued":
                    if self.chats.jobs.restoring(db):
                        reason = "restore_quarantine"
                    elif not self.scheduler.eligible(db, intent, check_holds=False):
                        reason = "waiting_capacity"
                return {"state": state, "reason": reason, "answer": segment["text"] if segment else None,
                        "sources": self.source_titles(db, context["sources"]), "omitted": context["omitted"],
                        "review": json.loads(run["review"])["outcome"] if run["review"] else None}
            if not segment:
                raise Rejected("unavailable", 409)
            key = valid_key(data["key"])
            outcome = data["outcome"]
            entry = None
            if outcome == "accept":
                saved = self.projects.save(db, project, dict(entry=None, parent=None, kind="handout" if run["mode"] == "handout" else "canon",
                    session=None, title=data["title"], body=data["body"]),
                    source=encoded({"job": job, "revisions": context["sources"],
                                    "audience": "player" if run["mode"] == "handout" else "private",
                                    "approvals": context["approvals"]}))
                entry = saved["entry"]
            elif outcome != "dismiss" or data["title"] is not None or data["body"] is not None:
                raise Rejected("invalid")
            review = dict(key=key, digest=self.projects.fingerprint(data).hex(), outcome=outcome, entry=entry)
            db.execute("UPDATE content.project_generations SET review=? WHERE job=?", (encoded(review), job))
            if self.chats.remaining(db, owner) < 0:
                raise Rejected("quota", 429)
            return {"review": outcome, "entry": entry}

    @staticmethod
    def source_titles(db, references):
        titles = []
        for entry, revision in references:
            (title,) = db.execute("SELECT title FROM content.project_revisions WHERE entry=? AND id=?",
                                  (entry, revision)).fetchone()
            titles.append({"entry": entry, "revision": revision, "title": title})
        return titles

    def lookup(self, db, owner, project, job):
        self.projects.owned(db, owner, project)
        row = db.execute("""
            SELECT g.*,j.state,j.reason,j.intent,t.incarnation FROM content.project_generations g
            JOIN main.jobs j ON j.id=g.job JOIN content.turns t ON t.job=g.job
            WHERE g.project=? AND g.job=? AND t.owner=?
        """, (project, job, owner)).fetchone()
        if row is None:
            raise Rejected("unknown_job", 404)
        return row

    def submit(self, owner, project, data, policy):
        from .conversations import ANSWER_BYTES, PLACEHOLDER, TITLE_BYTES, valid_key

        alias, mode = data["alias"], data["mode"]
        narrator = alias == NARRATOR_ALIAS
        if (not narrator and alias not in ALIASES) or mode not in (DM_MODES if narrator else MODES):
            raise Rejected("invalid")
        brief = identifier(data["brief"]) if mode == "handout" else bounded(data["brief"], 16384)
        required = data["required"]
        if not isinstance(required, list) or len(required) > 16:
            raise Rejected("invalid")
        expected = {}
        for source in required:
            if not isinstance(source, dict) or source.keys() != {"entry", "revision"}:
                raise Rejected("invalid")
            entry = identifier(source["entry"])
            if entry in expected:
                raise Rejected("invalid")
            expected[entry] = integer(source["revision"], 1, 2**63 - 1)
        required = list(expected)
        key = valid_key(data["key"])
        with self.scheduler.enrollment.lock, self.chats.transaction() as db:
            item = self.projects.owned(db, owner, project)
            thread = data.get("thread")
            if "thread" in data:
                self.chats.owned(db, owner, thread)
                if not db.execute("SELECT 1 FROM content.workspace_projects WHERE conversation=? AND project=?",
                                  (thread, project)).fetchone():
                    raise Rejected("unknown_project", 404)
            incarnation = self.chats.jobs.incarnation(db)
            if identifier(data["incarnation"]) != incarnation:
                raise Rejected("ledger_changed", 409)
            digest = self.projects.fingerprint(data).hex()
            prior = db.execute("SELECT job,digest FROM content.turns WHERE owner=? AND incarnation=? AND request_key=?",
                               (owner, incarnation, key)).fetchone()
            if prior:
                if prior["digest"] != digest:
                    raise Rejected("conflict", 409)
                return {"job": prior["job"]}
            specialist = self.scheduler.specialists
            profile = (specialist.narrator(db) if specialist else None) if narrator else self.scheduler.catalog.active(db, alias)
            settings = json.loads(item["settings"])
            qualification = None
            preset = DM_PRESET if narrator else PRESET
            if profile and profile["policy"] == policy:
                qualification = (profile["qualification"] if narrator else
                                 decision(db, self.chats.jobs, mode, profile["revision"], preset, policy))
            if (not qualification or settings["preset"] != PRESET or item["kind"] not in ("campaign", "general")):
                raise Rejected("mode_unqualified", 409)
            effort = {}
            if "thinking" in data:
                thinking_settings(profile, data["thinking"])
                effort["thinking"] = data["thinking"]
            rows = db.execute("""
                SELECT e.id,e.kind,e.session,r.id AS revision,r.title,r.body
                FROM content.project_entries e JOIN content.project_revisions r ON r.id=e.head
                WHERE e.project=? ORDER BY coalesce(session,0) DESC,e.id
            """, (project,)).fetchall()
            approvals = {}
            if mode == "handout":
                for row in rows:
                    receipt = visible(db, project, row["id"], row["revision"], policy, incarnation)
                    if receipt:
                        approvals[row["id"]] = receipt
                rows = [row for row in rows if row["id"] in approvals]
                required.insert(0, brief)
            indexed = {row["id"]: row for row in rows}
            if any(value not in indexed for value in required):
                raise Rejected("unknown_entry", 404)
            if mode == "handout":
                brief = indexed[brief]["body"]
            if any(indexed[entry]["revision"] != revision for entry, revision in expected.items()):
                raise Rejected("conflict", 409)
            recap = next((row["id"] for row in rows if row["kind"] == "recap"), None)
            mandatory = [indexed[value] for value in dict.fromkeys(required + ([recap] if recap else []))]
            ranked = [row for row in search(rows, brief[:320], match_any=True) if row not in mandatory]
            system = dm_instructions(mode) if narrator else instructions(mode)
            selected = list(mandatory)
            history = []
            if mode == "dialogue" and thread is not None:
                prior_rows = db.execute("""
                    SELECT w.job,g.context,s.text,j.intent FROM content.workspace_generations w
                    JOIN content.project_generations g ON g.job=w.job
                    JOIN content.segments s ON s.job=w.job AND s.policy=?
                    JOIN main.jobs j ON j.id=w.job AND j.owner=? AND j.state='succeeded'
                    WHERE w.thread=? AND g.project=? AND g.mode<>'handout'
                    ORDER BY w.rowid DESC LIMIT 4
                """, (policy, owner, thread, project)).fetchall()
                for prior in reversed(prior_rows):
                    try:
                        prior_context = current(db, prior["job"])
                    except Rejected:
                        continue
                    if not self.scheduler.inference_profile(db, json.loads(prior["intent"])):
                        continue
                    prompt = json.loads(prior_context["messages"][-1]["content"])["brief"]
                    history.append({"request": prompt[-1000:], "draft": prior["text"][:2000]})

            def payload():
                sources = [dict(title=row["title"], body=row["body"]) for row in selected]
                content = {"brief": brief, "preferences": settings["preferences"] if mode != "handout" else "",
                           "sources": sources}
                if history:
                    content["previous_private_drafts"] = history
                return encoded(content)

            # The byte ceiling bounds transfer, storage and checker input.
            # The selected worker fits whole excerpts with its pinned tokenizer.
            budget = 16384
            while history and len(payload().encode()) + len(system.encode()) > budget:
                history.pop(0)
            if len(payload().encode()) + len(system.encode()) > budget:
                raise Rejected("context_limit", 413)
            for row in ranked[:32]:
                selected.append(row)
                if len(payload().encode()) + len(system.encode()) > budget:
                    selected.pop()
            prompt = payload()
            context = encoded(dict(messages=[{"role": "system", "content": system},
                                             {"role": "user", "content": prompt}],
                                   sources=[[row["id"], row["revision"]] for row in selected],
                                   omitted=len(ranked) + len(mandatory) - len(selected), policy=policy, incarnation=incarnation, mandatory=len(mandatory),
                                   approvals={row["id"]: approvals[row["id"]] for row in selected
                                              if row["id"] in approvals}))
            reserve = ANSWER_BYTES + TITLE_BYTES
            if self.chats.remaining(db, owner) < len(prompt.encode()) + len(context.encode()) + reserve + 512:
                raise Rejected("quota", 429)
            conversation = secrets.token_hex(16)
            deadline = LARGE_DEADLINE if alias == LARGE_ALIAS else 120
            intent = encoded(dict(profile=profile["revision"], alias=alias, tokens=profile["output"],
                                  deadline=deadline, resource_class="inference", project=project,
                                  inventory=False, mode=mode, preset=preset, qualification=qualification,
                                  **({"narrator_slot": profile["slot"]} if narrator else {}), **effort))
            job = self.chats.jobs.enqueue(db, owner, secrets.token_hex(16), intent, deadline)["id"]
            db.execute("INSERT INTO content.conversations(id,owner,request_key,title,activity) VALUES (?,?,?,?,?)",
                       (conversation, owner, secrets.token_hex(16), PLACEHOLDER, int(self.chats.jobs.wall())))
            db.execute("INSERT INTO content.turns VALUES (?,?,?,?,?,?,?,?,'active')",
                       (job, conversation, owner, incarnation, key, digest, prompt, reserve))
            db.execute("INSERT INTO content.project_generations VALUES (?,?,?,?,?,?,NULL)",
                       (job, conversation, project, item["version"], mode, context))
            if thread is not None:
                db.execute("INSERT INTO content.workspace_generations VALUES (?,?)", (job, thread))
            return {"job": job}
