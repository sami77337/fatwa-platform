"""Native synthetic case projection composed with the concrete offline ranker."""
from dataclasses import replace
from datetime import timedelta

from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from . import local_semantic_ranker as local
from . import semantic_candidates, semantic_contract, services
from .models import SearchDocument
from .test_local_semantic_ranker import FixtureEncoder, canonical, identity, sha
from .test_support import FEATURES, SearchFixture
from .text import digest


@override_settings(**FEATURES)
class NativePinnedVectorRankerTests(SearchFixture, TransactionTestCase):
    def test_scoped_native_search_and_open_with_exact_verified_local_artifacts(self):
        self.answer("جواب اصطناعي")
        self.build()
        other = self.new_case("سؤال اصطناعي خارج الصلاحية")
        self.grant(other["public_ref"])
        self.build(case_id=other["case_id"])
        other_id = other["case_id"]
        self.authority.refs.remove(other["public_ref"])
        for subject, actor in self.directory.identities.items():
            self.directory.identities[subject] = replace(
                actor, case_keys=actor.case_keys - {other["public_ref"]}
            )

        # Test-only synthetic embeddings. The index intentionally includes all
        # three synthetic documents; native scope admits exactly one question.
        entries = [
            identity(semantic_contract.Candidate(str(row.pk), str(row.generation_id), digest(row.pin)))
            for row in SearchDocument.objects.order_by("pk")
        ]
        self.assertEqual(len(entries), 3)
        model = b"neutral-fixture-encoder-v1"
        manifest_bytes = canonical({"schema": local.MANIFEST_SCHEMA, "entries": entries})
        index_bytes = canonical({
            "schema": local.INDEX_SCHEMA,
            "model_id": "synthetic-fixture-v1",
            "model_sha256": sha(model),
            "encoder_generation_sha256": "a" * 64,
            "source_manifest_sha256": sha(manifest_bytes),
            "dimension": 3,
            "rows": [{**entry, "vector": [1, 0, 0]} for entry in entries],
        })
        pin = semantic_contract.RankerPin(
            "synthetic-fixture-v1", sha(model), sha(index_bytes), sha(manifest_bytes),
            timezone.now() + timedelta(hours=1),
        )
        ranker = local.PinnedVectorRanker.load(
            expected_pin=pin, model_artifact=model, index_artifact=index_bytes,
            source_manifest_artifact=manifest_bytes, encoder_type=FixtureEncoder,
        )
        permitted = SearchDocument.objects.get(
            generation__case_id=self.receipt["case_id"], kind="QUESTION"
        )
        with override_settings(
            FATWA_SEMANTIC_CANDIDATES_ENABLED=True,
            FATWA_SEMANTIC_CANDIDATES_RANKER=ranker,
            FATWA_SEMANTIC_CANDIDATES_PIN=pin,
        ):
            response = semantic_candidates.candidates(
                **self.common, value="neutral astronomy query", scope="SCOPED", kind="QUESTION"
            )
        self.assertEqual(response["status"], "UNJUDGED_CANDIDATES")
        self.assertEqual(response["index_sha256"], pin.index_sha256)
        self.assertFalse(response["relevance_verified"])
        self.assertEqual(response["candidates"], [{
            "case_id": str(permitted.generation.case_id),
            "document_id": str(permitted.pk),
            "generation_id": str(permitted.generation_id),
            "source_pin_sha256": digest(permitted.pin),
        }])
        self.assertNotEqual(response["candidates"][0]["case_id"], other_id)
        opened = services.open_source(
            **self.common, generation_id=permitted.generation_id, document_id=permitted.pk,
        )
        self.assertEqual(opened["text"], self.question)
