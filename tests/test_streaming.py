"""Tests for streaming audio playback functionality.

``StreamingAudioPlayer`` runs for real here (thread, queue, player discovery,
command building); only the OS-level launch is stubbed by ``_FakeProcess``
(autouse fixture below), so no test starts a real mpv/VLC/ffplay. Tests that
assert on the launch patch ``subprocess.Popen`` themselves, which wins over
the fixture.
"""

import io
import os
import subprocess
import time
import pytest
from unittest.mock import MagicMock, patch

from TTS_ka.streaming_player import StreamingAudioPlayer


class _FakeProcess:
    """``subprocess.Popen`` stand-in for a media player that exits at once."""

    def __init__(self, args, stdin=None, **kwargs):
        self.args = args
        self.stdin = io.BytesIO() if stdin == subprocess.PIPE else None
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


@pytest.fixture(autouse=True)
def _no_real_player():
    with patch("subprocess.Popen", _FakeProcess), \
         patch("os.startfile", MagicMock(), create=True):
        yield


class TestStreamingAudioPlayer:
    """Test suite for StreamingAudioPlayer class."""
    
    def test_player_initialization(self):
        """Test that player initializes correctly."""
        player = StreamingAudioPlayer()
        
        assert player.chunk_queue is not None
        assert player.playback_thread is None
        assert player.is_playing is False
        assert player.finished_generating is False
        assert player.process is None
    
    def test_add_chunk(self, temp_dir):
        """Test adding chunks to the player queue."""
        player = StreamingAudioPlayer()
        
        # Create a test audio file
        chunk_path = os.path.join(temp_dir, "test_chunk.mp3")
        with open(chunk_path, 'wb') as f:
            f.write(b'fake audio data')
        
        # Add chunk
        player.add_chunk(chunk_path)
        
        # Verify it was added
        assert not player.chunk_queue.empty()
        assert player.chunk_queue.get() == chunk_path

    def test_add_chunk_orders_by_index_parallel_completion(self, temp_dir):
        """Out-of-order completion still yields playback order 0,1,2."""
        player = StreamingAudioPlayer()

        def p(i: int) -> str:
            path = os.path.join(temp_dir, f"seg{i}.mp3")
            with open(path, "wb") as f:
                f.write(b"x")
            return path

        player.add_chunk(p(2), 2)
        player.add_chunk(p(0), 0)
        assert player.chunk_queue.get() == p(0)
        player.add_chunk(p(1), 1)
        assert player.chunk_queue.get() == p(1)
        assert player.chunk_queue.get() == p(2)
        assert player.chunk_queue.empty()

    def test_infer_chunk_index_from_part_basename(self, temp_dir):
        """``.part_<n>.mp3`` implies index when chunk_index is omitted."""
        player = StreamingAudioPlayer()
        p2 = os.path.join(temp_dir, ".part_2.mp3")
        p0 = os.path.join(temp_dir, ".part_0.mp3")
        for path in (p2, p0):
            with open(path, "wb") as f:
                f.write(b"x")
        player.add_chunk(p2)
        assert player.chunk_queue.empty()
        player.add_chunk(p0)
        assert player.chunk_queue.get() == p0
        player.finish_generation()
        assert player.chunk_queue.get() == p2
        assert player.chunk_queue.get() is None
    
    def test_add_nonexistent_chunk(self):
        """Test that nonexistent chunks are not added."""
        player = StreamingAudioPlayer()
        
        # Try to add a file that doesn't exist
        player.add_chunk("/fake/path/that/does/not/exist.mp3")
        
        # Queue should be empty
        assert player.chunk_queue.empty()
    
    def test_add_empty_chunk(self, temp_dir):
        """Test that empty chunks are not added."""
        player = StreamingAudioPlayer()
        
        # Create an empty file
        chunk_path = os.path.join(temp_dir, "empty_chunk.mp3")
        open(chunk_path, 'wb').close()  # empty file
        
        # Add chunk
        player.add_chunk(chunk_path)
        
        # Queue should be empty (empty files not added)
        assert player.chunk_queue.empty()
    
    def test_finish_generation(self):
        """Test signaling generation completion."""
        player = StreamingAudioPlayer()
        
        assert player.finished_generating is False
        
        player.finish_generation()
        
        assert player.finished_generating is True
        # Verify sentinel was added
        assert player.chunk_queue.get() is None
    
    def test_start_playback(self):
        """Test starting the playback thread."""
        player = StreamingAudioPlayer()
        
        assert player.is_playing is False
        assert player.playback_thread is None
        
        player.start()
        
        assert player.is_playing is True
        assert player.playback_thread is not None
        assert player.playback_thread.daemon is True
        
        # Cleanup
        player.finish_generation()
        player.playback_thread.join(timeout=1)
    
    def test_start_playback_twice(self):
        """Test that starting twice doesn't create multiple threads."""
        player = StreamingAudioPlayer()
        
        player.start()
        first_thread = player.playback_thread
        
        player.start()
        second_thread = player.playback_thread
        
        assert first_thread is second_thread
        
        # Cleanup
        player.finish_generation()
        player.playback_thread.join(timeout=1)
    
    def test_stop_playback(self):
        """Test stopping playback."""
        player = StreamingAudioPlayer()
        player.start()
        
        assert player.is_playing is True
        
        player.stop()
        
        assert player.is_playing is False
    
    @patch.dict(os.environ, {"TTS_KA_VLC_RC": "1"}, clear=False)
    @patch('TTS_ka.streaming_player.subprocess.Popen')
    @patch('TTS_ka.streaming_player._connect_vlc_rc')
    @patch.object(StreamingAudioPlayer, '_vlc_rc_wait_until_finished')
    @patch.object(StreamingAudioPlayer, '_vlc_rc_cmd')
    def test_windows_vlc_rc_playlist_single_process(
        self, mock_rc_cmd, mock_wait, mock_connect, mock_popen, temp_dir
    ):
        """Windows + VLC uses TCP oldrc: one Popen, add + enqueue over the socket."""
        from TTS_ka.streaming_player import PlayerDetector

        mock_sock = MagicMock()
        mock_connect.return_value = mock_sock
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 0
        mock_proc.wait.return_value = 0
        mock_popen.return_value = mock_proc

        chunk1 = os.path.join(temp_dir, "c1.mp3")
        chunk2 = os.path.join(temp_dir, "c2.mp3")
        for p in (chunk1, chunk2):
            with open(p, "wb") as f:
                f.write(b"x")

        player = StreamingAudioPlayer(show_gui=True)
        player.chunk_queue.put(chunk1)
        player.chunk_queue.put(chunk2)
        player.chunk_queue.put(None)

        with patch("sys.platform", "win32"), patch.object(
            PlayerDetector, "find", return_value="vlc"
        ):
            player._playback_worker_windows()

        oldrc_calls = [
            c
            for c in mock_popen.call_args_list
            if c[0]
            and isinstance(c[0][0], (list, tuple))
            and any("oldrc" in str(x) for x in c[0][0])
        ]
        assert len(oldrc_calls) == 1, mock_popen.call_args_list
        argv = oldrc_calls[0][0][0]
        assert "oldrc" in argv
        assert any("127.0.0.1:" in str(x) for x in argv)
        flat = " ".join(repr(c) for c in mock_rc_cmd.call_args_list)
        assert "add " in flat and "enqueue" in flat
        mock_wait.assert_called_once_with(mock_sock, mock_proc)

    @patch.dict(os.environ, {"TTS_KA_VLC_RC": "0"}, clear=False)
    @patch('TTS_ka.streaming_player.subprocess.Popen')
    def test_windows_vlc_rc_disabled_uses_sequential_popen(self, mock_popen, temp_dir):
        """TTS_KA_VLC_RC=0 skips oldrc and runs one subprocess per chunk."""
        from TTS_ka.streaming_player import PlayerDetector

        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_popen.return_value = mock_proc

        chunk1 = os.path.join(temp_dir, "a.mp3")
        chunk2 = os.path.join(temp_dir, "b.mp3")
        for p in (chunk1, chunk2):
            with open(p, "wb") as f:
                f.write(b"x")

        player = StreamingAudioPlayer(show_gui=True)
        player.chunk_queue.put(chunk1)
        player.chunk_queue.put(chunk2)
        player.chunk_queue.put(None)

        with patch("sys.platform", "win32"), patch.object(
            PlayerDetector, "find", return_value="vlc"
        ):
            player._playback_worker_windows()

        assert mock_popen.call_count == 2
        for call in mock_popen.call_args_list:
            argv = call[0][0]
            assert "--play-and-exit" in argv

    @patch('subprocess.Popen')
    def test_windows_mpv_stdin_playlist_preferred_over_vlc(self, mock_popen, temp_dir):
        """When mpv is available on Windows, _playback_worker_windows uses stdin playlist."""
        from TTS_ka.streaming_player import PlayerDetector

        mock_stdin = MagicMock()
        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_proc.stdin = mock_stdin
        mock_popen.return_value = mock_proc

        chunk1 = os.path.join(temp_dir, "a.mp3")
        chunk2 = os.path.join(temp_dir, "b.mp3")
        for p in (chunk1, chunk2):
            with open(p, "wb") as f:
                f.write(b"x")

        player = StreamingAudioPlayer(show_gui=False)
        player.chunk_queue.put(chunk1)
        player.chunk_queue.put(chunk2)
        player.chunk_queue.put(None)

        # find(preferred="mpv") returns mpv; find() without preferred would return vlc
        def find_side_effect(preferred=None):
            if preferred == "mpv":
                return "mpv"
            return "vlc"

        with patch("sys.platform", "win32"), patch.object(
            PlayerDetector, "find", side_effect=find_side_effect
        ):
            player._playback_worker_windows()

        # Popen must be called with --playlist=- and stdin=PIPE
        assert mock_popen.call_count == 1
        argv = mock_popen.call_args[0][0]
        assert "--playlist=-" in argv
        assert "--gapless-audio=yes" in argv
        assert mock_popen.call_args[1].get("stdin") == -1 or \
               mock_popen.call_args[0] and \
               mock_popen.call_args[1].get("stdin") is not None  # subprocess.PIPE

        # Both chunk paths must have been written to stdin
        written = b"".join(
            call_args[0][0]
            for call_args in mock_stdin.write.call_args_list
        )
        assert os.path.basename(chunk1).encode() in written
        assert os.path.basename(chunk2).encode() in written

    @patch('subprocess.Popen')
    def test_unix_mpv_uses_stdin_playlist(self, mock_popen, temp_dir):
        """On Unix, the mpv path uses stdin playlist (doesn't wait for all chunks)."""
        mock_stdin = MagicMock()
        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_proc.stdin = mock_stdin
        mock_popen.return_value = mock_proc

        chunk1 = os.path.join(temp_dir, "c1.mp3")
        chunk2 = os.path.join(temp_dir, "c2.mp3")
        for p in (chunk1, chunk2):
            with open(p, "wb") as f:
                f.write(b"x")

        player = StreamingAudioPlayer()
        player.chunk_queue.put(chunk1)
        player.chunk_queue.put(chunk2)
        player.chunk_queue.put(None)

        player._play_mpv_stdin_playlist("mpv")

        assert mock_popen.call_count == 1
        argv = mock_popen.call_args[0][0]
        assert "--playlist=-" in argv
        # Own process group, so stop() reaches a flatpak mpv inside bwrap.
        assert mock_popen.call_args.kwargs.get("start_new_session") is True
        written = b"".join(
            ca[0][0] for ca in mock_stdin.write.call_args_list
        )
        assert os.path.basename(chunk1).encode() in written
        assert os.path.basename(chunk2).encode() in written

    @patch('subprocess.Popen')
    def test_unix_vlc_single_process_all_chunks(self, mock_popen, temp_dir):
        """On Unix, VLC is launched once with every chunk (no overlapping second instance)."""
        chunks = [os.path.join(temp_dir, f"c{i}.mp3") for i in range(3)]
        player = StreamingAudioPlayer(show_gui=False)
        for c in chunks:
            player.chunk_queue.put(c)
        player.chunk_queue.put(None)

        player._play_vlc_unix("vlc")

        assert mock_popen.call_count == 1
        argv = mock_popen.call_args[0][0]
        assert argv[:4] == ["vlc", "--intf", "dummy", "--play-and-exit"]
        assert argv[4:] == [os.path.abspath(c) for c in chunks]

    @patch('subprocess.Popen')
    def test_unix_ffplay_sequential_chunks(self, mock_popen, temp_dir):
        """On Unix, _play_ffplay plays one chunk at a time (sequential)."""
        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_popen.return_value = mock_proc

        chunks = []
        for i in range(3):
            p = os.path.join(temp_dir, f"ff{i}.mp3")
            with open(p, "wb") as f:
                f.write(b"x")
            chunks.append(p)

        player = StreamingAudioPlayer()
        for c in chunks:
            player.chunk_queue.put(c)
        player.chunk_queue.put(None)

        player._play_ffplay("ffplay")

        # One Popen per chunk
        assert mock_popen.call_count == 3
        for i, call in enumerate(mock_popen.call_args_list):
            argv = call[0][0]
            assert "-autoexit" in argv
            assert chunks[i] in argv

    @patch('os.startfile', create=True)
    def test_windows_playback(self, mock_startfile, temp_dir):
        """Test Windows playback path (no VLC, falls back to os.startfile)."""
        from TTS_ka.streaming_player import PlayerDetector

        with patch('sys.platform', 'win32'), \
             patch.object(PlayerDetector, 'find', return_value=None):
            player = StreamingAudioPlayer()

            chunk1 = os.path.join(temp_dir, "chunk1.mp3")
            chunk2 = os.path.join(temp_dir, "chunk2.mp3")

            with open(chunk1, 'wb') as f:
                f.write(b'audio data 1')
            with open(chunk2, 'wb') as f:
                f.write(b'audio data 2')

            player.start()
            player.add_chunk(chunk1)
            player.add_chunk(chunk2)
            player.finish_generation()

            player.playback_thread.join(timeout=2)

            # Should have called os.startfile for the audio chunks
            assert mock_startfile.called
    
    def test_find_returns_first_candidate_on_path(self):
        from TTS_ka.streaming_player import PlayerDetector

        on_path = {"vlc", "ffplay"}
        with patch('TTS_ka.streaming_player.shutil.which',
                   side_effect=lambda name: f"/usr/bin/{name}" if name in on_path else None), \
             patch('TTS_ka.streaming_player.os.path.exists', return_value=False):
            assert PlayerDetector.find() == "vlc"
            assert PlayerDetector.find(preferred="ffplay") == "ffplay"
            # Unavailable preferred player falls through to the default order.
            assert PlayerDetector.find(preferred="mplayer") == "vlc"

    def test_find_no_player(self):
        from TTS_ka.streaming_player import PlayerDetector

        with patch('TTS_ka.streaming_player.shutil.which', return_value=None), \
             patch('sys.platform', 'linux'):
            assert PlayerDetector.find() is None

    def test_locate_windows_install_path_fallback(self):
        """Not on PATH, but VLC is at a standard install path on Windows."""
        from TTS_ka.streaming_player import PlayerDetector

        with patch('TTS_ka.streaming_player.shutil.which', return_value=None), \
             patch('sys.platform', 'win32'), \
             patch('os.path.exists', side_effect=lambda p: p == PlayerDetector._WIN_VLC_PATHS[0]):
            assert PlayerDetector._locate("vlc") == PlayerDetector._WIN_VLC_PATHS[0]
            assert PlayerDetector._locate("mpv") is None

    @patch('subprocess.Popen')
    def test_unix_fallback_subprocess_argv_linux(self, mock_popen, temp_dir):
        """Unix fallback uses argv list (no shell) so paths with quotes are safe."""
        player = StreamingAudioPlayer()
        chunk = os.path.join(temp_dir, "chunk's path.mp3")
        with open(chunk, 'wb') as f:
            f.write(b'audio')
        player.chunk_queue.put(chunk)
        player.chunk_queue.put(None)

        with patch('sys.platform', 'linux'):
            player._unix_fallback()

        mock_popen.assert_called_once()
        cmd = mock_popen.call_args[0][0]
        assert cmd[0] == 'mpg123'
        assert os.path.isabs(cmd[1])
        assert cmd[1].endswith("chunk's path.mp3")

    @patch('subprocess.Popen')
    def test_unix_fallback_subprocess_argv_darwin(self, mock_popen, temp_dir):
        from TTS_ka.streaming_player import StreamingAudioPlayer as SAP

        player = SAP()
        chunk = os.path.join(temp_dir, "a.mp3")
        with open(chunk, 'wb') as f:
            f.write(b'x')
        player.chunk_queue.put(chunk)
        player.chunk_queue.put(None)

        with patch('sys.platform', 'darwin'):
            player._unix_fallback()

        mock_popen.assert_called_once()
        cmd = mock_popen.call_args[0][0]
        assert cmd[0] == 'afplay'
        assert os.path.isabs(cmd[1])

    def test_stop_with_process_oserror(self):
        """stop() handles OSError when terminating the player process."""
        player = StreamingAudioPlayer()
        mock_proc = MagicMock()
        mock_proc.terminate.side_effect = OSError("already dead")
        player.process = mock_proc
        player.stop()  # must not raise

    def test_wait_for_completion_timeout(self):
        """Test waiting for playback completion with timeout."""
        player = StreamingAudioPlayer()
        player.start()
        player.finish_generation()
        
        # Should complete quickly since there are no chunks
        start = time.time()
        player.wait_for_completion()
        elapsed = time.time() - start
        
        # Should finish quickly (not hit 300s timeout)
        assert elapsed < 5
    
    @patch('os.startfile', create=True)
    def test_full_streaming_workflow(self, mock_startfile, temp_dir):
        """Test complete streaming workflow (no VLC, uses os.startfile)."""
        from TTS_ka.streaming_player import PlayerDetector

        with patch('sys.platform', 'win32'), \
             patch.object(PlayerDetector, 'find', return_value=None):
            player = StreamingAudioPlayer()

            chunks = []
            for i in range(3):
                chunk_path = os.path.join(temp_dir, f"chunk_{i}.mp3")
                with open(chunk_path, 'wb') as f:
                    f.write(f'audio data {i}'.encode())
                chunks.append(chunk_path)

            player.start()
            assert player.is_playing is True

            for chunk in chunks:
                player.add_chunk(chunk)
                time.sleep(0.01)

            player.finish_generation()
            assert player.finished_generating is True

            player.wait_for_completion()

            assert mock_startfile.called


class TestStreamingIntegration:
    """Test streaming integration with generation functions."""
    
    @pytest.mark.asyncio
    async def test_streaming_with_ultra_fast_generation(self, temp_dir):
        """Test streaming with ultra_fast_parallel_generation."""
        from TTS_ka.ultra_fast import ultra_fast_parallel_generation
        
        # Create player
        player = StreamingAudioPlayer()
        player.start()
        
        # Mock chunks
        chunks = ["Hello world", "This is a test", "Streaming audio"]
        
        # Mock fast_generate_audio to create fake files
        async def mock_generate(text, lang, output, quiet=False, **kwargs):
            with open(output, 'wb') as f:
                f.write(b'fake audio')
            return True
        
        with patch('TTS_ka.ultra_fast.fast_generate_audio', mock_generate):
            # Change to temp directory
            original_dir = os.getcwd()
            os.chdir(temp_dir)
            
            try:
                parts = await ultra_fast_parallel_generation(
                    chunks, 'en', parallel=2, streaming_player=player
                )
                
                # Signal completion
                player.finish_generation()
                
                # Verify parts were created
                assert len(parts) == len(chunks)
                for part in parts:
                    assert os.path.exists(part)
                
                # Cleanup
                for part in parts:
                    if os.path.exists(part):
                        os.remove(part)
            finally:
                os.chdir(original_dir)
    
    @pytest.mark.asyncio
    async def test_smart_generate_with_streaming(self, temp_dir):
        """Test smart_generate_long_text with streaming enabled."""
        from TTS_ka.ultra_fast import smart_generate_long_text
        
        # Long text to trigger chunking
        long_text = "This is a test sentence. " * 100
        output_path = os.path.join(temp_dir, "streaming_test.mp3")
        
        # Mock the fast_generate_audio function
        async def mock_generate(text, lang, output, quiet=False, **kwargs):
            with open(output, 'wb') as f:
                f.write(b'fake audio data')
            return True
        
        # Mock merge function
        def mock_merge(parts, output):
            with open(output, 'wb') as f:
                f.write(b'merged audio')
        
        with patch('TTS_ka.ultra_fast.fast_generate_audio', mock_generate), \
             patch('TTS_ka.ultra_fast.fast_merge_audio_files', mock_merge):
            
            # Change to temp directory
            original_dir = os.getcwd()
            os.chdir(temp_dir)
            
            try:
                await smart_generate_long_text(
                    text=long_text,
                    language='en',
                    chunk_seconds=15,
                    parallel=2,
                    output_path=output_path,
                    enable_streaming=True,
                    show_gui=False,
                )
                
                # Verify output was created
                assert os.path.exists(output_path)
            finally:
                os.chdir(original_dir)
    
    @pytest.mark.asyncio
    async def test_streaming_disabled_by_default(self, temp_dir):
        """Test that streaming is disabled by default."""
        from TTS_ka.ultra_fast import smart_generate_long_text
        
        long_text = "This is a test. " * 100
        output_path = os.path.join(temp_dir, "no_streaming_test.mp3")
        
        async def mock_generate(text, lang, output, quiet=False, **kwargs):
            with open(output, 'wb') as f:
                f.write(b'fake audio')
            return True
        
        def mock_merge(parts, output):
            with open(output, 'wb') as f:
                f.write(b'merged')
        
        with patch('TTS_ka.ultra_fast.fast_generate_audio', mock_generate), \
             patch('TTS_ka.ultra_fast.fast_merge_audio_files', mock_merge):
            
            original_dir = os.getcwd()
            os.chdir(temp_dir)
            
            try:
                # Call without enable_streaming
                await smart_generate_long_text(
                    text=long_text,
                    language='en',
                    output_path=output_path,
                    enable_streaming=False  # Explicitly disabled
                )
                
                assert os.path.exists(output_path)
            finally:
                os.chdir(original_dir)


class TestStreamingEdgeCases:
    """Test edge cases and error handling."""
    
    def test_player_with_no_chunks(self):
        """Test player behavior with no chunks."""
        player = StreamingAudioPlayer()
        player.start()
        player.finish_generation()
        
        # Should complete without errors
        player.wait_for_completion()
        
        assert player.finished_generating is True
    
    @patch('os.startfile', side_effect=Exception("Playback error"), create=True)
    def test_playback_error_handling(self, mock_startfile, temp_dir):
        """Test that playback errors don't crash the system (no VLC, uses os.startfile)."""
        from TTS_ka.streaming_player import PlayerDetector

        with patch('sys.platform', 'win32'), \
             patch.object(PlayerDetector, 'find', return_value=None):
            player = StreamingAudioPlayer()

            chunk_path = os.path.join(temp_dir, "error_chunk.mp3")
            with open(chunk_path, 'wb') as f:
                f.write(b'audio data')

            player.start()
            player.add_chunk(chunk_path)
            player.finish_generation()

            # Should handle error gracefully
            player.wait_for_completion()

            # Should still have attempted playback
            assert mock_startfile.called
    
    def test_multiple_sentinel_values(self):
        """Test that multiple sentinel values don't break the queue."""
        player = StreamingAudioPlayer()
        
        player.finish_generation()
        player.finish_generation()  # Call twice
        
        # Should still work
        assert player.finished_generating is True


class TestStreamingQueuePerformance:
    """Test streaming performance characteristics."""
    
    @pytest.mark.slow
    def test_chunk_queue_performance(self, temp_dir):
        """Test that queue handles many chunks efficiently."""
        player = StreamingAudioPlayer()
        
        # Create many chunks
        chunks = []
        for i in range(50):
            chunk_path = os.path.join(temp_dir, f"perf_chunk_{i}.mp3")
            with open(chunk_path, 'wb') as f:
                f.write(b'audio')
            chunks.append(chunk_path)
        
        # Add all chunks
        start = time.time()
        for chunk in chunks:
            player.add_chunk(chunk)
        elapsed = time.time() - start
        
        # Should be very fast (<1 second for 50 chunks)
        assert elapsed < 1.0
        
        # Verify all were added
        added_count = 0
        while not player.chunk_queue.empty():
            player.chunk_queue.get()
            added_count += 1
        
        assert added_count == 50


class TestStreamingFileHandling:
    """Test file handling and cleanup for streaming functionality."""
    
    def test_locked_file_handling(self, temp_dir):
        """Test handling of locked files during cleanup."""
        from TTS_ka.ultra_fast import ultra_fast_cleanup_parts
        
        # Create test files
        part_files = []
        for i in range(3):
            part_file = os.path.join(temp_dir, f"part_{i}.mp3")
            with open(part_file, "wb") as f:
                f.write(b"dummy data")
            part_files.append(part_file)
        
        # Mock one file as locked
        original_remove = os.remove
        def mock_remove(path):
            if "part_1" in path:
                raise PermissionError("File locked by media player")
            else:
                original_remove(path)
        
        with patch('os.remove', side_effect=mock_remove):
            # Should not crash on locked file
            ultra_fast_cleanup_parts(part_files, keep_parts=False)
        
        # Non-locked files should be removed, locked file should remain
        assert not os.path.exists(part_files[0])  # part_0 - removed
        assert os.path.exists(part_files[1])      # part_1 - locked, remains
        assert not os.path.exists(part_files[2])  # part_2 - removed


class TestStreamingIntegrationWithMainSystem:
    """Test streaming integration with main TTS system."""
    
    @pytest.mark.asyncio
    async def test_streaming_enabled_in_smart_generate(self, temp_dir):
        """Test that enable_streaming=True forces chunked generation."""
        from TTS_ka.ultra_fast import smart_generate_long_text
        
        output_path = os.path.join(temp_dir, "streaming_test.mp3")
        
        # Short text that would normally use direct generation
        short_text = "This is short text."
        
        with patch('TTS_ka.ultra_fast.fast_generate_audio') as mock_direct:
            with patch('TTS_ka.ultra_fast.ultra_fast_parallel_generation') as mock_parallel:
                # Mock parallel generation to write one part into the run dir
                async def mock_parallel_gen(*args, **kwargs):
                    part = os.path.join(kwargs['work_dir'], '.part_0000.mp3')
                    with open(part, 'wb') as f:
                        f.write(b'streaming audio')
                    return [part]
                
                mock_parallel.side_effect = mock_parallel_gen
                
                await smart_generate_long_text(
                    text=short_text,
                    language="en",
                    chunk_seconds=15,
                    parallel=1,
                    output_path=output_path,
                    enable_streaming=True,
                    show_gui=False,
                )
                
                # Should use parallel generation, not direct
                mock_direct.assert_not_called()
                mock_parallel.assert_called_once()
                
                # Should have created output file
                assert os.path.exists(output_path)
    
    @pytest.mark.asyncio
    async def test_single_chunk_streaming_copies_part_to_output(self, temp_dir):
        """A single streamed chunk lands in output_path and its run dir is removed."""
        from TTS_ka.ultra_fast import smart_generate_long_text

        output_path = os.path.join(temp_dir, "single_chunk_test.mp3")
        seen = {}

        async def single_chunk_gen(*args, **kwargs):
            seen['work_dir'] = kwargs['work_dir']
            part = os.path.join(kwargs['work_dir'], '.part_0000.mp3')
            with open(part, 'wb') as f:
                f.write(b'single chunk audio')
            return [part]

        with patch('TTS_ka.ultra_fast.ultra_fast_parallel_generation',
                   side_effect=single_chunk_gen):
            await smart_generate_long_text(
                text="Single chunk text",
                language="en",
                chunk_seconds=15,
                parallel=1,
                output_path=output_path,
                enable_streaming=True,
                show_gui=False,
            )

        with open(output_path, 'rb') as f:
            assert f.read() == b'single chunk audio'
        assert not os.path.exists(seen['work_dir'])
    
    @pytest.mark.asyncio
    async def test_multi_chunk_streaming_with_merge(self, temp_dir):
        """Test multi-chunk streaming performs merge correctly."""
        from TTS_ka.ultra_fast import smart_generate_long_text
        from TTS_ka.streaming_player import PlayerDetector

        output_path = os.path.join(temp_dir, "multi_chunk_test.mp3")

        with patch('TTS_ka.ultra_fast.ultra_fast_parallel_generation') as mock_parallel, \
             patch('TTS_ka.ultra_fast.fast_merge_audio_files') as mock_merge, \
             patch.object(PlayerDetector, 'find', return_value=None):

            # Mock multi-chunk generation writing parts into the run dir
            async def multi_chunk_gen(*args, **kwargs):
                parts = []
                for i in range(3):
                    part_path = os.path.join(kwargs['work_dir'], f".part_{i:04d}.mp3")
                    with open(part_path, 'wb') as f:
                        f.write(f'chunk {i}'.encode())
                    parts.append(part_path)
                return parts

            mock_parallel.side_effect = multi_chunk_gen

            def mock_merge_func(parts, out):
                with open(out, 'wb') as f:
                    f.write(b'merged audio from all chunks')

            mock_merge.side_effect = mock_merge_func

            await smart_generate_long_text(
                text="Multi chunk text " * 20,
                language="en",
                chunk_seconds=5,
                parallel=2,
                output_path=output_path,
                enable_streaming=True,
                show_gui=False,
            )

            # Should have attempted merge for multiple chunks
            assert mock_merge.called


class TestStreamingPlayerRobustness:
    """Test streaming player robustness and error handling."""
    
    def test_streaming_player_with_invalid_files(self):
        """Test streaming player handles invalid files gracefully."""
        player = StreamingAudioPlayer()
        
        # Test various invalid inputs
        invalid_inputs = [
            "",                    # Empty string
            None,                  # None
            "/nonexistent/path.mp3",  # Non-existent file
            "not_an_audio_file.txt",  # Wrong file type
        ]
        
        for invalid_input in invalid_inputs:
            # Should not crash
            try:
                player.add_chunk(invalid_input)
            except Exception as e:
                pytest.fail(f"add_chunk should handle invalid input gracefully: {e}")
        
        # Queue should remain empty
        assert player.chunk_queue.empty()
    
    def test_streaming_player_empty_file_handling(self, temp_dir):
        """Test streaming player handles empty audio files."""
        player = StreamingAudioPlayer()
        
        # Create empty file
        empty_file = os.path.join(temp_dir, "empty.mp3")
        open(empty_file, 'wb').close()
        
        player.add_chunk(empty_file)
        
        # Empty files should not be queued (size check)
        assert player.chunk_queue.empty()
    
    @patch('sys.platform', 'win32')
    @patch('os.startfile', create=True)
    def test_windows_playback_error_recovery(self, mock_startfile, temp_dir):
        """Test Windows playback error recovery."""
        # Mock os.startfile to fail
        mock_startfile.side_effect = OSError("Cannot start file")
        
        player = StreamingAudioPlayer()
        
        # Create test chunk
        test_file = os.path.join(temp_dir, "test.mp3")
        with open(test_file, 'wb') as f:
            f.write(b'test audio')
        
        player.add_chunk(test_file)
        player.finish_generation()
        
        # Should handle error gracefully without crashing
        try:
            player._playback_worker()
        except Exception as e:
            pytest.fail(f"Player should handle OS errors gracefully: {e}")
    
    def test_streaming_player_thread_safety(self, temp_dir):
        """Test streaming player thread safety."""
        player = StreamingAudioPlayer()
        
        # Create multiple test files
        test_files = []
        for i in range(10):
            test_file = os.path.join(temp_dir, f"thread_test_{i}.mp3")
            with open(test_file, 'wb') as f:
                f.write(f'audio chunk {i}'.encode())
            test_files.append(test_file)
        
        # Add chunks from multiple threads
        import threading
        
        def add_chunks(files):
            for file in files:
                player.add_chunk(file)
                time.sleep(0.001)  # Small delay
        
        threads = []
        chunk_size = len(test_files) // 3
        for i in range(0, len(test_files), chunk_size):
            chunk = test_files[i:i + chunk_size]
            thread = threading.Thread(target=add_chunks, args=(chunk,))
            threads.append(thread)
        
        # Start all threads
        for thread in threads:
            thread.start()
        
        # Wait for completion
        for thread in threads:
            thread.join()
        
        # Should have all chunks in queue
        assert player.chunk_queue.qsize() == len(test_files)


class TestStreamingPerformance:
    """Test streaming performance characteristics."""
    
    def test_queue_performance_large_chunks(self, temp_dir):
        """Test queue performance with many chunks."""
        player = StreamingAudioPlayer()
        
        # Create many test chunks
        chunk_files = []
        for i in range(100):
            chunk_file = os.path.join(temp_dir, f"perf_{i}.mp3")
            with open(chunk_file, 'wb') as f:
                f.write(f'chunk {i} data'.encode())
            chunk_files.append(chunk_file)
        
        # Measure time to add all chunks
        start_time = time.time()
        for chunk_file in chunk_files:
            player.add_chunk(chunk_file)
        add_time = time.time() - start_time
        
        # Should be fast (under 0.5 seconds for 100 chunks)
        assert add_time < 0.5
        
        # All valid chunks should be queued
        assert player.chunk_queue.qsize() == 100
    
    def test_streaming_memory_usage(self, temp_dir):
        """Test streaming doesn't accumulate excessive memory."""
        player = StreamingAudioPlayer()
        
        # Add many chunks to test memory usage
        for i in range(50):
            chunk_file = os.path.join(temp_dir, f"mem_test_{i}.mp3")
            with open(chunk_file, 'wb') as f:
                f.write(b'x' * 1024)  # 1KB per chunk
            player.add_chunk(chunk_file)
        
        # Queue should not grow excessively
        # (This is more of a regression test)
        assert player.chunk_queue.qsize() == 50
        
        # Finish to clean up
        player.finish_generation()


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])


def _mp3(dirpath, name, data=b"x"):
    path = os.path.join(dirpath, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def _drain(player):
    out = []
    while not player.chunk_queue.empty():
        out.append(player.chunk_queue.get_nowait())
    return out


class TestChunkOrderingGaps:
    """A chunk that never arrives must not silence everything after it."""

    def test_skip_index_releases_later_chunks(self, temp_dir):
        player = StreamingAudioPlayer()
        c2 = _mp3(temp_dir, "c2.mp3")
        c0 = _mp3(temp_dir, "c0.mp3")
        player.add_chunk(c2, chunk_index=2)
        player.add_chunk(c0, chunk_index=0)
        assert _drain(player) == [c0]           # 1 not ready yet: 2 waits
        player.skip_index(1)                     # sentence 1 failed to synthesize
        assert _drain(player) == [c2]

    def test_skip_before_neighbours_arrive(self, temp_dir):
        player = StreamingAudioPlayer()
        player.skip_index(0)
        c1 = _mp3(temp_dir, "c1.mp3")
        player.add_chunk(c1, chunk_index=1)
        assert _drain(player) == [c1]

    def test_empty_file_with_index_counts_as_skip(self, temp_dir):
        player = StreamingAudioPlayer()
        empty = _mp3(temp_dir, "e.mp3", b"")
        c1 = _mp3(temp_dir, "c1.mp3")
        player.add_chunk(c1, chunk_index=1)
        player.add_chunk(empty, chunk_index=0)
        assert _drain(player) == [c1]

    def test_missing_part_file_inferred_index_skips(self, temp_dir):
        player = StreamingAudioPlayer()
        c1 = _mp3(temp_dir, ".part_0001.mp3")
        player.add_chunk(c1)
        player.add_chunk(os.path.join(temp_dir, ".part_0000.mp3"))  # never written
        assert _drain(player) == [c1]


class TestStop:
    def test_stop_drains_queue_and_unblocks_worker(self, temp_dir):
        player = StreamingAudioPlayer()
        player.chunk_queue.put(_mp3(temp_dir, "a.mp3"))
        player.add_chunk(_mp3(temp_dir, "late.mp3"), chunk_index=5)
        player.stop()
        assert _drain(player) == [None]
        assert player._pending == {}
        player.add_chunk(_mp3(temp_dir, "after.mp3"), chunk_index=0)
        assert player.chunk_queue.empty()        # ignored after stop

    def test_stop_kills_player_that_ignores_sigterm(self):
        from TTS_ka.streaming_player import _terminate_process_quietly
        proc = MagicMock()
        proc.wait.side_effect = [subprocess.TimeoutExpired("mpv", 2), 0]
        _terminate_process_quietly(proc)
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()

    def test_stop_closes_ipc(self):
        player = StreamingAudioPlayer()
        ipc = MagicMock()
        player._ipc = ipc
        player.stop()
        ipc.close.assert_called_once()

    def test_ffplay_loop_stops_after_stop(self, temp_dir):
        player = StreamingAudioPlayer()
        for i in range(3):
            player.chunk_queue.put(_mp3(temp_dir, f"{i}.mp3"))
        player._stopped = True
        with patch("subprocess.Popen") as mpopen:
            player._play_ffplay("ffplay")
        mpopen.assert_not_called()

    def test_stop_all_streaming_players_stops_every_registered_player(self):
        from TTS_ka import streaming_player as sp
        a, b = MagicMock(), MagicMock()
        sp.register_active_streaming_player(a)
        sp.register_active_streaming_player(b)
        try:
            sp.stop_active_streaming_player()   # old name still works
        finally:
            sp.unregister_active_streaming_player(a)
            sp.unregister_active_streaming_player(b)
        a.stop.assert_called_once()
        b.stop.assert_called_once()


class TestControls:
    def test_controls_report_unsupported_without_ipc(self):
        player = StreamingAudioPlayer()
        assert player.pause() is False
        assert player.resume() is False
        assert player.skip_current() is False
        assert player.controllable is False

    def test_controls_delegate_to_ipc(self):
        player = StreamingAudioPlayer()
        ipc = MagicMock()
        player._ipc = ipc
        assert player.controllable
        assert player.pause() and player.resume() and player.skip_current()
        ipc.pause.assert_called_once()
        ipc.resume.assert_called_once()
        ipc.skip.assert_called_once()

    def test_ipc_error_reports_false(self):
        from TTS_ka.mpv_ipc import MpvIpcError
        player = StreamingAudioPlayer()
        player._ipc = MagicMock(pause=MagicMock(side_effect=MpvIpcError("gone")))
        assert player.pause() is False

    def test_change_speed_steps_and_clamps(self):
        player = StreamingAudioPlayer()
        player._ipc = MagicMock()
        assert player.change_speed(0.1) == 1.1
        player._ipc.set_speed.assert_called_with(1.1)
        assert player.change_speed(5) == 2.5
        assert player.change_speed(-5) == 0.5

    def test_change_speed_without_ipc_keeps_speed(self):
        player = StreamingAudioPlayer()
        assert player.change_speed(0.1) is None
        player._ipc = MagicMock()
        assert player.change_speed(0.1) == 1.1


class TestPlayerSelection:
    def test_preferred_player_is_honoured(self):
        from TTS_ka.streaming_player import PlayerDetector
        player = StreamingAudioPlayer(show_gui=False, preferred="ffplay")
        player.chunk_queue.put(None)
        with patch.object(PlayerDetector, "find", return_value="ffplay") as mfind:
            player._playback_worker_unix()
        mfind.assert_called_once_with(preferred="ffplay")

    @pytest.mark.skipif(os.name != "posix", reason="mpv IPC needs Unix sockets")
    def test_mpv_uses_ipc_when_supported(self, monkeypatch):
        monkeypatch.setenv("TTS_KA_MPV_IPC", "1")
        from TTS_ka.streaming_player import PlayerDetector
        player = StreamingAudioPlayer(show_gui=False)
        with patch.object(PlayerDetector, "find", return_value="mpv"), \
             patch.object(player, "_play_mpv_ipc", return_value=True) as mipc, \
             patch.object(player, "_play_mpv_stdin_playlist") as mstdin:
            player._playback_worker_unix()
        mipc.assert_called_once_with("mpv")
        mstdin.assert_not_called()

    def test_gui_mpv_keeps_stdin_playlist(self, monkeypatch):
        monkeypatch.setenv("TTS_KA_MPV_IPC", "1")
        from TTS_ka.streaming_player import PlayerDetector
        player = StreamingAudioPlayer(show_gui=True)
        with patch.object(PlayerDetector, "find", return_value="mpv"), \
             patch.object(player, "_play_mpv_ipc") as mipc, \
             patch.object(player, "_play_mpv_stdin_playlist") as mstdin:
            player._playback_worker_unix()
        mipc.assert_not_called()
        mstdin.assert_called_once_with("mpv")

    def test_ipc_start_failure_falls_back_to_stdin_playlist(self, monkeypatch):
        monkeypatch.setenv("TTS_KA_MPV_IPC", "1")
        from TTS_ka.mpv_ipc import MpvIpcError
        from TTS_ka.streaming_player import PlayerDetector
        player = StreamingAudioPlayer(show_gui=False)
        with patch.object(PlayerDetector, "find", return_value="mpv"), \
             patch("TTS_ka.streaming_player.MpvIpc") as mcls, \
             patch.object(player, "_play_mpv_stdin_playlist") as mstdin:
            mcls.return_value.start.side_effect = MpvIpcError("no socket")
            player._playback_worker_unix()
        mstdin.assert_called_once_with("mpv")


class TestPlayMpvIpc:
    def _run(self, temp_dir, wait_done=True):
        player = StreamingAudioPlayer(show_gui=False)
        player.is_playing = True
        paths = [_mp3(temp_dir, f"{i}.mp3") for i in range(2)]
        for p in paths:
            player.chunk_queue.put(p)
        player.chunk_queue.put(None)
        with patch("TTS_ka.streaming_player.MpvIpc") as mcls:
            ipc = mcls.return_value
            ipc.wait_done.return_value = wait_done
            assert player._play_mpv_ipc("mpv") is True
        return player, ipc, paths

    def test_appends_in_order_waits_then_quits(self, temp_dir):
        player, ipc, paths = self._run(temp_dir)
        assert [c.args[0] for c in ipc.append.call_args_list] == paths
        ipc.wait_done.assert_called_once()
        ipc.close.assert_called_once()
        assert player._released is True
        assert player.wait_until_released(timeout=1) is True

    def test_interrupted_wait_is_not_released(self, temp_dir):
        player, ipc, _ = self._run(temp_dir, wait_done=False)
        ipc.close.assert_called_once()
        assert player._released is False
        assert player.playback_error is None

    def test_stuck_mpv_is_recorded_as_a_playback_error(self, temp_dir):
        from TTS_ka.mpv_ipc import MpvIpcError

        player = StreamingAudioPlayer(show_gui=False)
        player.is_playing = True
        player.chunk_queue.put(_mp3(temp_dir, "0.mp3"))
        player.chunk_queue.put(None)
        with patch("TTS_ka.streaming_player.MpvIpc") as mcls:
            mcls.return_value.wait_done.side_effect = MpvIpcError("mpv did not start playing within 10s")
            assert player._play_mpv_ipc("mpv") is True
        mcls.return_value.close.assert_called_once()
        assert player.playback_error == "mpv did not start playing within 10s"
        assert player._released is False

    def test_stop_while_mpv_starts_closes_it_without_fallback(self):
        """stop() must reach an mpv that has no IPC connection yet (it leaked before)."""
        from TTS_ka.mpv_ipc import MpvIpcError

        player = StreamingAudioPlayer(show_gui=False)
        with patch("TTS_ka.streaming_player.MpvIpc") as mcls:
            def start():
                assert player.controllable is False
                player.stop()
                mcls.return_value.close.assert_called_once()
                raise MpvIpcError("exited before opening its IPC socket")

            mcls.return_value.start.side_effect = start
            # True: handled, so the caller does not start a stdin-playlist mpv.
            assert player._play_mpv_ipc("mpv") is True

    def test_stop_before_mpv_starts_never_launches_it(self):
        player = StreamingAudioPlayer(show_gui=False)
        player.stop()
        with patch("TTS_ka.streaming_player.MpvIpc") as mcls:
            assert player._play_mpv_ipc("mpv") is True
        mcls.return_value.start.assert_not_called()

    def test_unplayable_chunk_is_recorded_as_a_playback_error(self):
        player = StreamingAudioPlayer(show_gui=False)
        player._on_mpv_entry_error({"playlist_entry_id": 1, "file_error": "audio output initialization failed"})
        player._on_mpv_entry_error({"playlist_entry_id": 2, "file_error": "later error"})
        assert player.playback_error == "audio output initialization failed"


class TestStdinPlaylistArgv:
    @pytest.mark.parametrize("show_gui, loads_scripts", [(False, False), (True, True)])
    def test_only_headless_mpv_skips_scripts(self, show_gui, loads_scripts):
        """Headless needs no scripts (one that hangs stalls mpv); a window keeps the user's."""
        player = StreamingAudioPlayer(show_gui=show_gui)
        player.chunk_queue.put(None)
        with patch("TTS_ka.streaming_player.subprocess.Popen") as mpopen:
            mpopen.return_value.wait.return_value = 0
            player._play_mpv_stdin_playlist("mpv")
        argv = mpopen.call_args[0][0]
        assert ("--load-scripts=no" not in argv) is loads_scripts


class TestWaitUntilReleased:
    def test_waits_for_launched_process(self):
        player = StreamingAudioPlayer(show_gui=False)
        proc = MagicMock()
        proc.poll.return_value = None
        player.process = proc
        assert player.wait_until_released(timeout=1) is True
        proc.wait.assert_called_once()

    def test_timeout_returns_false(self):
        player = StreamingAudioPlayer(show_gui=False)
        proc = MagicMock()
        proc.poll.return_value = None
        proc.wait.side_effect = subprocess.TimeoutExpired("vlc", 0.1)
        player.process = proc
        assert player.wait_until_released(timeout=0.1) is False

    def test_cancel_while_the_process_plays_returns_false(self):
        import threading

        player = StreamingAudioPlayer(show_gui=False)
        proc = MagicMock()
        proc.poll.return_value = None
        cancel = threading.Event()

        def still_playing(timeout=None):
            cancel.set()
            raise subprocess.TimeoutExpired("vlc", timeout)

        proc.wait.side_effect = still_playing
        player.process = proc
        assert player.wait_until_released(cancel_event=cancel) is False
        proc.wait.assert_called_once_with(timeout=0.25)

    def test_cancel_while_the_worker_plays_returns_false(self):
        import threading

        player = StreamingAudioPlayer(show_gui=False)
        done = threading.Event()
        player.playback_thread = threading.Thread(target=done.wait, daemon=True)
        player.playback_thread.start()
        cancel = threading.Event()
        cancel.set()
        try:
            start = time.monotonic()
            assert player.wait_until_released(cancel_event=cancel) is False
            assert time.monotonic() - start < 1
        finally:
            done.set()

    def test_gui_process_left_open_is_not_released(self):
        player = StreamingAudioPlayer(show_gui=True)
        proc = MagicMock()
        proc.poll.return_value = None
        player.process = proc
        assert player.wait_until_released(timeout=1) is False
        proc.wait.assert_not_called()


class TestPlayerWindowLeftOpen:
    """A GUI window outlives the playback worker; Stop must still reach it."""

    def _window_player(self):
        player = StreamingAudioPlayer(show_gui=True)
        proc = MagicMock()
        proc.poll.return_value = None
        player.process = proc
        return player, proc

    def test_worker_end_keeps_an_open_window_registered(self):
        from TTS_ka import streaming_player as sp

        player, proc = self._window_player()
        player.chunk_queue.put(None)
        with patch.object(player, "_playback_worker_unix"), \
             patch.object(player, "_playback_worker_windows"):
            player.start()
            player.playback_thread.join(timeout=2)
        try:
            assert player.running()
            assert sp.any_streaming_player_running()
            proc.poll.return_value = 0  # the user closed the window
            assert not player.running()
            assert not sp.any_streaming_player_running()
        finally:
            sp.unregister_active_streaming_player(player)

    def test_stop_closes_the_window_and_unregisters(self):
        from TTS_ka import streaming_player as sp

        player, proc = self._window_player()
        sp.register_active_streaming_player(player)
        with patch("TTS_ka.streaming_player._terminate_process_quietly") as mterm:
            sp.stop_all_streaming_players()
        mterm.assert_called_once_with(proc)
        assert not player.running()
        assert player not in sp._active_streaming_players

    def test_headless_player_unregisters_when_its_worker_ends(self):
        from TTS_ka import streaming_player as sp

        player = StreamingAudioPlayer(show_gui=False)
        player.process = MagicMock()
        player.process.poll.return_value = None
        with patch.object(player, "_playback_worker_unix"), \
             patch.object(player, "_playback_worker_windows"):
            player.start()
            player.playback_thread.join(timeout=2)
        assert player not in sp._active_streaming_players
        assert not player.running()
