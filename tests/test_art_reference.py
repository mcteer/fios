import unittest

from backend.art_reference import ReferenceStaging, UPLOAD_LIFETIME
from backend.enrollment import Rejected
import test_art_storage


class ReferenceStagingTests(unittest.TestCase):
    def setUp(self):
        # Reuse the same real attached content store and owned Project fixture.
        test_art_storage.ArtStorageTests.setUp(self)
        self.now = 100
        self.actual_png = test_art_storage.png()
        self.staging = ReferenceStaging(self.projects, lambda raw: (self.actual_png, (1, 1)),
                                        lambda: self.now)

    def stage(self):
        return self.staging.stage("gm", self.project, b"raw fixture with private metadata")

    def claim(self, response, *, owner="gm", project=None):
        with self.chats.transaction() as db:
            return self.staging.claim(db, owner, project or self.project,
                                      response["reference"], response["digest"])

    def test_exact_photo_single_claim_and_private_scope(self):
        response = self.stage()
        other = self.projects.handle("friend", "create", dict(title="Other", kind="campaign", key="other"),
                                     None)["id"]
        with self.assertRaisesRegex(Rejected, "unknown_reference"):
            self.claim(response, owner="friend", project=other)
        with self.assertRaisesRegex(Rejected, "unknown_reference"):
            self.claim(dict(response, digest="0" * 64))
        self.assertEqual(self.claim(response).png, self.actual_png)
        with self.assertRaisesRegex(Rejected, "unknown_reference"):
            self.claim(response)

    def test_expiry_deletion_and_restart_fence_claims(self):
        response = self.stage()
        self.now += UPLOAD_LIFETIME
        with self.assertRaisesRegex(Rejected, "unknown_reference"):
            self.claim(response)
        old = self.stage()
        self.staging = ReferenceStaging(self.projects, self.staging.normalize, lambda: self.now)
        with self.assertRaisesRegex(Rejected, "unknown_reference"):
            self.claim(old)
        response = self.stage()
        self.projects.handle("gm", "delete", dict(project=self.project, version=1, key="delete"), None)
        self.staging.discard_project(self.project)
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.claim(response)

    def test_reject_non_campaign_before_normalizing(self):
        project = self.projects.handle("gm", "create", dict(title="Code", kind="coding", key="coding"), None)["id"]
        self.staging.normalize = lambda raw: self.fail("Unexpected decode")
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.staging.stage("gm", project, b"fixture")
