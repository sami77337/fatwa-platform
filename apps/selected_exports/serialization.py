"""Explicit transport contracts; no ORM dump, secrets, arbitrary paths or evaluation."""

import io
import re
import zipfile
from hashlib import sha256
from xml.sax.saxutils import escape

from apps.casework.services import CaseConflict
from apps.editorial_export.services import MAX_FILE_BYTES, ExportError, encode_csv, encode_json

MAX_ARCHIVE = 8 * 1024 * 1024
COLUMNS = (
    "ordinal",
    "kind",
    "identifier",
    "version_sha256",
    "metadata",
    "content",
    "relationships",
    "files",
)
# Defense in depth for recognizable credentials accidentally present in source
# text. Arbitrary personal information is not automatically redacted: sensitive
# source material requires the independent explicit human-owned grant.
# The credential-in-URL pattern keys on :// (a superset of matching only a
# scheme prefix) to avoid repeatedly scanning long scheme-like source text.
SECRET = re.compile(
    r"(?i)(?:\b(?:authorization\s*:\s*bearer|password|api[_-]?key|access[_-]?token|secret)\s*[:=]\s*\S+|\bbearer\s+[A-Za-z0-9._~+/-]{12,}|\bsk-[A-Za-z0-9_-]{20,}|://[^\s/:]+:[^\s/@]+@|[?&](?:token|key|secret|password|credential)=)"
)


def checked(value):
    if isinstance(value, str):
        if SECRET.search(value):
            raise CaseConflict("export_sensitive_marker")
    elif isinstance(value, dict):
        for key, child in value.items():
            checked(key)
            checked(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            checked(child)
    return value


def canonical(value):
    try:
        return encode_json(checked(value))
    except ExportError as exc:
        raise CaseConflict("export_serialization_bound") from exc


def digest(value):
    return sha256(canonical(value)).hexdigest()


# Explicit minimal SpreadsheetML package. Stored ZIP members and exact XML
# strings make replay deterministic, independent of installed office libraries.
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_XLSX_ESCAPE = re.compile(r"_x[0-9a-f]{4}_", re.I)
_MAX_XLSX_ROWS = 20
_MAX_XLSX_UTF16 = 32767


def _xlsx_text(value):
    # Data cells are exact JSON strings. XML entities are transport escapes;
    # literal SpreadsheetML _xHHHH_ sequences would be decoded by office
    # readers and are therefore rejected rather than reinterpreted or altered.
    if (
        len(value.encode("utf-16-le")) // 2 > _MAX_XLSX_UTF16
        or _XLSX_ESCAPE.search(value)
        or any(
            ord(char) < 0x20 and char not in "\t\n\r"
            or 0xFDD0 <= ord(char) <= 0xFDEF
            or (ord(char) & 0xFFFF) >= 0xFFFE
            for char in value
        )
    ):
        raise CaseConflict("export_xlsx_cell_bound")
    return escape(value)


def _xlsx(records):
    if len(records) > _MAX_XLSX_ROWS:
        raise CaseConflict("export_xlsx_rows_bound")
    prefix = (
        _XML + f'<worksheet xmlns="{_MAIN}">'
        '<sheetViews><sheetView workbookViewId="0" rightToLeft="1"/></sheetViews><sheetData>'
    ).encode("utf-8")
    suffix = b"</sheetData></worksheet>"
    parts = [prefix]
    size = len(prefix) + len(suffix)
    for number, row in enumerate([None, *records], 1):
        if row is not None:
            canonical(row)
        values = COLUMNS if row is None else [
            encode_json(row[key]).decode("utf-8")[:-1] for key in COLUMNS
        ]
        cells = [
            f'<c r="{chr(65 + col)}{number}" t="inlineStr"><is><t xml:space="preserve">'
            f'{_xlsx_text(value)}</t></is></c>'
            for col, value in enumerate(values)
        ]
        line = (f'<row r="{number}">' + "".join(cells) + "</row>").encode("utf-8")
        size += len(line)
        if size > MAX_FILE_BYTES:
            raise CaseConflict("export_serialization_bound")
        parts.append(line)
    parts.append(suffix)
    members = {
        "[Content_Types].xml": _XML + f'<Types xmlns="{_TYPES}">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>',
        "_rels/.rels": _XML + f'<Relationships xmlns="{_PACKAGE_REL}">'
        f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>',
        "xl/workbook.xml": _XML + f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}">'
        '<bookViews><workbookView/></bookViews>'
        '<sheets><sheet name="Records" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": _XML + f'<Relationships xmlns="{_PACKAGE_REL}">'
        f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>',
        "xl/worksheets/sheet1.xml": b"".join(parts),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as workbook:
        for name, content in sorted(members.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100600 << 16
            workbook.writestr(info, content.encode("utf-8") if isinstance(content, str) else content)
    if buffer.tell() > MAX_FILE_BYTES:
        raise CaseConflict("export_serialization_bound")
    return buffer.getvalue()


# Parquet v1 is a bounded projection, not a generic analytics store. A fixed
# writer version and explicit encoding options protect byte replay of durable
# artifacts; a different/missing runtime fails closed instead of silently
# producing different bytes under the same manifest format.
_PARQUET_VERSION = "25.0.1"
_PARQUET_JSON = ("metadata", "content", "relationships", "files")


def _parquet(records):
    if len(records) > 20:
        raise CaseConflict("export_parquet_rows_bound")
    size = 0
    rows = []
    for row in records:
        size += len(canonical(row))
        if size > MAX_FILE_BYTES:
            raise CaseConflict("export_serialization_bound")
        if type(row["ordinal"]) is not int or any(
            type(row[key]) is not str for key in ("kind", "identifier", "version_sha256")
        ):
            raise CaseConflict("export_parquet_scalar_type")
        rows.append({key: (encode_json(row[key]).decode("utf-8")[:-1]
                           if key in _PARQUET_JSON else row[key]) for key in COLUMNS})
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except (ImportError, OSError) as exc:
        raise CaseConflict("export_parquet_runtime") from exc
    if pa.__version__ != _PARQUET_VERSION:
        raise CaseConflict("export_parquet_runtime")
    schema = pa.schema(
        [pa.field(key, pa.int64() if key == "ordinal" else pa.string(), nullable=False)
         for key in COLUMNS],
        metadata={b"selected-export-contract": b"selected-export-parquet.v1",
                  b"json-columns": b"metadata,content,relationships,files"},
    )
    try:
        table = pa.Table.from_pylist(rows, schema=schema)
        buffer = pa.BufferOutputStream()
        pq.write_table(table, buffer, version="2.6", data_page_version="1.0",
                       compression="NONE", use_dictionary=False, write_statistics=False,
                       store_schema=True, row_group_size=20)
        raw = buffer.getvalue().to_pybytes()
    except (pa.ArrowException, OSError) as exc:
        raise CaseConflict("export_parquet_runtime") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise CaseConflict("export_serialization_bound")
    return raw


def data_file(format, records):
    if any(set(row) != set(COLUMNS) for row in records):
        raise CaseConflict("export_record_schema")
    try:
        if format == "JSON":
            return "records.json", canonical(
                {"schema": "selected-export-records.v1", "records": records}
            )
        if format == "JSONL":
            return "records.jsonl", b"".join(canonical(row) for row in records)
        if format == "CSV":
            checked(records)
            return "records.csv", encode_csv(COLUMNS, records)
        if format == "XLSX":
            return "records.xlsx", _xlsx(records)
        if format == "PARQUET":
            return "records.parquet", _parquet(records)
    except ExportError as exc:
        raise CaseConflict("export_serialization_bound") from exc
    raise CaseConflict("export_format_invalid")


def validate_new_data_scope(format, records):
    """Reject new impossible/oversized scopes, retaining historical artifact replay.

    JSONL's serializer has historically bounded each complete line and the ZIP,
    rather than its cumulative data member. Preserve exact bytes for existing
    admitted jobs, but reject new scopes exceeding the shared data-file bound.
    Stop counting as soon as the bound is exceeded instead of joining all lines.
    """
    if format == "JSONL":
        size = 0
        for row in records:
            _, raw = data_file(format, [row])
            size += len(raw)
            if size > MAX_FILE_BYTES:
                raise CaseConflict("export_serialization_bound")
        return
    _, raw = data_file(format, records)
    if len(raw) > MAX_FILE_BYTES:
        raise CaseConflict("export_serialization_bound")


def archive(*, job, records, files, outcomes):
    name, data = data_file(job.format, records)
    members = {name: data, **files}
    manifest = {
        "schema": "selected-export-manifest.v1",
        "bundle_id": str(job.pk),
        "created_at": job.created_at.isoformat(),
        "expires_at": job.expires_at.isoformat(),
        "scope": "private-selected-resources",
        "format": job.format,
        "files_requested": job.include_files,
        "requested": len(job.selection),
        "included": len(records),
        "outcomes": outcomes,
        "materials": [
            {
                key: row[key]
                for key in (
                    "ordinal",
                    "kind",
                    "identifier",
                    "version_sha256",
                    "relationships",
                    "files",
                )
            }
            for row in records
        ],
        "files": [
            {"path": path, "bytes": len(raw), "sha256": sha256(raw).hexdigest()}
            for path, raw in sorted(members.items())
        ],
        "contract": "Checksums verify bytes, not source authenticity or scholarly correctness. This private data export is not a system backup, public dataset or grant of redistribution rights.",
    }
    members["manifest.json"] = canonical(manifest)
    if sum(map(len, members.values())) > MAX_ARCHIVE:
        raise CaseConflict("export_archive_bound")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as bundle:
        for path, raw in sorted(members.items()):
            if not re.fullmatch(
                r"(?:records\.(?:json|jsonl|csv|xlsx|parquet)|manifest\.json|media/[0-9]{4}\.[a-z0-9]{2,4})",
                path,
            ):
                raise CaseConflict("export_path_invalid")
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100600 << 16
            bundle.writestr(info, raw)
    raw = buffer.getvalue()
    if len(raw) > MAX_ARCHIVE:
        raise CaseConflict("export_archive_bound")
    return raw, manifest
