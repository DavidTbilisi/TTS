"""Ultra-Fast Text-to-Speech CLI tool."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Dict, Optional

from .rich_progress import LANG_FLAG, cprint as _cprint, use_utf8_output
from .readers.plain import decode_text


def _warn_no_player(file_path: str) -> None:
    """Tell the user where the audio is when no player opened it automatically."""
    abs_path = os.path.abspath(file_path)
    print(
        f"Saved {abs_path}. No audio player opened it automatically — open it manually.",
        file=sys.stderr,
    )
    if not sys.platform.startswith("win") and sys.platform != "darwin":
        print("Install mpv or vlc to enable auto-play.", file=sys.stderr)


def _print_welcome() -> None:
    """Friendly no-args banner: the common example plus where to go next."""
    if is_first_run():
        print("Looks like your first run — verify your setup with: tts-ka --doctor")
        print()
        mark_first_run_done()
    print("TTS_ka — text to speech for Georgian, Russian, English, and French.")
    print()
    print("Languages:  en (English)   ru (Russian)   ka / ka-m (Georgian female/male)   fr (French)")
    print()
    print("Try:")
    print('  tts-ka "Hello world" -l en      Speak some text')
    print("  tts-ka cb                       Speak whatever you copied (clipboard)")
    print("  tts-ka file.txt -l ru           Speak a file")
    print()
    print("Next:")
    print("  tts-ka --doctor                 Verify ffmpeg / players / Python deps")
    print("  tts-ka --help-full              All options and examples")


from .fast_audio import (
    GenerationFailed,
    MergeFailed,
    discard_empty_output,
    fast_generate_audio,
    generate_audio_with_subs,
    generation_failed,
    play_audio,
)
from .streaming_player import stop_active_streaming_player
from .ultra_fast import (
    EmptyInputError,
    OPTIMAL_WORKERS,
    get_optimal_settings,
    smart_generate_long_text,
)
from .simple_help import show_simple_help, show_troubleshooting
from .constants import STREAMING_CHUNK_SECONDS, VOICE_MAP
from .user_config import (
    apply_env_from_config,
    argparse_defaults_from_config,
    default_config_path,
    is_first_run,
    load_user_config,
    mark_first_run_done,
    resolved_playback_flags,
)
from . import voices as _voices
from . import prosody as _prosody
from .readers import READERS, read_file as _read_file, MissingExtraError, PageRangeError
from . import metadata as _metadata
from . import subtitles as _subtitles
from . import completion as _completion
from . import chunk_cache as _chunk_cache
from . import notify as _notify
from .not_reading import replace_not_readable


def format_cli_version_info() -> str:
    """Return version line, runtime facts, and PyPI distribution metadata when available."""
    from . import __version__ as pkg_ver

    lines = [
        f"TTS_ka {pkg_ver}",
        f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        f"Executable: {sys.executable}",
        f"Platform: {sys.platform}",
    ]
    try:
        from importlib.metadata import PackageNotFoundError, metadata, version

        dist_ver = version("TTS_ka")
        lines.append(f"Distribution version: {dist_ver}")
        meta = metadata("TTS_ka")
        name = meta.get("Name")
        if name:
            lines.append(f"Name: {name}")
        summary = meta.get("Summary")
        if summary:
            lines.append(f"Summary: {summary}")
        author = meta.get("Author")
        if author:
            lines.append(f"Author: {author}")
        author_email = meta.get("Author-email")
        if author_email:
            lines.append(f"Author-email: {author_email}")
        license_name = meta.get("License")
        if license_name:
            lines.append(f"License: {license_name}")
        home = meta.get("Home-page")
        if home:
            lines.append(f"Home-page: {home}")
        rp = meta.get("Requires-Python")
        if rp:
            lines.append(f"Requires-Python: {rp}")
        req = meta.get_all("Requires-Dist")
        if req:
            preview = ", ".join(req[:8])
            if len(req) > 8:
                preview += f", … (+{len(req) - 8} more)"
            lines.append(f"Requires-Dist: {preview}")
    except PackageNotFoundError:
        lines.append("Distribution: not installed as a package (metadata unavailable)")
    except Exception as exc:  # pragma: no cover - defensive
        lines.append(f"Distribution metadata: unavailable ({exc})")

    return "\n".join(lines)


def _make_emitter(enabled: bool, stream) -> Callable[[Dict[str, Any]], None]:
    """Return a function that writes one JSON event per line to *stream*."""
    if not enabled:
        return lambda _event: None

    def emit(event: Dict[str, Any]) -> None:
        stream.write(json.dumps(event, ensure_ascii=False))
        stream.write("\n")
        stream.flush()
    return emit


async def _run_preview(text: str, voice_id: str, output_path: str) -> bool:
    """Generate a short sample with *voice_id* into *output_path*; False on failure."""
    return await fast_generate_audio(text, "en", output_path, quiet=True, voice=voice_id)


def _resolve_output_path(raw: Optional[str], force: bool = False,
                          fallback: str = "data.mp3") -> str:
    """Normalize an output path.

    - When *raw* is None, return *fallback* unchanged (silent overwrite, used
      for both the legacy ``data.mp3`` default and config-derived paths).
    - Otherwise infer a ``.mp3`` extension if missing, create any missing parent
      directories, and refuse to overwrite an existing file unless *force* is set.

    Raises SystemExit(2) with a stderr message on overwrite conflict.
    """
    if raw is None:
        parent = os.path.dirname(fallback)
        if parent:
            os.makedirs(parent, exist_ok=True)
        return fallback
    path = raw
    if not os.path.splitext(path)[1]:
        path = path + ".mp3"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if os.path.exists(path) and not force:
        print(
            f"Error: '{path}' already exists. Pass --force to overwrite.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return path


def _read_clipboard_linux() -> str:
    """Read the clipboard on Linux via the session's own clipboard helper.

    Preferred over tkinter on Linux: under Wayland, tkinter talks to XWayland
    and returns a *stale* X11 selection (or nothing) when the compositor does
    not bridge clipboards, so ``wl-paste`` is the only authoritative source.
    Returns an empty string when no helper is installed or the clipboard is
    empty.
    """
    candidates = []
    if os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(["wl-paste", "--no-newline"])
    candidates.append(["xclip", "-selection", "clipboard", "-o"])
    candidates.append(["xsel", "--clipboard", "--output"])

    for cmd in candidates:
        if shutil.which(cmd[0]) is None:
            continue
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
        except Exception:
            continue
        # Non-zero usually just means "nothing is copied" — try the next helper.
        if result.returncode == 0 and result.stdout:
            return result.stdout
    return ""


def _read_clipboard() -> str:
    """Read clipboard text using stdlib — no third-party dependencies.

    On Linux the session clipboard helper wins (see ``_read_clipboard_linux``);
    elsewhere tkinter is tried first, then platform-specific fallbacks.
    Returns an empty string when the clipboard cannot be accessed.
    """
    if sys.platform.startswith("linux"):
        text = _read_clipboard_linux()
        if text:
            return text

    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            return root.clipboard_get()
        finally:
            root.destroy()
    except Exception:
        pass

    if sys.platform.startswith("win"):
        try:
            result = subprocess.run(
                ["powershell", "-command", "Get-Clipboard"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.rstrip("\n")
        except Exception:
            pass

    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["pbpaste"], capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                return result.stdout
        except Exception:
            pass

    return ""


def resolve_positional_text_source(text: str) -> str:
    """Map clipboard shorthands to ``clipboard`` unless they name a real file.

    Recognizes ``cb``, ``clip``, and ``paste`` (case-insensitive). If such a
    string is an existing file path, it is left unchanged.
    """
    stripped = text.strip()
    lowered = stripped.lower()
    if lowered not in {"cb", "clip", "paste"}:
        return text
    candidate = os.path.expanduser(stripped)
    if os.path.isfile(candidate):
        return stripped
    return "clipboard"


def get_input_text(text_input: str, pages: Optional[str] = None) -> str:
    """Process text input — handle clipboard, file paths, or direct text.

    *pages* selects PDF pages (``--pages``); the caller has already checked
    that the input is a file.
    """
    if text_input == "clipboard":
        text = _read_clipboard().replace("\r\n", "\n")
        if not text.strip():
            print("No text was copied from the clipboard.", file=sys.stderr)
            return ""
        return text

    if os.path.exists(text_input) and os.path.isfile(text_input):
        try:
            return _read_file(text_input, pages=pages)
        except MissingExtraError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            raise SystemExit(2)
        except PageRangeError as exc:
            print(f"Error: --pages: {exc}", file=sys.stderr)
            raise SystemExit(2)

    return text_input


def _looks_like_missing_file(text: str) -> bool:
    """True when *text* is a single token that reads as a file path but does not exist.

    Catches typos like ``tts-ka chaptr1.pdf``, which would otherwise be spoken
    aloud as the literal filename.
    """
    s = text.strip()
    if not s or any(c.isspace() for c in s) or os.path.exists(os.path.expanduser(s)):
        return False
    ext = os.path.splitext(s)[1].lower()
    if ext in READERS:
        return True
    return bool(ext) and ext != "." and ("/" in s or os.sep in s)


def _maybe_serve(argv: list) -> bool:
    """If argv invokes `TTS_ka serve ...`, handle it and return True."""
    if not argv or argv[0] != "serve":
        return False
    serve_parser = argparse.ArgumentParser(prog="TTS_ka serve")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=7777)
    serve_parser.add_argument("--token", default=None,
                              help="API token; overrides TTS_API_TOKEN env var.")
    sargs = serve_parser.parse_args(argv[1:])
    from . import server
    try:
        server.run_server(host=sargs.host, port=sargs.port, token=sargs.token)
    except server.MissingExtraError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    return True


class Terminated(KeyboardInterrupt):
    """SIGTERM, raised like Ctrl+C so the same cleanup runs; exits 143 instead of 130."""


def _raise_terminated(signum: int, frame: object) -> None:
    raise Terminated()


def _install_sigterm_handler() -> None:
    # Python's default SIGTERM exits without cleanup, leaving a headless mpv (--idle) to
    # play on and idle forever. A flatpak mpv sits in its own process group, so the
    # caller's `kill -- -PGID` can't reach it either: only we can stop it.
    if signal.getsignal(signal.SIGTERM) is signal.SIG_DFL:
        signal.signal(signal.SIGTERM, _raise_terminated)


def _interrupt_exit_code(exc: KeyboardInterrupt) -> int:
    return 143 if isinstance(exc, Terminated) else 130


def main() -> None:
    use_utf8_output()
    if _maybe_serve(sys.argv[1:]):
        return
    _install_sigterm_handler()

    cfg_parser = argparse.ArgumentParser(add_help=False)
    cfg_parser.add_argument("--config", metavar="PATH", default=None)
    cfg_ns, argv_rest = cfg_parser.parse_known_args()

    cfg = load_user_config(cfg_ns.config)
    apply_env_from_config(cfg)
    defs = argparse_defaults_from_config(cfg)

    dc = str(default_config_path()).replace("\\", "/")
    epilog = f"""
EXAMPLES:
  %(prog)s "Hello world" -l en                     # Quick English (-l = --lang)
  %(prog)s "გამარჯობა" --lang ka                   # Georgian with auto-optimization
  %(prog)s file.txt -l ru                          # Russian from file
  %(prog)s cb                                      # Clipboard: cb / clip / paste
  %(prog)s "text" --lang ka -o out/clip.mp3       # Custom output path
  %(prog)s serve --port 7777                       # Run REST server
  %(prog)s --version                               # Version and metadata
  %(prog)s --check-deps                            # ffmpeg, players, Python deps

LANGUAGES: 🇬🇪 ka / ka-m (Georgian female/male) | 🇷🇺 ru | 🇬🇧 en | 🇫🇷 fr
CONFIG: %(prog)s --config PATH.json  |  env TTS_KA_CONFIG  |  {dc}
For comprehensive help with examples: %(prog)s --help-full
"""

    parser = argparse.ArgumentParser(
        description="🚀 Ultra-Fast TTS - Georgian, Russian, English, French generation",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )

    parser.add_argument(
        "-V",
        "--version",
        action="store_true",
        dest="show_version",
        help="Print version, Python, platform, and package metadata, then exit.",
    )
    parser.add_argument(
        "--check-deps",
        "--doctor",
        action="store_true",
        dest="check_deps",
        help="Diagnose setup: ffmpeg, streaming player, and Python deps with fix commands; exit 1 if critical deps missing. (--doctor is an alias)",
    )

    parser.add_argument(
        "text",
        nargs="?",
        help='Text to convert (file path, "clipboard", cb/clip/paste, or direct text)',
    )
    parser.add_argument(
        "-l",
        "--lang",
        default=defs["lang"],
        choices=list(VOICE_MAP),
        help="Language: ka=Georgian female, ka-m=Georgian male, ru=Russian, en=English (UK), en-US=English (US), fr=French",
    )
    parser.add_argument(
        "-c",
        "--chunk-seconds",
        type=int,
        default=defs["chunk_seconds"],
        help="Chunk size in seconds (0=auto-detect, 20-60 recommended)",
    )
    parser.add_argument(
        "-j",
        "--parallel",
        type=int,
        default=defs["parallel"],
        help=f"Parallel workers (0=auto, 2-8 recommended, max={OPTIMAL_WORKERS})",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=defs["output"],
        metavar="PATH",
        help="Output MP3 file path (default: data.mp3)",
    )
    parser.add_argument(
        "--pages",
        default=None,
        metavar="SPEC",
        help="PDF input: read only these pages (1-based), e.g. 20-24, 1-3,7, 10-",
    )
    parser.add_argument(
        "-n",
        "--no-play",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Skip automatic audio playback",
    )
    parser.add_argument(
        "--turbo",
        action="store_true",
        help="No-op: auto-optimization is already the default (kept for scripts and older docs).",
    )
    parser.add_argument(
        "--no-turbo",
        "--legacy",
        action="store_true",
        default=argparse.SUPPRESS,
        dest="no_turbo",
        help="Disable auto-optimization (legacy mode); --legacy is an alias",
    )
    parser.add_argument(
        "-s",
        "--stream",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Enable streaming playback (audio starts playing while still generating)",
    )
    parser.add_argument(
        "--no-gui",
        action="store_true",
        default=argparse.SUPPRESS,
        dest="no_gui",
        help="Streaming: headless VLC (dummy). Default: one GUI window, playlist grows with chunks (Windows).",
    )
    parser.add_argument(
        "--player",
        default=None,
        help="Preferred streaming player name (e.g. vlc, mpv, ffplay, mplayer). "
             "Falls back to auto-detection if not found.",
    )
    parser.add_argument(
        "--no-keys",
        action="store_true",
        help="Don't read playback keys (space pause, n next, +/- speed, q quit) "
             "from the terminal while streaming",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Linux: don't show the desktop notification with the estimated reading time "
             "(also TTS_KA_NOTIFY=0 or \"notify\": false in the config)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite output file if it already exists",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="ID3 title (TIT2) to embed in the output MP3.",
    )
    parser.add_argument(
        "--author",
        default=None,
        help="ID3 artist/author (TPE1) to embed in the output MP3.",
    )
    parser.add_argument(
        "--album",
        default=None,
        help="ID3 album (TALB) to embed in the output MP3.",
    )
    parser.add_argument(
        "--cover",
        default=None,
        help="Path to a JPEG/PNG to embed as the cover image (APIC).",
    )
    parser.add_argument(
        "--chapters",
        default=None,
        help="Path to a JSON file with [{title, start_ms, end_ms}, ...] chapter entries.",
    )
    parser.add_argument(
        "--srt",
        action="store_true",
        help="Write an SRT subtitle file next to the output MP3.",
    )
    parser.add_argument(
        "--vtt",
        action="store_true",
        help="Write a WebVTT subtitle file next to the output MP3.",
    )
    parser.add_argument(
        "--voice",
        default=None,
        help="Specific voice ID (e.g. en-US-JennyNeural). "
             "If given, --lang is inferred from the voice locale.",
    )
    parser.add_argument(
        "--rate",
        default=defs.get("rate"),
        help="Speech rate as a signed percentage (e.g. +30%%, -20%%). "
             "Config key: rate.",
    )
    parser.add_argument(
        "--pitch",
        default=defs.get("pitch"),
        help="Pitch shift in Hz or %% (e.g. +5Hz, -2Hz, +10%%). Config key: pitch.",
    )
    parser.add_argument(
        "--volume",
        default=defs.get("volume"),
        help="Volume as a signed percentage (e.g. +10%%, -25%%). Config key: volume.",
    )
    parser.add_argument(
        "--list-voices",
        action="store_true",
        help="Print available voices and exit. Combine with --lang to filter.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON events on stdout; suppress decorative output.",
    )
    parser.add_argument(
        "--preview-voice",
        default=None,
        metavar="VOICE_ID",
        help="Generate and play a short sample with the given voice, then exit.",
    )
    parser.add_argument(
        "-H",
        "--help-full",
        action="store_true",
        help="Show comprehensive help with examples and workflows",
    )
    parser.add_argument(
        "--print-completion",
        choices=["bash", "zsh", "fish"],
        default=None,
        help="Print a shell completion script and exit.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Read stdin incrementally and speak each sentence as it lands. "
             "For piping AI/LLM output (e.g. `claude … | tts-ka --live -l en`).",
    )
    parser.add_argument(
        "--live-idle-ms",
        type=int,
        default=800,
        help="In --live mode, flush a partial sentence after this many ms of stdin silence (default 800).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Synthesize every chunk fresh instead of reusing cached audio "
             "(env TTS_KA_CACHE=0, config \"cache\": false).",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Delete all cached chunk audio, report how much was freed, and exit.",
    )
    parser.add_argument(
        "--study",
        action="store_true",
        help="Open the synchronized RSVP + audio study window for the input text "
             "(requires the [study] extra: `pip install -e \".[study]\"`).",
    )
    parser.add_argument(
        "--study-chunk-words",
        type=int,
        default=200,
        help="Words per chunk for study-mode comprehension checks (default 200).",
    )

    args = parser.parse_args(argv_rest)

    flags = resolved_playback_flags(args, defs)
    no_play = flags["no_play"]
    stream = flags["stream"]
    no_turbo = flags["no_turbo"]
    show_player = flags["show_player"]

    if args.show_version:
        print(format_cli_version_info())
        return

    if args.check_deps:
        from .deps import run_dependency_check

        sys.exit(run_dependency_check())

    if args.clear_cache:
        cache = _chunk_cache.ChunkCache(_chunk_cache.default_dir(), 0)
        files, size = cache.clear()
        print(f"Cleared {files} cached file(s), {size / 1_048_576:.1f} MB from {cache.root}")
        return

    if args.no_cache:
        _chunk_cache.configure(enabled=False)

    if args.help_full:
        show_simple_help()
        show_troubleshooting()
        return

    if args.print_completion:
        sys.stdout.write(_completion.render(args.print_completion))
        return

    if args.list_voices:
        voices = _voices.voices_for_lang(args.lang) or _voices.all_voices()
        if "--lang" not in sys.argv[1:] and not any(a.startswith("--lang=") for a in sys.argv[1:]):
            voices = _voices.all_voices()
        print(_voices.format_table(voices))
        return

    if args.preview_voice:
        voice = _voices.get_voice(args.preview_voice)
        if voice is None:
            print(
                f"Error: unknown voice {args.preview_voice!r}. "
                f"Use --list-voices to see available voices.",
                file=sys.stderr,
            )
            raise SystemExit(2)
        phrase = _voices.PREVIEW_PHRASE.get(voice.lang, _voices.PREVIEW_PHRASE["en"])
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            preview_path = tmp.name
        try:
            if not asyncio.run(_run_preview(phrase, voice.id, preview_path)):
                print(f"❌ {generation_failed('Voice preview failed')}", file=sys.stderr)
                raise SystemExit(1)
            if not play_audio(preview_path):
                _warn_no_player(preview_path)
        finally:
            try:
                os.remove(preview_path)
            except OSError:
                pass
        return

    # Reconcile --voice and --lang: voice locale wins, with explicit conflict error.
    if args.voice:
        inferred_lang = _voices.lang_for_voice(args.voice)
        if inferred_lang is None:
            print(
                f"Error: unknown voice {args.voice!r}. "
                f"Use --list-voices to see available voices.",
                file=sys.stderr,
            )
            raise SystemExit(2)
        explicit_lang = (
            "--lang" in sys.argv[1:]
            or any(a.startswith("--lang=") for a in sys.argv[1:])
        )
        if explicit_lang and args.lang != inferred_lang:
            print(
                f"Error: --voice {args.voice!r} is {inferred_lang!r}, "
                f"but --lang {args.lang!r} was given.",
                file=sys.stderr,
            )
            raise SystemExit(2)
        args.lang = inferred_lang

    # JSON mode: redirect decorative stdout to stderr, save real stdout for events.
    json_stream = sys.stdout
    if args.json:
        sys.stdout = sys.stderr
    emit = _make_emitter(args.json, json_stream)

    # --live: incremental stdin → per-sentence speak. Branches before the
    # blocking sys.stdin.read() below so we read line-by-line instead.
    if args.live:
        prosody_opts = _prosody.build_opts(args.rate, args.pitch, args.volume)
        from .live_stream import live_loop as _live_loop
        try:
            asyncio.run(_live_loop(
                lang=args.lang,
                voice=args.voice,
                prosody=prosody_opts,
                idle_flush_ms=args.live_idle_ms,
                show_player_gui=show_player,
                # A terminal on stdin is where the text is typed; keys would steal it.
                key_controls=not args.no_keys and not sys.stdin.isatty(),
            ))
        except KeyboardInterrupt as exc:
            stop_active_streaming_player()
            emit({"event": "error", "message": "cancelled"})
            raise SystemExit(_interrupt_exit_code(exc))
        return

    # Stdin handling: if no text arg and stdin is piped, or text == "-", read stdin.
    from_stdin = args.text == "-" or (not args.text and not sys.stdin.isatty())
    if from_stdin:
        try:
            # Not sys.stdin.read(): Windows would decode a pipe as cp1252.
            raw = getattr(sys.stdin, "buffer", None)
            args.text = decode_text(raw.read()) if raw is not None else sys.stdin.read()
        except (OSError, ValueError):
            args.text = ""

    if not args.text or not args.text.strip():
        if args.json:
            emit({"event": "error", "message": "no text provided"})
        elif from_stdin:
            print("Error: No text provided on stdin", file=sys.stderr)
        else:
            _print_welcome()
            return
        raise SystemExit(2)

    if not from_stdin and _looks_like_missing_file(args.text):
        missing = args.text.strip()
        emit({"event": "error", "message": f"file not found: {missing}"})
        print(
            f"Error: file not found: {missing} "
            f"(to speak it as text: echo '{missing}' | tts-ka -)",
            file=sys.stderr,
        )
        raise SystemExit(2)

    if args.pages is not None and (from_stdin or not os.path.isfile(args.text)):
        emit({"event": "error", "message": "--pages needs a PDF file"})
        print("Error: --pages needs a PDF file argument", file=sys.stderr)
        raise SystemExit(2)

    text = (args.text if args.text and "\n" in args.text and not os.path.exists(args.text)
            else get_input_text(resolve_positional_text_source(args.text), pages=args.pages))
    if not text or not text.strip():
        if args.json:
            emit({"event": "error", "message": "empty input"})
        else:
            print("Error: No text provided", file=sys.stderr)
        raise SystemExit(2)

    if args.study:
        try:
            from .study_player import launch as _study_launch
        except ImportError as exc:
            print(
                f"Error: study mode requires the 'study' extra. "
                f"Install with: pip install -e \".[study]\"  ({exc})",
                file=sys.stderr,
            )
            raise SystemExit(2)
        _study_launch(
            text=text,
            language=args.lang,
            voice=args.voice,
            prosody=_prosody.build_opts(args.rate, args.pitch, args.volume),
            chunk_size_words=args.study_chunk_words,
        )
        return

    # Overwrite protection applies only to explicit CLI --output / -o, not config defaults.
    output_explicit = any(
        a == "-o" or a == "--output" or a.startswith("--output=") or a.startswith("-o=")
        for a in sys.argv[1:]
    )
    output_path = _resolve_output_path(
        args.output if output_explicit else None,
        force=args.force,
        fallback=os.path.abspath(args.output) if args.output else "data.mp3",
    )

    chunk_seconds = args.chunk_seconds
    parallel = args.parallel
    prosody_opts = _prosody.build_opts(args.rate, args.pitch, args.volume)
    # Estimate on what will actually be spoken (code blocks / URLs are dropped).
    spoken_text = replace_not_readable(text)
    speech_seconds = _notify.estimate_speech_seconds(spoken_text, args.lang, prosody_opts.rate)

    if not no_turbo:
        optimal = get_optimal_settings(text)
        if chunk_seconds == 0:
            chunk_seconds = optimal["chunk_seconds"]
        if parallel == 0:
            parallel = optimal["parallel"]

        if stream and chunk_seconds == 0:
            chunk_seconds = STREAMING_CHUNK_SECONDS
            optimal["method"] = "smart"

        lang_names = {"ka": "Georgian", "ka-m": "Georgian (male)", "ru": "Russian",
                      "en": "English", "en-US": "English (US)", "fr": "French"}
        lang_name = lang_names.get(args.lang, "Unknown")
        flag = LANG_FLAG.get(args.lang, "🔊")
        word_count = len(text.split())
        _cprint(
            f"\n  {flag}  [bold]{lang_name}[/bold]"
            f"  [dim]·  {optimal['method']}  ·  {parallel} workers  ·  {word_count:,} words"
            f"  ·  ~{_notify.format_duration(speech_seconds)}[/dim]\n"
        )

    if parallel == 0:
        parallel = min(4, OPTIMAL_WORKERS)
    elif parallel > OPTIMAL_WORKERS:
        _cprint(f"  [dim]-j {parallel} capped at {OPTIMAL_WORKERS} "
                "(more parallel requests only get throttled)[/dim]")
        parallel = OPTIMAL_WORKERS

    emit({"event": "start", "words": len(text.split()), "lang": args.lang,
          "estimated_seconds": round(speech_seconds, 1)})
    if (stream or not no_play) and not args.no_notify:
        _notify.notify_reading_started(spoken_text, args.lang, prosody_opts.rate)

    async def run_generation() -> None:
        run_start = time.perf_counter()
        want_subs = args.srt or args.vtt
        try:
            if want_subs:
                # Subtitle export needs WordBoundary events; route through edge-tts.
                start = time.perf_counter()
                events = await generate_audio_with_subs(
                    text, args.lang, output_path,
                    voice=args.voice, prosody=prosody_opts,
                )
                elapsed = time.perf_counter() - start
                print(f"⚡ Completed in {elapsed:.2f}s (subtitled)")
                base, _ = os.path.splitext(output_path)
                if args.srt:
                    _subtitles.write_subs(events, base + ".srt", "srt")
                if args.vtt:
                    _subtitles.write_subs(events, base + ".vtt", "vtt")
            elif chunk_seconds > 0 or len(text.split()) > 200 or stream:
                await smart_generate_long_text(
                    text,
                    args.lang,
                    chunk_seconds=chunk_seconds or 30,
                    parallel=parallel,
                    output_path=output_path,
                    enable_streaming=stream,
                    show_gui=show_player,
                    preferred_player=args.player,
                    voice=args.voice,
                    prosody=prosody_opts,
                    key_controls=not args.no_keys,
                )
            else:
                start = time.perf_counter()
                ok = await fast_generate_audio(text, args.lang, output_path, quiet=True,
                                               voice=args.voice, prosody=prosody_opts)
                if not ok:
                    discard_empty_output(output_path)
                    raise generation_failed("Audio generation failed")
                elapsed = time.perf_counter() - start
                print(f"⚡ Completed in {elapsed:.2f}s (direct)")

            # Apply ID3 tags + chapters if any were requested
            chapters = None
            if args.chapters:
                try:
                    chapters = _metadata.load_chapters(args.chapters)
                except (OSError, ValueError) as exc:
                    print(f"Error: --chapters {args.chapters!r}: {exc}",
                          file=sys.stderr)
                    raise SystemExit(2)
            meta_spec = _metadata.MetadataSpec(
                title=args.title,
                author=args.author,
                album=args.album,
                cover_path=args.cover,
                chapters=chapters,
            )
            if not meta_spec.is_empty():
                try:
                    _metadata.apply(output_path, meta_spec)
                except _metadata.MissingExtraError as exc:
                    print(f"Error: {exc}", file=sys.stderr)
                    raise SystemExit(2)

            if not no_play and not stream:
                if not play_audio(output_path):
                    _warn_no_player(output_path)
            emit({
                "event": "done",
                "output": output_path,
                "seconds": round(time.perf_counter() - run_start, 3),
            })
        except Exception as exc:
            emit({"event": "error", "message": str(exc)})
            raise

    try:
        asyncio.run(run_generation())
    except (GenerationFailed, MergeFailed, EmptyInputError) as exc:
        # run_generation already emitted the --json error event.
        print(f"❌ {exc}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt as exc:
        stop_active_streaming_player()
        _cprint("\n  [yellow]⚡[/yellow]  Generation cancelled")
        emit({"event": "error", "message": "cancelled"})
        raise SystemExit(_interrupt_exit_code(exc))


if __name__ == "__main__":
    main()
