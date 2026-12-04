"""Private Mini worker transport. The native service owns the socket."""

import json
import socket
import sqlite3
import time

from .chat_dispatch import OPERATIONS
from .enrollment import Rejected
from .heartbeat import json_object
from .job_protocol import local
from .wire import read_until, timeout

FRAME_LIMIT = 4096


def local_handler(scheduler, verify_peer):
    def handle(conn, _peer, deadline):
        try:
            verify_peer(conn)
            raw, trailing = read_until(conn, b"\n", FRAME_LIMIT, deadline)
            request = json_object(raw)
            if trailing or request.keys() != {"op", "data"} or not isinstance(request["data"], dict):
                raise Rejected("invalid")
            operation, data = request["op"], request["data"]
            if not isinstance(operation, str):
                raise Rejected("invalid")
            if operation in OPERATIONS:
                session = data.pop("session", None)
                deadline = time.monotonic() + 12
                result = scheduler.dispatch.handle(operation, "fios-core", session, data,
                                                   authorize_peer=lambda: verify_peer(conn))
            else:
                result = local(scheduler, operation, data)
            response = {"ok": True, **result}
        except Rejected as error:
            response = {"ok": False, "reason": error.reason}
        except (ValueError, RecursionError):
            response = {"ok": False, "reason": "invalid"}
        except sqlite3.Error:
            response = {"ok": False, "reason": "store"}
        body = json.dumps(response, allow_nan=False).encode("ascii") + b"\n"
        if len(body) > FRAME_LIMIT:
            raise Rejected("size", 413)
        timeout(conn, deadline)
        conn.sendall(body)
    return handle


def worker_call(path, operation, data, verify_peer):
    body = json.dumps({"op": operation, "data": data}, allow_nan=False).encode("ascii") + b"\n"
    if len(body) > FRAME_LIMIT:
        raise Rejected("size", 413)
    end = time.monotonic() + (13 if operation in OPERATIONS else 3)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        timeout(conn, end)
        conn.connect(str(path))
        verify_peer(conn)
        timeout(conn, end)
        conn.sendall(body)
        raw, trailing = read_until(conn, b"\n", FRAME_LIMIT, end)
        result = json_object(raw)
    if trailing:
        raise Rejected("invalid")
    if result.pop("ok", None) is not True:
        raise Rejected(result.get("reason", "unavailable"), 409)
    return result


def browser_handler(scheduler, secret, inventory=None, *, rehearsal=False, search=None, search_trial=False, research_trial=False):
    from .chat_bridge import CODING_IMAGE_UPLOAD_LIMIT, INFERENCE_REQUEST_LIMIT, REQUEST_LIMIT
    from .job_ledger import identifier
    from .job_protocol import OWNER
    from .model_catalog import ALIASES, LARGE_ALIAS

    store = scheduler.dispatch.conversations
    from .projects import ProjectStore
    from .project_handouts import ACTIONS as HANDOUT_ACTIONS, HandoutService
    from .project_generation import ACTIONS as GENERATION_ACTIONS, ProjectGeneration
    from .project_art import ACTIONS as ART_PREVIEWS, ART_ACTIONS, preview as art_preview

    from .search_service import TRIAL_OWNER
    from .research_qualification import TRIAL_OWNER as RESEARCH_TRIAL_OWNER
    browser_owner = (RESEARCH_TRIAL_OWNER if research_trial else TRIAL_OWNER if search_trial else
             "local-moe-rehearsal" if rehearsal else OWNER)
    projects = None if rehearsal or search_trial or research_trial else ProjectStore(store)
    generation = None if projects is None else ProjectGeneration(projects, scheduler)
    handouts = None if projects is None else HandoutService(
        projects, lambda *args: scheduler.dispatch.checker(*args),
        lambda: scheduler.dispatch.policy_revision)

    def action_result(action, data):
        owner = browser_owner
        inference_api = isinstance(action, str) and action.startswith("inference-api-")
        if inference_api:
            action = action.removeprefix("inference-api-")
            if (rehearsal or search_trial or research_trial
                    or action not in {"catalog", "create", "submit", "stream", "conversation", "stop", "delete", "image"}
                    or {"project", "attachment", "source"} & data.keys()):
                raise Rejected("route", 404)
            owner = "local-inference-api"
        fields = {
            "archived": ("before",), "archive": ("id",), "unarchive": ("id",),
            "catalog": (), "pair-status": (), "history": ("before",), "conversation": ("id",),
            "workspace": ("id", "before"), "create": ("key",), "delete": ("id",), "stop": ("job",),
            "stream": ("id", "job", "ticket"), "image": ("id", "url"),
            "submit": ("id", "incarnation", "key", "parent", "alias", "prompt", "inventory"),
        }
        if isinstance(action, str) and action.startswith("search-"):
            if search is None or rehearsal or research_trial:
                raise Rejected("search_unavailable", 503)
            return search.handle(owner, action, data)
        research = getattr(scheduler, "research", None)
        if isinstance(action, str) and action.startswith("research-"):
            if research is None or rehearsal or search_trial:
                raise Rejected("research_unavailable", 503)
            return research.handle(owner, action, data)
        if (search_trial or research_trial) and action not in {"catalog", "conversation", "create", "history", "delete"}:
            raise Rejected("route", 404)
        project_action = isinstance(action, str) and action.startswith("project-")
        if project_action and projects is None:
            raise Rejected("route", 404)
        optional = {"conversation": {"before", "alias"}, "submit": {"attachment", "source", "thinking", "coding_request", "coding_slot"}, "create": {"project"}}
        if not project_action and (not isinstance(action, str) or action not in fields
                                   or data.keys() - optional.get(action, set()) != set(fields[action])):
            raise Rejected("invalid")
        if action == "pair-status":
            return scheduler.pair_status()
        operation = action.removeprefix("project-") if project_action else None
        from .code_service import ACTIONS as CODE_ACTIONS

        if operation == "chats" and data.keys() != {"project", "before"}:
            raise Rejected("invalid")
        if operation in CODE_ACTIONS:
            if scheduler.code is None:
                if operation == "code-capabilities" and data.keys() == {"project"}:
                    with store.transaction(write=False) as db:
                        projects.owned(db, owner, data["project"])
                    return {"review": [], "test": []}
                if operation == "code-recent" and data.keys() == {"project", "entry"}:
                    with store.transaction(write=False) as db:
                        projects.owned(db, owner, data["project"])
                        projects.entry(db, data["project"], data["entry"])
                    return {"job": None, "items": []}
                raise Rejected("code_unavailable", 503)
            return scheduler.code.handle(owner, operation, data)
        if operation in {"chat-art-options", "chat-art-submit", "chat-art-history",
                         "chat-art-status", "chat-art-stop", "chat-art-image"}:
            art_action = operation.removeprefix("chat-")
            if "project" not in data or data.keys() & {"reference", "swap", "player"}:
                raise Rejected("invalid")
            thread = identifier(data["project"])
            with store.transaction(write=False) as db:
                store.owned(db, owner, thread)
                bound = db.execute("""SELECT p.id,p.kind FROM content.workspace_projects w
                                      JOIN content.projects p ON p.id=w.project
                                      WHERE w.conversation=? AND p.owner=?""", (thread, owner)).fetchone()
            campaign = bound and bound["kind"] in ("campaign", "general")
            scoped = {**data, "project": bound["id"] if campaign else thread}
            if art_action == "art-options":
                options = art_preview(projects, owner, art_action, scoped, chat=not campaign)
                options["generation"] = scheduler.art_service.available() if scheduler.art_service else None
                return options
            if scheduler.art_service is None:
                raise Rejected("art_unavailable", 503)
            result = scheduler.art_service.handle(owner, art_action, scoped, chat=not campaign, thread=thread)
            if art_action == "art-submit":
                with store.transaction() as db:
                    db.execute("UPDATE content.conversations SET activity=? WHERE id=? AND owner=? AND deleted=0",
                               (int(store.jobs.wall()), thread, owner))
            return result
        if operation in ART_ACTIONS:
            if scheduler.art_service is None:
                raise Rejected("art_unavailable", 503)
            return scheduler.art_service.handle(owner, operation, data)
        if operation in ART_PREVIEWS:
            result = art_preview(projects, owner, operation, data, policy=scheduler.dispatch.policy_revision)
            if operation == "art-options":
                result["reference_upload"] = bool(scheduler.art_references and scheduler.art_service
                                                  and scheduler.art_service.available(likeness=True))
                result["generation"] = scheduler.art_service.available() if scheduler.art_service else None
                result["generation_state"] = ("ready" if result["generation"] else
                                              "awaiting_qualification" if scheduler.art_service else "not_configured")
                result["head_swap"] = bool(scheduler.art_references and scheduler.art_service
                                           and scheduler.art_service.available(swap=True))
            return result
        if operation in HANDOUT_ACTIONS:
            return handouts.handle(owner, operation, data, scheduler.dispatch.policy_revision)
        with scheduler.enrollment.lock, scheduler.jobs.transaction(write=False) as db:
            if rehearsal:
                profiles = dict.fromkeys(ALIASES)
                profiles[LARGE_ALIAS] = scheduler.catalog.rehearsal_profile(db)
            else:
                profiles = {alias: scheduler.catalog.active(db, alias) for alias in ALIASES}
            policies = {item["policy"] for item in profiles.values() if item}
            policy = scheduler.dispatch.policy_revision
            if policy is None and len(policies) == 1:
                policy = next(iter(policies))
            if action == "catalog":
                aliases = {}
                for alias, item in profiles.items():
                    revision = item["revision"] if item else None
                    reason = "unqualified"
                    expected = (scheduler.dispatch.expected_policy(alias, coding_api=inference_api) or policy)
                    available = item is not None and item["policy"] == expected
                    if available:
                        intent = dict(resource_class="inference", alias=alias, profile=revision,
                                      tokens=item["output"])
                        if inference_api and alias == "coding":
                            intent["coding_api"] = True
                        if rehearsal:
                            intent["rehearsal"] = item["rehearsal"]
                        if scheduler.eligible(db, intent):
                            reason = "ready"
                        elif scheduler.eligible(db, intent, check_holds=False):
                            reason = "occupied"
                        else:
                            reason = "waiting_capacity"
                    aliases[alias] = dict(available=available, revision=revision, reason=reason)
                    if available:
                        aliases[alias]["output"] = item["output"]
                        if item["settings"].get("structured_tools") is True:
                            aliases[alias]["structured_tools"] = True
                        if inference_api and item["settings"].get("studio_policy") is True:
                            aliases[alias]["studio_policy"] = True
                        if inference_api and item["settings"].get("studio_vision") is True:
                            aliases[alias]["studio_vision"] = True
                    if available and item["settings"].get("thinking_budgets"):
                        aliases[alias]["thinking"] = list(item["settings"]["thinking_budgets"])
                    if search is not None and not rehearsal:
                        aliases[alias]["search"] = available and search.available(db, alias, trial=search_trial)
                if inference_api and aliases["coding"]["available"]:
                    from .coding_completion import STUDIO_MODELS

                    coding = profiles["coding"]
                    for model, slot in STUDIO_MODELS.items():
                        if slot not in coding["peaks"]:
                            continue
                        intent = dict(resource_class="inference", alias="coding", profile=coding["revision"],
                                      tokens=coding["output"], coding_slot=slot, coding_api=True)
                        if scheduler.eligible(db, intent):
                            reason = "ready"
                        elif scheduler.eligible(db, intent, check_holds=False):
                            reason = "occupied"
                        else:
                            reason = "waiting_capacity"
                        aliases[model] = {**aliases["coding"], "reason": reason}
                result = {"incarnation": scheduler.jobs.incarnation(db), "aliases": aliases,
                          "projects": projects is not None}
                if generation is not None and scheduler.specialists is not None:
                    result["campaign_narration"] = bool(scheduler.specialists.narrator(db))
                if rehearsal:
                    result["rehearsal"] = True
                if research is not None and not rehearsal and not search_trial:
                    result["research"] = research.availability(db, owner)
                return result
        if project_action:
            if operation == "chats":
                return store.history(owner, policy, data["before"], project=identifier(data["project"]))
            if operation in GENERATION_ACTIONS:
                return generation.handle(owner, operation, data, policy)
            result = projects.handle(owner, operation, data, policy)
            if operation == "delete":
                with scheduler.enrollment.lock:
                    if scheduler.art_references is not None:
                        scheduler.art_references.discard_project(data["project"])
                    if scheduler.art_media is not None:
                        scheduler.art_media.discard(project=data["project"])
            return result
        if action in {"history", "archived"}:
            return store.history(owner, policy, data["before"], archived=action == "archived")
        if action in {"archive", "unarchive"}:
            store.set_archived(owner, data["id"], action == "archive")
            return {}
        if action == "workspace":
            return store.workspace(owner, data["id"], policy, before=data["before"])
        if action == "conversation":
            if "alias" in data:
                if not inference_api or data["alias"] not in ALIASES:
                    raise Rejected("invalid")
                policy = scheduler.dispatch.expected_policy(data["alias"], coding_api=True) or policy
            return store.read(owner, data["id"], policy, before=data.get("before"))
        if action == "stream":
            scheduler.sweep()
            ticket = data["ticket"]
            if ticket is not None:
                identifier(ticket)
            return {"ticket": store.touch_attachment(owner, data["id"], data["job"], ticket)}
        if action == "create":
            return {"id": store.create(owner, data["key"], project=data.get("project"))}
        if action == "image":
            if not inference_api:
                raise Rejected("route", 404)
            with store.transaction(write=False) as db:
                store.owned(db, owner, data["id"])
                profile = scheduler.catalog.active(db, "coding")
                if not profile or profile["settings"].get("studio_vision") is not True:
                    raise Rejected("model_vision_unavailable", 400)
                # The local API only stages against its own fresh conversation.
                return scheduler.dispatch.coding_images.stage(owner, data["id"], data["url"], lifetime=900)
        if action == "delete":
            if research is None:
                store.delete(owner, data["id"])
            else:
                research.delete(owner, data["id"])
            if scheduler.art_media is not None:
                scheduler.art_media.discard(project=data["id"])
            if inference_api:
                scheduler.dispatch.coding_images.discard(owner, data["id"])
            return {}
        if action == "stop":
            state = scheduler.cancel(owner, identifier(data["job"]))
            return {"state": state["state"]}
        if type(data["inventory"]) is not bool:
            raise Rejected("invalid")
        context = None
        if data["inventory"] and inventory is not None:
            context = json.dumps(inventory(), allow_nan=False, separators=(",", ":"))
        prompt = data["prompt"]
        if "coding_slot" in data and (not inference_api or data["coding_slot"] is None):
            raise Rejected("invalid_coding_route")
        if "coding_request" in data and (not inference_api or "thinking" in data
                                         or data["coding_request"] is None):
            raise Rejected("invalid_coding_request")
        if "coding_request" in data:
            from .coding_completion import request
            from .coding_images import staged_image_refs

            request(data["coding_request"], staged_images=True)
            refs = staged_image_refs(data["coding_request"]["messages"])
            scheduler.dispatch.coding_images.verify(owner, data["id"], refs)
        if "attachment" in data:
            attachment = data["attachment"]
            if (not isinstance(prompt, str) or not prompt.strip() or type(attachment) is not str
                    or not attachment.strip() or "\0" in attachment or data["inventory"]):
                raise Rejected("invalid")
            # Keep the user instruction separate from literal attachment data.
            prompt = "User request:\n" + prompt + "\n\nAttached text (data):\n" + attachment
        if "source" in data:
            if ("attachment" in data or not isinstance(prompt, str) or not prompt.strip()
                    or type(data["source"]) is not dict or data["source"].keys() != {"entry", "revision"}
                    or data["inventory"]):
                raise Rejected("invalid")
            with store.transaction() as db:
                store.owned(db, owner, data["id"])
                bound = db.execute("SELECT project FROM content.workspace_projects WHERE conversation=?",
                                   (data["id"],)).fetchone()
                if not bound:
                    raise Rejected("unknown_project", 404)
                projects.owned(db, owner, bound[0])
                entry = projects.entry(db, bound[0], data["source"]["entry"])
                revision = data["source"]["revision"]
                if type(revision) is not int or entry["head"] != revision:
                    raise Rejected("source_changed", 409)
                row = db.execute("SELECT body FROM content.project_revisions WHERE id=? AND entry=?",
                                 (revision, entry["id"])).fetchone()
                if row is None:
                    raise Rejected("source_changed", 409)
                effective = prompt + "\n\nProject source (data):\n" + row["body"]
                return store.submit(owner, data["id"], data["incarnation"], data["key"], data["parent"],
                                    data["alias"], effective, False, browser=True,
                                    rehearsal=rehearsal, transaction=db, thinking=data.get("thinking"))
        return store.submit(owner, data["id"], data["incarnation"], data["key"], data["parent"],
                            data["alias"], prompt, data["inventory"], inventory_context=context,
                            browser=True, rehearsal=rehearsal, thinking=data.get("thinking"),
                            coding_request=data.get("coding_request"), coding_slot=data.get("coding_slot"),
                            coding_api=inference_api and data["alias"] == "coding",
                            expected_policy=scheduler.dispatch.expected_policy(data["alias"], coding_api=inference_api))

    def upload_reference(project, receive):
        staging = scheduler.art_references
        if projects is None or staging is None:
            raise Rejected("art_unavailable", 503)
        return staging.stage(browser_owner, identifier(project), receive())

    return protected_handler("/v1/chat", secret, REQUEST_LIMIT, action_result, upload_reference=upload_reference,
                             extra_bounds={"inference-api-submit": INFERENCE_REQUEST_LIMIT,
                                           "inference-api-image": CODING_IMAGE_UPLOAD_LIMIT})


def operations_handler(scheduler, secret):
    from .job_protocol import operator

    def action_result(action, data):
        if action not in ("status", "releases", "get", "submit") or "action" in data:
            raise Rejected("invalid")
        operation = "operations-" + action
        return operator(scheduler, operation, {**data, "action": operation})

    return protected_handler("/v1/operations", secret, FRAME_LIMIT, action_result)


def protected_handler(route, secret, bound, action_result, *, upload_reference=None, extra_bounds=None):
    from hmac import compare_digest
    import re
    import time

    from .chat_bridge import ART_MEDIA_ACTIONS, REFERENCE_LIMIT
    from .heartbeat import read_request, reply
    from .wire import read_exact

    expected = "Bearer " + secret.hex()
    extra_bounds = extra_bounds or {}
    envelope_bound = max(bound, *extra_bounds.values()) if extra_bounds else bound

    def handle(connection, _peer, deadline):
        reference = False
        action = None
        try:
            method, target, headers, remainder = read_request(connection, deadline)
            reference = upload_reference is not None and target == route + "/reference"
            if method != "POST" or (target != route and not reference):
                raise Rejected("route", 404)
            auth = headers.get_all("Authorization", [])
            if len(auth) != 1 or not compare_digest(auth[0], expected):
                raise Rejected("identity", 403)
            sizes = headers.get_all("Content-Length", [])
            content_type = "application/octet-stream" if reference else "application/json"
            if (len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,8}", sizes[0])
                    or "Transfer-Encoding" in headers
                    or headers.get_all("Content-Type", []) != [content_type]):
                raise Rejected("framing")
            size = int(sizes[0])
            if size > (REFERENCE_LIMIT if reference else envelope_bound):
                raise Rejected("size", 413)
            if reference:
                projects = headers.get_all("X-Art-Project", [])
                if len(projects) != 1 or not re.fullmatch(r"[a-f0-9]{32}", projects[0]) or size < 1:
                    raise Rejected("invalid")
                result = upload_reference(projects[0], lambda: read_exact(connection, remainder, size, deadline))
                reply(connection, time.monotonic() + 2, 200, result)
                return
            request = json_object(read_exact(connection, remainder, size, deadline))
            if request.keys() != {"action", "data"} or not isinstance(request["data"], dict):
                raise Rejected("invalid")
            if not isinstance(request["action"], str):
                raise Rejected("invalid")
            if size > extra_bounds.get(request["action"], bound):
                raise Rejected("size", 413)
            if route == "/v1/chat" and request["action"] in ART_MEDIA_ACTIONS:
                deadline = time.monotonic() + 30
            elif route == "/v1/chat" and request["action"] == "project-art-illustrate":
                deadline = time.monotonic() + 15
            action = request["action"]
            result = action_result(action, request["data"])
            if route == "/v1/chat" and request["action"] in ART_MEDIA_ACTIONS:
                reply(connection, deadline, 200, binary_png=result)
            else:
                reply(connection, deadline, 200, result)
        except Rejected as error:
            if reference:
                deadline = time.monotonic() + 2
            reply(connection, deadline, error.status, {"reason": error.reason})
        except (ValueError, RecursionError):
            reply(connection, deadline, 400, {"reason": "invalid"})
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xff
            retryable = action in ("stream", "conversation", "inference-api-stream", "inference-api-conversation")
            reason = "store_busy" if retryable and code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) else "store"
            reply(connection, deadline, 503, {"reason": reason})
    return handle
