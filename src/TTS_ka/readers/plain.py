"""Plain-text reader. Default fallback when no extension matches."""

from __future__ import annotations

import codecs
import locale


def decode_text(data: bytes) -> str:
    """Decode text of unknown origin: BOM, then UTF-8, then the system code page.

    Windows pipes and files mix UTF-8, UTF-16 (PowerShell 5.1 ``>``) and legacy
    code pages. Text that is valid UTF-8 is practically never anything else, so
    trying it strictly first is safe.
    """
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode(locale.getpreferredencoding(False), errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_plain(path: str) -> str:
    """Read *path* as text (see :func:`decode_text`) and return its contents."""
    with open(path, "rb") as f:
        return decode_text(f.read())
