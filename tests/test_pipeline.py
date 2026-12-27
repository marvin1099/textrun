"""Pipeline behavior tests using fake screenshot, OCR, and speech backends."""

from __future__ import annotations

import threading
from pathlib import Path

from textrun.config import Config
from textrun.pipeline import Pipeline
from textrun.runner import BackendResult


def _config(tmp_path: Path, **settings) -> Config:
    global_cfg = {
        "output_dir": str(tmp_path),
        "max_scroll_attempts": 1,
        "scroll_delay": 0,
        "tts_enabled": False,
        "screenshot": {"chain": ["fake"], "backends": {}},
        "ocr": {"chain": ["fake"], "backends": {}},
        "scroll": {"chain": ["fake"], "backends": {}},
        "tts": {"chain": ["fake"], "backends": {}, "live": False},
        "audio": {"chain": ["fake"], "backends": {}},
    }
    global_cfg.update(settings)
    return Config({"global": global_cfg})


def _install_capture_backends(monkeypatch, text: str, scroll_calls: list[bool]) -> None:
    from textrun.backends import ocr, screenshot, scroll

    def capture(_config, context, skip=None):
        Path(context["output_path"]).write_bytes(b"fake screenshot")
        return BackendResult(success=True, output=context["output_path"])

    monkeypatch.setattr(screenshot, "capture", capture)
    monkeypatch.setattr(
        ocr,
        "extract_text",
        lambda _config, _context, skip=None: BackendResult(
            success=True, output=text
        ),
    )
    monkeypatch.setattr(
        scroll,
        "scroll",
        lambda _config, _context, skip=None: (
            scroll_calls.append(True) or BackendResult(success=True)
        ),
    )


def test_last_capture_attempt_does_not_scroll(monkeypatch, tmp_path) -> None:
    scroll_calls: list[bool] = []
    _install_capture_backends(monkeypatch, "one line", scroll_calls)

    text = Pipeline(_config(tmp_path)).run()

    assert text == "one line"
    assert scroll_calls == []


def test_file_tts_prefetches_multiple_utterances_during_playback(
    monkeypatch, tmp_path
) -> None:
    from textrun.backends import audio, tts

    scroll_calls: list[bool] = []
    transcript = "First sentence.\n\nDr. Vale spoke. Third sentence!\nFourth sentence."
    _install_capture_backends(monkeypatch, transcript, scroll_calls)
    pipeline = Pipeline(
        _config(
            tmp_path,
            tts_enabled=True,
            tts={
                "chain": ["piper"],
                "backends": {"piper": {"type": "command"}},
                "live": False,
            },
        )
    )
    synthesized: list[tuple[str, str]] = []
    played: list[str] = []
    fourth_synthesis_done = threading.Event()

    def synthesize(_config, context, skip=None):
        path = Path(context["tts_output_path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(context["text"].encode())
        synthesized.append((context["text"], str(path)))
        if context["text"] == "Fourth sentence.":
            fourth_synthesis_done.set()
        return BackendResult(
            success=True,
            output=str(path),
            backend_name="piper",
        )

    def play(_config, context, skip=None):
        played.append(context["audio_path"])
        if len(played) == 1:
            assert fourth_synthesis_done.wait(timeout=2)
        return BackendResult(success=True)

    monkeypatch.setattr(tts, "synthesize", synthesize)
    monkeypatch.setattr(audio, "play", play)

    assert pipeline.run() == transcript
    assert pipeline.reader.snapshot().last_error is None

    assert [text for text, _path in synthesized] == [
        "First sentence.",
        "Dr. Vale spoke.",
        "Third sentence!",
        "Fourth sentence.",
    ]
    assert len({path for _, path in synthesized}) == 4
    assert played == [path for _, path in synthesized]


def test_direct_audio_tts_is_not_prefetched(monkeypatch, tmp_path) -> None:
    from textrun.backends import tts

    scroll_calls: list[bool] = []
    _install_capture_backends(
        monkeypatch, "First sentence.\nSecond sentence.", scroll_calls
    )
    pipeline = Pipeline(
        _config(
            tmp_path,
            tts_enabled=True,
            tts={
                "chain": ["speechd"],
                "backends": {
                    "speechd": {
                        "type": "adapter",
                        "direct_audio": True,
                    }
                },
                "live": False,
            },
        )
    )
    spoken: list[str] = []
    monkeypatch.setattr(
        tts,
        "synthesize",
        lambda _config, context, skip=None: (
            spoken.append(context["text"])
            or BackendResult(
                success=True,
                direct_audio=True,
                backend_name="speechd",
            )
        ),
    )

    assert pipeline.run() == "First sentence.\nSecond sentence."
    assert spoken == ["First sentence.", "Second sentence."]


def test_live_pipeline_starts_readback_before_capture_finishes(
    monkeypatch, tmp_path
) -> None:
    import textrun.pipeline as pipeline_module
    from textrun.backends import ocr, screenshot, scroll, tts

    pipeline = Pipeline(
        _config(
            tmp_path,
            max_scroll_attempts=2,
            tts_enabled=True,
            tts={
                "chain": ["speechd"],
                "backends": {},
                "live": True,
                "live_queue_chunks": True,
            },
        )
    )
    speech_started = threading.Event()
    capture_was_still_running: list[bool] = []
    ocr_calls = 0

    def capture(_config, context, skip=None):
        Path(context["output_path"]).write_bytes(b"fake screenshot")
        return BackendResult(success=True, output=context["output_path"])

    def extract(_config, _context, skip=None):
        nonlocal ocr_calls
        ocr_calls += 1
        text = (
            "first confirmed row\nsecond confirmed row\n"
            "third row\nfourth row"
            if ocr_calls == 1
            else "third row\nfourth row\nfifth row\nsixth row"
        )
        return BackendResult(success=True, output=text)

    def scroll_frame(_config, _context, skip=None):
        if not capture_was_still_running:
            assert speech_started.wait(timeout=2)
            capture_was_still_running.append(
                not pipeline.reader.snapshot().capture_finished
            )
        return BackendResult(success=True)

    monkeypatch.setattr(screenshot, "capture", capture)
    monkeypatch.setattr(ocr, "extract_text", extract)
    monkeypatch.setattr(scroll, "scroll", scroll_frame)
    monkeypatch.setattr(pipeline_module, "images_differ", lambda *_args: True)
    monkeypatch.setattr(
        tts,
        "synthesize",
        lambda _config, context, skip=None: (
            speech_started.set()
            or BackendResult(
                success=True,
                direct_audio=True,
                backend_name="speechd",
            )
        ),
    )

    pipeline.run()

    assert capture_was_still_running == [True]


def test_pause_invalidates_pending_prefetch(tmp_path) -> None:
    from textrun.pipeline import _PrefetchedSpeech
    from textrun.reader import ReaderUtterance

    pipeline = Pipeline(_config(tmp_path))
    record = _PrefetchedSpeech(
        utterance=ReaderUtterance(0, 1, "Next sentence."),
        backend_name="piper",
        path=tmp_path / "prefetched.wav",
        cancel_event=threading.Event(),
        done_event=threading.Event(),
    )
    pipeline._prefetched[record.utterance.token] = record
    record.path.write_bytes(b"finished speech")
    record.done_event.set()
    in_flight = _PrefetchedSpeech(
        utterance=ReaderUtterance(0, 2, "Later sentence."),
        backend_name="piper",
        path=tmp_path / "in-flight.wav",
        cancel_event=threading.Event(),
        done_event=threading.Event(),
    )
    pipeline._prefetched[in_flight.utterance.token] = in_flight

    assert pipeline.reader.pause_reading()
    assert record.cancel_event.is_set()
    assert in_flight.cancel_event.is_set()
    assert not pipeline._prefetched
    assert not record.path.exists()


def test_navigation_invalidates_pending_prefetch(tmp_path) -> None:
    from textrun.pipeline import _PrefetchedSpeech
    from textrun.reader import ReaderUtterance

    pipeline = Pipeline(_config(tmp_path))
    pipeline.reader.start(live=False)
    pipeline.reader.append_text("First sentence.\nNext sentence.")
    record = _PrefetchedSpeech(
        utterance=ReaderUtterance(0, 1, "Next sentence."),
        backend_name="piper",
        path=tmp_path / "prefetched.wav",
        cancel_event=threading.Event(),
        done_event=threading.Event(),
    )
    pipeline._prefetched[record.utterance.token] = record

    assert pipeline.reader.jump_to_line(1) == 1
    assert record.cancel_event.is_set()
    assert not pipeline._prefetched
    pipeline.reader.close()


def test_prefetch_backend_filter_keeps_streaming_backends_untouched(tmp_path) -> None:
    pipeline = Pipeline(
        _config(
            tmp_path,
            tts={
                "chain": ["speechd", "piper-stream", "piper"],
                "backends": {
                    "speechd": {
                        "type": "adapter",
                        "function": "speechd_say",
                    },
                    "piper-stream": {"type": "stream"},
                    "piper": {"type": "command"},
                },
            },
        )
    )

    assert not pipeline._prefetchable_backend("speechd")
    assert not pipeline._prefetchable_backend("piper-stream")
    assert pipeline._prefetchable_backend("piper")


def test_stop_capture_finishes_readback_without_scrolling(
monkeypatch, tmp_path
) -> None:
    scroll_calls: list[bool] = []
    spoken: list[str] = []
    from textrun.backends import ocr, tts

    pipeline = Pipeline(
        _config(
            tmp_path,
            max_scroll_attempts=1,
            tts_enabled=True,
        )
    )
    _install_capture_backends(monkeypatch, "one\ntwo", scroll_calls)

    def stop_after_first_ocr(_config, _context, skip=None):
        pipeline.stop_capture()
        return BackendResult(success=True, output="one\ntwo")

    monkeypatch.setattr(ocr, "extract_text", stop_after_first_ocr)
    monkeypatch.setattr(
        tts,
        "synthesize",
        lambda _config, context, skip=None: (
            spoken.append(context["text"])
            or BackendResult(success=True, direct_audio=True)
        ),
    )

    assert pipeline.run() == "one\ntwo"

    assert scroll_calls == []
    assert spoken == ["one two"]


def test_stop_all_keeps_captured_text_but_cancels_readback(
    monkeypatch, tmp_path
) -> None:
    scroll_calls: list[bool] = []
    spoken: list[str] = []
    from textrun.backends import ocr, tts

    pipeline = Pipeline(
        _config(
            tmp_path,
            max_scroll_attempts=1,
            tts_enabled=True,
        )
    )
    _install_capture_backends(monkeypatch, "one\ntwo", scroll_calls)

    def stop_after_first_ocr(_config, _context, skip=None):
        pipeline.stop_all()
        return BackendResult(success=True, output="one\ntwo")

    monkeypatch.setattr(ocr, "extract_text", stop_after_first_ocr)
    monkeypatch.setattr(
        tts,
        "synthesize",
        lambda _config, context, skip=None: (
            spoken.append(context["text"])
            or BackendResult(success=True, direct_audio=True)
        ),
    )

    assert pipeline.run() == "one\ntwo"

    assert scroll_calls == []
    assert spoken == []


def test_stop_capture_drains_frames_already_in_the_queue(monkeypatch, tmp_path) -> None:
    import textrun.pipeline as pipeline_module
    from textrun.backends import ocr, screenshot, scroll, tts

    pipeline = Pipeline(
        _config(
            tmp_path,
            max_scroll_attempts=3,
            tts_enabled=True,
        )
    )
    second_frame_queued = threading.Event()
    capture_count = 0
    ocr_calls = 0
    scroll_calls: list[bool] = []
    spoken: list[str] = []

    def capture(_config, context, skip=None):
        nonlocal capture_count
        capture_count += 1
        Path(context["output_path"]).write_bytes(f"frame {capture_count}".encode())
        return BackendResult(success=True, output=context["output_path"])

    def extract(_config, _context, skip=None):
        nonlocal ocr_calls
        ocr_calls += 1
        if ocr_calls == 1:
            assert second_frame_queued.wait(timeout=1)
            return BackendResult(success=True, output="first page")
        return BackendResult(success=True, output="second page")

    def scroll_frame(_config, _context, skip=None):
        scroll_calls.append(True)
        if len(scroll_calls) == 2:
            # The producer enqueues a frame before starting its following scroll.
            pipeline.stop_capture()
            second_frame_queued.set()
        return BackendResult(success=True)

    monkeypatch.setattr(screenshot, "capture", capture)
    monkeypatch.setattr(ocr, "extract_text", extract)
    monkeypatch.setattr(scroll, "scroll", scroll_frame)
    monkeypatch.setattr(
        tts,
        "synthesize",
        lambda _config, context, skip=None: (
            spoken.append(context["text"])
            or BackendResult(success=True, direct_audio=True)
        ),
    )
    monkeypatch.setattr(pipeline_module, "images_differ", lambda *_args: True)

    assert pipeline.run() == "first page\nsecond page"

    assert capture_count == 2
    assert ocr_calls == 2
    assert scroll_calls == [True, True]
    assert spoken == ["first page second page"]


def test_stop_all_drops_queued_ocr_but_keeps_processed_text(
    monkeypatch, tmp_path
) -> None:
    import textrun.pipeline as pipeline_module
    from textrun.backends import ocr, screenshot, scroll

    pipeline = Pipeline(
        _config(
            tmp_path,
            max_scroll_attempts=3,
            tts_enabled=False,
        )
    )
    second_frame_queued = threading.Event()
    capture_count = 0
    ocr_calls = 0
    scroll_calls: list[bool] = []

    def capture(_config, context, skip=None):
        nonlocal capture_count
        capture_count += 1
        Path(context["output_path"]).write_bytes(f"frame {capture_count}".encode())
        return BackendResult(success=True, output=context["output_path"])

    def extract(_config, _context, skip=None):
        nonlocal ocr_calls
        ocr_calls += 1
        if ocr_calls == 1:
            assert second_frame_queued.wait(timeout=1)
            return BackendResult(success=True, output="processed frame")
        return BackendResult(success=True, output="queued frame")

    def scroll_frame(_config, _context, skip=None):
        scroll_calls.append(True)
        if len(scroll_calls) == 2:
            pipeline.stop_all()
            second_frame_queued.set()
        return BackendResult(success=True)

    monkeypatch.setattr(screenshot, "capture", capture)
    monkeypatch.setattr(ocr, "extract_text", extract)
    monkeypatch.setattr(scroll, "scroll", scroll_frame)
    monkeypatch.setattr(pipeline_module, "images_differ", lambda *_args: True)

    assert pipeline.run() == "processed frame"

    assert capture_count == 2
    assert ocr_calls == 1
    assert scroll_calls == [True, True]


def test_stop_reading_leaves_capture_loop_running(monkeypatch, tmp_path) -> None:
    scroll_calls: list[bool] = []
    ocr_calls: list[bool] = []
    import textrun.pipeline as pipeline_module
    from textrun.backends import ocr

    pipeline = Pipeline(
        _config(
            tmp_path,
            max_scroll_attempts=2,
            tts_enabled=True,
        )
    )
    _install_capture_backends(monkeypatch, "line", scroll_calls)
    monkeypatch.setattr(pipeline_module, "images_differ", lambda *_args: True)

    def stop_reading_on_first_frame(_config, _context, skip=None):
        ocr_calls.append(True)
        if len(ocr_calls) == 1:
            pipeline.stop_reading()
        return BackendResult(success=True, output=f"line {len(ocr_calls)}")

    monkeypatch.setattr(ocr, "extract_text", stop_reading_on_first_frame)

    assert pipeline.run() == "line 1\nline 2"

    assert len(ocr_calls) == 2
    assert scroll_calls == [True]


def test_run_outputs_use_private_per_run_directories(monkeypatch, tmp_path) -> None:
    scroll_calls: list[bool] = []
    _install_capture_backends(monkeypatch, "one line", scroll_calls)
    first = Pipeline(_config(tmp_path))
    second = Pipeline(_config(tmp_path, keep_artifacts=True))

    first.run()
    second.run()

    assert first._run_dir is not None
    assert second._run_dir is not None
    assert first._run_dir != second._run_dir
    assert first._run_dir.stat().st_mode & 0o777 == 0o700
    assert (first._run_dir / "stitched.txt").read_text() == "one line"
    first.close()
    second.close()
    assert not first._run_dir.exists()
    assert (second._run_dir / "stitched.txt").is_file()


def test_capture_and_scroll_continue_while_ocr_processes_previous_frame(
    monkeypatch, tmp_path
) -> None:
    import textrun.pipeline as pipeline_module
    from textrun.backends import ocr, screenshot, scroll

    pipeline = Pipeline(_config(tmp_path, max_scroll_attempts=2))
    first_ocr_started = threading.Event()
    release_first_ocr = threading.Event()
    first_scroll_done = threading.Event()
    second_capture_done = threading.Event()
    capture_paths: list[str] = []
    ocr_calls = 0
    results: list[str] = []
    errors: list[BaseException] = []

    def capture(_config, context, skip=None):
        capture_paths.append(context["output_path"])
        Path(context["output_path"]).write_bytes(f"frame {len(capture_paths)}".encode())
        if len(capture_paths) == 2:
            second_capture_done.set()
        return BackendResult(success=True, output=context["output_path"])

    def extract(_config, _context, skip=None):
        nonlocal ocr_calls
        ocr_calls += 1
        if ocr_calls == 1:
            first_ocr_started.set()
            release_first_ocr.wait(timeout=3)
            return BackendResult(success=True, output="First frame")
        return BackendResult(success=True, output="Second frame")

    def scroll_frame(_config, _context, skip=None):
        first_scroll_done.set()
        return BackendResult(success=True)

    monkeypatch.setattr(screenshot, "capture", capture)
    monkeypatch.setattr(ocr, "extract_text", extract)
    monkeypatch.setattr(scroll, "scroll", scroll_frame)
    monkeypatch.setattr(pipeline_module, "images_differ", lambda *_args: True)

    def run_pipeline():
        try:
            results.append(pipeline.run())
        except BaseException as exc:
            errors.append(exc)

    runner = threading.Thread(target=run_pipeline)
    runner.start()
    try:
        assert first_ocr_started.wait(timeout=1)
        assert first_scroll_done.wait(timeout=0.5)
        assert second_capture_done.wait(timeout=0.5)
    finally:
        release_first_ocr.set()
        runner.join(timeout=5)

    assert not runner.is_alive()
    assert not errors
    assert results == ["First frame\nSecond frame"]
    assert len(capture_paths) == 2
    assert capture_paths[0] != capture_paths[1]
