"""Tests for TTS_ka.deps."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from TTS_ka.deps import (
    DepRow,
    check_clipboard,
    check_ffmpeg,
    check_speech_service,
    format_dep_report,
    run_dependency_check,
)


def _which(*present: str):
    """shutil.which stub: only *present* executables resolve."""
    return lambda cmd: f"/usr/bin/{cmd}" if cmd in present else None


@pytest.fixture(autouse=True)
def _no_network_probe():
    """Keep the live synthesis probe out of unit tests."""
    row = DepRow("speech service", True, "test synthesis ok")
    with patch("TTS_ka.deps.check_speech_service", return_value=row):
        yield


class TestCheckSpeechService:
    """--doctor must fail when edge-tts imports but the service rejects it."""

    @staticmethod
    def _doctor(chunks, error=None) -> int:
        class FakeCommunicate:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def stream(self):
                for chunk in chunks:
                    yield chunk
                if error:
                    raise error

        good = [DepRow(n, True, "ok") for n in ("edge-tts", "pydub", "ffmpeg")]
        with patch("edge_tts.Communicate", FakeCommunicate), \
             patch("TTS_ka.deps.check_speech_service", check_speech_service), \
             patch("TTS_ka.deps.collect_dep_rows", return_value=good):
            return run_dependency_check()

    def test_rejected_request_fails_without_leaking_url(self, capsys) -> None:
        error = RuntimeError("403, message='Invalid response status', url='wss://x?token=T'")
        assert self._doctor([], error) == 1
        out = capsys.readouterr().out
        assert "403" in out and "token=T" not in out
        assert "All set" not in out

    def test_no_audio_fails(self) -> None:
        assert self._doctor([{"type": "WordBoundary"}]) == 1

    def test_audio_passes(self, capsys) -> None:
        assert self._doctor([{"type": "audio", "data": b"x"}]) == 0
        assert "All set" in capsys.readouterr().out


def test_format_dep_report_smoke() -> None:
    rows = [
        DepRow("edge-tts", True, "ok"),
        DepRow("ffmpeg", True, "ffmpeg version 6"),
    ]
    text = format_dep_report(rows)
    assert "edge-tts" in text
    assert "ffmpeg" in text
    assert "[OK]" in text


def test_format_dep_report_shows_fix_for_failing_row() -> None:
    rows = [
        DepRow("edge-tts", True, "ok"),
        DepRow("pydub", True, "ok"),
        DepRow("ffmpeg", False, "not on PATH", fix="winget install Gyan.FFmpeg"),
    ]
    text = format_dep_report(rows)
    assert "fix: winget install Gyan.FFmpeg" in text


def test_format_dep_report_success_closer() -> None:
    rows = [
        DepRow("edge-tts", True, "ok"),
        DepRow("pydub", True, "ok"),
        DepRow("ffmpeg", True, "ok"),
    ]
    text = format_dep_report(rows)
    assert "All set" in text


def test_check_ffmpeg_missing_populates_fix() -> None:
    with patch("TTS_ka.deps.shutil.which", return_value=None):
        row = check_ffmpeg()
    assert not row.ok
    assert row.fix  # a platform-specific install command is present


class TestCheckClipboard:
    """`cb` needs a session clipboard helper on Linux; OS-native elsewhere."""

    def test_wayland_with_wl_paste_is_ok(self) -> None:
        with patch("TTS_ka.deps.sys.platform", "linux"), \
             patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}), \
             patch("TTS_ka.deps.shutil.which", _which("wl-paste", "xclip")):
            row = check_clipboard()
        assert row.ok
        assert "wl-paste" in row.detail

    def test_wayland_with_only_x11_helper_warns_about_stale_selection(self) -> None:
        with patch("TTS_ka.deps.sys.platform", "linux"), \
             patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}), \
             patch("TTS_ka.deps.shutil.which", _which("xsel")):
            row = check_clipboard()
        assert not row.ok
        assert "stale" in row.detail
        assert "wl-clipboard" in row.fix

    def test_x11_with_xclip_is_ok(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"}
        with patch("TTS_ka.deps.sys.platform", "linux"), \
             patch.dict(os.environ, env, clear=True), \
             patch("TTS_ka.deps.shutil.which", _which("xclip")):
            row = check_clipboard()
        assert row.ok
        assert "xclip" in row.detail

    def test_no_helper_reports_fix(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"}
        with patch("TTS_ka.deps.sys.platform", "linux"), \
             patch.dict(os.environ, env, clear=True), \
             patch("TTS_ka.deps.shutil.which", _which()):
            row = check_clipboard()
        assert not row.ok
        assert row.fix

    def test_windows_and_macos_are_built_in(self) -> None:
        for platform in ("win32", "darwin"):
            with patch("TTS_ka.deps.sys.platform", platform), \
                 patch("TTS_ka.deps.shutil.which", _which()):
                row = check_clipboard()
            assert row.ok, platform

    def test_clipboard_row_is_optional_not_critical(self) -> None:
        """A missing clipboard helper must not fail the whole doctor run."""
        rows = [
            DepRow("edge-tts", True, "ok"),
            DepRow("pydub", True, "ok"),
            DepRow("ffmpeg", True, "ok"),
            DepRow("clipboard", False, "no wl-paste / xclip / xsel"),
        ]
        text = format_dep_report(rows)
        assert "[opt]" in text
        with patch("TTS_ka.deps.collect_dep_rows", return_value=rows):
            assert run_dependency_check() == 0


@patch("TTS_ka.deps.collect_dep_rows")
def test_run_dependency_check_success(mock_collect) -> None:
    mock_collect.return_value = [
        DepRow("edge-tts", True, "ok"),
        DepRow("pydub", True, "ok"),
        DepRow("rich", True, "ok"),
        DepRow("soundfile", False, "optional"),
        DepRow("clipboard", False, "optional"),
        DepRow("ffmpeg", True, "ok"),
        DepRow("streaming player", False, "none"),
    ]
    assert run_dependency_check() == 0


@patch("TTS_ka.deps.collect_dep_rows")
def test_run_dependency_check_missing_ffmpeg(mock_collect) -> None:
    mock_collect.return_value = [
        DepRow("edge-tts", True, "ok"),
        DepRow("pydub", True, "ok"),
        DepRow("rich", True, "ok"),
        DepRow("soundfile", False, "optional"),
        DepRow("clipboard", False, "optional"),
        DepRow("ffmpeg", False, "missing"),
        DepRow("streaming player", True, "vlc"),
    ]
    assert run_dependency_check() == 1


@patch("TTS_ka.deps.collect_dep_rows")
def test_run_dependency_check_missing_edge(mock_collect) -> None:
    mock_collect.return_value = [
        DepRow("edge-tts", False, "ImportError"),
        DepRow("pydub", True, "ok"),
        DepRow("rich", True, "ok"),
        DepRow("soundfile", False, "optional"),
        DepRow("clipboard", False, "optional"),
        DepRow("ffmpeg", True, "ok"),
        DepRow("streaming player", True, "vlc"),
    ]
    assert run_dependency_check() == 1


class TestPdfReaderRow:
    def test_pdftotext_found(self):
        from TTS_ka.deps import check_pdf_reader
        with patch("TTS_ka.deps.shutil.which", return_value="/usr/bin/pdftotext"):
            row = check_pdf_reader()
        assert row.ok and "pdftotext" in row.detail

    def test_pypdf_only_suggests_poppler(self):
        from TTS_ka.deps import check_pdf_reader
        with patch("TTS_ka.deps.shutil.which", return_value=None), \
             patch("TTS_ka.deps.importlib.util.find_spec", return_value=object()):
            row = check_pdf_reader()
        assert not row.ok and "pypdf only" in row.detail and "poppler" in row.fix

    def test_nothing_installed(self):
        from TTS_ka.deps import check_pdf_reader
        with patch("TTS_ka.deps.shutil.which", return_value=None), \
             patch("TTS_ka.deps.importlib.util.find_spec", return_value=None):
            row = check_pdf_reader()
        assert not row.ok and "TTS_ka[readers]" in row.fix
