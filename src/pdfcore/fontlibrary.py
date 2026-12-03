"""Look up original font candidates from a private, administrator-managed directory."""

from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
import os
from pathlib import Path
import re
import stat
import struct
from threading import Lock
from typing import Iterator

from fontTools.ttLib import TTFont

from pdfcore import fontassets


MAX_FONT_BYTES = 32 * 1024 ** 2
_MAX_DIRECTORY_ENTRIES = 256
_MAX_CANDIDATES = 8
_FONT_TYPES = {".ttf", ".otf", ".ttc"}
_FONT_SIGNATURES = (b"\x00\x01\x00\x00", b"OTTO", b"ttcf", b"true")
_FONT_ERRORS = fontassets.FONT_ERRORS + (struct.error, TypeError, OverflowError)


def _key(name):
    return re.sub(r"[^\w]", "", re.sub(r"^[A-Z]{6}\+", "", name).casefold())


def _signature(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


@dataclass(frozen=True)
class _FontFile:
    path: Path
    signature: tuple[int, int, int, int, int]


def _valid(st):
    return stat.S_ISREG(st.st_mode) and 0 < st.st_size <= MAX_FONT_BYTES


@contextmanager
def _checked_stream(file):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(file.path, flags)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not _valid(before) or _signature(before) != file.signature:
            raise OSError("Font file changed before reading")
        yield stream, before.st_size
        if _signature(os.fstat(stream.fileno())) != file.signature:
            raise OSError("Font file changed while reading")


def _read(file):
    try:
        with _checked_stream(file) as (stream, size):
            data = stream.read(size + 1)
            if len(data) != size:
                return None
    except OSError:
        return None
    return data


def _aliases(file):
    aliases = set()
    try:
        with _checked_stream(file) as (stream, _):
            header = stream.read(12)
            if not header.startswith(_FONT_SIGNATURES):
                return frozenset()
            for index in range(fontassets.face_count(header)):
                # TTFont owns its lazy reader. Duplicate the checked descriptor
                # so closing one face cannot close the file used for attestation
                # or reopen a path that can change after the original check.
                with os.fdopen(os.dup(stream.fileno()), "rb") as face_stream:
                    with TTFont(face_stream, fontNumber=index, lazy=True, recalcTimestamp=False) as font:
                        metadata = fontassets.face_metadata(font)
                        if metadata:
                            aliases.update(key for alias in metadata[1] if (key := _key(alias)))
    except _FONT_ERRORS:
        return frozenset()
    return frozenset(aliases)


class FontLibrary:
    """A lazy index of embeddable faces. The caller still verifies identity."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self._index = {}
        self._lock = Lock()

    def _scan(self):
        files = []
        try:
            with os.scandir(self.directory) as entries:
                for index, entry in enumerate(islice(entries, _MAX_DIRECTORY_ENTRIES + 1)):
                    if index == _MAX_DIRECTORY_ENTRIES:
                        # Reject an oversized directory as a whole; an arbitrary
                        # partial result would depend on filesystem iteration order.
                        return []
                    path = Path(entry.path)
                    if path.suffix.lower() not in _FONT_TYPES:
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if _valid(st):
                        files.append(_FontFile(path, _signature(st)))
        except OSError:
            return []
        return sorted(files, key=lambda file: (file.path.name.casefold(), file.path.name))

    def _matches(self, wanted):
        with self._lock:
            refreshed = {}
            exact, prefixes = [], []
            for file in self._scan():
                aliases = self._index.get(file)
                if aliases is None:
                    aliases = _aliases(file)
                refreshed[file] = aliases
                if wanted in aliases:
                    exact.append(file)
                elif len(wanted) >= 20 and any(alias.startswith(wanted) for alias in aliases):
                    # MuPDF may truncate long PostScript names in extracted spans.
                    prefixes.append(file)
            self._index = refreshed
            return (exact + prefixes)[:_MAX_CANDIDATES]

    def candidates(self, original_name: str) -> Iterator[bytes]:
        wanted = _key(original_name)
        if not wanted:
            return
        for file in self._matches(wanted):
            data = _read(file)
            if data is not None:
                yield data
            del data
