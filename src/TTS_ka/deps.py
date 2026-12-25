"""Runtime dependency checks (ffmpeg, players, Python stack)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import List, Optional

from .constants import VOICE_MAP


class MissingExtraError(RuntimeError):
    """An optional dependency (installed via a ``TTS_ka[extra]``) is missing."""

    def __init__(self, requirement: str, extra: str) -> None:
        super().__init__(f"{requirement}. Install with: pip install TTS_ka[{extra}]")
        self.extra = extra


@dataclass
class DepRow:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def _platform_fix(win: str, mac: str, linux: str) -> str:
    """Return the install command for the current platform."""
    if sys.platform.startswith("win"):
        return win
    if sys.platform == "darwin":
        return mac
    return linux


_FFMPEG_FIX = _platform_fix(
    win="winget install Gyan.FFmpeg  (or: choco install ffmpeg / scoop install ffmpeg)",
    mac="brew install ffmpeg",
    linux="sudo apt install ffmpeg  (or your distro's package manager)",
)

_PLAYER_FIX = _platform_fix(
    win="winget install mpv  (or install VLC)",
    mac="brew install mpv",
    linux="sudo apt install mpv  (or vlc)",
)


def _check_module(spec: str, import_name: str) -> DepRow:
    """Verify *import_name* is importable (distribution name *spec* for display)."""
    try:
        mod = importlib.import_module(import_name)
        ver = getattr(mod, "__version__", "")
        detail = f"import ok{f' ({ver})' if ver else ''}"
        return DepRow(spec, True, detail)
    except Exception as exc:  # pragma: no cover - import paths vary
        return DepRow(spec, False, str(exc))


def check_ffmpeg() -> DepRow:
    exe = shutil.which("ffmpeg")
    if not exe:
        return DepRow(
            "ffmpeg",
            False,
            "not on PATH - required for merging chunks / pydub MP3",
            fix=_FFMPEG_FIX,
        )
    try:
        r = subprocess.run(
            [exe, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode != 0:
            return DepRow("ffmpeg", False, f"exit {r.returncode}")
        first = (r.stdout or "").splitlines()[0] if r.stdout else "ok"
        return DepRow("ffmpeg", True, first.strip())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return DepRow("ffmpeg", False, str(exc))


def check_speech_service(timeout: float = 15.0) -> DepRow:
    """Synthesize one word: an importable edge-tts can still be rejected (403)."""
    import asyncio

    async def probe() -> bool:
        from edge_tts import Communicate

        # Read to the end: leaving early strands the open connection.
        got_audio = False
        async for chunk in Communicate("ok", VOICE_MAP["en"]).stream():
            got_audio |= chunk.get("type") == "audio" and bool(chunk.get("data"))
        return got_audio

    try:
        if asyncio.run(asyncio.wait_for(probe(), timeout)):
            return DepRow("speech service", True, "test synthesis ok")
        detail = "connected, but no audio returned"
    except Exception as exc:  # noqa: BLE001 - any failure means no speech
        # The handshake error embeds a token-bearing URL; keep it out of reports.
        detail = (str(exc).split(", url=")[0] or type(exc).__name__)[:160]
    return DepRow(
        "speech service",
        False,
        detail,
        fix="check your internet connection, then: pip install -U edge-tts",
    )


def check_streaming_player() -> DepRow:
    from .streaming_player import PlayerDetector

    path = PlayerDetector.find()
    if path:
        return DepRow("streaming player", True, f"first match: {path}")
    return DepRow(
        "streaming player",
        False,
        "none of vlc, mpv, ffplay, mplayer found - optional unless you use --stream",
        fix=_PLAYER_FIX,
    )


def check_clipboard() -> DepRow:
    """Report the helper that ``TTS_ka cb`` will use to read the clipboard.

    Only meaningful on Linux: Windows and macOS read the clipboard through the
    OS itself. Under Wayland, tkinter sees a stale XWayland selection, so
    wl-clipboard is what makes `cb` correct there.
    """
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return DepRow("clipboard", True, "built in (OS clipboard)")

    wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
    if wayland and shutil.which("wl-paste"):
        return DepRow("clipboard", True, "wl-paste (Wayland)")
    for exe, label in (("xclip", "xclip (X11)"), ("xsel", "xsel (X11)")):
        if shutil.which(exe):
            if wayland:
                return DepRow(
                    "clipboard",
                    False,
                    f"only {exe} found - on Wayland it reads a stale X11 selection",
                    fix="sudo apt install wl-clipboard  (or your distro's package manager)",
                )
            return DepRow("clipboard", True, label)
    return DepRow(
        "clipboard",
        False,
        "no wl-paste / xclip / xsel - `cb` cannot read the clipboard",
        fix=(
            "sudo apt install wl-clipboard"
            if wayland
            else "sudo apt install xclip  (or xsel)"
        ),
    )


def check_pdf_reader() -> DepRow:
    """Report which PDF text extractor ``readers.pdf`` will use."""
    if shutil.which("pdftotext"):
        return DepRow("pdf reader", True, "pdftotext (poppler)")
    fix = _platform_fix(
        win="install poppler (e.g. scoop install poppler) for cleaner text",
        mac="brew install poppler  (cleaner text than pypdf)",
        linux="sudo apt install poppler-utils  (cleaner text than pypdf)",
    )
    if importlib.util.find_spec("pypdf") is not None:
        return DepRow("pdf reader", False,
                      "pypdf only - hyphenated words in typeset books may be read as fragments",
                      fix=fix)
    return DepRow("pdf reader", False, "none - PDF input needs pdftotext or pypdf",
                  fix=f"{fix}  or: pip install TTS_ka[readers]")


def check_soundfile() -> DepRow:
    if importlib.util.find_spec("soundfile") is None:
        return DepRow(
            "soundfile",
            False,
            "optional - faster merges when available",
            fix="pip install soundfile",
        )
    return _check_module("soundfile", "soundfile")


def check_chunk_cache() -> DepRow:
    """Report where synthesized chunks are cached and how much space they use."""
    from . import chunk_cache

    cache = chunk_cache.get_cache()
    if cache is None:
        return DepRow("chunk cache", False, "disabled (TTS_KA_CACHE=0 or config \"cache\": false)")
    files, size = cache.usage()
    cap = cache.max_bytes / 1_048_576
    return DepRow("chunk cache", True,
                  f"{cache.root}  ({files} files, {size / 1_048_576:.1f} of {cap:.0f} MB)")


def collect_dep_rows() -> List[DepRow]:
    rows: List[DepRow] = []
    rows.append(_check_module("edge-tts", "edge_tts"))
    rows.append(_check_module("pydub", "pydub"))
    rows.append(check_soundfile())
    rows.append(check_ffmpeg())
    rows.append(check_streaming_player())
    rows.append(check_clipboard())
    rows.append(check_pdf_reader())
    rows.append(check_chunk_cache())
    return rows


_CRITICAL_NAMES = ("edge-tts", "pydub", "ffmpeg", "speech service")
_OPTIONAL_NAMES = frozenset({"soundfile", "streaming player", "clipboard", "pdf reader",
                             "chunk cache"})


def format_dep_report(rows: Optional[List[DepRow]] = None) -> str:
    rows = rows or collect_dep_rows()
    lines = ["TTS_ka dependency check", "=" * 40]
    w = max(len(r.name) for r in rows) if rows else 10
    for r in rows:
        if r.ok:
            flag = "OK"
        elif r.name in _OPTIONAL_NAMES:
            flag = "opt"
        else:
            flag = "!!"
        tag = f"[{flag}]".ljust(5)  # "[OK]" / "[opt]" / "[!!]" share one column
        lines.append(f"  {tag}  {r.name.ljust(w)}  {r.detail}")
        if not r.ok and r.fix:
            lines.append(f"  {' ' * 7}{' ' * w}  fix: {r.fix}")
    lines.append("")
    lines.append("ffmpeg: required for long/chunked output and reliable MP3 handling.")
    lines.append("streaming player: needed only for --stream (live playback while generating).")
    lines.append("clipboard: needed only for `tts-ka cb` (speak what you copied).")
    lines.append("pdf reader: needed only for PDF input.")
    if all(r.ok for r in rows if r.name in _CRITICAL_NAMES):
        lines.append("")
        lines.append('All set — try: tts-ka "Hello world" -l en')
    return "\n".join(lines)


def run_dependency_check() -> int:
    """Print report to stdout; return 0 if critical deps OK, else 1."""
    rows = collect_dep_rows()
    rows.append(check_speech_service())
    print(format_dep_report(rows))
    bad = [r for r in rows if r.name in _CRITICAL_NAMES and not r.ok]
    if bad:
        print("Fix the items marked [!!] above, then run again.", file=sys.stderr)
        return 1
    return 0
