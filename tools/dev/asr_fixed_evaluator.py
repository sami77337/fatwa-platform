"""Offline developer reproduction of one fixed public-speech ASR experiment.

Not an application/provider or permission mechanism. No download, installation,
network request, arbitrary audio input, or transcript export. Temporary inference text is
discarded; the persisted report contains only metric rows. All inputs must
already be locally authorized; the fixed byte identities only limit this tool's
scope and are not proof of permission or scientific acceptance.
"""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import time
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath


class EvaluationError(ValueError):
    """The fixed experiment cannot be evaluated."""


RECEIPT = ("48cc63ceee0544b67fa75f5ca41f4038e1aa48e85ab39a3014b976ebf2a644d6", 8739)
BINARY_ZIP = ("ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b", 9168428)
MODELS = {
    "small": ("1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b", 487601967),
    "medium": ("6c14d5adee5f86394037b4e4e8b59f1673b6cee10e3cf0b11bbdbee79c156208", 1533763059),
}
AUDIO = (
    ("ca8c67ed5ad965db2e34c4882997e1f932e26e5e6bb39ddfef6391e1ec428f6a", 403470),
    ("54744e579ad9fa3145585a0e987cab1f199779b30580eb2be35bca5a048c65f3", 48804),
    ("28fc8680e7b14fcd8e61d95cc3f1988734a366c7dfd9a2bc279b834d10d38274", 36516),
)
MAX_TEXT = 10000


def _normalize(value):
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise EvaluationError("expected bounded literal text")
    return " ".join(
        "".join(
            c
            for c in unicodedata.normalize("NFC", value)
            if not unicodedata.category(c).startswith(("M", "P"))
        ).split()
    )


def _distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j - 1] + (x != y)))
        row = nxt
    return row[-1]


def score(reference, hypothesis):
    """Same WER and space-excluding CER as the prior fixed comparison."""
    a, b = _normalize(reference), _normalize(hypothesis)
    if not a:
        raise EvaluationError("empty normalized reference")
    aw, bw = a.split(), b.split()
    ac, bc = a.replace(" ", ""), b.replace(" ", "")
    w, c = _distance(aw, bw), _distance(ac, bc)
    return {
        "word_edits": w, "reference_words": len(aw),
        "char_edits": c, "reference_chars": len(ac),
        "WER": w / len(aw), "CER": c / len(ac),
    }


def verify_file(path, digest, size):
    path = Path(path).resolve()
    if not path.is_file() or path.stat().st_size != size:
        raise EvaluationError("fixed input file size/type mismatch")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise EvaluationError("fixed input file digest mismatch")
    return path


def _verify_binary(archive_path, binary_dir):
    pin = verify_file(archive_path, *BINARY_ZIP)
    directory = Path(binary_dir).resolve()
    expected = set()
    with zipfile.ZipFile(pin) as archive:
        for entry in archive.infolist():
            member = PurePosixPath(entry.filename)
            if member.suffix.lower() not in {".exe", ".dll"}:
                continue
            if member.parts != ("Release", member.name) or member.name in expected:
                raise EvaluationError("unexpected pinned archive member layout")
            expected.add(member.name)
            verify_file(
                directory / member.name,
                hashlib.sha256(archive.read(entry)).hexdigest(),
                entry.file_size,
            )
    if not directory.is_dir() or {p.name for p in directory.iterdir()} != expected:
        raise EvaluationError("unexpected extracted binary directory contents")
    return directory / "whisper-cli.exe"


def _inputs(args):
    if args.acknowledge_fixed_public_fixtures_only is not True:
        raise EvaluationError("fixed public fixture acknowledgement required")
    if os.name != "nt":
        raise EvaluationError("fixed binary is Windows-only")
    receipt = json.loads(verify_file(args.receipt, *RECEIPT).read_text(encoding="utf-8-sig"))
    by_hash = {digest: label for label, digest in receipt["audio_sha256"].items()}
    if set(by_hash) != {digest for digest, _ in AUDIO} or len(args.audio) != len(AUDIO):
        raise EvaluationError("unexpected fixed reference set")
    clips = []
    # The explicit three input paths must be supplied in documented order.
    for i, (path, (digest, size)) in enumerate(zip(args.audio, AUDIO), 1):
        label = by_hash[digest]
        meta = receipt["sample_sources"][label]
        clips.append((i, verify_file(path, digest, size), meta["text"], i != 1))
    # Ensure normalization exactly reproduces previously recorded edit counts.
    for row in receipt["runs"]:
        recomputed = score(row["reference_text"], row["observed_text"])
        for field in ("word_edits", "reference_words", "char_edits", "reference_chars"):
            if recomputed[field] != row[field]:
                raise EvaluationError("prior score mismatch")
    models = {k: verify_file(getattr(args, k), *pin) for k, pin in MODELS.items()}
    binary = _verify_binary(args.binary_zip, args.binary_dir)
    return clips, models, binary


def _summary(runs):
    result = {}
    for model in MODELS:
        result[model] = {}
        for group in ("all", "short_exact"):
            subset = [
                row for row in runs
                if row["model"] == model and (group == "all" or row["exact_label"])
            ]
            totals = {
                key: sum(row[key] for row in subset)
                for key in ("word_edits", "reference_words", "char_edits", "reference_chars", "wall_seconds")
            }
            totals["WER"] = totals["word_edits"] / totals["reference_words"]
            totals["CER"] = totals["char_edits"] / totals["reference_chars"]
            result[model][group] = totals
    return result


def run(args):
    clips, models, binary = _inputs(args)
    output = Path(args.output).resolve()
    repo = Path(__file__).resolve().parents[2]
    if output == repo or repo in output.parents or output.exists():
        raise EvaluationError("choose a new output directory outside the repository")
    output.mkdir(parents=False)
    rows = []
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        prefix = Path(scratch) / "result"
        for model, path in models.items():
            for i, clip, reference, exact_label in clips:
                start = time.perf_counter()
                subprocess.run(
                    [str(binary), "-m", str(path), "-f", str(clip), "-l", "ar",
                     "-t", "4", "-ng", "-otxt", "-of", str(prefix)],
                    cwd=scratch, capture_output=True, timeout=120, check=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                elapsed = time.perf_counter() - start
                transcript_file = prefix.with_suffix(".txt")
                hypothesis = transcript_file.read_text(encoding="utf-8-sig")
                transcript_file.unlink()
                rows.append({
                    "clip": i, "model": model, "exact_label": exact_label,
                    "wall_seconds": elapsed, **score(reference, hypothesis),
                })
    # Deliberately omit raw text, paths, runtime logs, and source names.
    report = {
        "status": "LOCAL_OFFLINE_PROOF_NOT_ACCEPTANCE",
        "engine": "whisper.cpp b5907 Windows CPU4 Arabic no prompt",
        "receipt_sha256": RECEIPT[0],
        "models_sha256": {name: pin[0] for name, pin in MODELS.items()},
        "runs": rows,
        "summary": _summary(rows),
        "limitations": "three fixed public clips, one approximate printed reference; "
                       "not a provider, privacy or scholarly acceptance decision",
    }
    with (output / "metrics.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("receipt", "small", "medium", "binary-zip", "binary-dir", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument(
        "--audio", nargs=3, required=True,
        help="three previously authorized clips in the fixed AUDIO digest order",
    )
    parser.add_argument("--acknowledge-fixed-public-fixtures-only", action="store_true")
    args = parser.parse_args()
    try:
        report = run(args)
    except (EvaluationError, OSError, UnicodeError, subprocess.SubprocessError):
        parser.exit(1, "Fixed local ASR experiment did not complete. No acceptance claim.\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
