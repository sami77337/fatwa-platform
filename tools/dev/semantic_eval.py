"""Explicit, offline, fabricated-only dense retrieval experiment, never a product engine."""

import argparse
import ctypes
import json
import math
import re
import statistics
import sys
import time
import unicodedata
from hashlib import file_digest, sha256
from importlib.metadata import version
from pathlib import Path

MODELS = {
    "small": {
        "model": "intfloat/multilingual-e5-small",
        "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "dimension": 384,
        "model.onnx": (
            470268510,
            "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
        ),
        "tokenizer.json": (
            17082730,
            "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        ),
    },
    "base": {
        "model": "intfloat/multilingual-e5-base",
        "revision": "d128750597153bb5987e10b1c3493a34e5a4502a",
        "dimension": 768,
        "model.onnx": (
            1110059084,
            "84a4d426f7e87a6bf5bf195f0bae2c4a7d15f675b23ca96f42fab8326d7a77aa",
        ),
        "tokenizer.json": (
            17082660,
            "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
        ),
    },
}
VERSIONS = {"numpy": "2.3.5", "onnxruntime": "1.23.2", "tokenizers": "0.22.2"}
ID = re.compile(r"[A-Za-z0-9._-]{1,40}\Z")


def verify_bytes(raw, size, expected_sha):
    if len(raw) != size or sha256(raw).hexdigest() != expected_sha:
        raise ValueError("size/checksum mismatch")


def verify_file(path, size, expected_sha):
    if path.stat().st_size != size:
        raise ValueError(f"artifact size mismatch: {path.name}")
    with path.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != expected_sha:
            raise ValueError(f"artifact checksum mismatch: {path.name}")


def _identifier(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _text(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= len(value) <= 1000


def fixture_from_bytes(raw, expected_sha, *, synthetic_only):
    if synthetic_only is not True or len(raw) > 1024 * 1024:
        raise ValueError("explicit bounded synthetic-only fixture required")
    verify_bytes(raw, len(raw), expected_sha)
    data = json.loads(raw)
    if type(data) is not dict or set(data) != {"synthetic_only", "docs", "queries"}:
        raise ValueError("invalid fixture fields")
    if data["synthetic_only"] is not True:
        raise ValueError("fixture must be marked fabricated")
    docs, queries = data["docs"], data["queries"]
    if (
        type(docs) is not dict
        or not 2 <= len(docs) <= 64
        or any(not _identifier(k) or not _text(v) for k, v in docs.items())
        or type(queries) is not list
        or not 1 <= len(queries) <= 32
    ):
        raise ValueError("invalid fixture bounds")
    seen = set()
    fields = {"id", "text", "gold", "hard_negative", "kind"}
    for q in queries:
        if (
            type(q) is not dict
            or set(q) not in (fields, fields | {"reason"})
            or not _identifier(q["id"])
            or q["id"] in seen
            or not _text(q["text"])
            or q["kind"] not in {"lexical", "paraphrase", "no_answer"}
            or ("reason" in q and not _text(q["reason"]))
        ):
            raise ValueError("invalid query fields")
        seen.add(q["id"])
        gold, negatives = q["gold"], q["hard_negative"]
        if (
            type(gold) is not list
            or type(negatives) is not list
            or len(gold) > 1
            or any(not _identifier(i) or i not in docs for i in gold + negatives)
            or len(set(negatives)) != len(negatives)
            or set(gold) & set(negatives)
            or (q["kind"] == "no_answer") != (not gold)
            or (not gold and negatives)
        ):
            raise ValueError("invalid expected IDs")
    if not any(q["gold"] for q in queries):
        raise ValueError("at least one positive query required")
    return data


def _words(text):
    text = "".join(
        c
        for c in unicodedata.normalize("NFKC", text)
        if unicodedata.category(c) != "Mn" and c != "ـ"
    )
    return set(re.findall(r"[^\W\d_]+", text.casefold(), flags=re.UNICODE))


def lexical_rankings(fixture):
    docs = fixture["docs"]
    rankings = {}
    for q in fixture["queries"]:
        scores = [(i, len(_words(q["text"]) & _words(d))) for i, d in docs.items()]
        rankings[q["id"]] = sorted(
            ((i, s) for i, s in scores if s > 0), key=lambda x: (-x[1], x[0])
        )
    return rankings


def score_rankings(fixture, rankings):
    if set(rankings) != {q["id"] for q in fixture["queries"]}:
        raise ValueError("rankings must cover each query exactly")
    positive, no_answer = [], []
    for q in fixture["queries"]:
        ranked = rankings[q["id"]]
        if any(
            type(row) not in (list, tuple)
            or len(row) != 2
            or row[0] not in fixture["docs"]
            or type(row[1]) not in (int, float)
            or not math.isfinite(row[1])
            for row in ranked
        ):
            raise ValueError("invalid ranking row")
        ids = [row[0] for row in ranked]
        if len(set(ids)) != len(ids) or any(a[1] < b[1] for a, b in zip(ranked, ranked[1:])):
            raise ValueError("duplicate or unordered rankings")
        if not q["gold"]:
            no_answer.append(
                {"id": q["id"], "top": list(ranked[0]) if ranked else None, "returned": len(ranked)}
            )
            continue
        gold = q["gold"][0]
        rank = ids.index(gold) + 1 if gold in ids else None
        hit = int(rank is not None and rank <= 5)
        positive.append(
            {
                "id": q["id"],
                "rank": rank,
                "precision_at_5_fixed": hit / 5,
                "precision_at_5_returned": hit / max(1, min(5, len(ids))),
                "recall_at_5": hit,
                "reciprocal_rank_at_5": 1 / rank if hit else 0,
                "ndcg_at_5": 1 / math.log2(rank + 1) if hit else 0,
                "hit_at_1": int(rank == 1),
                "hit_at_3": int(rank is not None and rank <= 3),
                "hard_negatives_below_gold": (
                    rank is not None
                    and all(
                        neg not in ids or ids.index(neg) + 1 > rank for neg in q["hard_negative"]
                    )
                    if q["hard_negative"]
                    else None
                ),
            }
        )
    metrics = (
        "precision_at_5_fixed",
        "precision_at_5_returned",
        "recall_at_5",
        "reciprocal_rank_at_5",
        "ndcg_at_5",
        "hit_at_1",
        "hit_at_3",
    )
    return {
        "positive_count": len(positive),
        "per_query": positive,
        "means": {k: statistics.mean(r[k] for r in positive) for k in metrics},
        "hard_negative_eligible_count": sum(
            r["hard_negatives_below_gold"] is not None for r in positive
        ),
        "hard_negative_pass_count": sum(r["hard_negatives_below_gold"] is True for r in positive),
        "no_answer": no_answer,
        "abstention_proven": False,
    }


def _peak_ram():
    if sys.platform != "win32":
        return None

    class Mem(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [
            (n, ctypes.c_size_t)
            for n in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            )
        ]

    mem = Mem()
    mem.cb = ctypes.sizeof(mem)
    ctypes.windll.kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    process = ctypes.c_void_p(ctypes.windll.kernel32.GetCurrentProcess())
    if ctypes.windll.psapi.GetProcessMemoryInfo(process, ctypes.byref(mem), mem.cb):
        return mem.PeakWorkingSetSize
    return None


def dense_rankings(fixture, model, artifacts):
    # Optional dependencies imported only after verifying local artifact bytes.
    for name in ("model.onnx", "tokenizer.json"):
        verify_file(artifacts / name, *model[name])
    if any(version(name) != pinned for name, pinned in VERSIONS.items()):
        raise ValueError("use the explicitly pinned offline experiment runtime")
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    start = time.perf_counter()
    tok = Tokenizer.from_file(str(artifacts / "tokenizer.json"))
    tok.enable_truncation(max_length=512)
    pad_id = tok.token_to_id("<pad>")
    if pad_id is None:
        raise ValueError("unexpected tokenizer")
    tok.enable_padding(pad_id=pad_id, pad_token="<pad>")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(
        str(artifacts / "model.onnx"), sess_options=opts, providers=["CPUExecutionProvider"]
    )
    names = {x.name for x in sess.get_inputs()}
    if sess.get_providers() != ["CPUExecutionProvider"] or not {
        "input_ids",
        "attention_mask",
    } <= names <= {"input_ids", "attention_mask", "token_type_ids"}:
        raise ValueError("unexpected model input/provider")
    load_ms = (time.perf_counter() - start) * 1000

    def embed(texts, prefix):
        enc = tok.encode_batch([prefix + s for s in texts])
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in names:
            feed["token_type_ids"] = np.zeros_like(ids)
        hidden = sess.run(None, feed)[0]
        if hidden.shape[:2] != mask.shape or hidden.shape[-1] != model["dimension"]:
            raise ValueError("unexpected embedding shape")
        weights = mask[:, :, None]
        pool = (hidden * weights).sum(1) / weights.sum(1)
        norm = np.linalg.norm(pool, axis=1, keepdims=True)
        if not (norm > 0).all() or not np.isfinite(pool).all():
            raise ValueError("invalid vector")
        result = pool / norm
        if not np.allclose(np.linalg.norm(result, axis=1), 1, atol=1e-6):
            raise ValueError("invalid normalized vector")
        return result

    docs = fixture["docs"]
    start = time.perf_counter()
    passages = embed(list(docs.values()), "passage: ")
    index_ms = (time.perf_counter() - start) * 1000
    embed([fixture["queries"][0]["text"]], "query: ")
    ranks, times = {}, []
    for q in fixture["queries"]:
        for _ in range(3):
            t = time.perf_counter()
            vector = embed([q["text"]], "query: ")[0]
            times.append((time.perf_counter() - t) * 1000)
        scores = passages @ vector
        ranks[q["id"]] = sorted(zip(docs, map(float, scores)), key=lambda x: (-x[1], x[0]))
    runtime = {
        "packages": VERSIONS,
        "device": "CPUExecutionProvider",
        "threads": 4,
        "dimension": int(passages.shape[1]),
        "load_ms": load_ms,
        "passage_batch_index_ms": index_ms,
        "query_embedding_median_ms": statistics.median(times),
        "query_embedding_p95_ms": float(np.percentile(times, 95)),
        "peak_working_set_bytes": _peak_ram(),
        "prefixes": ["query: ", "passage: "],
        "pooling": "masked attention mean+L2",
        "max_length": 512,
        "warm_query_repeats": 3,
    }
    return ranks, runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-only", action="store_true", required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--fixture-sha256", required=True)
    parser.add_argument("--model", choices=MODELS, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("refusing to overwrite experiment evidence")
    fixture = fixture_from_bytes(
        args.fixture.read_bytes(), args.fixture_sha256, synthetic_only=args.synthetic_only
    )
    model = MODELS[args.model]
    dense, runtime = dense_rankings(fixture, model, args.artifacts)
    lexical = lexical_rankings(fixture)
    report = {
        "scope": "synthetic offline experiment; not production FTS or Gold Benchmark",
        "fixture_sha256": args.fixture_sha256,
        "model": model,
        "runtime": runtime,
        "lexical_baseline": "positive exact normalized token overlap, no stemming",
        "rankings": {"dense": dense, "lexical": lexical},
        "metrics": {
            "dense": score_rankings(fixture, dense),
            "lexical": score_rankings(fixture, lexical),
        },
        "limitations": "No abstention threshold or scholarly acceptance; no API calls.",
    }
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print("Wrote synthetic experiment report; not acceptance:", args.output)


if __name__ == "__main__":
    main()
