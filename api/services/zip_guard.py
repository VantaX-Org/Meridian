"""The one decompression guard for every uploaded zip container: xlsx, xlsm, docx, pptx and plain zip archives.

``check`` reads only the zip's central directory (plus the first four bytes of each entry, to spot a nested archive)
and refuses, before anything is unpacked:

* a file that is not a zip at all (422);
* more than ``MERIDIAN_UPLOAD_ZIP_MAX_ENTRIES`` entries (default 1000; a real workbook holds tens of parts) (413);
* more than ``MERIDIAN_UPLOAD_ZIP_MAX_UNPACKED_MB`` declared uncompressed bytes in all (default 500 MB) (413);
* an entry, or the whole file, that expands more than ``MERIDIAN_UPLOAD_ZIP_MAX_RATIO`` times (default 250; office
  XML compresses 5 to 50 times, a deflate bomb about 1000), counted only past 1 MB unpacked so a small, very
  regular part never trips it (413);
* an entry name that is absolute, holds a ``..`` segment, a backslash, a drive letter or a NUL byte (422);
* an entry that is itself an archive (by name or by its first bytes), unless the caller reads archives of
  workbooks (``allow_nested``, one level, each member checked again) or stores members as opaque attachments; the
  OOXML ``*/embeddings/`` parts are exempt, because no reader here opens them (422).

``file_size`` is the declared size, and zipfile never reads past it, so the declared sizes bound what any reader
(openpyxl, pandas, calamine, python-docx) can unpack. tests/test_zip_guard.py proves each refusal with a crafted
archive, and its inventory test fails when a module in api/ or workers/ opens an uploaded workbook or zip without
passing through here.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePosixPath
from typing import Optional

_RATIO_FLOOR = 1024 * 1024
_ARCHIVE_EXT = (".zip", ".jar", ".war", ".ear", ".7z", ".rar", ".gz", ".tgz", ".tar", ".bz2", ".xz", ".zst")
_ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"7z\xbc\xaf", b"Rar!", b"\x1f\x8b", b"BZh", b"\xfd7zXZ",
                  b"\x28\xb5\x2f\xfd")
_EMBEDDED = re.compile(r"^(xl|word|ppt)/embeddings/")
_DRIVE = re.compile(r"^[A-Za-z]:")


TOO_LARGE = "This file is too large once unpacked."


class ZipRejected(ValueError):
    """An upload the guard refuses: ``status`` is 413 for a size limit, 422 for a malformed or unsafe archive."""

    def __init__(self, detail: str, status: int = 422) -> None:
        super().__init__(detail)
        self.status = status


def _limits() -> tuple[int, int, int]:
    from api.config import settings

    return (settings.upload_zip_max_entries, settings.upload_zip_max_unpacked_mb * 1024 * 1024,
            settings.upload_zip_max_ratio)


def is_zip(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04" or data[:4] == b"PK\x05\x06"


def unsafe_name(name: str) -> bool:
    if not name or "\x00" in name or "\\" in name or name.startswith("/") or _DRIVE.match(name):
        return True
    return ".." in PurePosixPath(name).parts


def check(data: bytes, *, allow_nested: bool = False, budget: Optional[list[int]] = None) -> None:
    """Refuse ``data`` unless it is a zip within every limit above. ``budget`` is a one-item list of bytes still
    allowed, shared across an archive and its members (it is decremented); None starts a fresh budget."""
    max_entries, max_bytes, max_ratio = _limits()
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError) as e:
        raise ZipRejected("This file is not a valid zip container (xlsx, docx or zip).") from e
    with z:
        infos = z.infolist()
        if len(infos) > max_entries:
            raise ZipRejected(f"This file holds more than {max_entries} parts.", 413)
        total = sum(i.file_size for i in infos)
        left = budget if budget is not None else [max_bytes]
        left[0] -= total
        if left[0] < 0:
            raise ZipRejected(TOO_LARGE, 413)
        packed = sum(i.compress_size for i in infos)
        if total > _RATIO_FLOOR and total > max_ratio * max(packed, 1):
            raise ZipRejected("This file expands far more than a real document does (a decompression bomb).", 413)
        for i in infos:
            if unsafe_name(i.filename):
                raise ZipRejected("An entry in this file has an unsafe path (absolute, '..' or a drive letter).")
            if i.file_size > _RATIO_FLOOR and i.file_size > max_ratio * max(i.compress_size, 1):
                raise ZipRejected("This file expands far more than a real document does (a decompression bomb).",
                                  413)
            if allow_nested or i.is_dir() or _EMBEDDED.match(i.filename):
                continue
            if i.filename.lower().endswith(_ARCHIVE_EXT) or _head(z, i).startswith(_ARCHIVE_MAGIC):
                raise ZipRejected("This file holds another archive inside it; upload the inner file itself.")


def _head(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        with z.open(info) as f:
            return f.read(4)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as e:
        # encrypted, unknown compression or a damaged entry: no reader here can open it either
        raise ZipRejected("An entry in this file cannot be read (encrypted or damaged).") from e


def check_if_zip(data: bytes, **kw: object) -> None:
    """``check`` when ``data`` is a zip; nothing for a CSV, an XLS (BIFF) or XML spreadsheet. For readers that sniff
    the content (pandas opens any zip as xlsx, whatever the file is called)."""
    if is_zip(data):
        check(data, **kw)  # type: ignore[arg-type]
