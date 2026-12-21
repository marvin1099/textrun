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
    assert spoken == ["one", "two"]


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
    assert spoken == ["first page", "second page"]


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
    second = Pipeline(_config(tmp_path))

    first.run()
    second.run()

    assert first._run_dir is not None
    assert second._run_dir is not None
    assert first._run_dir != second._run_dir
    assert first._run_dir.stat().st_mode & 0o777 == 0o700
    assert (first._run_dir / "stitched.txt").read_text() == "one line"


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
