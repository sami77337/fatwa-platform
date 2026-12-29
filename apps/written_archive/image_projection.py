"""Synthetic private image derivative of one exact question/answer placement.

Independent current IMAGE_READ grants never imply archive/raw export, source
rights, scholarly acceptance, publication, or a live Case. No HTTP surface.
"""
import io
import zipfile
from abc import ABC, abstractmethod
from copy import deepcopy
from hashlib import sha256

from django.conf import settings

from apps.operational_workspace import identity
from apps.platform_recovery.integration import mutation_service
from apps.upload_security.contract import MAX_BYTES
from tools.written_fatwa_preview.archive_word import ArchiveError
from tools.written_fatwa_preview.bundle import _members, _read
from tools.written_fatwa_preview.native_preflight import NATIVE_MAX_PIXELS

from . import contract, services
from .image_raster import RasterError, project_raster
from .models import ArchiveRecord


class ImageReadAuthority(ABC):
    """Separate from both stored-archive read and review-event permissions."""

    @abstractmethod
    def projection_epoch(self):
        """Pure atomic revision of complete current image grants."""

    @abstractmethod
    def authorize(self, *, provider_id, subject_id, role, auth_epoch, action, resource):
        """Return aware UTC deadline or None for exactly the specified placement."""


def _policy():
    authority = getattr(settings, "FATWA_WRITTEN_ARCHIVE_IMAGE_AUTHORITY", None)
    if (getattr(settings, "FATWA_WRITTEN_ARCHIVE_IMAGE_ENABLED", False) is not True
            or not isinstance(authority, ImageReadAuthority)):
        services.deny()
    try:
        epoch = authority.projection_epoch()
    except Exception:
        services.deny()
    if type(epoch) is not str or not 1 <= len(epoch) <= 131072:
        services.deny()
    return authority, epoch


class ImageScope(services.Scope):
    def __init__(self, *args):
        self.image_policy = _policy()
        self.image_resource = None
        super().__init__(*args)

    def configuration_pins(self):
        super().configuration_pins()
        if (
            getattr(settings, "FATWA_WRITTEN_ARCHIVE_IMAGE_ENABLED", False) is not True
            or getattr(settings, "FATWA_WRITTEN_ARCHIVE_IMAGE_AUTHORITY", None) is not self.image_policy[0]
        ):
            services.deny()

    def pins(self):
        super().pins()
        current = _policy()
        if current[0] is not self.image_policy[0] or current[1] != self.image_policy[1]:
            services.deny()
        self.configuration_pins()

    def _image_grant(self, resource):
        try:
            until = self.image_policy[0].authorize(
                provider_id=self.provider.provider_id, subject_id=self.actor.subject_id,
                role=self.actor.role, auth_epoch=self.actor.auth_epoch,
                action="IMAGE_READ", resource=deepcopy(resource),
            )
        except Exception:
            services.deny()
        if not identity.valid_deadline(until):
            services.deny()
        self.deadline = min(self.deadline, until)

    def permit_image(self, resource):
        self.pins()
        self._image_grant(resource)
        self.image_resource = deepcopy(resource)
        self.pins()

    def check(self):
        super().check()
        if self.image_resource is not None:
            self._image_grant(self.image_resource)
        self.pins()


def _hash(value):
    if type(value) is not str or contract.HEX.fullmatch(value) is None:
        services.deny()
    return value


def _extract(raw, asset, receipt):
    """No filesystem extraction. The declared exact scanned member only."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = _members(archive)
            member = members.get(asset["path"])
            if member is None or not 1 <= member.file_size <= MAX_BYTES:
                services.deny()
            source = _read(archive, member)
        if (type(asset["size"]) is not int or len(source) != asset["size"]
                or sha256(source).hexdigest() != asset["sha256"]
                or (asset["sha256"], asset["size"]) not in receipt.files):
            services.deny()
        return source
    except (ArchiveError, zipfile.BadZipFile, OSError, ValueError, TypeError, KeyError, RuntimeError):
        services.deny()


@mutation_service
def read_image(*, namespace, producer_batch_id, raw_sha256, receipt_digest, source_row_id,
               record_sha256, section, block_id, asset_id, asset_sha256, provider, subject_id,
               synthetic_fixtures_only=False, request_pins=None):
    scope = ImageScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    supplied = {"batch__producer_batch_id": services._identifier(producer_batch_id),
                "batch__raw_sha256": _hash(raw_sha256), "batch__digest": _hash(receipt_digest)}
    return _read_image(scope=scope, namespace=namespace, source_row_id=source_row_id,
                       record_sha256=record_sha256, section=section, block_id=block_id,
                       asset_id=asset_id, asset_sha256=_hash(asset_sha256), supplied=supplied)


@mutation_service
def read_record_image(*, namespace, source_row_id, record_sha256, section, block_id,
                      asset_id, provider, subject_id, synthetic_fixtures_only=False,
                      request_pins=None):
    """A record-only reader need not receive parent receipt or source-byte pins.

    The server resolves the immutable exact parent and asset under READ_INDEX,
    SCAN_READ and READ_RECORD, and grants the identical exact IMAGE_READ resource
    as the full-pin entry point. Only the derived image response fields return.
    """
    scope = ImageScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    result = _read_image(scope=scope, namespace=namespace, source_row_id=source_row_id,
                         record_sha256=record_sha256, section=section, block_id=block_id,
                         asset_id=asset_id, asset_sha256=None, supplied={})
    return {key: result[key] for key in (
        "image", "media_type", "projection_kind", "derivative_sha256",
        "status", "source_rights_verified", "scientific_approval", "publication_authorized",
    )}


def _read_image(*, scope, namespace, source_row_id, record_sha256, section,
                block_id, asset_id, asset_sha256, supplied):
    namespace = services._namespace(namespace)
    source_row_id = services._identifier(source_row_id)
    block_id = services._identifier(block_id)
    asset_id = services._identifier(asset_id)
    _hash(record_sha256)
    if type(section) is not str or section not in {"question", "answer"}:
        services.deny()
    scope.permit("READ_INDEX", {"namespace": namespace, "source_row_id": source_row_id})
    row = ArchiveRecord.objects.select_related("batch").filter(
        namespace=namespace, source_row_id=source_row_id, record_sha256=record_sha256,
        batch__namespace=namespace, **supplied,
    ).first()
    if row is None:
        services.deny()
    batch = row.batch
    producer_batch_id, raw_sha256, receipt_digest = (
        batch.producer_batch_id, batch.raw_sha256, batch.digest,
    )
    raw = bytes(batch.raw)
    scan_resource = {**services._resource(namespace, raw), "producer_batch_id": producer_batch_id}
    if scan_resource["raw_sha256"] != raw_sha256:
        services.deny()
    scope.permit("SCAN_READ", scan_resource)
    preview, receipt = services._scan(raw, scope)
    services._verify(batch, preview, receipt)
    record_resource = {
        **scan_resource, "preview_sha256": batch.preview_sha256, "receipt_digest": receipt_digest,
        "source_row_id": source_row_id, "record_sha256": record_sha256,
    }
    scope.permit("READ_RECORD", record_resource)
    if not 1 <= row.ordinal <= batch.record_count:
        services.deny()
    record = preview["records"][row.ordinal - 1]
    if row.record_payload != contract.canonical(record):
        services.deny()
    placement = [
        (index, block) for index, block in enumerate(record[section], 1)
        if block["id"] == block_id and block["type"] == "image" and block["asset_id"] == asset_id
    ]
    assets = [asset for asset in preview["assets"] if asset["id"] == asset_id
              and (asset_sha256 is None or asset["sha256"] == asset_sha256)]
    if len(placement) != 1 or len(assets) != 1:
        services.deny()
    ordinal, _ = placement[0]
    asset = assets[0]
    asset_sha256 = _hash(asset["sha256"])
    image_resource = {
        **record_resource, "batch_id": str(batch.pk), "record_id": str(row.pk),
        "manifest_sha256": batch.manifest_sha256, "section": section,
        "block_id": block_id, "block_ordinal": ordinal, "asset_id": asset_id,
        "asset_sha256": asset_sha256, "asset_size": asset["size"],
        "asset_width": asset["width"], "asset_height": asset["height"],
        "asset_media_type": asset["media_type"],
    }
    scope.permit_image(image_resource)
    services._check_receipt(receipt)
    source = _extract(raw, asset, receipt)
    try:
        png, width, height = project_raster(source, asset["media_type"], asset["width"], asset["height"])
    except RasterError:
        services.deny()
    # Validate output contract independently of the renderer, before disclosure.
    if (type(png) is not bytes or not 8 < len(png) <= MAX_BYTES or png == source
            or not png.startswith(b"\x89PNG\r\n\x1a\n")
            or type(width) is not int or type(height) is not int
            or not 1 <= width <= max(asset["width"], asset["height"])
            or not 1 <= height <= max(asset["width"], asset["height"])
            or width*height > NATIVE_MAX_PIXELS):
        services.deny()
    fresh = ArchiveRecord.objects.select_related("batch").filter(pk=row.pk).first()
    if (fresh is None or fresh.batch_id != batch.pk or fresh.namespace != namespace
            or fresh.record_sha256 != record_sha256 or fresh.source_row_id != source_row_id
            or fresh.ordinal != row.ordinal or fresh.record_payload != row.record_payload
            or bytes(fresh.batch.raw) != raw or fresh.batch.digest != receipt_digest):
        services.deny()
    services._verify(fresh.batch, preview, receipt)
    services._check_receipt(receipt)
    scope.pins()
    services._retain_response(scope, receipt)
    return {
        "namespace": namespace, "producer_batch_id": producer_batch_id,
        "receipt_digest": receipt_digest, "source_row_id": source_row_id,
        "record_sha256": record_sha256, "section": section, "block_id": block_id,
        "block_ordinal": ordinal, "asset_id": asset_id, "asset_sha256": asset_sha256,
        "source_width": asset["width"], "source_height": asset["height"],
        "width": width, "height": height, "media_type": "image/png",
        "image": png, "derivative_sha256": sha256(png).hexdigest(),
        "projection_kind": "PRIVATE_RASTER_DERIVATIVE",
        "status": "REVIEW_REQUIRED", "source_rights_verified": False,
        "scientific_approval": False, "publication_authorized": False,
    }
