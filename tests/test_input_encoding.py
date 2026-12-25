"""Piped and file text must survive whatever encoding Windows used for it."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from TTS_ka.readers.plain import decode_text, read_plain

SRC = str(Path(__file__).resolve().parents[1] / "src")
GEORGIAN = "გამარჯობა, მსოფლიო"

# Prints the text the CLI would synthesize, escaped so output encoding is irrelevant.
_CLI = """
import sys
from unittest.mock import AsyncMock, patch
from TTS_ka.main import main
sys.argv = ["tts-ka", "-l", "ka", "-n", "-o", sys.argv[1]]
with patch("TTS_ka.main.fast_generate_audio", new=AsyncMock(return_value=True)) as synth:
    main()
print("SPOKEN", ascii(synth.call_args.args[0]))
"""


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_decode_text_unicode_encodings(encoding) -> None:
    assert decode_text((GEORGIAN + "\r\n").encode(encoding)) == GEORGIAN + "\n"


def test_decode_text_falls_back_to_system_code_page() -> None:
    with patch("TTS_ka.readers.plain.locale.getpreferredencoding", return_value="cp1252"):
        assert decode_text("café".encode("cp1252")) == "café"


def test_decode_text_never_raises() -> None:
    with patch("TTS_ka.readers.plain.locale.getpreferredencoding", return_value="utf-8"):
        assert decode_text(b"ok \xff\xfe\xfa").startswith("ok ")
    assert decode_text(b"") == ""


def test_read_plain_utf16_file(tmp_path) -> None:
    """PowerShell 5.1 ``>`` writes UTF-16."""
    path = tmp_path / "ka.txt"
    path.write_bytes(GEORGIAN.encode("utf-16"))
    assert read_plain(str(path)) == GEORGIAN


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_cli_speaks_piped_georgian(tmp_path, encoding) -> None:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
    env.update(PYTHONIOENCODING="cp1252", PYTHONPATH=SRC)
    result = subprocess.run(
        [sys.executable, "-c", _CLI, str(tmp_path / "o.mp3")],
        input=GEORGIAN.encode(encoding), capture_output=True, env=env, cwd=tmp_path, timeout=60,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert f"SPOKEN {ascii(GEORGIAN)}" in result.stdout.decode("utf-8")
