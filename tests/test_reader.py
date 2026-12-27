"""Behavioral tests for reader-session navigation and independent controls."""

from __future__ import annotations

import queue
import threading

from textrun.reader import ReaderSession


def _blocking_speaker(started: queue.Queue[str]):
    def speak(line: str, cancel_event: threading.Event) -> bool:
        started.put(line)
        cancel_event.wait(timeout=5)
        return not cancel_event.is_set()

    return speak


def _next_started(started: queue.Queue[str]) -> str:
    return started.get(timeout=2)


def test_stop_reading_before_worker_start_is_preserved() -> None:
    session = ReaderSession(lambda *_: True)
    assert session.stop_reading()
    session.start()
    try:
        assert not session.snapshot().reading_enabled
    finally:
        session.close()


def test_capture_only_navigation_does_not_enable_tts() -> None:
    session = ReaderSession(lambda *_: True)
    session.start(reading_enabled=False)
    session.finish_capture("First.\nSecond.")
    try:
        assert session.next_line() is None
        assert session.jump_to_line(2) is None
        assert not session.snapshot().reading_enabled
    finally:
        session.close()

def test_skip_line_interrupts_current_line_and_continues_at_next() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.append_text("one.\ntwo.\nthree.\n")

    try:
        assert _next_started(started) == "one."
        assert session.skip_line() == 2
        assert _next_started(started) == "two."
    finally:
        session.stop_reading()
        session.close()


def test_live_reader_joins_wrapped_sentence_rows_before_speaking() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.append_text("The first half of a sentence\n")

    try:
        assert started.empty()
        session.append_text("continues on the next visual row.")
        assert _next_started(started) == (
            "The first half of a sentence continues on the next visual row."
        )
        snapshot = session.snapshot()
        assert snapshot.current_line == 1
        assert snapshot.current_line_end == 2
        assert session.next_line() == 2
        assert _next_started(started) == "continues on the next visual row."
    finally:
        session.stop_reading()
        session.close()


def test_live_reader_starts_with_buffered_rows_before_capture_finishes() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.append_text("A sentence may continue\nacross confirmed OCR rows")

    try:
        assert _next_started(started) == (
            "A sentence may continue across confirmed OCR rows"
        )
        assert not session.snapshot().capture_finished
    finally:
        session.stop_reading()
        session.close()


def test_skip_line_skips_pending_line_that_next_line_would_read() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=False)
    session.append_text("one.\ntwo.\nthree.")

    try:
        assert session.next_line() == 1
        assert session.skip_line() == 2
        session.finish_capture()
        assert _next_started(started) == "two."
    finally:
        session.stop_reading()
        session.close()


def test_previous_line_replays_previous_line() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=False)
    session.finish_capture("one.\ntwo.\nthree.")

    try:
        assert _next_started(started) == "one."
        assert session.jump_to_line(3) == 3
        assert _next_started(started) == "three."
        assert session.previous_line() == 2
        assert _next_started(started) == "two."
    finally:
        session.stop_reading()
        session.close()


def test_five_line_navigation_targets_boundaries_and_clamps_at_end() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=False)
    session.finish_capture("\n".join(f"line {i}." for i in range(1, 8)))

    try:
        assert _next_started(started) == "line 1."
        assert session.jump_to_line(3) == 3
        assert _next_started(started) == "line 3."
        assert session.next_five_line() == 5
        assert _next_started(started) == "line 5."
        # The next five-line boundary is past the end, so clamp to line 7.
        assert session.next_five_line() == 7
        assert _next_started(started) == "line 7."
        assert session.previous_five_line() == 5
        assert _next_started(started) == "line 5."
    finally:
        session.stop_reading()
        session.close()


def test_five_line_navigation_visits_ten_line_boundary() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.append_text("\n".join(f"line {i}." for i in range(1, 13)))

    try:
        assert _next_started(started) == "line 1."
        assert session.jump_to_line(5) == 5
        assert _next_started(started) == "line 5."
        assert session.next_five_line() == 10
        assert _next_started(started) == "line 10."
        assert session.previous_five_line() == 5
        assert _next_started(started) == "line 5."
    finally:
        session.stop_reading()
        session.close()


def test_stop_capture_does_not_stop_readback() -> None:
    started: list[str] = []
    done = threading.Event()

    def speak(line: str, _cancel_event: threading.Event) -> bool:
        started.append(line)
        if line == "two.":
            done.set()
        return True

    session = ReaderSession(speak)
    session.start(live=True)
    session.append_text("one.\n")
    assert session.stop_capture()
    session.finish_capture("one.\ntwo.")

    try:
        assert done.wait(timeout=2)
        assert started == ["one.", "two."]
    finally:
        session.close()


def test_stop_reading_cancels_audio_but_capture_can_continue() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.append_text("one.\n")

    try:
        assert _next_started(started) == "one."
        assert session.stop_reading()
        session.append_text("two.\n")
        session.finish_capture("one.\ntwo.")
        assert session.wait_until_finished(timeout=2)
        assert session.snapshot().current_line == 1
        assert not session.snapshot().reading_enabled
    finally:
        session.close()


def test_next_line_restarts_from_the_stopped_position() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.finish_capture("one.\ntwo.\nthree.")

    try:
        assert _next_started(started) == "one."
        assert session.stop_reading()
        assert session.wait_until_finished(timeout=1)
        assert session.next_line() == 2
        assert _next_started(started) == "two."
    finally:
        session.stop_reading()
        session.close()


def test_skip_line_restarts_from_the_stopped_position() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.finish_capture("one.\ntwo.\nthree.")

    try:
        assert _next_started(started) == "one."
        assert session.stop_reading()
        assert session.wait_until_finished(timeout=1)
        assert session.skip_line() == 2
        assert _next_started(started) == "two."
    finally:
        session.stop_reading()
        session.close()


def test_pause_resume_restarts_interrupted_line_from_the_beginning() -> None:
    started: queue.Queue[str] = queue.Queue()
    session = ReaderSession(_blocking_speaker(started))
    session.start(live=True)
    session.append_text("one.\ntwo.")

    try:
        assert _next_started(started) == "one."
        assert session.pause_reading()
        assert session.snapshot().paused
        assert session.snapshot().status == "Paused"
        assert session.resume_reading()
        assert not session.snapshot().paused
        assert _next_started(started) == "one."
        assert session.next_line() == 2
        assert _next_started(started) == "two."
    finally:
        session.stop_reading()
        session.close()


def test_wait_does_not_finish_until_cancelled_audio_returns() -> None:
    started = threading.Event()
    allow_return = threading.Event()

    def speak(_line: str, cancel_event: threading.Event) -> bool:
        started.set()
        cancel_event.wait(timeout=2)
        allow_return.wait(timeout=2)
        return False

    session = ReaderSession(speak)
    session.start(live=True)
    session.append_text("one.")
    assert started.wait(timeout=1)
    session.stop_reading()
    session.finish_capture("one")

    try:
        assert not session.wait_until_finished(timeout=0.05)
        allow_return.set()
        assert session.wait_until_finished(timeout=1)
    finally:
        allow_return.set()
        session.close()


def test_speech_interrupt_runs_without_holding_session_lock() -> None:
    started: queue.Queue[str] = queue.Queue()
    interrupt_entered = threading.Event()
    allow_interrupt = threading.Event()
    snapshot_done = threading.Event()

    def interrupt() -> None:
        interrupt_entered.set()
        allow_interrupt.wait(timeout=2)

    session = ReaderSession(_blocking_speaker(started), interrupt_speech=interrupt)
    session.start(live=True)
    session.append_text("one.\ntwo.")
    navigation_done = threading.Event()

    def navigate() -> None:
        session.jump_to_line(2)
        navigation_done.set()

    try:
        assert _next_started(started) == "one."
        navigator = threading.Thread(target=navigate)
        navigator.start()
        assert interrupt_entered.wait(timeout=1)

        observer = threading.Thread(
            target=lambda: (session.snapshot(), snapshot_done.set())
        )
        observer.start()
        assert snapshot_done.wait(timeout=0.5)
        assert not navigation_done.is_set()
        assert started.empty()

        allow_interrupt.set()
        assert navigation_done.wait(timeout=1)
        assert _next_started(started) == "two."
        navigator.join(timeout=1)
        observer.join(timeout=1)
    finally:
        allow_interrupt.set()
        session.stop_reading()
        session.close()
