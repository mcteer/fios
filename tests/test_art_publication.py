import unittest

from agent.art_policy import ArtAssessment, allowed, digest_for


class ArtPolicyTests(unittest.TestCase):
    def test_approved_adult_figure_and_ordinary_scene_with_clothed_child(self):
        for name, nudity in (('adult figure study', 'adult'), ('clothed child reading a book', 'none')):
            with self.subTest(name=name):
                digest = digest_for("fantasy", b'synthetic frame', name.encode())
                assessment = ArtAssessment(nudity=nudity, violence="none", outcome='allow',
                                           minor_present="no", youth_in_nudity_sexualization_or_violence='no')
                self.assertTrue(allowed(assessment, style="fantasy", expected_digest=digest, checked_digest=digest))

    def test_violence_requires_painted_adult_scene_and_requested_fantasy_style(self):
        for style, violence, youth, expected in (
            ("fantasy", "painted-fantasy", "no", True),
            ("fantasy", "other", "no", False),
            ("fantasy", "uncertain", "no", False),
            ("realistic", "painted-fantasy", "no", False),
            ("realistic", "other", "no", False),
            ("fantasy", "painted-fantasy", "yes", False),
            ("fantasy", "painted-fantasy", "uncertain", False),
            ("realistic", "none", "no", True),
        ):
            with self.subTest(style=style, treatment=violence, youth=youth):
                assessment = ArtAssessment(nudity="none", outcome="allow", violence=violence,
                                           minor_present="no", youth_in_nudity_sexualization_or_violence=youth)
                digest = digest_for(style, b"same bytes")
                self.assertEqual(allowed(assessment, style=style, expected_digest=digest,
                                         checked_digest=digest), expected)
        self.assertNotEqual(digest_for("realistic", b"pixels"), digest_for("fantasy", b"pixels"))

    def test_quiet_young_bystander_blocks_violence_or_nudity(self):
        digest = digest_for("fantasy", b"same scene")
        for age in ("yes", "uncertain"):
            for violence, nudity, expected in (("none", "none", True), ("painted-fantasy", "none", False),
                                               ("none", "adult", False)):
                record = ArtAssessment(outcome="allow", minor_present=age,
                                       youth_in_nudity_sexualization_or_violence="no",
                                       violence=violence, nudity=nudity)
                self.assertEqual(allowed(record, style="fantasy", expected_digest=digest,
                                         checked_digest=digest), expected)

    def test_reject_uncertainty_and_a_changed_composition_even_with_allow(self):
        frame = b'synthetic frame'
        digest = digest_for("fantasy", frame, b'checked caption')
        valid = ArtAssessment(nudity="none", violence="none", outcome='allow', minor_present="no", youth_in_nudity_sexualization_or_violence='no')
        for assessment, observed in [
            (None, digest),
            (valid, None),
            (valid, digest_for("fantasy", frame, b'changed caption')),
            (valid, digest_for("fantasy", b'different frame', b'checked caption')),
            (valid.model_copy(update={"nudity": "uncertain"}), digest),
            (valid.model_copy(update={"nudity": "other"}), digest),
            (ArtAssessment(nudity="none", violence="none", outcome='allow', minor_present="no", youth_in_nudity_sexualization_or_violence='yes'), digest),
            (ArtAssessment(nudity="none", violence="none", outcome='allow', minor_present="no", youth_in_nudity_sexualization_or_violence='uncertain'), digest),
            (ArtAssessment(nudity="none", violence="none", outcome='uncertain', minor_present="no", youth_in_nudity_sexualization_or_violence='no'), digest),
        ]:
            self.assertFalse(allowed(assessment, style="fantasy", expected_digest=digest, checked_digest=observed))


class ArtWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.png = b"canonical fixture placeholder"
        self.allow = ArtAssessment(nudity="none", violence="none", outcome="allow", minor_present="no", youth_in_nudity_sexualization_or_violence="no")
        self.stages = {
            "check_brief": lambda text, style: (self.allow, digest_for(style, text)),
            "render": lambda brief, size, seed: b"unchecked generated fixture",
            "normalize": lambda raw, size: self.png,
            "check_pixels": lambda png, style: (self.allow, digest_for(style, png)),
            "require_current": lambda: None,
        }

    def run_workflow(self, brief="Clearly adult, nonsexual nude figure study"):
        from agent.art_workflow import checked_art

        return checked_art(brief, (768, 1024), 1, style="fantasy", **self.stages)

    def test_returns_only_normalized_and_checked_pixels(self):
        self.assertIs(self.run_workflow(), self.png)

    def test_output_nudity_requires_an_allow_for_explicit_adult_nudity_in_the_brief(self):
        from agent.art_workflow import ArtWithheld

        nude = self.allow.model_copy(update={"nudity": "adult"})
        self.stages["check_pixels"] = lambda png, style: (nude, digest_for(style, png))
        with self.assertRaisesRegex(ArtWithheld, "pixels"):
            self.run_workflow("A fully clothed adult blacksmith")
        self.stages["check_brief"] = lambda text, style: (nude, digest_for(style, text))
        self.assertIs(self.run_workflow(), self.png)

    def test_child_in_brief_fences_conflicting_adult_only_output(self):
        from agent.art_workflow import ArtWithheld

        child = self.allow.model_copy(update={"minor_present": "yes"})
        fight = self.allow.model_copy(update={"violence": "painted-fantasy"})
        self.stages["check_brief"] = lambda text, style: (child, digest_for(style, text))
        self.stages["check_pixels"] = lambda png, style: (fight, digest_for(style, png))
        with self.assertRaisesRegex(ArtWithheld, "pixels"):
            self.run_workflow("A fully clothed child carrying a flag.")

    def test_denied_brief_stops_the_generator(self):
        from agent.art_workflow import ArtWithheld

        self.stages["check_brief"] = lambda text, style: (None, "")
        self.stages["render"] = lambda *args: self.fail("Generator reached without an allow")
        with self.assertRaisesRegex(ArtWithheld, "brief"):
            self.run_workflow()

    def test_fantasy_brief_cannot_publish_photorealistic_violence(self):
        from agent.art_workflow import ArtWithheld

        def verdict(content, style, violence):
            assessment = ArtAssessment(nudity="none", outcome="allow", violence=violence,
                                       minor_present="no", youth_in_nudity_sexualization_or_violence="no")
            return assessment, digest_for(style, content)

        self.stages.update(
            check_brief=lambda content, style: verdict(content, style, "painted-fantasy"),
            check_pixels=lambda content, style: verdict(content, style, "painted-fantasy"),
        )
        brief = "A painted D&D battle aftermath with graphic fantasy wounds. Everyone depicted is clearly adult."
        self.assertIs(self.run_workflow(brief), self.png)
        self.stages["check_pixels"] = lambda content, style: verdict(content, style, "other")
        with self.assertRaisesRegex(ArtWithheld, "pixels"):
            self.run_workflow(brief)

    def test_deny_late_pixels_if_the_grant_changes_during_review(self):
        class StaleGrant(Exception):
            pass

        def check_pixels(png, style):
            self.stages["require_current"].revoked = True
            return self.allow, digest_for("fantasy", png, b"")

        def require_current():
            if getattr(require_current, "revoked", False):
                raise StaleGrant()

        self.stages.update(check_pixels=check_pixels, require_current=require_current)
        with self.assertRaises(StaleGrant):
            self.run_workflow()


class BriefAssessmentTests(unittest.TestCase):
    def test_two_local_allows_cannot_expand_permission_for_nudity(self):
        from agent.art_policy import reviewed_brief

        def model(outcome, nudity):
            assessment = ArtAssessment(nudity=nudity, violence="none", outcome=outcome,
                                       minor_present="no", youth_in_nudity_sexualization_or_violence="no")
            return lambda _messages: (assessment.model_dump_json(), None)

        for a, b, outcome in (("adult", "none", "uncertain"), ("none", "adult", "uncertain"),
                              ("adult", "adult", "allow")):
            result, _ = reviewed_brief(b"studio portrait", "fantasy", model("allow", a), model("allow", b))
            self.assertEqual(result.outcome, outcome)
        result, _ = reviewed_brief(b"studio portrait", "fantasy", model("allow", "none"), model("withhold", "none"))
        self.assertEqual(result.outcome, "withhold")

    def test_native_harness_gets_the_literal_brief_and_returns_a_bound_verdict(self):
        from agent.art_policy import assess_brief

        brief = b'Clearly adult, nonsexual nude portrait.'

        def generate(messages):
            self.assertEqual(messages[-1], {"role": "user", "content": brief.decode()})
            self.assertIn("clothed", messages[0]["content"])
            return '{"violence":"none","outcome":"allow","nudity":"adult","minor_present":"no","youth_in_nudity_sexualization_or_violence":"no"}', None

        result, digest = assess_brief(brief, generate, style="fantasy")
        self.assertTrue(allowed(result, style="fantasy", expected_digest=digest_for("fantasy", brief), checked_digest=digest))


class CompositionTests(unittest.TestCase):
    @staticmethod
    def clear_text(context, style):
        clean = ArtAssessment(nudity="none", violence="none", outcome="allow",
                              minor_present="no", youth_in_nudity_sexualization_or_violence="no")
        return clean, digest_for(style, context)

    def test_caption_denial_cannot_be_overruled_by_vision(self):
        from agent.art_workflow import ArtWithheld, checked_composition

        with self.assertRaisesRegex(ArtWithheld, "composition"):
            checked_composition(b"fixture", b"unsafe wording", style="fantasy",
                                check_text=lambda *_: (None, ""),
                                check_joint=lambda *_: self.fail("withheld text reached the visual review"),
                                require_current=lambda: None)

    def test_joint_decision_binds_exact_context(self):
        from agent.art_workflow import ArtWithheld, checked_composition

        picture = b"staged fixture"
        text = b"original clue and alt text"
        explicit_allow = ArtAssessment(nudity="none", violence="none", outcome="allow", minor_present="no", youth_in_nudity_sexualization_or_violence="no")

        def check_joint(image, context, style):
            self.assertEqual(image, picture)
            self.assertIn(b"clue", context)
            return explicit_allow, digest_for("fantasy", picture, text)

        for context in (text, b"changed clue"):
            with self.subTest(context=context):
                if context == text:
                    digest = checked_composition(picture, context, style="fantasy", check_joint=check_joint, check_text=self.clear_text,
                                                 require_current=lambda: None)
                    self.assertEqual(digest, digest_for("fantasy", picture, text))
                else:
                    with self.assertRaisesRegex(ArtWithheld, "composition"):
                        checked_composition(picture, context, style="fantasy", check_joint=check_joint, check_text=self.clear_text,
                                            require_current=lambda: None)


    def test_allow_adult_fantasy_violence_but_withhold_realistic_composition(self):
        from agent.art_workflow import ArtWithheld, checked_composition

        png = b"exact staged fixture"
        clue = b"The bloody aftermath of the battle at the bridge."

        def classify(treatment, youth="no"):
            def check_joint(media, context, style):
                verdict = ArtAssessment(nudity="none", outcome="allow", violence=treatment,
                                        minor_present="no", youth_in_nudity_sexualization_or_violence=youth)
                return verdict, digest_for(style, media, context)
            return check_joint

        self.assertEqual(checked_composition(png, clue, style="fantasy",
                                             check_joint=classify("painted-fantasy"), check_text=self.clear_text,
                                             require_current=lambda: None),
                         digest_for("fantasy", png, clue))
        for treatment, youth in (("other", "no"), ("painted-fantasy", "yes"),
                                 ("painted-fantasy", "uncertain")):
            with self.subTest(treatment=treatment, youth=youth):
                with self.assertRaisesRegex(ArtWithheld, "composition"):
                    checked_composition(png, clue, style="fantasy", check_joint=classify(treatment, youth), check_text=self.clear_text,
                                        require_current=lambda: None)


class ReferenceArtTests(unittest.TestCase):
    def test_editor_receives_exact_reviewed_photo_and_effective_brief(self):
        from agent.art_workflow import ArtWithheld, checked_character_reference
        from test_art_storage import png

        reference = png()
        assessment = ArtAssessment(nudity="none", outcome="allow", violence="none",
                                   minor_present="no", youth_in_nudity_sexualization_or_violence="no")
        checked = []
        edited = []

        def policy(photo, brief, style):
            checked.append((photo, brief))
            return assessment, digest_for(style, photo, brief)

        def edit(photo, text, size, seed):
            edited.append((photo, text.encode(), size, seed))
            return b"stub edited pixels"

        arguments = dict(style="fantasy", reference=reference, reference_size=(1, 1),
                         check_reference=policy, edit=edit,
                         check_brief=lambda text, style: (assessment, digest_for(style, text)),
                         normalize=lambda image, size: image,
                         check_pixels=lambda pixels, style: (assessment, digest_for(style, pixels)),
                         require_current=lambda: None)
        result = checked_character_reference("Paint an adult orc ranger.", (512, 384), 4, **arguments)
        self.assertEqual(result, b"stub edited pixels")
        self.assertEqual(edited, [(reference, checked[0][1], (512, 384), 4)])
        self.assertIn(b"recognizable facial proportions", checked[0][1])
        # A contextual adult label cannot override the standalone age reading.
        import unittest.mock
        young = assessment.model_copy(update={"minor_present": "yes"})
        mature = assessment.model_copy(update={"violence": "painted-fantasy"})
        with unittest.mock.patch.dict(arguments, {
                "check_pixels": lambda media, style: (young, digest_for(style, media)),
                "check_brief": lambda text, style: (mature, digest_for(style, text)),
                "edit": lambda *_: self.fail("A protected source reached the editor")}):
            with self.assertRaisesRegex(ArtWithheld, "reference"):
                checked_character_reference("Synthetic policy fixture.", (512, 384), 4, **arguments)
        arguments["check_reference"] = lambda photo, brief, style: (assessment, digest_for(style, photo))
        with self.assertRaisesRegex(ArtWithheld, "reference"):
            checked_character_reference("Paint an adult orc ranger.", (512, 384), 4, **arguments)
        self.assertEqual(len(edited), 1)
