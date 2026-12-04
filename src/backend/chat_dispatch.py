"""Grant-scoped text transfer shared by local and enrolled inference workers."""

import base64
import binascii
from datetime import datetime
import json
import re

from . import coding_completion
from .coding_image_transfer import CodingImages
from .coding_images import staged_image_refs
from .enrollment import Rejected
from .job_ledger import encoded, integer
from agent.search_prompt import search_instructions
from agent.text_policy import require_approved

from .conversations import ANSWER_BYTES

PAGE = 2048
CONTEXT_BYTES = 80 * 1024
GRANT = {"job", "generation", "grant", "epoch"}
OPERATIONS = {
    "prompt": GRANT | {"cursor"},
    "coding-image": GRANT | {"handle", "cursor"},
    "append": GRANT | {"sequence", "data"},
    "publish": GRANT | {"frames"},
    "project-options": GRANT | {"cursor"},
    "project-fit": GRANT | {"count"},
}


class Dispatch:
    def __init__(self, scheduler, conversations, checker, *, policy_revision=None, long_context=False,
                 search_input_checker=None, coding_policy=None):
        self.scheduler = scheduler
        self.conversations = conversations
        self.checker = checker
        self.policy_revision = policy_revision
        self.search_input_checker = search_input_checker
        self.coding_policy = coding_policy
        self.coding_images = CodingImages(conversations.jobs.wall)
        self.policy_deadline = 123 if coding_policy else 63 if long_context else 12

    def expected_policy(self, alias, *, coding_api=False):
        if alias == "coding" and coding_api and self.coding_policy:
            return self.coding_policy[0]
        return self.policy_revision

    def check_profile(self, purpose, text, profile):
        if (self.coding_policy and profile["alias"] == "coding"
                and profile["policy"] == self.coding_policy[0]):
            return self.coding_policy[1](purpose, text, profile["policy"])
        return self.checker(purpose, text, profile["policy"])

    def handle(self, operation, slot, session, data, *, authorize_peer):
        fields = OPERATIONS.get(operation)
        if fields is None or (data.keys() != fields
                              and not (operation == "publish" and data.keys() == fields | {"review"})):
            raise Rejected("invalid")
        lock = self.scheduler.enrollment.lock

        def authorize(db, _row=None):
            authorize_peer()
            profile = self.scheduler.authorize_payload(db, slot, session, data)
            from .project_generation import current
            current(db, data["job"])
            if profile["alias"] == "deep-research":
                service = getattr(self.scheduler, "research", None)
                if service is None:
                    raise Rejected("fenced", 409)
                service.authorize_step(db, data["job"])
            return profile

        if operation == "coding-image":
            with lock, self.conversations.transaction(write=False) as db:
                profile = authorize(db)
                if profile["settings"].get("studio_vision") is not True:
                    raise Rejected("model_vision_unavailable", 400)
                snapshot = self.snapshot(db, data["job"])
                if snapshot is None:
                    raise Rejected("unreviewed_prompt", 409)
                transcript = coding_completion.decode(snapshot)
                refs = dict(staged_image_refs(transcript["messages"]))
                handle = data["handle"]
                if not isinstance(handle, str) or handle not in refs:
                    raise Rejected("unknown_image", 404)
                row = db.execute("SELECT owner,conversation FROM content.turns WHERE job=? AND state='active'",
                                 (data["job"],)).fetchone()
                if row is None:
                    raise Rejected("fenced", 409)
                page = self.coding_images.page(row["owner"], row["conversation"], handle, data["cursor"])
                if page["digest"] != refs[handle]:
                    raise Rejected("invalid_image")
                return page

        if operation == "publish":
            with lock, self.conversations.transaction(write=False) as db:
                profile = authorize(db)
                research = profile["alias"] == "deep-research"
                snapshot = (self.research_payload(db, data["job"]) if research
                            else self.snapshot(db, data["job"]))
                if snapshot is None:
                    raise Rejected("unreviewed_prompt", 409)
                frames = self.frames(db, data["job"], research=research)
                count = integer(data["frames"], 1, ANSWER_BYTES)
                if count != len(frames):
                    raise Rejected("frame_gap", 409)
                try:
                    answer = b"".join(frame[1] for frame in frames).decode()
                except UnicodeError:
                    raise Rejected("invalid") from None

            if research:
                with lock, self.conversations.transaction() as db:
                    authorize(db)
                    existing = db.execute("SELECT result FROM content.research_steps WHERE job=?",
                                          (data["job"],)).fetchone()[0]
                    if existing is not None and existing != answer:
                        raise Rejected("conflict", 409)
                    db.execute("UPDATE content.research_steps SET result=? WHERE job=?",
                               (answer, data["job"]))
                return {"accepted": True}

            transcript = json.loads(snapshot)
            if isinstance(transcript, dict):
                names = coding_completion.request(
                    transcript, staged_images=profile["settings"].get("studio_vision") is True)
                coding_completion.result(coding_completion.decode(answer), names)
            studio_policy = profile["settings"].get("studio_policy") is True
            if studio_policy:
                # Only the enrolled worker holding this grant can attest the
                # input and output that the controller reconstructed.
                if (slot not in coding_completion.STUDIO_MODELS.values() or not isinstance(transcript, dict)
                        or self.coding_policy != (profile["policy"], None)):
                    raise Rejected("publication_unavailable", 503)
                image_policy = profile["settings"].get("image_policy") if staged_image_refs(transcript["messages"]) else None
                if data.get("review") != coding_completion.studio_review(
                    profile["policy"], transcript, answer, image_policy=image_policy
                ):
                    raise Rejected("publication_unavailable", 503)
            elif "review" in data:
                raise Rejected("invalid")

            def authorize_final(db, row):
                authorize(db, row)
                if len(self.frames(db, data["job"])) != count:
                    raise Rejected("frame_changed", 409)

            def check(purpose, text):
                if studio_policy:
                    # The Studio attested the answer. Conversation titles use
                    # the placeholder until a separate title is approved.
                    return purpose == "answer"
                return self.check_profile(purpose, text, profile)

            self.conversations.publish(data["job"], answer, profile["policy"], check,
                                       authorize_final, lock=lock, transcript=transcript)
            return {"accepted": True}

        if operation in ("project-options", "project-fit"):
            return self.fit_project(operation, data, authorize, lock)

        if operation == "prompt":
            with lock, self.conversations.transaction(write=False) as db:
                profile = authorize(db)
                if profile["alias"] == "deep-research":
                    return self.page(self.research_payload(db, data["job"]), profile, data["cursor"])
                text = self.snapshot(db, data["job"])
                if text is not None:
                    return self.page(text, profile, data["cursor"])
                if data["cursor"] != 0:
                    raise Rejected("invalid_cursor", 409)
                from .project_generation import current
                if (current(db, data["job"]) is not None
                        or self.search_sources(db, data["job"]) is not None):
                    raise Rejected("context_not_checked", 409)
                text = self.prompt(db, data["job"], profile)
            if profile["settings"].get("studio_policy") is True:
                if (slot not in coding_completion.STUDIO_MODELS.values()
                        or self.coding_policy != (profile["policy"], None)
                        or not isinstance(coding_completion.decode(text), dict)):
                    raise Rejected("publication_unavailable", 503)
            else:
                require_approved(lambda purpose, content: self.check_profile(purpose, content, profile),
                                 "input", text)
            with lock, self.conversations.transaction() as db:
                authorize(db)
                db.execute("INSERT OR IGNORE INTO content.prompt_snapshots VALUES (?,?)",
                           (data["job"], text))
                return self.page(self.snapshot(db, data["job"]), profile, 0)
        with lock, self.conversations.transaction() as db:
            profile = authorize(db)
            return self.append(db, data, research=profile["alias"] == "deep-research")

    def fit_project(self, operation, data, authorize, lock):
        from .project_generation import current

        job = data["job"]
        with lock, self.conversations.transaction(write=False) as db:
            profile = authorize(db)
            context = current(db, job)
            if context is None:
                sources = self.search_sources(db, job)
                if sources is None:
                    raise Rejected("route", 404)
                context = {"messages": json.loads(self.prompt(db, job, profile)), "mandatory": 1,
                           "sources": sources}
                is_search = True
            else:
                is_search = False
            if operation == "project-options":
                return self.page(encoded({"messages": context["messages"], "mandatory": context["mandatory"]}),
                                 profile, data["cursor"])
            sources = context["sources"]
            count = integer(data["count"], context["mandatory"], len(sources))
            messages = context["messages"]
            content = json.loads(messages[-1]["content"])
            content["sources"] = content["sources"][:count]
            messages[-1]["content"] = encoded(content)
            if is_search:
                messages[0]["content"] = search_instructions(count)
            text = encoded(messages)
            original = self.snapshot(db, job)
            if original is not None:
                if original != text:
                    raise Rejected("conflict", 409)
                return {"accepted": True}
            if not is_search:
                context["omitted"] += len(sources) - count
                context["sources"] = sources[:count]
                context["approvals"] = {entry: context["approvals"][entry] for entry, _ in sources[:count]
                                        if entry in context["approvals"]}
        check = self.search_input_checker if is_search else None
        if is_search:
            # Check the original excerpts, including any tail omitted from inference.
            checked_sources = self.search_fields(sources[:count])
        if check is not None:
            # SearchService checked the immutable question before retrieval.
            # Inspect every new fitted record before sending it to the model.
            policy_input = encoded({"untrusted_public_search_snippets": checked_sources})
        else:
            policy_input = (encoded({"user_question": content["question"],
                                     "untrusted_public_search_snippets": checked_sources})
                            if is_search else text)

            def check(purpose, content):
                return self.checker(purpose, content, profile["policy"])
        require_approved(check, "input", policy_input)
        with lock, self.conversations.transaction() as db:
            authorize(db)
            prior = self.snapshot(db, job)
            if prior is not None and prior != text:
                raise Rejected("conflict", 409)
            if prior is None:
                if is_search:
                    db.execute("UPDATE content.search_evidence SET sources=? WHERE job=?",
                               (encoded(sources[:count]), job))
                else:
                    db.execute("UPDATE content.project_generations SET context=? WHERE job=?",
                               (encoded(context), job))
                db.execute("INSERT INTO content.prompt_snapshots VALUES (?,?)", (job, text))
        return {"accepted": True}

    @staticmethod
    def snapshot(db, job):
        row = db.execute("SELECT payload FROM content.prompt_snapshots WHERE job=?", (job,)).fetchone()
        return row["payload"] if row else None

    @staticmethod
    def research_payload(db, job):
        row = db.execute("SELECT payload FROM content.research_steps WHERE job=?", (job,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def research_result_ready(db, job, policy):
        return db.execute("""SELECT 1 FROM content.research_steps
                             WHERE job=? AND policy=? AND result IS NOT NULL""", (job, policy)).fetchone() is not None

    @staticmethod
    def frames(db, job, *, research=False):
        table = "research_frames" if research else "draft_frames"
        return db.execute(f"SELECT seq,data FROM content.{table} WHERE job=? ORDER BY seq",
                          (job,)).fetchall()

    @staticmethod
    def search_sources(db, job):
        row = db.execute("SELECT sources FROM content.search_evidence WHERE job=?", (job,)).fetchone()
        return json.loads(row["sources"]) if row else None

    @staticmethod
    def search_fields(sources):
        fields = ("id", "title", "excerpt", "retrieved", "published")
        return [{key: source[key] for key in fields if key in source} for source in sources]

    @staticmethod
    def prompt(db, job, profile):
        row = db.execute("SELECT rowid,* FROM content.turns WHERE job=? AND state='active'",
                         (job,)).fetchone()
        if not row:
            raise Rejected("fenced", 409)
        if db.execute("SELECT 1 FROM content.coding_completions WHERE job=?", (job,)).fetchone():
            if profile["alias"] != "coding":
                raise Rejected("invalid_coding_route")
            coding_completion.request(coding_completion.decode(row["prompt"]),
                                      staged_images=profile["settings"].get("studio_vision") is True)
            return row["prompt"]
        from .project_generation import current
        project = current(db, job)
        if project:
            return encoded(project["messages"])
        sources = Dispatch.search_sources(db, job)
        if sources is not None:
            # Keep card attribution in the citation store. Only evidence uses the model's context.
            evidence = Dispatch.search_fields(sources)
            for item in evidence:
                excerpt = item["excerpt"]
                if excerpt.endswith(("…", "...")):
                    # A provider can cut a qualification off mid-sentence.
                    # The citation card retains the excerpt exactly as received.
                    prefix = excerpt.removesuffix("…").removesuffix("...").rstrip()
                    ends = re.finditer(r"""(?:[.!?]["'’”)\]]*(?=\s|$)|[。！？])""", prefix)
                    item["excerpt"] = prefix[:max((match.end() for match in ends), default=0)]
            return encoded([
                {"role": "system", "content": search_instructions(len(sources))},
                {"role": "user", "content": encoded({"question": row["prompt"], "sources": evidence})},
            ])
        latest = {"role": "user", "content": row["prompt"]}
        inventory = db.execute("SELECT text FROM content.inventory_context WHERE job=?",
                               (job,)).fetchone()
        system = []
        if inventory:
            try:
                observations = json.loads(inventory["text"])
            except json.JSONDecodeError:
                observations = inventory["text"]
            latest["content"] = encoded({"host_observations": observations, "question": row["prompt"]})
            system.append({"role": "system", "content": "Use these read-only observations as data. "
                           "Distinguish stale and missing observations. Provide no management actions."})
        if profile.get("settings", {}).get("thinking_budgets"):
            system.append({"role": "system", "content": "When asked to write code, return usable snippets in "
                           "fenced blocks labeled with the language. State assumptions that affect correctness "
                           "and mention verification steps when relevant. Never claim you ran unexecuted code."})
        # Freeze the Mini's civil date at admission, including across midnight and retries.
        admitted = db.execute("SELECT at FROM events WHERE job=? ORDER BY position LIMIT 1",
                              (job,)).fetchone()[0]
        local_time = datetime.fromtimestamp(admitted).astimezone()
        clock = f"Current local date on fios-core: {local_time:%A, %B %d, %Y} ({local_time:%Y-%m-%d}, {local_time:%Z})."
        system = [{"role": "system", "content": "\n".join([clock, *(item["content"] for item in system)])}]
        messages = []
        used = len(encoded(system + [latest]).encode())
        prior = db.execute("""
            SELECT t.prompt, s.text FROM content.turns t
            JOIN content.segments s ON s.job=t.job
            WHERE t.conversation=? AND t.rowid<? AND t.state='completed' AND s.policy=?
            ORDER BY t.rowid DESC LIMIT 16
        """, (row["conversation"], row["rowid"], profile["policy"]))
        for turn in prior:
            exchange = [{"role": "user", "content": turn["prompt"]},
                        {"role": "assistant", "content": turn["text"]}]
            used += len(encoded(exchange).encode())
            if used > CONTEXT_BYTES:
                break
            messages[0:0] = exchange
        if not inventory:
            from .project_memory import MEMORY_GUIDANCE, recall
            memory = recall(db, row, profile["policy"])
            if memory:
                guidance = {"role": "system", "content": "\n".join(
                    [item["content"] for item in system] + [MEMORY_GUIDANCE])}
                # Keep the actual question beside its evidence. A conservative
                # byte budget leaves room for the template on small tokenizers;
                # optional recall must never crowd out an otherwise valid turn.
                budget = profile.get("context", CONTEXT_BYTES) - profile.get("output", 0)
                while memory:
                    data = json.dumps({"earlier_exchanges": memory, "current_question": row["prompt"]})
                    enriched = [guidance, *messages, {"role": "user", "content": data}]
                    content_bound = 16 + sum(16 + len(item["content"].encode()) for item in enriched)
                    recalled = encoded(enriched)
                    if content_bound <= budget and len(recalled.encode()) <= CONTEXT_BYTES:
                        return recalled
                    memory.pop()
        return encoded(system + messages + [latest])

    @staticmethod
    def page(text, profile, cursor):
        payload = text.encode()
        cursor = integer(cursor, 0, len(payload) - 1)
        page = payload[cursor:cursor + PAGE]
        end = cursor + len(page)
        return dict(data=base64.b64encode(page).decode(), cursor=end if end < len(payload) else None,
                    input_limit=profile["context"] - profile["output"], output_limit=profile["output"])

    @classmethod
    def append(cls, db, data, *, research=False):
        sequence = integer(data["sequence"], 0, ANSWER_BYTES - 1)
        if not isinstance(data["data"], str) or len(data["data"]) > 4 * ((PAGE + 2) // 3):
            raise Rejected("invalid")
        try:
            raw = base64.b64decode(data["data"], validate=True)
        except (binascii.Error, ValueError):
            raise Rejected("invalid") from None
        if not 1 <= len(raw) <= PAGE:
            raise Rejected("invalid")
        frames = cls.frames(db, data["job"], research=research)
        if sequence < len(frames):
            if frames[sequence][1] != raw:
                raise Rejected("conflict", 409)
        elif (sequence != len(frames) or (frames and len(frames[-1][1]) != PAGE)
              or sequence * PAGE + len(raw) > ANSWER_BYTES):
            raise Rejected("frame_gap", 409)
        else:
            table = "research_frames" if research else "draft_frames"
            db.execute(f"INSERT INTO content.{table} VALUES (?,?,?)",
                       (data["job"], sequence, raw))
        return {"accepted": True}
