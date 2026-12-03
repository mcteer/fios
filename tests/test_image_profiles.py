import json
from pathlib import Path
import unittest

from agent.campaign_art import dnd_scene, options, prepare_brief


class ArtProfileTests(unittest.TestCase):
    def test_fantasy_style_varies_detail_with_subject_and_distance(self):
        scene = prepare_brief("campaign", "fantasy", "1:1", "A full-length traveler.", [])["brief"]
        portrait = prepare_brief("campaign", "fantasy", "1:1", "A close-up portrait of an orc.", [])["brief"]
        self.assertIn("broader broken brushwork", scene)
        self.assertIn("visible bristle strokes", scene)
        self.assertIn("small broken pigment highlights", scene)
        self.assertIn("progressively softer distant forms", scene)
        self.assertIn("distinct buildings and landmarks readable in the middle distance", scene)
        self.assertIn("layered warm and cool tones", scene)
        self.assertIn("scenes with architecture", scene)
        self.assertIn("Reserve the strongest atmospheric haze for the far distance", scene)
        self.assertIn("eyes and mouth crisp", portrait)
        self.assertIn("broader visible brushwork", portrait)

    def test_full_body_half_orc_prompt_keeps_orc_facial_anatomy(self):
        prompt = prepare_brief(
            "campaign", "fantasy", "1:1", "A full-length half-orc traveler with a quarterstaff.", []
        )["brief"]
        for cue in ("prominent orc brow", "wide cheekbones", "broad squared lower jaw",
                    "olive-gray undertone", "in front of each base"):
            self.assertIn(cue, prompt)

    def test_orc_portraits_lead_with_complexion_and_keep_the_skin_under_the_tusks_continuous(self):
        for species in ("orc", "half-orc"):
            scene = f"A chest-up portrait of a {species} wearing a blue scarf."
            result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
            prompt = result["brief"]
            self.assertIn("slate-gray", result["subjects"][0]["palette"])
            self.assertLess(prompt.index("slate-gray"), prompt.index("lower tusks"))
            self.assertIn("unbroken skin", prompt)
            personal = dict(name="Ash", species=species, lineage="", palette="deep moss-green")
            overridden = prepare_brief("campaign", "fantasy", "1:1", scene, [personal])
            self.assertIn("deep moss-green", overridden["brief"])
            self.assertNotIn("slate-gray", overridden["brief"])

    def test_explicit_face_portrait_uses_visible_species_traits_and_clothing(self):
        for scene in ("A chest-up portrait of an orc innkeeper.", "A close frontal portrait of an orc painter.",
                      "An orc on a horse. Three-quarter view of his face."):
            with self.subTest(scene=scene):
                result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
                prompt = result["brief"]
                self.assertIn("lower lip", prompt)
                self.assertIn("collar", prompt)
                self.assertNotIn("rib cage over the pelvis", prompt)
                self.assertNotIn("Limbs:", prompt)
                self.assertIn("Limbs:", result["subjects"][0]["anatomy"])
        for scene in ("A full-length portrait of an orc.", "A close-up of an orc's hands.",
                      "An orc holds a close-up portrait on paper. Show him from head to toe."):
            with self.subTest(scene=scene):
                self.assertIn("Limbs:", prepare_brief("campaign", "fantasy", "1:1", scene, [])["brief"])
        explicit = [{"name": "Mara", "species": "half-orc", "lineage": "",
                     "palette": "warm aubergine", "appearance": "a silver eyebrow ring"}]
        prompt = prepare_brief("campaign", "realistic", "1:1", "Head-and-shoulders portrait.", explicit,
                               setting="steampunk")["brief"]
        for cue in ("warm aubergine", "silver eyebrow ring", "steampunk", "lower lip"):
            self.assertIn(cue, prompt.lower())
        portrait = prepare_brief("campaign", "fantasy", "1:1", "Head-and-shoulders portrait.",
                                 [dict(explicit[0], figure="adult-female", build="athletic")])
        self.assertIn("Adult female", portrait["brief"])
        self.assertIn("athletic", portrait["brief"])
        self.assertNotIn("Limbs:", portrait["brief"])

    def test_standalone_art_routes_recognizable_dnd_requests(self):
        self.assertTrue(dnd_scene("An Orc in armor"))
        self.assertTrue(dnd_scene("A Shadar‑kai with a greataxe"))
        self.assertTrue(dnd_scene("An empty street in Waterdeep"))
        self.assertTrue(dnd_scene("A dwarf holding a warhammer at the foundry"))
        self.assertTrue(dnd_scene("A gnome in chainmail"))
        self.assertFalse(dnd_scene("A gnome with a sigil on a garden pot"))
        self.assertFalse(dnd_scene("A medieval crossbow in a display cabinet"))
        self.assertFalse(dnd_scene("A winter forest and a red fox"))

    def test_steampunk_is_opt_in_from_plain_english(self):
        def prepare(text, **options):
            return prepare_brief("campaign", "fantasy", "1:1", text, [], **options)

        requested = prepare("A steampunk dwarf in half plate holding a light crossbow in Sharn.")
        self.assertEqual(requested["setting"], "steampunk")
        self.assertIn("riveted metal", requested["brief"])
        self.assertIn("fictional steampunk weapon", requested["brief"])
        self.assertIn("transverse bow across the front", requested["brief"])
        self.assertIn("cast-iron", requested["brief"])
        self.assertNotIn("Medieval fantasy setting", requested["brief"])
        self.assertEqual(prepare("An artisan repairing a clockwork toy.")["setting"], "medieval")
        self.assertEqual(prepare("A medieval smith without steampunk details.")["setting"], "medieval")
        self.assertEqual(prepare("A medieval market, not a steam-punk city.")["setting"], "medieval")
        self.assertEqual(prepare("A steam‑punk illustration of Waterdeep.")["setting"], "steampunk")
        self.assertEqual(prepare("A steampunk portrait.", setting="medieval")["setting"], "medieval")

    def test_edition_rosters_and_supplements(self):
        common = {'dragonborn', 'dwarf', 'elf', 'gnome', 'halfling', 'human', 'tiefling'}
        for edition, extras in [('5.1', {'half-elf', 'half-orc'}), ('5.2.1', {'goliath', 'orc'})]:
            with self.subTest(edition=edition):
                self.assertEqual(set(options(edition)['species']), common | extras)
                self.assertEqual(set(options(edition)['supplements']), {'shadar-kai', 'aasimar'})

    def test_frozen_art_review_covers_each_species_and_style_through_plain_prompts(self):
        dataset = Path(__file__).parent / "fixtures/campaign_art/visual_holdout.json"
        review = json.loads(dataset.read_bytes())
        catalog = options("campaign")
        expected = {(species, style) for species in catalog["species"] + catalog["supplements"]
                    for style in ("fantasy", "realistic")}
        self.assertCountEqual([(species, style) for species, style, _ in review["cases"]], expected)
        self.assertEqual(len(set(review["seeds"])), 2)
        for i, (species, style, prompt) in enumerate(review["cases"]):
            with self.subTest(species=species, style=style):
                ratio = review["ratios"][i % len(review["ratios"])]
                tier = review["tiers"][i % len(review["tiers"])]
                result = prepare_brief("campaign", style, ratio, prompt, [], resolution=tier)
                self.assertIn(species, [subject["species"] for subject in result["subjects"]])

    def test_subjects_resolve_separately_and_adult_figure_study_is_supported(self):
        result = prepare_brief('5.2.1', 'fantasy', '3:4', 'A nonsexual adult nude figure study.', [
            {'name': 'Mara', 'species': 'orc', 'lineage': '', 'palette': 'warm slate gray'},
            {'name': 'Ves', 'species': 'shadar-kai', 'lineage': '', 'palette': ''},
        ])
        self.assertEqual(result['size'], [768, 1024])
        self.assertIn('adult nude figure study', result['brief'])
        self.assertIn('lower canines', result['subjects'][0]['anatomy'])
        self.assertEqual(result['subjects'][0]['palette'], 'warm slate gray')
        self.assertIn('pale ash-gray', result['subjects'][1]['palette'].lower())
        self.assertIn('tapered', result['subjects'][1]['anatomy'])
        self.assertIn('solid pitch black', result['subjects'][1]['anatomy'])
        self.assertIn('without a visible iris, pupil or sclera', result['subjects'][1]['anatomy'])

    def test_appearance_override_stays_with_the_named_character(self):
        subjects = [dict(name="Mira", species="elf", lineage="", palette="", appearance="One silver eyebrow"),
                    dict(name="Vale", species="human", lineage="", palette="")]
        prepared = prepare_brief("5.2.1", "fantasy", "1:1", "Two adult clerks.", subjects)
        self.assertEqual(prepared["subjects"][0]["appearance"], "One silver eyebrow")
        self.assertNotIn("appearance", prepared["subjects"][1])
        self.assertIn("Individual features for Mira: One silver eyebrow", prepared["brief"])
        subjects[0]["appearance"] = "x" * 257
        with self.assertRaises(ValueError):
            prepare_brief("5.2.1", "fantasy", "1:1", "Two adult clerks.", subjects)

    def test_edition_and_variant_validation(self):
        data = {'name': 'Lark', 'species': 'elf', 'lineage': 'wood-elf', 'palette': ''}
        with self.assertRaises(ValueError):
            prepare_brief('5.1', 'realistic', '1:1', 'Portrait', [data])
        self.assertEqual(options('5.1')['lineages']['tiefling'], ['infernal'])
        self.assertEqual(set(options('5.2.1')['lineages']['tiefling']), {'abyssal', 'chthonic', 'infernal'})
        result = prepare_brief('5.2.1', 'realistic', '1:1', 'Portrait', [data])
        self.assertIn('copper', result['subjects'][0]['palette'].lower())
        with self.assertRaises(ValueError):
            prepare_brief('5.2.1', 'realistic', '1:1', 'Portrait', [dict(data, palette='\x00')])

    def test_resolved_prompts_include_distinct_body_landmarks_and_painted_style(self):
        choices = options('campaign')
        subjects = [dict(name=species, species=species, lineage='', palette='')
                    for species in choices['species'] + choices['supplements']]
        for subject in subjects:
            with self.subTest(species=subject['species']):
                result = prepare_brief('campaign', 'fantasy', '4:3', 'A full-length portrait', [subject])
                for region in ('Stature', 'Head', 'Torso', 'Limbs'):
                    self.assertIn(f'{region}:', result['brief'])
        result = prepare_brief('campaign', 'fantasy', '4:3', 'A halfling boy reading',
                               [subject for subject in subjects if subject['species'] == 'halfling'])
        for cue in ('moderate head size', 'rounded upper rim', 'short legs', 'human-sized furniture', 'brushwork',
                    'shins and ankles have smooth bare skin', 'modestly elongated forefoot', 'normal heel and moderate width',
                    'foot hair on the tops of the feet, below the ankles', 'heel to toe from the side'):
            self.assertIn(cue, result['brief'].lower())
        self.assertNotIn('leather shoes', result['brief'])
        self.assertNotIn('vulva', result['brief'])
        self.assertNotIn('pubic area', result['brief'])
        self.assertNotIn('scrotum', result['brief'])
        result = prepare_brief('campaign', 'realistic', '1:1', 'A Shadar-kai cartographer',
                               [subject for subject in subjects if subject['species'] == 'shadar-kai'])
        for cue in ('entire eyeballs', 'inner corner to outer corner', 'continuous matte black shape',
                    'pale ash-gray', 'face, ears, neck and hands'):
            self.assertIn(cue, result['brief'])
        self.assertNotIn('brushwork', result['brief'])

    def test_plain_text_shadar_kai_and_ravenloft_get_visual_cues(self):
        scene = ("A female Shadar-kai warrior dressed in half plate and holding a greataxe. "
                 "The city of Ravenloft is in the background.")
        result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
        self.assertEqual([person["species"] for person in result["subjects"]], ["shadar-kai"])
        self.assertIn("holding a greataxe with one broad axehead, cradled horizontally in both hands", result["brief"])
        self.assertIn("rounded metal end cap", result["brief"])
        self.assertIn("Deep scallops", result["brief"])
        self.assertNotIn("Village of Barovia", result["brief"])
        self.assertIn("Gothic", result["brief"])
        self.assertNotIn("city of Ravenloft", result["brief"])
        self.assertEqual(result["brief"].count("Castle Ravenloft"), 1)
        for landmark in ("needle-tipped round spire", "arched gate", "drawbridge"):
            self.assertIn(landmark, result["brief"])
        for cue in ("pitch black", "pale ash-gray", "tapered outer ears", "Castle Ravenloft", "ravine"):
            self.assertIn(cue, result["brief"])
        self.assertLess(result["brief"].index("pitch black"), result["brief"].index("brushwork"))

    def test_named_barovian_village_can_still_share_the_scene_with_the_castle(self):
        scene = "The Village of Barovia in daylight, with Castle Ravenloft on the cliff."
        result = prepare_brief("campaign", "fantasy", "4:3", scene, [])
        self.assertTrue(result["brief"].startswith(scene))
        self.assertIn("Setting cue for Village of Barovia:", result["brief"])
        self.assertIn("Setting cue for Castle Ravenloft:", result["brief"])

    def test_prompt_matches_distinct_species_and_named_cities(self):
        result = prepare_brief("campaign", "fantasy", "1:1",
                               "Two half-orcs and a dwarf walk from Waterdeep to Baldur’s Gate.", [])
        self.assertEqual([person["species"] for person in result["subjects"]], ["half-orc", "dwarf"])
        self.assertIn("Setting cue for Waterdeep:", result["brief"])
        self.assertIn("Setting cue for Baldur's Gate:", result["brief"])
        ordinary = prepare_brief("campaign", "fantasy", "1:1", "A stone door with a sigil carved into it.", [])
        self.assertNotIn("Setting cue", ordinary["brief"])
        extraplanar = prepare_brief("campaign", "fantasy", "1:1", "A street in Sigil.", [])
        self.assertIn("upside-down city roofs", extraplanar["brief"])
        self.assertIn("districts across the open central void", extraplanar["brief"])
        self.assertIn("separate silhouettes", extraplanar["brief"])

    def test_orc_profile_tusk_visibility_follows_the_view(self):
        for species in ("orc", "half-orc"):
            with self.subTest(species=species):
                scene = f"A full-length side profile of an {species} woman in Sigil."
                result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
                self.assertTrue(result["brief"].startswith(scene))
                anatomy = result["subjects"][0]["anatomy"]
                self.assertIn("one continuous near tusk", anatomy)
                self.assertIn("hide the far tusk", anatomy)

    def test_dragonborn_muzzle_is_compact_and_deep(self):
        scene = "A full-length dragonborn woman with a trident in Port Nyanzaru."
        result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
        anatomy = result["subjects"][0]["anatomy"]
        self.assertIn("compact draconic muzzle", anatomy)
        self.assertIn("blunt tip", anatomy)
        self.assertIn("hinged toothed jaw", anatomy)
        self.assertIn("shaded arcades on the stepped hills", result["brief"])

    def test_unoccupied_city_views_focus_on_architecture(self):
        view = prepare_brief("campaign", "fantasy", "16:9",
                             "An unoccupied landscape painting of Bral.", [])
        self.assertIn("asteroid", view["brief"])
        self.assertIn("Visible brushwork", view["brief"])
        self.assertNotIn("facial planes", view["brief"])
        self.assertNotIn("Default wardrobe", view["brief"])
        self.assertNotIn("rib cage", view["brief"])
        traveler = prepare_brief("campaign", "fantasy", "16:9",
                                 "A traveler overlooks the empty streets of the city of Tyr.", [])
        self.assertIn("ziggurat", traveler["brief"])
        self.assertIn("Default wardrobe", traveler["brief"])

    def test_plain_text_greataxe_is_grounded_as_a_distinct_prop(self):
        view = prepare_brief("campaign", "fantasy", "1:1",
                             "A Shadar-kai holding a great axe in half-plate at Castle Ravenloft.", [])
        self.assertIn("Weapon cue for Greataxe:", view["brief"])
        self.assertIn("mirror", view["brief"].lower())
        self.assertIn("butterfly", view["brief"])
        self.assertIn("shaped steel plates", view["brief"])
        self.assertIn("Setting cue for Castle Ravenloft:", view["brief"])
        self.assertNotIn("Weapon cue for Battleaxe:", view["brief"])

    def test_explicit_greataxe_pose_survives_the_equipment_default(self):
        for action in ("holding a greataxe overhead", "carrying a greataxe. Her right hand holds it upright",
                       "bearing a shield and holding a greataxe"):
            scene = f"A traveler {action}."
            result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
            self.assertTrue(result["brief"].startswith(scene))
            self.assertNotIn("cradled horizontally", result["brief"])

    def test_held_greataxe_followed_by_a_setting_uses_the_same_visual_default(self):
        scene = "A traveler carrying a great axe outside Castle Ravenloft."
        result = prepare_brief("campaign", "fantasy", "1:1", scene, [])
        self.assertIn("cradled horizontally in both hands outside Castle Ravenloft", result["brief"])

    def test_waterdeep_has_a_distinct_harbor_outline(self):
        view = prepare_brief("campaign", "fantasy", "16:9",
                             "An unoccupied landscape painting of Waterdeep.", [])
        for landmark in ("Mount Waterdeep", "curving rocky peninsula", "Walking Statues"):
            self.assertIn(landmark, view["brief"])

    def test_weapon_aliases_keep_compounds_and_skip_ambiguous_scenery(self):
        view = prepare_brief("campaign", "fantasy", "4:3",
                             "A halberd and hand crossbow on a rack in a club by a pond full of pike.", [])
        self.assertIn("Weapon cue for Halberd:", view["brief"])
        self.assertIn("Weapon cue for Hand Crossbow:", view["brief"])
        self.assertNotIn("Weapon cue for Pike:", view["brief"])
        self.assertNotIn("Weapon cue for Club:", view["brief"])
        view = prepare_brief("campaign", "fantasy", "1:1", "A guard carrying a pike.", [])
        self.assertIn("Weapon cue for Pike:", view["brief"])

    def test_both_srd_weapon_tables_resolve_visible_cues(self):
        weapons = (
            "Club", "Dagger", "Greatclub", "Handaxe", "Javelin", "Light Hammer", "Mace", "Quarterstaff",
            "Sickle", "Spear", "Dart", "Light Crossbow", "Shortbow", "Sling", "Battleaxe", "Flail", "Glaive",
            "Greataxe", "Greatsword", "Halberd", "Lance", "Longsword", "Maul", "Morningstar", "Pike", "Rapier",
            "Scimitar", "Shortsword", "Trident", "Warhammer", "War Pick", "Whip", "Blowgun", "Hand Crossbow",
            "Heavy Crossbow", "Longbow", "Net", "Musket", "Pistol",
        )
        for name in weapons:
            with self.subTest(name=name):
                view = prepare_brief("campaign", "fantasy", "1:1",
                                     f"A clothed adult holding a {name.lower()} at rest.", [])
                if name == "Greataxe":
                    self.assertIn("equal crescent wings", view["brief"])
                    self.assertNotIn("Weapon cue for", view["brief"])
                else:
                    self.assertIn(f"Weapon cue for {name}:", view["brief"])
                    self.assertEqual(view["brief"].count("Weapon cue for "), 1)

    def test_all_resolution_tiers_preserve_ratios_and_media_budget(self):
        from backend.art_storage import ART_LIMIT

        sizes = options('5.2.1')['resolutions']
        self.assertEqual(set(sizes), {'low', 'medium', 'high'})
        for ratio in ('1:1', '3:4', '4:3', '9:16', '16:9'):
            horizontal, vertical = map(int, ratio.split(':'))
            previous_area = 0
            for tier in ('low', 'medium', 'high'):
                with self.subTest(ratio=ratio, tier=tier):
                    width, height = sizes[tier][ratio]
                    self.assertEqual(width * vertical, height * horizontal)
                    self.assertEqual((width % 16, height % 16), (0, 0))
                    self.assertGreater(width * height, previous_area)
                    self.assertLessEqual((width * 3 + 1) * height + 8192, ART_LIMIT)
                    result = prepare_brief('5.2.1', 'fantasy', ratio, 'Portrait', [], resolution=tier)
                    self.assertEqual(result['size'], [width, height])
                    previous_area = width * height
        self.assertEqual(prepare_brief('5.2.1', 'fantasy', '16:9', 'Portrait', [])['size'], [1280, 720])
        with self.assertRaises(ValueError):
            prepare_brief('5.2.1', 'fantasy', '16:9', 'Portrait', [], resolution='arbitrary')

    def test_campaign_species_defaults_reach_the_named_character(self):
        for species in ("gnome", "dwarf", "halfling", "human", "aasimar", "elf", "goliath"):
            with self.subTest(species=species):
                result = prepare_brief("campaign", "fantasy", "3:4", f"A {species} potter in Sharn.", [])
                subject, = result["subjects"]
                self.assertEqual(subject["species"], species)
                anatomy = subject["anatomy"].lower().split("head:", 1)[1].split("torso:", 1)[0]
                if species == "halfling":
                    self.assertIn("mostly rounded upper rim ending in a subtle point", anatomy)
                    self.assertIn("keep the ear short", anatomy)
                elif species in {"dwarf", "human", "aasimar"}:
                    self.assertIn("rounded", anatomy)
                    self.assertNotIn("point", anatomy)
                    self.assertNotIn("taper", anatomy)
                elif species == "gnome":
                    self.assertIn("pointed ears", anatomy)
                elif species == "elf":
                    self.assertIn("tapering upward", anatomy)
                else:
                    self.assertIn("slate-gray", subject["palette"])
                    self.assertIn("charcoal", subject["palette"])
                self.assertIn(subject["palette"], result["brief"])

    def test_adult_halfling_prompt_uses_age_appropriate_landmarks(self):
        result = prepare_brief("campaign", "fantasy", "1:1", "A halfling woman at a market.", [])
        self.assertNotIn("child", result["brief"].lower())
        self.assertIn("proportioned to the person's age", result["subjects"][0]["anatomy"])

    def test_small_species_ear_profiles_stay_with_each_character(self):
        for edition, lineage in (("5.1", "rock-gnome"), ("5.2.1", "rock-gnome"), ("5.2.1", "forest-gnome")):
            subjects = [dict(name=name, species=species, lineage=family, palette="")
                        for name, species, family in (("Tal", "gnome", lineage), ("Bea", "halfling", ""),
                                                      ("Ren", "dwarf", ""))]
            with self.subTest(edition=edition, lineage=lineage):
                result = prepare_brief(edition, "realistic", "4:3", "Three friends share a meal.", subjects)
                for subject in result["subjects"]:
                    head = subject["anatomy"].lower().split("head:", 1)[1].split("torso:", 1)[0]
                    if subject["name"] == "Tal":
                        self.assertIn("pointed ears", head)
                    elif subject["name"] == "Bea":
                        self.assertIn("mostly rounded upper rim ending in a subtle point", head)
                    else:
                        self.assertIn("rounded", head)
                        self.assertNotIn("point", head)

    def test_goliath_default_build_and_ear_shape_reach_the_brief(self):
        for scene in ("A Goliath woman at a forge.", "A Goliath man in a workshop."):
            prompt = prepare_brief("campaign", "fantasy", "1:1", scene, [])["brief"]
            self.assertIn("small rounded human-shaped ears", prompt)
            self.assertIn("Fuller deltoids", prompt)
            self.assertIn("Default unless the brief specifies another build", prompt)
        portrait = prepare_brief("campaign", "fantasy", "1:1", "A chest-up portrait of a Goliath.", [])
        self.assertIn("small rounded human-shaped ears", portrait["brief"])
        self.assertNotIn("Fuller deltoids", portrait["brief"])

    def test_goliath_family_and_individual_palette_override_campaign_default(self):
        for lineage, palette, expected in [("fire", "", "red hair"),
                                          ("fire", "Deep umber skin and silver hair.", "Deep umber")]:
            subject = dict(name="Lira", species="goliath", lineage=lineage, palette=palette)
            result = prepare_brief("campaign", "fantasy", "3:4", "A smith in a market", [subject])
            self.assertIn(expected, result["brief"])
            self.assertNotIn("charcoal", result["brief"].lower())
            self.assertNotIn("slate-gray", result["brief"])

    def test_orc_and_half_orc_tusks_have_visible_shape_and_attachment(self):
        for species in ('orc', 'half-orc'):
            with self.subTest(species=species):
                subject = dict(name='Artisan', species=species, lineage='', palette='')
                brief = prepare_brief('campaign', 'fantasy', '3:4', 'A potter at rest', [subject])
                anatomy = brief['subjects'][0]['anatomy'].lower()
                for cue in ('tusks', 'lower jaw', 'lower lip', 'worn', 'light'):
                    self.assertIn(cue, anatomy)
                for cue in ('inside the mouth', 'in front of each base', 'upper lip'):
                    self.assertIn(cue, anatomy)

    def test_flail_is_resolved_from_a_conjugated_verb(self):
        brief = prepare_brief("campaign", "fantasy", "3:4", "An orc woman carries a flail.", [])
        self.assertIn("Weapon cue for Flail:", brief["brief"])

    def test_adult_figure_guidance_precedes_species_and_preserves_wardrobe(self):
        subject = dict(name='Dagna', species='dwarf', lineage='', palette='')
        default = prepare_brief('campaign', 'fantasy', '3:4', 'A clothed stonemason', [subject])['brief']
        self.assertIn('rib cage over the pelvis', default)
        self.assertNotIn('Adult female figure', default)
        self.assertNotIn('Adult male figure', default)
        for figure, label in (('adult-female', 'Adult female figure'), ('adult-male', 'Adult male figure')):
            prompt = prepare_brief('campaign', 'fantasy', '3:4', 'A clothed stonemason',
                                  [dict(subject, figure=figure)])['brief']
            self.assertLess(prompt.index(label), prompt.index('Stature:'))
            self.assertIn('A clothed stonemason', prompt)
            self.assertIn('dense forearms', prompt.lower())
            self.assertNotIn('nude', prompt.lower())
        with self.assertRaises(ValueError):
            prepare_brief('campaign', 'fantasy', '3:4', 'Portrait', [dict(subject, figure='unknown')])

    def test_figure_study_adds_only_the_selected_adult_anatomy(self):
        subject = dict(name='Dagna', species='dwarf', lineage='', palette='')
        scene = 'An adult dwarf figure study of an individual with an average build.'
        for figure, cue, anatomy, other in (
                ('adult-female-study', 'requested breast size', 'follow the requested grooming', 'scrotum'),
                ('adult-male-study', 'penis size', 'single scrotal sac', 'vulva')):
            with self.subTest(figure=figure):
                result = prepare_brief('campaign', 'fantasy', '3:4', scene, [dict(subject, figure=figure)])
                self.assertIn('Nonsexual nude adult figure study', result['brief'])
                self.assertIn(cue, result['brief'])
                self.assertIn(anatomy, result['brief'].lower())
                self.assertNotIn(other, result['brief'])
                self.assertIn('average build', result['brief'])
                self.assertNotIn('Default wardrobe', result['brief'])
                self.assertNotIn('wool and leather', result['brief'])

    def test_muscle_mass_selects_only_the_requested_build(self):
        subject = dict(name='Korr', species='goliath', lineage='stone', palette='')
        builds = {'frail': 'Reduced muscle volume', 'normal': 'soft transitions',
                  'athletic': 'Clearly defined', 'muscular': 'Fuller deltoids'}
        for build, cue in builds.items():
            with self.subTest(build=build):
                result = prepare_brief('campaign', 'fantasy', '3:4', 'A stonemason', [dict(subject, build=build)])
                self.assertIn(cue, result['brief'])
                self.assertIn('pliable skin over living muscle', result['brief'])
                for other in builds.keys() - {build}:
                    self.assertNotIn(builds[other], result['brief'])
        with self.assertRaises(ValueError):
            prepare_brief('campaign', 'fantasy', '3:4', 'A stonemason', [dict(subject, build='unknown')])

    def test_single_adult_study_leads_with_build_and_group_cues_stay_named(self):
        subject = dict(name='Korr', species='goliath', lineage='stone', palette='',
                       figure='adult-male-study', build='muscular')
        scene = 'An adult figure study.'
        solo = prepare_brief('campaign', 'fantasy', '3:4', scene, [subject])['brief']
        self.assertTrue(solo.startswith('A heavily muscled adult with wide shoulders'))
        self.assertEqual(solo.count('thick upper arms'), 1)
        group = prepare_brief('campaign', 'fantasy', '3:4', scene, [
            subject, dict(subject, name='Dagna', species='dwarf', lineage='', build='frail')])['brief']
        self.assertTrue(group.startswith(scene))
        first, second = group.split('Dagna (dwarf).')
        self.assertIn('Muscular build', first)
        self.assertIn('Frail build', second)

    def test_default_medieval_and_optional_steampunk_for_both_styles(self):
        for style in ('realistic', 'fantasy'):
            with self.subTest(style=style):
                args = ('campaign', style, '4:3', 'A clockmaker with their tools', [])
                normal = prepare_brief(*args)
                other = prepare_brief(*args, setting='steampunk')
                self.assertIn('linen tunics', normal['brief'])
                self.assertNotIn('quilted gambeson', normal['brief'])
                self.assertIn('brass fittings', other['brief'])
                self.assertNotIn('quilted gambeson', other['brief'])
                self.assertIn('A clockmaker with their tools', other['brief'])
                equipped = prepare_brief('campaign', style, '4:3', 'A guard wearing armor with a sword', [])
                self.assertIn('quilted gambeson', equipped['brief'])
                self.assertIn('period hand-forged metal', equipped['brief'])
                with self.assertRaises(ValueError):
                    prepare_brief(*args, setting='invalid')
