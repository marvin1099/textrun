"""Tests for textrun.speaker — live TTS speakers."""

from __future__ import annotations

from textrun.speaker import ChunkSpeaker, StreamSpeaker


class TestStreamSpeaker:
    def test_feed_and_finish(self):
        cfg = {
            "type": "stream",
            "program": "cat",
            "args": [],
            "player": "wc",
            "player_args": ["-c"],
        }
        sp = StreamSpeaker("test", cfg)
        assert sp.start({})
        assert sp.alive
        assert sp.feed("hello ")
        assert sp.feed("world\n")
        codes = sp.finish(timeout=10)
        assert codes == (0, 0)
        assert not sp.alive

    def test_missing_producer(self):
        cfg = {"program": "no_such_bin_xyz", "player": "cat"}
        sp = StreamSpeaker("test", cfg)
        assert not sp.start({})

    def test_missing_player(self):
        cfg = {"program": "cat", "player": "no_such_bin_xyz"}
        sp = StreamSpeaker("test", cfg)
        assert not sp.start({})

    def test_feed_after_death_returns_false(self):
        cfg = {"program": "true", "player": "cat"}
        sp = StreamSpeaker("test", cfg)
        assert sp.start({})
        # producer exits immediately; wait for it to die
        sp.finish(timeout=10)
        assert not sp.feed("more")

    def test_placeholder_resolution(self):
        cfg = {
            "program": "echo",
            "args": ["{model}"],
            "player": "grep",
            "player_args": ["--quiet", "{word}"],
        }
        sp = StreamSpeaker("test", cfg)
        assert sp.start({"model": "abc", "word": "abc"})
        sp.finish(timeout=10)


class TestChunkSpeaker:
    def test_chunks_played_in_order(self):
        played: list[str] = []

        def fake_synth(cfg, ctx):
            played.append(ctx["text"])
            from textrun.runner import BackendResult

            return BackendResult(success=True)

        cs = ChunkSpeaker(fake_synth, {}, {})
        cs.start()
        cs.feed("one")
        cs.feed("two")
        failures = cs.finish(timeout=10)
        assert failures == 0
        assert played == ["one", "two"]

    def test_failures_counted(self):
        from textrun.runner import BackendResult

        def failing_synth(cfg, ctx):
            return BackendResult(success=False, error="boom")

        cs = ChunkSpeaker(failing_synth, {}, {})
        cs.start()
        cs.feed("chunk")
        failures = cs.finish(timeout=10)
        assert failures == 1
