"""No real data or rights. Independent current grants for synthetic fixtures."""
from contextlib import contextmanager
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone

from apps.operational_workspace.test_support import Directory
from apps.upload_security.contract import ScanPolicy
from apps.upload_security.test_support import SyntheticScanner
from tools.written_fatwa_preview.test_bundle import fixture, package
from .authority import ArchiveStoreAuthority

A = "synthetic-archive-a"
B = "synthetic-archive-b"


class Authority(ArchiveStoreAuthority):
    def __init__(self):
        self.deadline = timezone.now() + timedelta(minutes=30)
        self.denied = set()
        self.namespaces = {A, B}
        self.actions = {
            "SCAN_STAGE", "STORE", "READ_INDEX", "SCAN_READ", "READ_ARCHIVE", "READ_RECORD",
        }

    def projection_epoch(self):
        return repr((sorted(self.denied), sorted(self.namespaces), sorted(self.actions),
                     self.deadline.isoformat()))

    def authorize(self, **value):
        resource = value["resource"]
        if (
            value["provider_id"] == Directory.provider_id
            and value["subject_id"] in {"admin", "operator"}
            and value["role"] in {"ORGANIZER_ADMIN", "ORGANIZER"}
            and value["auth_epoch"] == "epoch-1"
            and value["action"] in self.actions - self.denied
            and resource.get("namespace") in self.namespaces
        ):
            return self.deadline
        return None


@contextmanager
def configured():
    # The syntactic case-key required by the operational identity contract is
    # unused by this archive and need not identify any database Case.
    directory = Directory(["synthetic-private-archive-fixture-identity"])
    authority, scanner = Authority(), SyntheticScanner()
    with override_settings(
        FATWA_OPERATIONAL_WORKSPACE_ENABLED=True,
        FATWA_CASEWORK_IDENTITY_PROVIDER=directory,
        FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=True,
        FATWA_WRITTEN_ARCHIVE_STORE_AUTHORITY=authority,
        FATWA_STAFF_SESSIONS_ENABLED=False,
        FATWA_STAFF_MFA_ENABLED=False,
        FATWA_UPLOAD_SECURITY_ENABLED=True,
        FATWA_UPLOAD_SCAN_POLICY=ScanPolicy("synthetic-archive-scan", 20.0, 300, 64),
        FATWA_UPLOAD_SCANNER=scanner,
        FATWA_UPLOAD_SECURITY_ALLOW_SYNTHETIC=True,
    ):
        yield {
            "provider": directory, "subject_id": "admin", "synthetic_fixtures_only": True,
        }, authority, scanner


def example():
    from io import BytesIO
    from PIL import Image

    manifest, files = fixture()
    # Deliberately distinct neutral media/source bytes: the aggregate recovery
    # drill also retains unrelated SHA-addressed scanner histories.
    for name, color in (("assets/A.png", (17, 66, 123)), ("assets/B.png", (19, 77, 99))):
        out = BytesIO()
        Image.new("RGB", (5, 3), color).save(out, format="PNG")
        files[name] = out.getvalue()
    for name in ("sources/W.txt", "sources/Y.txt", "sources/R.txt"):
        files[name] = b"synthetic archive store recovery fixture: " + name.encode("ascii")
    return manifest, files, package(manifest, files)
