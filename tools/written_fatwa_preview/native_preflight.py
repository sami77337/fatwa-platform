"""Ephemeral narrow native preflight: no archive DB write or durable CLEAN receipt.

Uses the existing exact-byte scanner contract without fabricating a Case or
changing its quarantine/HTTP bounds. An authenticated caller supplies a current
grant guard and an existing blocked-hash predicate. No content interpretation
until envelope and every member have a complete CLEAN result.
"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from time import monotonic
import math
import re
import zipfile
from apps.upload_security.contract import (
    MAX_BYTES, MAX_FILES, FileScanner, ScanInput, ScannerSpec, ScanPolicy, ScanVerdict,
)
from apps.upload_security.execution import invoke
from .archive_word import ArchiveError, _require
from .bundle import _members, _read, read_bundle

REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
HASH = re.compile(r"[a-f0-9]{64}\Z")
NATIVE_MAX_PIXELS=4_000_000


def _spec(scanner,allow_synthetic):
    _require(isinstance(scanner,FileScanner),"scanner_required")
    try:spec=scanner.spec
    except Exception as e:raise ArchiveError("scanner_unavailable") from e
    _require(type(spec) is ScannerSpec and spec.mode in {"CONFIGURED","SYNTHETIC"}
        and (spec.mode=="CONFIGURED" or allow_synthetic is True)
        and all(type(v) is str and REF.fullmatch(v) for v in (spec.key,spec.engine_version,spec.signature_version))
        and all(type(v) is str and HASH.fullmatch(v) for v in (spec.signature_digest,spec.configuration_digest)),
        "scanner_spec_invalid")
    return spec


def _policy(policy):
    _require(type(policy) is ScanPolicy and type(policy.key) is str and REF.fullmatch(policy.key)
        and type(policy.timeout_seconds) in {int,float} and math.isfinite(policy.timeout_seconds)
        and 0.01<=policy.timeout_seconds<=30 and type(policy.validity_seconds) is int
        and 1<=policy.validity_seconds<=86400 and type(policy.max_quarantined_files) is int
        and 1<=policy.max_quarantined_files<=10000,"scan_policy_invalid")


def require_current_deadlines(*receipts):
    """Check all admitted receipt deadlines at one instant, without callbacks."""
    now = monotonic()
    _require(bool(receipts) and all(now < receipt.deadline for receipt in receipts),
             "scan_snapshot_changed")


@dataclass(frozen=True)
class Receipt:
    scanner: FileScanner
    spec: ScannerSpec
    policy: ScanPolicy
    allow_synthetic: bool
    deadline: float
    files: tuple
    guard: object
    blocked: object

    def pins(self):
        _require(monotonic()<self.deadline and _spec(self.scanner,self.allow_synthetic)==self.spec,"scan_snapshot_changed")
        for digest,size in self.files:
            _require(self.blocked(digest) is False,"blocked_or_unavailable")
        _require(monotonic()<self.deadline and _spec(self.scanner,self.allow_synthetic)==self.spec,"scan_snapshot_changed")
        # The final scanner.spec callback itself can outlive the deadline.
        require_current_deadlines(self)

    def check(self):
        self.guard()
        self.pins()
        self.guard()
        self.pins()


def prepare(data,*,scanner,policy,allow_synthetic,check,blocked):
    """Return (review-only projection, ephemeral receipt); exact same ZIP input."""
    _require(type(data) is bytes and 0<len(data)<=MAX_BYTES,"native_archive_size")
    _policy(policy)
    check()
    spec=_spec(scanner,allow_synthetic)
    deadline=monotonic()+policy.timeout_seconds
    scanned=[]
    def scan(raw):
        check()
        digest=sha256(raw).hexdigest()
        _require(blocked(digest) is False,"blocked_or_unavailable")
        _require(_spec(scanner,allow_synthetic)==spec and monotonic()<deadline,"scan_snapshot_changed")
        state,result=invoke(scanner,ScanInput(raw,digest,len(raw),deadline),max(0,deadline-monotonic()))
        _require(state=="RETURNED" and type(result) is ScanVerdict
            and result.spec==spec and result.sha256==digest and type(result.size) is int and result.size==len(raw)
            and result.status=="CLEAN" and result.complete is True
            and type(result.scanned_files) is int and result.scanned_files==1
            and type(result.loaded_signatures) is int and 1<=result.loaded_signatures<=100000000
            and monotonic()<deadline and _spec(scanner,allow_synthetic)==spec,"native_scan_not_clean")
        scanned.append((digest,len(raw)))
        check()
    scan(data)
    try:
        with zipfile.ZipFile(BytesIO(data)) as z:
            members=_members(z)
            _require(len(members)<=MAX_FILES-1 and sum(i.file_size for i in members.values())<=MAX_BYTES
                and all(i.file_size<=MAX_BYTES for i in members.values()),"native_archive_member_bound")
            for info in members.values():scan(_read(z,info))
    except ArchiveError:raise
    except (zipfile.BadZipFile,OSError,RuntimeError,ValueError,NotImplementedError) as e:
        raise ArchiveError("malformed_native_zip") from e
    receipt=Receipt(scanner,spec,policy,allow_synthetic,min(deadline,monotonic()+policy.validity_seconds),
                    tuple(scanned),check,blocked)
    receipt.check()
    preview=read_bundle(data,native_pixel_budget=NATIVE_MAX_PIXELS)
    receipt.check()
    return preview,receipt
