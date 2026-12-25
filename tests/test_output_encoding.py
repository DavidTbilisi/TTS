"""Piped output must not crash on a legacy code page (Windows cp1252)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from TTS_ka.rich_progress import use_utf8_output

SRC = str(Path(__file__).resolve().parents[1] / "src")

# Runs the real CLI with synthesis and playback stubbed out. main() is called
# directly, as the installed TTS_ka / tts-ka commands do.
_CLI = """
import sys
from unittest.mock import AsyncMock, patch
from TTS_ka.main import main
sys.argv = ["tts-ka", "hello", "-l", "en", "-o", sys.argv[1]]
with patch("TTS_ka.main.fast_generate_audio", new=AsyncMock(return_value=True)), \\
     patch("TTS_ka.main.play_audio", return_value=True) as play:
    main()
print("PLAYED", play.call_count)
"""


def _legacy_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
    return {**env, "PYTHONIOENCODING": "cp1252", "PYTHONPATH": SRC}


def test_cli_plays_audio_when_output_is_piped(tmp_path) -> None:
    """The "⚡ Completed" line used to raise before playback started."""
    result = subprocess.run(
        [sys.executable, "-c", _CLI, str(tmp_path / "o.mp3")],
        capture_output=True, env=_legacy_env(), cwd=tmp_path, timeout=60,
    )
    out = result.stdout.decode("utf-8")
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert "⚡ Completed" in out
    assert "PLAYED 1" in out


@pytest.mark.parametrize("name", ["stdout", "stderr"])
def test_use_utf8_output_switches_stream(monkeypatch, name) -> None:
    raw = io.BytesIO()
    monkeypatch.setattr(sys, name, io.TextIOWrapper(raw, encoding="cp1252"))
    use_utf8_output()
    print("⚡ გამარჯობა", file=getattr(sys, name), flush=True)
    assert raw.getvalue().decode("utf-8").strip() == "⚡ გამარჯობა"


def test_use_utf8_output_without_a_console(monkeypatch) -> None:
    """pythonw.exe sets both streams to None."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    use_utf8_output()
