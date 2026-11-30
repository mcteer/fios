from dataclasses import replace
from hashlib import sha256
import unittest

from backend.art_transfer import ArtGrant, ArtTransfer, CHUNK_LIMIT
from backend.enrollment import Rejected


class ArtTransferTests(unittest.TestCase):
    def setUp(self):
        self.grant = ArtGrant("worker-session", "campaign", "job", "lease", "generated-art", "approval")
        self.payload = b"a" * CHUNK_LIMIT + b"b"
        self.digest = sha256(self.payload).hexdigest()

    @staticmethod
    def current(grant):
        pass

    def test_delivers_only_exact_final_bytes_to_the_scoped_session(self):
        transfer = ArtTransfer(self.grant, len(self.payload), self.digest)
        for field in ("session", "project", "job", "lease", "stage", "decision"):
            with self.subTest(field=field), self.assertRaisesRegex(Rejected, "stale_transfer"):
                transfer.accept(replace(self.grant, **{field: "wrong"}), 0, self.payload[:CHUNK_LIMIT],
                                final=False, current=self.current)
        self.assertIsNone(transfer.accept(self.grant, 0, self.payload[:CHUNK_LIMIT],
                                          final=False, current=self.current))
        self.assertEqual(transfer.accept(self.grant, CHUNK_LIMIT, b"b", final=True, current=self.current),
                         self.payload)
        with self.assertRaisesRegex(Rejected, "stale_transfer"):
            transfer.accept(self.grant, CHUNK_LIMIT, b"b", final=True, current=self.current)

    def test_out_of_order_excess_and_wrong_digest_close_the_transfer(self):
        for offset, data, final in ((1, b"a", False), (0, self.payload, True), (0, b"a", True)):
            with self.subTest(offset=offset, length=len(data), final=final):
                transfer = ArtTransfer(self.grant, len(self.payload), self.digest)
                with self.assertRaisesRegex(Rejected, "invalid_media"):
                    transfer.accept(self.grant, offset, data, final=final, current=self.current)
                with self.assertRaisesRegex(Rejected, "stale_transfer"):
                    transfer.accept(self.grant, 0, self.payload[:CHUNK_LIMIT], final=False, current=self.current)
        transfer = ArtTransfer(self.grant, len(self.payload), self.digest)
        transfer.accept(self.grant, 0, self.payload[:CHUNK_LIMIT], final=False, current=self.current)
        with self.assertRaisesRegex(Rejected, "invalid_media"):
            transfer.accept(self.grant, CHUNK_LIMIT, b"c", final=True, current=self.current)

    def test_withdrawal_before_handoff_closes_transfer(self):
        transfer = ArtTransfer(self.grant, 1, sha256(b"a").hexdigest())
        checks = []

        def current(grant):
            checks.append(grant)
            if len(checks) == 2:
                raise Rejected("stale_transfer")

        with self.assertRaisesRegex(Rejected, "stale_transfer"):
            transfer.accept(self.grant, 0, b"a", final=True, current=current)
        with self.assertRaisesRegex(Rejected, "stale_transfer"):
            transfer.accept(self.grant, 0, b"a", final=True, current=self.current)
