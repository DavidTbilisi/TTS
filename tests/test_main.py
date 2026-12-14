"""Tests for main module CLI functionality."""

import json
import pytest
import sys
import os
from unittest.mock import MagicMock, patch, AsyncMock
from TTS_ka.main import (
    get_input_text,
    _read_clipboard,
    _read_clipboard_linux,
    format_cli_version_info,
    resolve_positional_text_source,
)


class TestGetInputText:
    """Tests for get_input_text() helper."""

    def test_direct_text(self):
        assert get_input_text("Hello world") == "Hello world"

    def test_clipboard(self):
        with patch('TTS_ka.main._read_clipboard', return_value="clipboard text"):
            assert get_input_text("clipboard") == "clipboard text"

    def test_clipboard_empty(self, capsys):
        with patch('TTS_ka.main._read_clipboard', return_value="   "):
            result = get_input_text("clipboard")
        assert result == ""
        assert "No text" in capsys.readouterr().err

    def test_clipboard_strips_crlf(self):
        with patch('TTS_ka.main._read_clipboard', return_value="line1\r\nline2"):
            result = get_input_text("clipboard")
        assert result == "line1\nline2"

    def test_file_path(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("file content", encoding="utf-8")
        assert get_input_text(str(f)) == "file content"

    def test_nonexistent_file_treated_as_text(self):
        result = get_input_text("nonexistent_xyz.txt")
        assert result == "nonexistent_xyz.txt"

    def test_directory_path_returned_as_is(self, tmp_path):
        assert get_input_text(str(tmp_path)) == str(tmp_path)

    def test_unicode_file(self, tmp_path):
        f = tmp_path / "unicode.txt"
        f.write_text("გამარჯობა\nПривет\nHello", encoding="utf-8")
        result = get_input_text(str(f))
        assert "გამარჯობა" in result
        assert "Привет" in result


class TestResolvePositionalTextSource:
    """Clipboard keyword shorthands (cb / clip / paste)."""

    def test_cb_maps_to_clipboard(self):
        assert resolve_positional_text_source("cb") == "clipboard"
        assert resolve_positional_text_source("CLIP") == "clipboard"

    def test_non_alias_unchanged(self):
        assert resolve_positional_text_source("hello") == "hello"
        assert resolve_positional_text_source("clipboard") == "clipboard"

    def test_existing_file_named_cb(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        p = tmp_path / "cb"
        p.write_text("x", encoding="utf-8")
        assert resolve_positional_text_source("cb") == "cb"
        assert get_input_text(resolve_positional_text_source("cb")) == "x"


class TestFormatCliVersionInfo:
    """Tests for format_cli_version_info()."""

    def test_contains_runtime_and_version(self):
        out = format_cli_version_info()
        assert "TTS_ka" in out
        assert "Python" in out
        assert "Platform:" in out
        assert "Executable:" in out


class TestMain:
    """Tests for main() entry point."""

    def test_version_flag_exits_without_text(self, capsys):
        """-V/--version prints metadata and does not require positional text."""
        with patch("sys.argv", ["TTS_ka", "--version"]):
            from TTS_ka import __version__
            from TTS_ka.main import main

            main()
        out = capsys.readouterr().out
        assert __version__ in out
        assert "TTS_ka" in out
        assert "Python" in out

    def test_version_short_flag(self, capsys):
        with patch("sys.argv", ["TTS_ka", "-V"]):
            from TTS_ka.main import main

            main()
        assert "TTS_ka" in capsys.readouterr().out

    def test_no_text_shows_help(self, capsys):
        """main() with no text argument on a terminal prints the friendly welcome and returns."""
        with patch('sys.argv', ['TTS_ka']), \
             patch('sys.stdin', new=MagicMock(isatty=lambda: True)):
            from TTS_ka.main import main
            main()
        out = capsys.readouterr().out
        assert "--doctor" in out
        assert "--help-full" in out

    def test_help_full_calls_show_simple_help(self, capsys):
        """--help-full calls show_simple_help and show_troubleshooting."""
        with patch('sys.argv', ['TTS_ka', 'hello', '--help-full']):
            with patch('TTS_ka.main.show_simple_help') as msh, \
                 patch('TTS_ka.main.show_troubleshooting') as mst:
                from TTS_ka.main import main
                main()
        msh.assert_called_once()
        mst.assert_called_once()

    def test_help_full_short_flag(self):
        """-H is an alias for --help-full."""
        with patch('sys.argv', ['TTS_ka', '-H']):
            with patch('TTS_ka.main.show_simple_help') as msh, \
                 patch('TTS_ka.main.show_troubleshooting') as mst:
                from TTS_ka.main import main
                main()
        msh.assert_called_once()
        mst.assert_called_once()

    def test_direct_generation_no_play(self):
        """Short text goes through fast_generate_audio; --no-play skips playback."""
        with patch('sys.argv', ['TTS_ka', 'Hello', '--lang', 'en', '--no-play']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        mfa.assert_called_once()

    def test_turbo_flag_accepted(self):
        """--turbo is accepted (no-op; kept for scripts and older docs)."""
        with patch('sys.argv', ['TTS_ka', 'Hello', '--lang', 'en', '--no-play', '--turbo']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        mfa.assert_called_once()

    def test_stream_flag_passes_enable_streaming(self):
        """--stream routes through smart_generate_long_text with enable_streaming=True."""
        with patch('sys.argv', ['TTS_ka', 'Hello world', '--lang', 'en', '--stream', '--no-play']):
            with patch('TTS_ka.main.smart_generate_long_text', new=AsyncMock()) as msl, \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        msl.assert_called_once()
        _, kwargs = msl.call_args
        assert kwargs.get('enable_streaming') is True

    @pytest.mark.parametrize("flag, value, key", [
        ("--chunk-seconds", "25", "chunk_seconds"),
        ("--parallel", "6", "parallel"),
    ])
    def test_stream_passes_chunk_and_parallel_flags(self, flag, value, key):
        """--chunk-seconds / --parallel reach smart_generate_long_text unchanged."""
        long_text = "Test text. " * 150
        with patch('sys.argv', ['TTS_ka', long_text, '--lang', 'en', '--stream', flag, value, '--no-play']):
            with patch('TTS_ka.main.smart_generate_long_text', new=AsyncMock()) as msl:
                from TTS_ka.main import main
                main()
        _, kwargs = msl.call_args
        assert kwargs.get('enable_streaming') is True
        assert kwargs.get(key) == int(value)

    def test_generation_failure_exits_1_without_completed(self, tmp_path, capsys):
        """A failed synth must not print "Completed" or leave a 0-byte MP3 behind."""
        out = tmp_path / "out.mp3"

        async def fake(text, lang, path, **kw):
            open(path, "wb").close()  # edge-tts leaves an empty file on 403
            return False

        with patch('sys.argv', ['TTS_ka', 'hello', '--lang', 'en', '--no-play', '-o', str(out)]):
            with patch('TTS_ka.main.fast_generate_audio', side_effect=fake), \
                 patch('TTS_ka.main.play_audio') as mpa:
                from TTS_ka.main import main
                with pytest.raises(SystemExit) as exc:
                    main()
        assert exc.value.code == 1
        captured = capsys.readouterr()
        assert "Completed" not in captured.out + captured.err
        assert "Audio generation failed" in captured.err
        assert not out.exists()
        mpa.assert_not_called()

    def test_generation_failure_json_emits_error_event(self, tmp_path, capsys):
        out = tmp_path / "out.mp3"
        with patch('sys.argv', ['TTS_ka', 'hello', '--lang', 'en', '--no-play', '--json',
                                '-o', str(out)]):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=False)):
                from TTS_ka.main import main
                with pytest.raises(SystemExit):
                    main()
        events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
        assert events[-1]["event"] == "error"
        assert "Audio generation failed" in events[-1]["message"]

    def test_help_flag_exits(self):
        with patch('sys.argv', ['TTS_ka', '--help']):
            from TTS_ka.main import main
            with pytest.raises(SystemExit):
                main()

    def test_no_play_skips_play_audio(self):
        """play_audio is NOT called when --no-play is used."""
        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.play_audio') as mpa, \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        mpa.assert_not_called()

    @pytest.mark.parametrize("extra, expected", [
        ([], True),
        (["--stream"], True),
        (["--no-play"], False),
        (["--no-notify"], False),
    ])
    def test_start_notification(self, extra, expected):
        """A playing run announces its estimated length; --no-play/--no-notify don't."""
        with patch('sys.argv', ['TTS_ka', 'hi there', '--lang', 'ka', *extra]):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.smart_generate_long_text', new=AsyncMock()), \
                 patch('TTS_ka.main.play_audio', return_value=True), \
                 patch('TTS_ka.main._notify.notify_reading_started') as mn, \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        assert mn.called is expected
        if expected:
            assert mn.call_args.args[:2] == ("hi there", "ka")

    def test_keyboard_interrupt_handled(self, capsys):
        """KeyboardInterrupt during asyncio.run is reported and exits 130 (SIGINT convention)."""
        def interrupt_before_run(coro):
            if hasattr(coro, "close"):
                coro.close()
            raise KeyboardInterrupt

        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play']):
            with patch('asyncio.run', side_effect=interrupt_before_run):
                from TTS_ka.main import main
                with pytest.raises(SystemExit) as exc:
                    main()
        assert exc.value.code == 130
        captured = capsys.readouterr()
        assert "cancelled" in (captured.out + captured.err).lower()

    def test_sigterm_stops_player_and_exits_143(self, capsys):
        """SIGTERM gets the Ctrl+C cleanup (player stopped) instead of dying on the spot."""
        import os
        import signal

        def terminated_during_run(coro):
            if hasattr(coro, "close"):
                coro.close()
            os.kill(os.getpid(), signal.SIGTERM)

        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play']):
            with patch('asyncio.run', side_effect=terminated_during_run), \
                 patch('TTS_ka.main.stop_active_streaming_player') as stop:
                from TTS_ka.main import main
                with pytest.raises(SystemExit) as exc:
                    main()
        assert exc.value.code == 143
        stop.assert_called_once()
        assert "cancelled" in capsys.readouterr().err.lower()

    def test_sigterm_handler_respects_an_ignored_sigterm(self):
        """A parent that set SIGTERM to SIG_IGN keeps it that way."""
        import signal

        from TTS_ka.main import _install_sigterm_handler

        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        _install_sigterm_handler()
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_IGN

    def test_live_sigterm_exits_143(self):
        import os
        import signal

        def terminated_during_run(coro):
            if hasattr(coro, "close"):
                coro.close()
            os.kill(os.getpid(), signal.SIGTERM)

        with patch('sys.argv', ['TTS_ka', '--live', '--lang', 'en']):
            with patch('asyncio.run', side_effect=terminated_during_run), \
                 patch('TTS_ka.main.stop_active_streaming_player') as stop:
                from TTS_ka.main import main
                with pytest.raises(SystemExit) as exc:
                    main()
        assert exc.value.code == 143
        stop.assert_called_once()

    @pytest.mark.parametrize("lang", ["ka", "ka-m", "ru", "en"])
    def test_valid_languages_accepted(self, lang):
        """Parser accepts ka, ru, en."""
        with patch('sys.argv', ['TTS_ka', 'test', '--lang', lang, '--no-play']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()  # must not raise SystemExit

    def test_invalid_language_exits(self):
        """Parser rejects unknown language codes."""
        with patch('sys.argv', ['TTS_ka', 'test', '--lang', 'xx']):
            with pytest.raises(SystemExit):
                from TTS_ka.main import main
                main()

    def test_clipboard_input_via_main(self):
        """'clipboard' text arg reads from _read_clipboard."""
        with patch('sys.argv', ['TTS_ka', 'clipboard', '--lang', 'en', '--no-play']):
            with patch('TTS_ka.main._read_clipboard', return_value='pasted text'), \
                 patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()

    def test_cb_positional_same_as_clipboard(self):
        """Positional cb reads clipboard like 'clipboard'."""
        with patch('sys.argv', ['TTS_ka', 'cb', '-l', 'en', '-n']):
            with patch('TTS_ka.main._read_clipboard', return_value='short'), \
                 patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()

    def test_short_stream_flag(self):
        """-s enables streaming like --stream."""
        with patch('sys.argv', ['TTS_ka', 'word ' * 50, '-l', 'en', '-s', '-n']):
            with patch('TTS_ka.main.smart_generate_long_text', new=AsyncMock()) as msg, \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'chunked', 'chunk_seconds': 30, 'parallel': 4}):
                from TTS_ka.main import main
                main()
        assert msg.call_args[1].get('enable_streaming') is True

    def test_file_input_via_main(self, tmp_path):
        """File path text arg reads the file content."""
        f = tmp_path / "input.txt"
        f.write_text("file text", encoding="utf-8")
        with patch('sys.argv', ['TTS_ka', str(f), '--lang', 'en', '--no-play']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.get_optimal_settings', return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()

    def test_output_flag_passes_abspath_to_generator(self, tmp_path):
        """-o/--output is forwarded as absolute path to fast_generate_audio."""
        out_mp3 = str(tmp_path / "custom.mp3")
        with patch(
            "sys.argv",
            ["TTS_ka", "hi", "--lang", "en", "--no-play", "-o", out_mp3],
        ):
            with patch(
                "TTS_ka.main.fast_generate_audio", new=AsyncMock(return_value=True)
            ) as mfa, patch(
                "TTS_ka.main.get_optimal_settings",
                return_value={"method": "direct", "chunk_seconds": 0, "parallel": 1},
            ):
                from TTS_ka.main import main

                main()
        mfa.assert_called_once()
        assert mfa.call_args[0][2] == os.path.abspath(out_mp3)

    def test_no_turbo_skips_optimization(self, capsys):
        """--no-turbo skips the optimization block."""
        with patch('sys.argv', ['TTS_ka', 'hello', '--lang', 'en', '--no-play', '--no-turbo']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)):
                from TTS_ka.main import main
                main()
        assert "OPTIMIZED MODE" not in capsys.readouterr().out

    def test_legacy_alias_skips_optimization(self, capsys):
        """--legacy is an alias for --no-turbo."""
        with patch('sys.argv', ['TTS_ka', 'hello', '-l', 'en', '-n', '--legacy']):
            with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)):
                from TTS_ka.main import main
                main()
        assert "OPTIMIZED MODE" not in capsys.readouterr().out

    def test_config_file_sets_default_lang(self, tmp_path):
        """--config JSON supplies default --lang when -l is omitted."""
        cfg = tmp_path / "prefs.json"
        cfg.write_text(json.dumps({"lang": "ru"}), encoding="utf-8")
        with patch("sys.argv", ["TTS_ka", "--config", str(cfg), "hi", "-n"]):
            with patch(
                "TTS_ka.main.fast_generate_audio", new=AsyncMock(return_value=True)
            ) as mfa, patch(
                "TTS_ka.main.get_optimal_settings",
                return_value={"method": "direct", "chunk_seconds": 0, "parallel": 1},
            ):
                from TTS_ka.main import main

                main()
        assert mfa.call_args[0][1] == "ru"


class TestReadClipboard:
    """Tests for _read_clipboard() implementation paths."""

    def test_tkinter_success(self):
        """When tkinter works, return clipboard_get() result."""
        mock_root = MagicMock()
        mock_root.clipboard_get.return_value = "tkinter clipboard"
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.return_value = mock_root
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('TTS_ka.main._read_clipboard_linux', return_value=""):
            result = _read_clipboard()
        assert result == "tkinter clipboard"

    def test_tkinter_clipboard_get_raises_falls_through(self):
        """When clipboard_get() raises, exception is caught and fallback runs."""
        mock_root = MagicMock()
        mock_root.clipboard_get.side_effect = Exception("no selection")
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.return_value = mock_root
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'linux'), \
             patch('TTS_ka.main._read_clipboard_linux', return_value=""):
            result = _read_clipboard()
        assert result == ""

    def test_tkinter_tk_raises_falls_back_to_powershell(self):
        """When tk.Tk() raises, Windows fallback (powershell) is tried."""
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.side_effect = Exception("no display")
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "powershell text\n"
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'win32'), \
             patch('subprocess.run', return_value=mock_proc):
            result = _read_clipboard()
        assert result == "powershell text"

    def test_tkinter_fails_powershell_nonzero_returns_empty(self):
        """When tkinter fails and powershell returns non-zero, return empty string."""
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.side_effect = Exception("no display")
        mock_proc = MagicMock()
        mock_proc.returncode = 1
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'win32'), \
             patch('subprocess.run', return_value=mock_proc):
            result = _read_clipboard()
        assert result == ""

    def test_tkinter_fails_subprocess_raises_returns_empty(self):
        """When tkinter and subprocess both fail, return empty string."""
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.side_effect = Exception("no display")
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'win32'), \
             patch('subprocess.run', side_effect=OSError("no powershell")):
            result = _read_clipboard()
        assert result == ""

    def test_darwin_pbpaste_success(self):
        """On macOS, pbpaste is tried when tkinter fails."""
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.side_effect = Exception("no display")
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "mac clipboard text"
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'darwin'), \
             patch('subprocess.run', return_value=mock_proc):
            result = _read_clipboard()
        assert result == "mac clipboard text"

    def test_linux_no_helper_and_no_tkinter_returns_empty(self):
        """On Linux, return empty when no clipboard helper and tkinter fail."""
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.side_effect = Exception("no display")
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'linux'), \
             patch('TTS_ka.main._read_clipboard_linux', return_value=""):
            result = _read_clipboard()
        assert result == ""

    def test_linux_helper_wins_over_tkinter(self):
        """On Linux the session helper is preferred over tkinter's stale X11 value."""
        mock_root = MagicMock()
        mock_root.clipboard_get.return_value = "stale x11 text"
        mock_tk_mod = MagicMock()
        mock_tk_mod.Tk.return_value = mock_root
        with patch.dict('sys.modules', {'tkinter': mock_tk_mod}), \
             patch('sys.platform', 'linux'), \
             patch('TTS_ka.main._read_clipboard_linux', return_value="wayland text"):
            result = _read_clipboard()
        assert result == "wayland text"


class TestReadClipboardLinux:
    """Tests for the Linux clipboard-helper chain."""

    @staticmethod
    def _proc(returncode=0, stdout=""):
        proc = MagicMock()
        proc.returncode = returncode
        proc.stdout = stdout
        return proc

    def test_wayland_prefers_wl_paste(self):
        """With WAYLAND_DISPLAY set, wl-paste is tried first."""
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return self._proc(0, "wayland clipboard")

        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}), \
             patch('TTS_ka.main.shutil.which', return_value="/usr/bin/wl-paste"), \
             patch('subprocess.run', side_effect=fake_run):
            result = _read_clipboard_linux()
        assert result == "wayland clipboard"
        assert calls[0][0] == "wl-paste"

    def test_x11_session_skips_wl_paste(self):
        """Without WAYLAND_DISPLAY, xclip is the first helper tried."""
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return self._proc(0, "x11 clipboard")

        env = {k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"}
        with patch.dict(os.environ, env, clear=True), \
             patch('TTS_ka.main.shutil.which', return_value="/usr/bin/xclip"), \
             patch('subprocess.run', side_effect=fake_run):
            result = _read_clipboard_linux()
        assert result == "x11 clipboard"
        assert calls[0][0] == "xclip"

    def test_falls_through_to_next_helper(self):
        """An empty/failed helper falls through to the next one."""
        results = {
            "wl-paste": self._proc(1, ""),          # nothing copied
            "xclip": self._proc(0, ""),             # empty
            "xsel": self._proc(0, "xsel text"),
        }
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}), \
             patch('TTS_ka.main.shutil.which', side_effect=lambda c: "/usr/bin/" + c), \
             patch('subprocess.run', side_effect=lambda cmd, **kw: results[cmd[0]]):
            result = _read_clipboard_linux()
        assert result == "xsel text"

    def test_missing_helpers_return_empty(self):
        """No helper installed → empty string, no subprocess spawned."""
        with patch('TTS_ka.main.shutil.which', return_value=None), \
             patch('subprocess.run', side_effect=AssertionError("should not run")):
            assert _read_clipboard_linux() == ""

    def test_subprocess_error_is_swallowed(self):
        """A helper that raises (timeout, OSError) does not propagate."""
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}), \
             patch('TTS_ka.main.shutil.which', side_effect=lambda c: "/usr/bin/" + c), \
             patch('subprocess.run', side_effect=OSError("boom")):
            assert _read_clipboard_linux() == ""


class TestCheckDepsFlag:
    """--check-deps exits with dependency checker return code."""

    def test_check_deps_exits_zero(self):
        with patch.object(sys, "argv", ["TTS_ka", "--check-deps"]):
            with patch("TTS_ka.deps.run_dependency_check", return_value=0):
                with pytest.raises(SystemExit) as exc:
                    from TTS_ka.main import main

                    main()
        assert exc.value.code == 0

    def test_check_deps_exits_one(self):
        with patch.object(sys, "argv", ["TTS_ka", "--check-deps"]):
            with patch("TTS_ka.deps.run_dependency_check", return_value=1):
                with pytest.raises(SystemExit) as exc:
                    from TTS_ka.main import main

                    main()
        assert exc.value.code == 1


class TestVersionFlag:
    """BUG-1: --version flag."""

    def _read_pyproject_version(self) -> str:
        import re
        path = os.path.join(
            os.path.dirname(__file__), "..", "pyproject.toml"
        )
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                m = re.match(r'^\s*version\s*=\s*"([^"]+)"', line)
                if m:
                    return m.group(1)
        raise AssertionError("version not found in pyproject.toml")

    def test_version_flag_prints_and_exits_zero(self, capsys):
        """`--version` prints a version line (does not raise)."""
        with patch('sys.argv', ['TTS_ka', '--version']):
            from TTS_ka.main import main
            main()
        out = capsys.readouterr().out
        assert out.startswith("TTS_ka ")
        import re
        assert re.search(r"TTS_ka \d+\.\d+\.\d+", out)

    def test_short_version_flag(self, capsys):
        """`-V` is equivalent to `--version`."""
        with patch('sys.argv', ['TTS_ka', '-V']):
            from TTS_ka.main import main
            main()
        assert capsys.readouterr().out.startswith("TTS_ka ")

    def test_dunder_version_matches_pyproject(self):
        """`TTS_ka.__version__` must equal the pyproject.toml [project].version."""
        import TTS_ka
        expected = self._read_pyproject_version()
        assert TTS_ka.__version__ == expected, (
            f"__version__={TTS_ka.__version__!r} != pyproject={expected!r}"
        )


class TestOutputFlag:
    """BUG-2: --output/-o flag and overwrite protection."""

    def test_output_flag_writes_to_custom_path(self, tmp_path):
        """--output PATH causes generation to target PATH instead of data.mp3."""
        target = tmp_path / "custom.mp3"
        with patch('sys.argv', ['TTS_ka', 'hello', '--lang', 'en', '--no-play',
                                '--output', str(target)]):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        # third positional arg of fast_generate_audio is output_path
        args, _ = mfa.call_args
        assert args[2] == str(target)

    def test_output_default_is_data_mp3(self):
        """When --output is omitted, generation targets a data.mp3 path."""
        with patch('sys.argv', ['TTS_ka', 'hello', '--lang', 'en', '--no-play']):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        args, _ = mfa.call_args
        # Upstream's user_config supplies an absolute default path; accept either.
        assert args[2].replace("\\", "/").endswith("data.mp3")

    def test_output_creates_parent_directories(self, tmp_path):
        """Missing parent directories in --output PATH are auto-created."""
        nested = tmp_path / "deep" / "nest" / "out.mp3"
        assert not nested.parent.exists()
        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play',
                                '--output', str(nested)]):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        assert nested.parent.is_dir()

    def test_output_refuses_overwrite_without_force(self, tmp_path, capsys):
        """If --output points at an existing file, refuse to overwrite (exit 2)."""
        existing = tmp_path / "already.mp3"
        existing.write_bytes(b"old")
        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play',
                                '--output', str(existing)]):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)), \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                with pytest.raises(SystemExit) as exc:
                    from TTS_ka.main import main
                    main()
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "already exists" in err
        assert "--force" in err
        # file must be untouched
        assert existing.read_bytes() == b"old"

    def test_output_force_overwrites_existing(self, tmp_path):
        """--force allows overwriting an existing output file."""
        existing = tmp_path / "already.mp3"
        existing.write_bytes(b"old")
        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play',
                                '--output', str(existing), '--force']):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        args, _ = mfa.call_args
        assert args[2] == str(existing)

    def test_output_extension_inferred(self, tmp_path):
        """An --output PATH with no extension gets `.mp3` appended."""
        target_noext = tmp_path / "clip"
        expected = str(target_noext) + ".mp3"
        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play',
                                '--output', str(target_noext)]):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        args, _ = mfa.call_args
        assert args[2] == expected

    def test_short_output_flag_o(self, tmp_path):
        """`-o` is equivalent to `--output`."""
        target = tmp_path / "short.mp3"
        with patch('sys.argv', ['TTS_ka', 'hi', '--lang', 'en', '--no-play',
                                '-o', str(target)]):
            with patch('TTS_ka.main.fast_generate_audio',
                       new=AsyncMock(return_value=True)) as mfa, \
                 patch('TTS_ka.main.get_optimal_settings',
                       return_value={'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}):
                from TTS_ka.main import main
                main()
        args, _ = mfa.call_args
        assert args[2] == str(target)


_DIRECT = {'method': 'direct', 'chunk_seconds': 0, 'parallel': 1}
_TTY = MagicMock(isatty=lambda: True)


def _run_main(argv, stdin=_TTY):
    """Run main() with *argv*; return its SystemExit code (0 when it returns)."""
    from TTS_ka.main import main
    with patch('sys.argv', ['TTS_ka', *argv]), patch('sys.stdin', new=stdin):
        try:
            main()
        except SystemExit as exc:
            return exc.code
    return 0


class TestExitCodes:
    """Errors go to stderr with a non-zero exit, so scripts and hotkeys can tell."""

    def test_missing_file_is_an_error_not_spoken(self, capsys):
        with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)) as mgen:
            code = _run_main(['chaptr1.pdf', '--no-play'])
        assert code == 2
        assert "file not found: chaptr1.pdf" in capsys.readouterr().err
        mgen.assert_not_called()

    @pytest.mark.parametrize("text", ["hello", "e.g.", "3.14", "node.js", "and/or", "hello world.txt"])
    def test_plain_words_are_not_mistaken_for_missing_files(self, text):
        from TTS_ka.main import _looks_like_missing_file
        assert _looks_like_missing_file(text) is False

    @pytest.mark.parametrize("text", ["notes.txt", "book.EPUB", "docs/intro.rst", "out/clip.wav"])
    def test_path_like_tokens_are_missing_files(self, text):
        from TTS_ka.main import _looks_like_missing_file
        assert _looks_like_missing_file(text) is True

    def test_piped_filename_is_spoken_not_checked(self):
        stdin = MagicMock(isatty=lambda: False, read=lambda: "notes.txt")
        with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)) as mgen, \
             patch('TTS_ka.main.get_optimal_settings', return_value=_DIRECT):
            assert _run_main(['--no-play'], stdin=stdin) == 0
        assert mgen.call_args.args[0] == "notes.txt"

    def test_empty_piped_stdin_exits_2(self, capsys):
        stdin = MagicMock(isatty=lambda: False, read=lambda: "  \n")
        assert _run_main([], stdin=stdin) == 2
        captured = capsys.readouterr()
        assert "No text provided on stdin" in captured.err
        assert "--help-full" not in captured.out  # no welcome banner for a script

    def test_empty_clipboard_exits_2(self, capsys):
        with patch('TTS_ka.main._read_clipboard', return_value=""):
            assert _run_main(['cb', '--no-play']) == 2
        assert "No text provided" in capsys.readouterr().err

    def test_preview_failure_exits_1(self, capsys):
        with patch('TTS_ka.main._run_preview', new=AsyncMock(return_value=False)), \
             patch('TTS_ka.main.play_audio') as mplay:
            assert _run_main(['--preview-voice', 'en-GB-HollieNeural']) == 1
        mplay.assert_not_called()
        assert "Voice preview failed" in capsys.readouterr().err

    @pytest.mark.parametrize("exc_name", ["MergeFailed", "EmptyInputError"])
    def test_merge_and_empty_input_failures_exit_1(self, exc_name, capsys):
        from TTS_ka import fast_audio, ultra_fast
        exc_type = getattr(fast_audio, exc_name, None) or getattr(ultra_fast, exc_name)
        with patch('TTS_ka.main.smart_generate_long_text',
                   new=AsyncMock(side_effect=exc_type("went wrong"))):
            assert _run_main(['word ' * 300, '--lang', 'en', '--no-play']) == 1
        assert "went wrong" in capsys.readouterr().err

    def test_subtitle_failure_exits_1_without_traceback(self, capsys):
        from TTS_ka.fast_audio import GenerationFailed
        with patch('TTS_ka.main.generate_audio_with_subs',
                   new=AsyncMock(side_effect=GenerationFailed("Subtitled audio generation failed: x"))), \
             patch('TTS_ka.main.get_optimal_settings', return_value=_DIRECT):
            assert _run_main(['hi', '--srt', '--no-play']) == 1
        assert "Subtitled audio generation failed" in capsys.readouterr().err


class TestStudyFlag:
    def _launch(self, argv):
        fake = MagicMock()
        with patch.dict(sys.modules, {'TTS_ka.study_player': fake}):
            assert _run_main(['some study text', '--study', *argv]) == 0
        return fake.launch.call_args.kwargs

    def test_default_prosody_is_neutral(self):
        """Without --rate, study mode must not hand rate=None to edge-tts."""
        from TTS_ka.prosody import ProsodyOpts
        kwargs = self._launch(['--lang', 'en'])
        assert kwargs['prosody'] == ProsodyOpts()
        assert kwargs['voice'] is None
        assert 'rate' not in kwargs

    def test_voice_and_prosody_pass_through(self):
        kwargs = self._launch(['--voice', 'en-GB-HollieNeural', '--rate', '+20%', '--pitch', '+5Hz'])
        assert kwargs['voice'] == 'en-GB-HollieNeural'
        assert kwargs['prosody'].rate == '+20%'
        assert kwargs['prosody'].pitch == '+5Hz'


class TestCacheFlags:
    def test_clear_cache_reports_and_exits(self, tmp_path, monkeypatch, capsys):
        from TTS_ka import chunk_cache
        monkeypatch.setenv("TTS_KA_CACHE_DIR", str(tmp_path))
        cache = chunk_cache.ChunkCache(tmp_path, 10**9)
        src = tmp_path / "src.mp3"
        src.write_bytes(b"x" * 2048)
        cache.store("a" * 64, str(src))
        with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock()) as mgen:
            assert _run_main(['--clear-cache']) == 0
        mgen.assert_not_called()
        assert "Cleared 1 cached file(s)" in capsys.readouterr().out
        assert cache.usage() == (0, 0)

    def test_no_cache_disables_for_the_run(self, monkeypatch):
        from TTS_ka import chunk_cache
        monkeypatch.setenv("TTS_KA_CACHE", "1")
        chunk_cache.configure()
        with patch('TTS_ka.main.fast_generate_audio', new=AsyncMock(return_value=True)), \
             patch('TTS_ka.main.get_optimal_settings', return_value=_DIRECT):
            assert _run_main(['hi', '--no-cache', '--no-play']) == 0
        assert chunk_cache.get_cache() is None

    def test_parallel_above_cap_is_clamped(self, capsys):
        with patch('TTS_ka.main.smart_generate_long_text', new=AsyncMock()) as mgen:
            assert _run_main(['word ' * 300, '-j', '32', '--no-play']) == 0
        assert mgen.call_args.kwargs['parallel'] == 6
        assert "capped at 6" in capsys.readouterr().err
