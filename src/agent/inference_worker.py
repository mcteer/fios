"""Execute one lease at a time and require verified runtime cleanup."""

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from subprocess import SubprocessError
import time

from backend.chat_dispatch import PAGE
from backend.coding_completion import STUDIO_REQUEST_BYTES
from backend.enrollment import Rejected


class InferenceWorker:
    """The transport supplies identity. The host runtime owns its process state."""

    def __init__(self, control, transfer, describe_capacity, runtime, *, paired_runtime=None, research_runtime=None,
                 sandbox_runtime=None, art_runtime=None, training_runtime=None, narrator_runtime=None,
                 specialist_art_runtime=None, coding_image_runtime=None, clock=time.monotonic,
                 stopping=lambda: False):
        self.control = control
        self.transfer = transfer
        self.describe_capacity = describe_capacity
        self.runtime = runtime
        self.paired_runtime = paired_runtime
        self.research_runtime = research_runtime
        self.sandbox_runtime = sandbox_runtime
        self.art_runtime = art_runtime
        self.training_runtime = training_runtime
        self.narrator_runtime = narrator_runtime
        self.specialist_art_runtime = specialist_art_runtime
        self.coding_image_runtime = coding_image_runtime
        self.clock = clock
        self.stopping = stopping
        self.resident = None
        self.retained_runtime = None
        self.prepared = None

    def report(self):
        if self.paired_runtime:
            self.paired_runtime.check_budget()
        if self.retained_runtime is not None:
            self.retained_runtime.check_budget()
        data = self.describe_capacity(self.resident)
        if self.art_runtime is not None:
            data = {**data, "art_revision": self.art_runtime.revision}
        if self.training_runtime is not None:
            data = {**data, "training_revision": self.training_runtime.revision}
        return self.control("capacity", self.specialist_capacity(data))

    def specialist_capacity(self, data):
        if self.narrator_runtime is not None:
            data = {**data, "narrator_revision": self.narrator_runtime.revision}
        if self.specialist_art_runtime is not None:
            data = {**data, "specialist_art_revision": self.specialist_art_runtime.revision}
        return data

    def reconcile(self, offer):
        runtimes = [runtime for runtime in (self.runtime, self.paired_runtime, self.research_runtime,
                                            self.art_runtime, self.training_runtime, self.narrator_runtime,
                                            self.specialist_art_runtime, self.coding_image_runtime)
                    if runtime is not None]
        for runtime in runtimes:
            runtime.stop()
        if any(not runtime.quiescent() for runtime in runtimes):
            raise Rejected("cleanup_required", 409)
        if offer.get("sandbox_cleanup") and self.sandbox_runtime is not None:
            self.sandbox_runtime.reconcile()
        if (offer.get("sandbox_cleanup") and self.sandbox_runtime is None
                or self.sandbox_runtime is not None and not self.sandbox_runtime.quiescent()):
            raise Rejected("cleanup_required", 409)
        self.resident = None
        self.retained_runtime = None
        sample = self.describe_capacity(None)
        if self.art_runtime is not None:
            sample = {**sample, "art_revision": self.art_runtime.revision}
        if self.training_runtime is not None:
            sample = {**sample, "training_revision": self.training_runtime.revision}
        self.control("capacity", self.specialist_capacity(sample))
        self.control("cleaned", {"challenge": offer["challenge"], "sequence": sample["sequence"],
                                 "disposition": "sandbox_quiescent"
                                 if offer.get("sandbox_cleanup") else "quiescent"})

    def step(self):
        self.report()
        sent = self.clock()
        offer = self.control("poll", {})
        action = offer["action"]
        if action in ("stop", "unload"):
            self.prepared = None
            self.reconcile(offer)
            return
        if (action == "wait" and self.runtime is not None and offer.get("preload") == self.runtime.revision
                and hasattr(self.runtime, "preload") and self.retained_runtime is None and not self.stopping()):
            self.runtime.arm()
            self.runtime.preload(self.clock() + 10)
            self.retained_runtime = self.runtime
            self.resident = self.runtime.revision
            self.report()
            return
        if action == "prepare":
            grant = {key: offer[key] for key in ("epoch", "job", "generation", "grant")}
            if self.retained_runtime is not None and (
                    offer["profile"] != self.resident or "pair" in offer or "trial" in offer
                    or "training" in offer or "campaign_art" in offer or "sandbox" in offer or "defensive_review" in offer):
                self.retained_runtime.stop()
                if not self.retained_runtime.quiescent():
                    raise Rejected("cleanup_required", 409)
                self.retained_runtime = None
                self.resident = None
                self.report()
            if "training" in offer:
                if self.training_runtime is None or not self.training_runtime.eligible(offer):
                    raise Rejected("training_unavailable", 409)
            elif "campaign_art" in offer:
                art_runtime = self.art_execution_runtime(offer)
                if art_runtime is None or not art_runtime.quiescent():
                    raise Rejected("art_unavailable", 409)
            elif "sandbox" in offer:
                if (self.sandbox_runtime is None
                        or self.sandbox_runtime.revision != offer["sandbox"]["artifact"]
                        or not self.sandbox_runtime.quiescent()):
                    raise Rejected("sandbox_unavailable", 409)
            elif "defensive_review" in offer:
                if not self.runtime or self.runtime.revision != offer["defensive_review"]:
                    raise Rejected("profile_changed", 409)
            elif "trial" in offer or "pair" in offer:
                if not self.paired_runtime:
                    raise Rejected("profile_unavailable", 409)
                self.paired_runtime.prepare(offer)
            else:
                runtime = self.execution_runtime(offer)
                if offer.get("research_context") and runtime.revision != offer["profile"]:
                    raise Rejected("profile_changed", 409)
            self.control("ready", grant)
            self.prepared = grant
            sent = self.clock()
            offer = self.control("poll", {})
            action = offer["action"]
        if action != "start":
            if action != "prepare":
                self.prepared = None
            return
        # Only the process which acknowledged preparation can honor a start.
        grant, self.prepared = self.prepared, None
        if not grant or any(offer.get(key) != value for key, value in grant.items()):
            return
        transit = self.clock() - sent
        start = {**offer, "remaining": offer["remaining"] - transit}
        if "job_remaining" in start:
            start["job_remaining"] -= transit
        if "training" in start:
            self.execute_training(start, grant)
            return
        if "campaign_art" in start:
            self.execute_art(start, grant)
            return
        if "sandbox" in start or "defensive_review" in start:
            self.execute_code(start, grant)
            return
        try:
            self.execute(start, grant)
        except (OSError, ValueError, TimeoutError, SubprocessError) as error:
            runtime = self.execution_runtime(start)
            runtime.stop()
            if runtime is self.retained_runtime:
                self.retained_runtime = None
                self.resident = None
            result = ("withheld" if isinstance(error, Rejected)
                      and error.reason == "publication_withheld" else "failed")
            try:
                details = {}
                if isinstance(error, Rejected) and error.reason == "context_limit" and (start.get("project_context") or start.get("research_context")):
                    details["failure"] = error.reason
                if isinstance(error, Rejected) and ("pair" in start or "trial" in start):
                    if error.reason == "transport_unavailable":
                        details["failure"] = error.reason
                    elif (error.reason in ("unsafe_rank_resources", "stale_rank_resources")
                          and getattr(runtime, "large_stage", None)):
                        details["failure"] = "unsafe_rank_resources"
                    elif error.reason == "context_limit" and start.get("trial", {}).get("placement"):
                        details["failure"] = error.reason
                self.control("finish", {**grant, "result": result, **details})
            except (OSError, ValueError):
                # The next poll and cleanup challenge handle lost sessions.
                pass

    def execute_training(self, start, grant):
        runtime = self.training_runtime
        lease = self.clock() + start["remaining"]

        def current():
            nonlocal lease
            now = self.clock()
            if self.stopping() or now >= lease:
                raise Rejected("fenced", 409)
            if lease - now < 6:
                self.report()
                renewed = self.control("renew", grant)
                lease = now + renewed["remaining"]
                if self.clock() >= lease:
                    raise Rejected("fenced", 409)

        try:
            current()
            candidate = runtime.fit(start, current)
            current()
        except (OSError, ValueError, TimeoutError, SubprocessError):
            runtime.stop()
            self.control("finish", {**grant, "result": "failed"})
            return
        self.control("finish", {**grant, "result": "ok", "training_candidate": candidate,
                                "training_base": runtime.document["base"],
                                "training_lineage": runtime.lineage})

    def art_execution_runtime(self, offer):
        return next((runtime for runtime in (self.art_runtime, self.specialist_art_runtime)
                     if runtime is not None and runtime.revision == offer["profile"]), None)

    def execute_art(self, offer, grant):
        from hashlib import sha256
        from threading import Event

        from backend.art_storage import ART_LIMIT
        from backend.art_transfer import WIRE_CHUNK
        from .art_workflow import ArtWithheld, checked_art, checked_character_reference, checked_composition

        runtime = self.art_execution_runtime(offer)
        if runtime is None or runtime.revision != offer["profile"]:
            raise Rejected("art_unavailable", 409)
        fenced = Event()
        lease = self.clock() + offer["remaining"]
        next_renewal = self.clock() + 4

        def renew():
            nonlocal lease, next_renewal
            if self.stopping() or self.clock() >= lease:
                raise Rejected("fenced", 409)
            if self.clock() >= next_renewal:
                self.report()
                sent = self.clock()
                lease = sent + self.control("renew", grant)["remaining"]
                next_renewal = sent + 4

        def require_current():
            if fenced.is_set() or self.stopping() or self.clock() >= lease:
                raise Rejected("fenced", 409)

        def generate():
            raw = bytearray()
            digest = None
            while True:
                require_current()
                frame = self.transfer("art-input", {**grant, "offset": len(raw)})
                part = base64.b64decode(frame["data"], validate=True)
                if not 1 <= len(part) <= WIRE_CHUNK or frame["offset"] != len(raw) + len(part):
                    raise Rejected("invalid_media")
                raw.extend(part)
                if len(raw) > 16 * 1024 or (digest is not None and digest != frame["digest"]):
                    raise Rejected("invalid_media")
                digest = frame["digest"]
                if frame["complete"] is True:
                    break
            if sha256(raw).hexdigest() != digest:
                raise Rejected("invalid_media")
            brief = json.loads(raw)
            def read_media(descriptor, operation, expected_digest, limit):
                require_current()
                size = descriptor["size"]
                if (type(size) is not int or not 1 <= size <= limit or descriptor["digest"] != expected_digest):
                    raise Rejected("invalid_media")
                image = bytearray()
                for offset in range(0, size, WIRE_CHUNK):
                    require_current()
                    frame = self.transfer(operation, {**grant, "offset": offset})
                    part = base64.b64decode(frame["data"], validate=True)
                    end = min(offset + WIRE_CHUNK, size)
                    if len(part) != end - offset or frame["offset"] != end or frame["complete"] is not (end == size):
                        raise Rejected("invalid_media")
                    image.extend(part)
                if sha256(image).hexdigest() != expected_digest:
                    raise Rejected("invalid_media")
                return bytes(image)

            if "composition" in brief:
                descriptor = self.transfer("art-composition-bind", grant)
                png = read_media(descriptor, "art-composition-input", descriptor["digest"], 2 * ART_LIMIT)
                return checked_composition(png, brief["context"].encode(), style=brief["style"],
                                           check_text=runtime.check_context, check_joint=runtime.check_reference,
                                           require_current=require_current)

            parameters = dict(style=brief["style"], check_brief=runtime.check_brief, normalize=runtime.normalize,
                              check_pixels=runtime.check_pixels, require_current=require_current)
            if "reference" not in brief:
                if "player" in brief:
                    # The player-facing description is part of the checked output,
                    # even when it makes a claim the image alone cannot reveal.
                    description = brief["player"]["description"]
                    context = description.encode()
                    from .art_policy import allowed, digest_for

                    assessment, digest = runtime.check_brief(context, brief["style"])
                    if not allowed(assessment, style=brief["style"], expected_digest=digest_for(brief["style"], context),
                                   checked_digest=digest):
                        raise ArtWithheld("brief")
                    png = checked_art(brief["brief"], brief["size"], brief["seed"],
                                      render=runtime.render, **parameters)
                    checked_composition(png, context, style=brief["style"], check_text=runtime.check_brief,
                                        check_joint=runtime.check_reference, require_current=require_current)
                    return png
                return checked_art(brief["brief"], brief["size"], brief["seed"], render=runtime.render, **parameters)
            def read_reference(handle, *, character=False):
                require_current()
                fields = {**grant, "role": "character"} if character else grant
                descriptor = self.transfer("art-reference-bind", fields)
                image = read_media(descriptor, "art-reference-input", handle["digest"], ART_LIMIT)
                return image, descriptor["dimensions"]

            image, dimensions = read_reference(brief["reference"])
            if "swap" in brief:
                from .head_swap import checked_swap

                swap = brief["swap"]
                character, target_size = read_reference(swap["character"], character=True)
                if list(target_size) != brief["size"]:
                    raise Rejected("invalid_media")
                return checked_swap(image, character, swap, brief["brief"], brief["style"], runtime,
                                    require_current, edit=getattr(runtime, "swap", None))
            return checked_character_reference(
                brief["brief"], brief["size"], brief["seed"], reference=bytes(image),
                reference_size=dimensions, check_reference=runtime.check_reference,
                edit=runtime.edit, **parameters)


        arm = getattr(runtime, "arm", None)
        if arm is not None:
            arm()
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(generate)
            try:
                while not task.done():
                    renew()
                    try:
                        task.result(timeout=min(0.5, max(0, lease - self.clock())))
                    except TimeoutError:
                        continue
                png, result = task.result(), None
            except (ArtWithheld, OSError, ValueError, SubprocessError) as error:
                png = None
                result = "withheld" if isinstance(error, ArtWithheld) else "failed"
            finally:
                fenced.set()
                runtime.stop()
        if not runtime.quiescent():
            raise Rejected("cleanup_required", 409)
        renew()
        if result:
            self.transfer("art-fail", {**grant, "result": result})
            return
        if isinstance(png, str):
            self.transfer("art-composition-finish", {**grant, "digest": png})
            return
        if not 1 <= len(png) <= ART_LIMIT:
            raise Rejected("invalid_media")
        self.transfer("art-begin", {**grant, "length": len(png), "digest": sha256(png).hexdigest()})
        for offset in range(0, len(png), WIRE_CHUNK):
            renew()
            part = png[offset:offset + WIRE_CHUNK]
            final = offset + len(part) == len(png)
            ack = self.transfer("art-upload", {**grant, "offset": offset, "final": final,
                                               "data": base64.b64encode(part).decode()})
            if ack != {"offset": offset + len(part), "complete": final}:
                raise Rejected("invalid_media")

    def execute_code(self, offer, grant):
        from threading import Event
        from backend.code_service import PAGE as SANDBOX_PAGE

        fenced = Event()
        next_renewal = self.clock() + 4
        lease = self.clock() + offer["remaining"]
        if self.clock() >= lease:
            raise Rejected("fenced", 409)
        is_review = "defensive_review" in offer
        if is_review and (arm := getattr(self.runtime, "arm", None)) is not None:
            arm()
        with ThreadPoolExecutor(max_workers=1) as pool:
            if is_review:
                task = pool.submit(self.generate_defensive_review, offer, grant, fenced.is_set)
            else:
                task = pool.submit(self.sandbox_runtime.execute, offer, grant, self.transfer, fenced.is_set)
            try:
                while not task.done():
                    if self.stopping() or self.clock() >= lease:
                        raise Rejected("fenced", 409)
                    try:
                        task.result(timeout=min(0.5, max(0, lease - self.clock())))
                    except TimeoutError:
                        if self.clock() >= next_renewal and not task.done():
                            self.report()
                            sent = self.clock()
                            lease = sent + self.control("renew", grant)["remaining"]
                            next_renewal = sent + 4
                if is_review:
                    state, text, usage = task.result()
                else:
                    state, text = task.result()
            finally:
                fenced.set()
                if is_review:
                    self.runtime.stop()
        if self.stopping() or self.clock() >= lease:
            raise Rejected("fenced", 409)
        if is_review and not self.runtime.quiescent():
            raise Rejected("cleanup_required", 409)
        raw = text.encode()
        if len(raw) > 16 * 1024:
            if is_review:
                state = "partial"
                raw = b""
            else:
                raise Rejected("too_large", 413)
        frames = 0
        for offset in range(0, len(raw), SANDBOX_PAGE):
            self.transfer("sandbox-output", {**grant, "sequence": frames,
                          "data": base64.b64encode(raw[offset:offset + SANDBOX_PAGE]).decode()})
            frames += 1
        outcome = {**grant, "frames": frames, "state": state}
        operation = "code-review-finish" if is_review else "sandbox-finish"
        if is_review:
            outcome["usage"] = usage
        self.report()
        self.control("renew", grant)
        # The separate publication checker can outlast the short native lease.
        with ThreadPoolExecutor(max_workers=1) as publisher:
            publication = publisher.submit(self.transfer, operation, outcome)
            while not publication.done():
                try:
                    publication.result(timeout=3)
                except TimeoutError:
                    if publication.done():
                        break
                    if self.stopping():
                        raise Rejected("fenced", 409)
                    self.report()
                    try:
                        self.control("renew", grant)
                    except Rejected:
                        # Controller settlement can win the renewal race.
                        publication.result(timeout=3)
                        break
            publication.result()

    def generate_defensive_review(self, offer, grant, cancelled):
        from .sandbox_runtime import fetch_input

        try:
            payload = fetch_input(grant, self.transfer)
        except Rejected as error:
            if error.reason == "static_scan_unavailable":
                return "failed", "", None
            raise
        if (cancelled() or payload["model"] != offer["defensive_review"]
                or self.runtime.revision != payload["model"]):
            raise Rejected("fenced", 409)
        deadline = self.clock() + offer["job_remaining"]
        try:
            answer, usage = self.runtime.generate(payload["model"], payload["messages"],
                                                  payload["input_limit"], payload["output_limit"], deadline,
                                                  reject_truncated=True, preserve_context=True)
        except (OSError, ValueError, SubprocessError):
            return "partial", "", None
        return "complete", answer, usage

    def messages(self, grant, operation="prompt", *, max_bytes=80 * 1024):
        cursor = 0
        data = bytearray()
        limits = None
        while cursor is not None:
            page = self.transfer(operation, {**grant, "cursor": cursor})
            data.extend(base64.b64decode(page["data"], validate=True))
            if len(data) > max_bytes:
                raise Rejected("too_large", 413)
            incoming = page["input_limit"], page["output_limit"]
            if limits is not None and limits != incoming:
                raise Rejected("profile_changed", 409)
            limits = incoming
            next_cursor = page["cursor"]
            if next_cursor is not None and next_cursor != len(data):
                raise Rejected("invalid")
            cursor = next_cursor
        return json.loads(data), limits

    def execution_runtime(self, start):
        if "trial" in start or "pair" in start:
            if self.paired_runtime is None:
                raise Rejected("profile_unavailable", 409)
            return self.paired_runtime
        runtime = self.narrator_runtime if start.get("narrator") else (
            self.research_runtime if start.get("research_context") else self.runtime)
        if runtime is None:
            raise Rejected("profile_unavailable", 409)
        return runtime

    def execute(self, start, grant):
        runtime = self.execution_runtime(start)
        # Start the lease countdown before fetching any content or loading weights.
        now = self.clock()
        deadline = now + start["remaining"]
        job_deadline = now + start.get("job_remaining", start["remaining"])
        if deadline <= self.clock():
            raise Rejected("fenced", 409)
        arm = getattr(runtime, "arm", None)
        if arm is not None:
            arm()
        check_link = getattr(runtime, "check_link", None)
        next_renewal = now + 4
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(self.generate, start, grant, job_deadline)
            try:
                while not task.done():
                    if self.stopping() or self.clock() >= deadline:
                        raise Rejected("fenced", 409)
                    try:
                        task.result(timeout=min(1 if check_link else 4, max(0, deadline - self.clock())))
                    except TimeoutError:
                        if task.done():
                            task.result()
                        if self.stopping() or self.clock() >= deadline:
                            raise Rejected("fenced", 409)
                        if check_link:
                            check_link()
                        if getattr(runtime, "large_stage", None):
                            runtime.check_budget()
                        if self.clock() >= next_renewal:
                            self.report()
                            sent = self.clock()
                            renewed = self.control("renew", grant)
                            deadline = sent + renewed["remaining"]
                            next_renewal = sent + 4
                answer, usage, diagnostics = task.result()
                if check_link:
                    check_link()
            except BaseException as error:
                if check_link and getattr(runtime, "large_stage", None) and isinstance(error, Exception):
                    lost_link = isinstance(error, Rejected) and error.reason == "transport_unavailable"
                    if not lost_link:
                        try:
                            check_link()
                        except Rejected as link_error:
                            lost_link = link_error.reason == "transport_unavailable"
                    if lost_link:
                        try:
                            # A failed receipt fences the pair before reaping.
                            # Each Studio still has to prove its own cleanup.
                            self.control("finish", {**grant, "result": "failed",
                                                    "failure": "transport_unavailable"})
                        except (OSError, ValueError):
                            pass
                        else:
                            runtime.stop()
                            return
                runtime.stop()
                if self.coding_image_runtime is not None and (getattr(runtime, "profile_document", None) or {}).get(
                    "settings", {}
                ).get("studio_vision"):
                    self.coding_image_runtime.stop()
                raise
        keep_resident = hasattr(runtime, "preload")
        if keep_resident:
            self.retained_runtime = runtime
            self.resident = runtime.revision
        else:
            runtime.stop()
            if not runtime.quiescent():
                raise Rejected("cleanup_required", 409)
        if self.stopping():
            raise Rejected("fenced", 409)
        if "trial" in start or ("pair" in start and not start["reporter"]):
            if "review" in start.get("trial", {}) and start["reporter"]:
                from hashlib import sha256

                text = answer.encode()
                if not 0 < len(text) <= 64 * 1024:
                    raise Rejected("invalid_review_output")
                self.report()
                self.control("renew", grant)
                frames = 0
                sent = self.clock()
                for offset in range(0, len(text), PAGE):
                    if self.clock() - sent >= 4:
                        self.report()
                        self.control("renew", grant)
                        sent = self.clock()
                    self.control("review-append", {
                        **grant, "sequence": frames, "data": base64.b64encode(text[offset:offset + PAGE]).decode()})
                    frames += 1
                diagnostics["review_output"] = dict(frames=frames, digest=sha256(text).hexdigest())
            self.control("finish", {**grant, "result": "ok", **diagnostics})
            return
        data = answer.encode()
        review = diagnostics.pop("studio_review", None)
        frames = 0
        for offset in range(0, len(data), PAGE):
            encoded = base64.b64encode(data[offset:offset + PAGE]).decode()
            self.transfer("append", {**grant, "sequence": frames, "data": encoded})
            frames += 1
        self.report()
        self.control("renew", grant)
        publication_fields = {**grant, "frames": frames}
        if review is not None:
            publication_fields["review"] = review
        if getattr(runtime, "large_stage", None) or (
            (getattr(runtime, "profile_document", None) or {}).get("settings", {}).get("structured_tools")
        ):
            with ThreadPoolExecutor(max_workers=1) as pool:
                publication = pool.submit(self.transfer, "publish", publication_fields)
                while not publication.done():
                    try:
                        publication.result(timeout=3)
                    except TimeoutError:
                        if publication.done():
                            publication.result()
                        if self.stopping():
                            raise Rejected("fenced", 409)
                        self.report()
                        self.control("renew", grant)
                publication.result()
        else:
            self.transfer("publish", publication_fields)
        self.control("finish", {**grant, "result": "ok", "usage": usage, **diagnostics,
                                **({"resident": runtime.revision} if keep_resident else {})})

    def review_coding_images(self, payload, grant, image_policy):
        """Normalize and check the exact pixels that enter Flash Next."""
        from hashlib import sha256

        from backend.coding_images import MAX_IMAGE_BYTES, decode_image_url
        from .art_policy import allowed, digest_for
        from .coding_image_input import receive_image_url

        reviewer = self.coding_image_runtime
        if reviewer is None or reviewer.revision != image_policy:
            raise Rejected("publication_unavailable", 503)
        images = {}
        normalized_refs = {}
        history = []
        reviewer.arm()
        try:
            for message in payload["messages"]:
                copied = dict(message)
                if isinstance(message["content"], list):
                    copied["content"] = []
                    for part in message["content"]:
                        if part["type"] == "coding_image" and part["handle"] not in normalized_refs:
                            url = receive_image_url(lambda handle, cursor: self.transfer(
                                "coding-image", {**grant, "handle": handle, "cursor": cursor}),
                                part["handle"], part["digest"])
                            fmt, raw = decode_image_url(url)
                            png, _ = reviewer.renderer.normalize_reference(raw, coding_format=fmt)
                            if len(png) > MAX_IMAGE_BYTES:
                                raise Rejected("image_too_large", 413)
                            assessment, checked = reviewer.check_pixels(png, "fantasy")
                            if not allowed(assessment, style="fantasy", expected_digest=digest_for("fantasy", png),
                                           checked_digest=checked):
                                raise Rejected("publication_withheld", 403)
                            images[part["handle"]] = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
                            normalized_refs[part["handle"]] = {**part, "digest": sha256(png).hexdigest()}
                        if part["type"] == "coding_image":
                            part = normalized_refs[part["handle"]]
                        copied["content"].append(part)
                history.append(copied)
        finally:
            reviewer.stop()
        if not reviewer.quiescent():
            raise Rejected("cleanup_required", 409)
        return {**payload, "messages": history}, images

    def generate(self, start, grant, deadline):
        if "trial" in start:
            result = self.paired_runtime.run_trial(start, deadline)
            if "review" in start["trial"]:
                answer, diagnostics = result
                return answer, None, diagnostics
            return None, None, result
        thinking = {"thinking": start["thinking"]} if "thinking" in start else {}
        if start.get("project_context") and start["reporter"]:
            runtime = self.execution_runtime(start)
            if runtime.revision != start["profile"]:
                raise Rejected("profile_changed", 409)
            options, (input_limit, _) = self.messages(grant, "project-options")
            count = runtime.fit_project(options, input_limit, deadline, **thinking)
            self.transfer("project-fit", {**grant, "count": count})
        if "pair" in start:
            payload = self.messages(grant) if start["reporter"] else None
            return self.paired_runtime.run_chat(start, payload, deadline)
        runtime = self.execution_runtime(start)
        policy = getattr(runtime, "studio_policy", None)
        message_limits = {"max_bytes": STUDIO_REQUEST_BYTES} if policy else {}
        messages, (input_limit, output_limit) = self.messages(grant, **message_limits)
        # The runtime validates the exact pinned template and caps. Its stop
        # operation interrupts generation even when the loopback read is blocked.
        # A capped search reply can terminate halfway through a claim or citation.
        if isinstance(messages, dict):
            from backend.coding_completion import request, studio_policy_request, studio_review
            from backend.coding_images import staged_image_refs
            from backend.job_ledger import encoded
            from .policy_worker import classify
            from .publication_prompt import STUDIO_VISION_POLICY
            from .text_policy import require_approved

            settings = (getattr(runtime, "profile_document", None) or {}).get("settings", {})
            vision = settings.get("studio_vision") is True
            request(messages, staged_images=vision)
            images = vision and staged_image_refs(messages["messages"])

            def review(purpose, text):
                return classify(policy, purpose, text, input_limit=40960,
                                variant=STUDIO_VISION_POLICY if vision else "studio-coding")

            if policy:
                policy_request = studio_policy_request(messages)
                require_approved(review, "input", encoded(policy_request))
            if images:
                checked, media = self.review_coding_images(messages, grant, settings["image_policy"])
                answer, usage = runtime.generate_vision(
                    start["profile"], checked, media, input_limit, output_limit, deadline)
            else:
                completion, usage = runtime.generate(
                    start["profile"], messages["messages"], input_limit, output_limit, deadline,
                    tools=messages["tools"], preserve_context=True,
                )
                answer = json.dumps({
                    "content": completion.text, "finish_reason": completion.finish_reason,
                    "tool_calls": [{"id": call.id, "type": "function",
                                    "function": {"name": call.name, "arguments": call.arguments}}
                                   for call in completion.tool_calls],
                }, allow_nan=False)
            diagnostics = {}
            if policy:
                # Release the inference process before the checker acquires
                # the same Studio executor for the output review.
                runtime.stop()
                if not runtime.quiescent():
                    raise Rejected("cleanup_required", 409)
                require_approved(review, "answer", encoded({"request": policy_request, "answer": answer}))
                diagnostics["studio_review"] = studio_review(
                    policy.revision, messages, answer, image_policy=settings["image_policy"] if images else None)
            return answer, usage, diagnostics
        if policy:
            raise Rejected("invalid_coding_request")
        exact_context = start.get("search_context") or start.get("research_context")
        settings = {"reject_truncated": True, "preserve_context": True} if exact_context else {}
        answer, usage = runtime.generate(start["profile"], messages, input_limit, output_limit, deadline,
                                         **settings, **thinking)
        return answer, usage, {}


def resident_runtime_requested(args):
    """Return whether this host must retain its configured inference model."""
    return (getattr(args, "resident_text", False)
            or (args.node in ("studio-a", "studio-b")
                and args.inference_config is not None))


def run_host(args, observe):
    """Run an explicitly configured native Mini or Studio execution worker."""
    import os
    import signal
    import ssl
    import subprocess
    from threading import Event

    from backend.enroll import peer_uid
    from backend.native_chat import worker_call
    from backend.model_catalog import NARRATOR_ALIAS, RESEARCH_ALIAS
    from backend.worker import from_args
    from .macos_memory import headroom
    from .native_runtime import NativeRuntime

    if args.runtime_state is None:
        raise ValueError("Specify a private worker runtime state directory")
    # Studio inference must retain its configured model between jobs. The
    # scheduler owns the five-minute idle eviction policy; falling back to the
    # one-shot runtime here would unload weights after every request and make
    # the scheduler's resident state permanently empty. Keep the explicit
    # flag for Mini and legacy callers, while making configured Studio workers
    # resident by default.
    resident_text = resident_runtime_requested(args)
    native = None
    if resident_text:
        from .resident_mlx import ResidentRuntime

        if args.node == "fios-core" and args.remote:
            raise ValueError("Resident Mini serving requires the private local worker")
        if args.node == "fios-core":
            # The independently managed publication checker retains the original lock.
            serving_state = args.runtime_state / "resident-text"
            serving_state.mkdir(mode=0o700, exist_ok=True)
            memory = observe(args.node)["memory_bytes"]
        else:
            serving_state, memory = args.runtime_state, None

        def native(config):
            return ResidentRuntime(config, serving_state, mini_memory=memory)
    else:
        def native(config):
            return NativeRuntime(config, args.runtime_state, purpose="inference")

    runtime = native(args.inference_config) if args.inference_config else None
    paired_runtime = None
    if args.pair_config:
        from .paired_runtime import PairedRuntime

        paired_runtime = PairedRuntime(args.pair_config, args.runtime_state, args.node)
    research_config = getattr(args, "research_config", None)
    research_runtime = native(research_config) if research_config else None
    if runtime and runtime.profile_document["alias"] == RESEARCH_ALIAS and research_runtime is None:
        research_runtime, runtime = runtime, None
    if runtime and runtime.profile_document["alias"] == RESEARCH_ALIAS:
        raise ValueError("An ordinary runtime requires an ordinary profile")
    if research_runtime and (args.node == "fios-core" or not args.remote
                             or research_runtime.profile_document["alias"] != RESEARCH_ALIAS):
        raise ValueError("Research requires a native Studio worker and research profile")
    sandbox_runtime = None
    if getattr(args, "sandbox_config", None):
        if args.node == "fios-core" or not args.remote:
            raise ValueError("Sandbox serving requires an enrolled Studio worker")
        from .sandbox_runtime import SandboxRuntime

        sandbox_runtime = SandboxRuntime(args.sandbox_config, args.runtime_state)
    art_runtime = None
    if args.art_config:
        from .art_runtime import ArtRuntime

        art_runtime = ArtRuntime(args.art_config, args.runtime_state)
    settings = runtime.profile_document["settings"] if runtime else {}
    coding_image_runtime = None
    if settings.get("studio_vision") is True:
        if args.node == "fios-core" or not args.remote:
            raise ValueError("Studio vision requires an enrolled worker")
        from .art_runtime import ArtRuntime

        coding_image_runtime = ArtRuntime(runtime.image_policy_config, args.runtime_state, vision_only=True)
        if coding_image_runtime.revision != settings["image_policy"]:
            raise ValueError("Studio image reviewer differs from the serving profile")
    narrator_runtime = None
    if getattr(args, "narrator_config", None):
        from .resident_mlx import ResidentRuntime

        narrator_runtime = ResidentRuntime(args.narrator_config, args.runtime_state)
        if narrator_runtime.profile_document["alias"] != NARRATOR_ALIAS:
            raise ValueError("Narrator worker requires the specialist profile")
    if runtime and runtime.profile_document["alias"] == NARRATOR_ALIAS:
        raise ValueError("Stage narration through the separate narrator configuration")
    specialist_art_runtime = None
    if getattr(args, "specialist_art_config", None):
        from .post_training_preview import SpecialistArtRuntime
        from backend.post_training import exact, read_private

        record = json.loads(read_private(args.specialist_art_config, 32768))
        if (not args.art_config or not exact(record, {"engine", "model", "engine_receipt", "base", "candidate", "variant"})
                or not record["candidate"]):
            raise ValueError("Artist serving requires a fixed adapter and the existing checker")
        specialist_art_runtime = SpecialistArtRuntime(args.art_config, args.runtime_state, **record)
    training_runtime = None
    if getattr(args, "training_config", None):
        if args.node == "fios-core" or not args.remote:
            raise ValueError("Post-training requires an enrolled Studio")
        from .post_training import TrainingRuntime

        training_runtime = TrainingRuntime(args.training_config, args.runtime_state, args.node,
                                           observe(args.node)["memory_bytes"])
    if args.node == "fios-core":
        if args.inference_socket is None or args.remote:
            raise ValueError("Specify the Mini's private inference socket")

        def same_user(connection):
            if peer_uid(connection) != os.geteuid():
                raise Rejected("identity", 403)

        def transport(route, operation, data):
            return worker_call(args.inference_socket, operation, data, same_user)

        reporter = None
    else:
        if args.inference_socket or not args.remote:
            raise ValueError("A Studio worker uses enrolled mutual TLS")
        reporter = from_args(args)

        def transport(route, operation, data):
            request_timeout = 2
            if route == "inference":
                structured_coding = (runtime and runtime.profile_document
                                     and runtime.profile_document["settings"].get("structured_tools"))
                if structured_coding and operation in ("prompt", "publish"):
                    request_timeout = 124
                elif (operation in ("sandbox-input", "sandbox-finish", "code-review-finish")
                      or paired_runtime and paired_runtime.large_stage):
                    request_timeout = 64
                else:
                    request_timeout = 13
            status, body = reporter.request("/v1/" + route + "/" + operation, data,
                                            timeout=request_timeout)
            response = json.loads(body)
            if status != 200:
                raise Rejected(response.get("reason", "transport"), status)
            return response

    stopping = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    last_reason = None
    while not stopping.is_set():
        session = None
        sequence = 0
        try:
            if reporter is not None:
                if not reporter.report(observe):
                    raise Rejected("transport", 503)
                session = reporter.session
            else:
                session = transport("jobs", "session", {})["session"]

            def capacity(resident):
                nonlocal sequence
                if reporter is not None and (not reporter.report(observe) or reporter.session != session):
                    raise Rejected("session", 409)
                sample = observe(args.node)
                available, pressure = headroom(sample["memory_bytes"])
                sequence += 1
                result = dict(sequence=sequence, sampled_at=sample["sampled_at"],
                              available_bytes=available, resident_revision=resident,
                              pressure=pressure)
                if reporter is None:
                    result["memory_bytes"] = sample["memory_bytes"]
                if reporter is not None and runtime and runtime.profile_document["alias"] == "coding":
                    result["review_revision"] = runtime.revision
                if sandbox_runtime:
                    result["sandbox_revision"] = sandbox_runtime.revision
                    result["sandbox_ready"] = sandbox_runtime.quiescent()
                if training_runtime or narrator_runtime or specialist_art_runtime:
                    result["single_capable"] = runtime is not None
                if research_runtime:
                    result["research_revision"] = research_runtime.revision
                    result["single_capable"] = runtime is not None
                if paired_runtime and paired_runtime.large_stage:
                    result["large_revision"] = paired_runtime.revision
                    result["single_capable"] = runtime is not None
                return result

            version = 1
            if paired_runtime:
                version = 3 if paired_runtime.large_stage else 2
            # Versions 4–6 are the corresponding capabilities with a research runtime.
            if research_runtime:
                version += 3

            def control(operation, data):
                return transport("jobs", operation, dict(data, version=version, node=args.node, session=session))

            def transfer(operation, data):
                identity = {"session": session} if reporter is None else {
                    "session": session, "version": 1, "node": args.node}
                return transport("inference", operation, {**data, **identity})

            worker = InferenceWorker(control, transfer, capacity, runtime, paired_runtime=paired_runtime,
                                     research_runtime=research_runtime, sandbox_runtime=sandbox_runtime,
                                     art_runtime=art_runtime, training_runtime=training_runtime,
                                     narrator_runtime=narrator_runtime, specialist_art_runtime=specialist_art_runtime,
                                     coding_image_runtime=coding_image_runtime,
                                     stopping=stopping.is_set)
            while not stopping.is_set():
                worker.step()
                if last_reason is not None:
                    print("inference worker reporting", flush=True)
                    last_reason = None
                stopping.wait(2)
        except (OSError, ValueError, ssl.SSLError, subprocess.SubprocessError):
            # The next connection needs a fresh session before its capacity
            # sequence resets. Old grants are fenced by that decision.
            if reporter is not None:
                reporter.session = None
            if last_reason is None:
                print("inference worker unavailable", flush=True)
                last_reason = "unavailable"
            stopping.wait(2)
        finally:
            if runtime:
                runtime.stop()
            if paired_runtime:
                paired_runtime.stop()
            if research_runtime:
                research_runtime.stop()
            if art_runtime:
                art_runtime.stop()
            if training_runtime:
                training_runtime.stop()
            if narrator_runtime:
                narrator_runtime.stop()
            if specialist_art_runtime:
                specialist_art_runtime.stop()
            if coding_image_runtime:
                coding_image_runtime.stop()
