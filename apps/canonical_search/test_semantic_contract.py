"""Offline synthetic candidate adapter contract; no Django or embedding dependency."""
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from . import semantic_contract as adapter


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.pin = adapter.RankerPin(
            "fixture-model-v1", "a" * 64, "b" * 64, "c" * 64,
            self.now + timedelta(minutes=2),
        )
        self.handles = tuple(
            adapter.Candidate(
                str(uuid.UUID(int=i)), str(uuid.UUID(int=20)), format(i, "064x")
            )
            for i in range(1, 5)
        )

    def request(self, **kwargs):
        return adapter.make_request(
            **dict({"pin": self.pin, "query": "سؤال اصطناعي", "candidates": self.handles,
                    "limit": 3, "now": self.now}, **kwargs)
        )

    def response(self, request, ids):
        return adapter.RankResponse(request.pin, request.sha256, ids)

    def test_ranker_order_preserved_and_only_exact_requested_handles_return(self):
        request = self.request()
        ids = (self.handles[2].document_id, self.handles[0].document_id)
        self.assertEqual(
            adapter.validate_response(request, self.response(request, ids), now=self.now),
            (self.handles[2], self.handles[0]),
        )

    def test_empty_is_unjudged_not_an_error(self):
        req = self.request()
        self.assertEqual(adapter.validate_response(req, self.response(req, ()), now=self.now), ())

    def test_rejects_unknown_duplicate_noncanonical_overlimit_or_malformed_ids(self):
        req = self.request()
        valid = tuple(row.document_id for row in self.handles)
        for ids in ((str(uuid.UUID(int=99)),), (valid[0], valid[0]), list(valid[:1]),
                    tuple(valid), (False,), (valid[0] + " ",)):
            with self.subTest(ids=ids), self.assertRaises(adapter.ContractError):
                adapter.validate_response(req, self.response(req, ids), now=self.now)

    def test_rejects_model_index_manifest_and_request_replay_mismatch(self):
        req = self.request()
        reply = self.response(req, (self.handles[0].document_id,))
        for pin in (replace(self.pin, model_sha256="e" * 64),
                    replace(self.pin, index_sha256="f" * 64),
                    replace(self.pin, source_manifest_sha256="d" * 64)):
            with self.assertRaises(adapter.ContractError):
                adapter.validate_response(req, replace(reply, pin=pin), now=self.now)
        for modified in (self.request(query="سؤال آخر"), self.request(limit=2),
                         self.request(candidates=self.handles[:2]),
                         self.request(candidates=(replace(self.handles[0], source_pin_sha256="e"*64),
                                                  *self.handles[1:]))):
            with self.assertRaises(adapter.ContractError):
                adapter.validate_response(modified, reply, now=self.now)

    def test_request_rejects_expired_invalid_pin_and_unbounded_candidates(self):
        over = tuple(
            adapter.Candidate(str(uuid.UUID(int=i + 1)), self.handles[0].generation_id, "0"*64)
            for i in range(adapter.MAX_CANDIDATES + 1)
        )
        for change in (
            {"now": self.pin.valid_until}, {"pin": replace(self.pin, model_sha256="bad")},
            {"pin": replace(self.pin, valid_until=self.now.replace(tzinfo=None))},
            {"candidates": (*self.handles, self.handles[0])}, {"candidates": over},
            {"limit": True}, {"limit": adapter.MAX_RESULTS + 1},
            {"query": ""}, {"query": "x"*121}, {"query": "\x00"},
            {"candidates": (replace(self.handles[0], generation_id="bad"),)},
        ):
            with self.subTest(change=change.keys()), self.assertRaises(adapter.ContractError):
                self.request(**change)

    def test_response_expiry_is_rechecked(self):
        req = self.request()
        with self.assertRaises(adapter.ContractError):
            adapter.validate_response(req, self.response(req, ()), now=self.pin.valid_until)


if __name__ == "__main__":
    unittest.main()
