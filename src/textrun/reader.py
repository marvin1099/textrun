"""Thread-safe transcript and playback controls for one reader session."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)

UtteranceToken = tuple[int, int, int]  # generation, visual row, character offset
_SENTENCE_END = re.compile(
    r"""[.!?…]+["'”’)\]}»]*(?=\s|$)|[。！？]+["'”’）】」』]*"""
)
_ABBREVIATION = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|St|vs|e\.g|i\.e)\.$")
_MAX_UTTERANCE_CHARS = 500


@dataclass(frozen=True)
class ReaderSnapshot:
    """Public, immutable view of the current reader session."""

    text: str
    current_line: int | None
    total_lines: int
    capture_finished: bool
    capture_stop_requested: bool
    reading_enabled: bool
    speaking: bool
    status: str
    last_error: str | None
    paused: bool = False
    current_line_end: int | None = None


@dataclass(frozen=True)
class ReaderUtterance:
    """A pending utterance and the reader generation it belongs to."""

    generation: int
    start_index: int
    text: str
    offset: int = 0

    @property
    def token(self) -> UtteranceToken:
        return self.generation, self.start_index, self.offset


class ReaderSession:
    """Coordinate captured lines, speech playback, and reader navigation.

    ``speak_line`` is called serially on a worker thread with a cancellation
    event for each utterance. Wrapped OCR rows can form one sentence utterance.
    Navigation cancels in-flight speech before moving the transcript cursor.
    The capture producer can append stable text while that worker is reading.
    """

    def __init__(
        self,
        speak_line: Callable[[str, threading.Event], bool],
        interrupt_speech: Callable[[], None] | None = None,
    ):
        self._speak_line = speak_line
        self._interrupt_speech = interrupt_speech
        self._condition = threading.Condition()
        self._lines: list[str] = []
        self._text = ""
        self._cursor = 0
        self._cursor_offset = 0
        self._position = -1
        self._active_index: int | None = None
        self._active_end_index: int | None = None
        self._active_end_offset = 0
        self._active_cancel: threading.Event | None = None
        self._interruptions_pending = 0
        self._generation = 0
        self._capture_stop = threading.Event()
        self._capture_finished = False
        self._tts_enabled = True
        self._reading_enabled = True
        self._paused = False
        self._live = True
        self._started = False
        self._closed = False
        self._last_error: str | None = None
        self._worker: threading.Thread | None = None

    def start(self, live: bool = True, reading_enabled: bool = True) -> None:
        """Start the playback worker.

        When ``live`` is false, appended text is held until capture finishes.
        Set ``reading_enabled`` false for capture-only sessions.
        """
        with self._condition:
            if self._started:
                return
            self._started = True
            self._live = live
            self._tts_enabled = reading_enabled
            self._reading_enabled = self._reading_enabled and reading_enabled
            if not self._reading_enabled:
                self._paused = False
            self._worker = threading.Thread(
                target=self._run, name="textrun-reader", daemon=True
            )
            self._worker.start()
            self._condition.notify_all()

    @property
    def capture_stop_requested(self) -> bool:
        return self._capture_stop.is_set()

    @property
    def capture_stop_event(self) -> threading.Event:
        """Event passed to cancellable capture backends."""
        return self._capture_stop

    def wait_for_capture_stop(self, timeout: float) -> bool:
        """Wait for capture cancellation during a settle delay."""
        return self._capture_stop.wait(timeout)

    def stop_capture(self) -> bool:
        """Stop acquiring new frames, without cancelling readback."""
        with self._condition:
            if self._capture_finished or self._capture_stop.is_set():
                return False
            self._capture_stop.set()
            self._condition.notify_all()
            return True

    def stop_reading(self) -> bool:
        """Cancel current audio and clear queued readback; capture continues."""
        with self._condition:
            if not self._reading_enabled:
                return False
            self._reading_enabled = False
            self._paused = False
            self._cursor = len(self._lines)
            self._cursor_offset = 0
            self._generation += 1
            interrupt = self._cancel_active_locked()
            self._condition.notify_all()
        self._interrupt(interrupt)
        return True

    def pause_reading(self) -> bool:
        """Pause readback, restarting the interrupted sentence when resumed."""
        with self._condition:
            if not self._reading_enabled or self._paused:
                return False
            self._paused = True
            self._generation += 1
            interrupt = self._cancel_active_locked()
            self._condition.notify_all()
        self._interrupt(interrupt)
        return True

    def resume_reading(self) -> bool:
        """Resume readback from its current line or pending cursor."""
        with self._condition:
            if not self._paused:
                return False
            self._paused = False
            self._reading_enabled = True
            self._condition.notify_all()
            return True

    def stop_all(self) -> bool:
        """Stop both capture and readback."""
        capture_stopped = self.stop_capture()
        reading_stopped = self.stop_reading()
        return capture_stopped or reading_stopped

    def append_text(self, text: str) -> None:
        """Append newly confirmed transcript text."""
        if not text:
            return
        with self._condition:
            self._lines.extend(text.splitlines())
            self._text = "\n".join(self._lines)
            self._condition.notify_all()

    def finish_capture(self, final_text: str | None = None) -> None:
        """Mark capture complete and provide its final stitched transcript."""
        with self._condition:
            if final_text is not None and (final_text or not self._lines):
                self._text = final_text
                self._lines = final_text.splitlines()
                self._cursor = min(self._cursor, len(self._lines))
                if (
                    self._cursor == len(self._lines)
                    or self._cursor_offset >= len(self._lines[self._cursor])
                ):
                    self._cursor_offset = 0
                if self._position >= len(self._lines):
                    self._position = len(self._lines) - 1
                if self._active_index is not None:
                    self._active_index = min(
                        self._active_index, len(self._lines) - 1
                    )
                if self._active_end_index is not None:
                    self._active_end_index = min(
                        self._active_end_index, len(self._lines) - 1
                    )
            self._capture_finished = True
            self._capture_stop.set()
            if not self._reading_enabled:
                self._cursor = len(self._lines)
            self._condition.notify_all()

    def jump_to_line(self, line_number: int) -> int | None:
        """Select and read a one-based transcript line, clamped to the text."""
        if line_number < 1:
            line_number = 1
        with self._condition:
            if not self._tts_enabled or not self._lines:
                return None
            target = line_number - 1
            target = min(target, len(self._lines) - 1)
            self._reading_enabled = True
            line, interrupt = self._move_to_index(target)
        self._interrupt(interrupt)
        return line

    def skip_line(self) -> int | None:
        """Stop the current line and continue at the next pending line."""
        with self._condition:
            if not self._tts_enabled or not self._lines:
                return None
            if self._active_index is not None:
                target = self._active_index + 1
            elif not self._reading_enabled:
                target = max(0, self._position + 1)
            else:
                target = self._cursor + 1
            self._reading_enabled = True
            if target >= len(self._lines):
                interrupt = self._move_to_end()
                line = None
            else:
                line, interrupt = self._move_to_index(target)
        self._interrupt(interrupt)
        return line

    def next_line(self) -> int | None:
        """Read the next line, or do nothing at the end of a finished text."""
        with self._condition:
            if not self._tts_enabled or not self._lines:
                return None
            target = (
                self._active_index + 1
                if self._active_index is not None
                else (
                    max(0, self._position + 1)
                    if not self._reading_enabled
                    else (
                        max(self._cursor, self._position + 1)
                        if self._paused
                        else self._cursor
                    )
                )
            )
            if target >= len(self._lines):
                if not self._capture_finished:
                    self._reading_enabled = True
                    interrupt = self._move_to_end()
                else:
                    interrupt = False
                line = None
            else:
                self._reading_enabled = True
                line, interrupt = self._move_to_index(target)
        self._interrupt(interrupt)
        return line

    def previous_line(self) -> int | None:
        """Interrupt the current line and replay the preceding line."""
        with self._condition:
            if not self._tts_enabled or not self._lines:
                return None
            anchor = (
                self._active_index
                if self._active_index is not None
                else self._position
            )
            target = max(0, anchor - 1) if anchor >= 0 else 0
            self._reading_enabled = True
            line, interrupt = self._move_to_index(target)
        self._interrupt(interrupt)
        return line

    def next_five_line(self) -> int | None:
        """Jump to the next 5-line boundary (5, 10, 15, ...)."""
        with self._condition:
            if not self._tts_enabled or not self._lines:
                return None
            current = self._current_line_number()
            if current is None:
                current = max(1, self._cursor + 1)
            target_line = ((current // 5) + 1) * 5
            target = target_line - 1
            target = min(target, len(self._lines) - 1)
            self._reading_enabled = True
            line, interrupt = self._move_to_index(target)
        self._interrupt(interrupt)
        return line

    def previous_five_line(self) -> int | None:
        """Jump to the previous 5-line boundary, clamped at line one."""
        with self._condition:
            if not self._tts_enabled or not self._lines:
                return None
            current = self._current_line_number()
            if current is None:
                current = max(1, self._cursor + 1)
            target_line = max(1, ((current - 1) // 5) * 5)
            target = target_line - 1
            target = min(target, len(self._lines) - 1)
            self._reading_enabled = True
            line, interrupt = self._move_to_index(target)
        self._interrupt(interrupt)
        return line

    def snapshot(self) -> ReaderSnapshot:
        """Return a consistent read-only view for the UI."""
        with self._condition:
            current_line = self._current_line_number()
            speaking = self._active_index is not None
            current_line_end = (
                self._active_end_index + 1
                if speaking and self._active_end_index is not None
                else current_line
            )
            if self._closed:
                status = "Closed"
            elif self._paused:
                status = "Paused"
            elif self._capture_stop.is_set() and not self._capture_finished:
                status = "Stopping capture"
            elif not self._capture_finished and speaking:
                status = f"Capturing · reading line {current_line}"
            elif not self._capture_finished:
                status = "Capturing"
            elif speaking:
                status = f"Reading line {current_line}"
            elif not self._reading_enabled:
                status = "Reading stopped"
            elif self._cursor >= len(self._lines):
                status = "Finished"
            else:
                status = "Waiting to read"
            return ReaderSnapshot(
                text=self._text,
                current_line=current_line,
                total_lines=len(self._lines),
                capture_finished=self._capture_finished,
                capture_stop_requested=self._capture_stop.is_set(),
                reading_enabled=self._reading_enabled,
                paused=self._paused,
                speaking=speaking,
                status=status,
                last_error=self._last_error,
                current_line_end=current_line_end,
            )

    def wait_until_finished(self, timeout: float | None = None) -> bool:
        """Wait for capture completion and all enabled readback to finish."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while True:
                finished = (
                    self._capture_finished
                    and self._active_index is None
                    and (
                        not self._reading_enabled
                        or self._cursor >= len(self._lines)
                    )
                )
                if finished:
                    return True
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._condition.wait(remaining)

    def active_utterance_token(self) -> UtteranceToken | None:
        """Return the active utterance identity, if it has not been cancelled."""
        with self._condition:
            if (
                self._active_index is None
                or self._active_cancel is None
                or self._active_cancel.is_set()
            ):
                return None
            return self._generation, self._active_index, self._cursor_offset

    def lookahead_utterances(
        self, token: UtteranceToken, limit: int
    ) -> list[ReaderUtterance]:
        """Return up to limit stable chunks following the specified active speech."""
        with self._condition:
            if (
                self.active_utterance_token() != token
                or self._active_end_index is None
                or not self._reading_enabled
                or self._paused
            ):
                return []
            offset = self._active_end_offset
            index = self._active_end_index + (offset == 0)
            pending = []
            while index < len(self._lines) and len(pending) < limit:
                chunk = self._speech_chunk_locked(index, offset, allow_partial=False)
                if chunk is None:
                    break
                text, end, next_offset = chunk
                if text:
                    pending.append(
                        ReaderUtterance(self._generation, index, text, offset)
                    )
                index, offset = end + (next_offset == 0), next_offset
            return pending

    def close(self, timeout: float = 2.0) -> bool:
        """Stop this session and report whether its worker has exited."""
        self.stop_all()
        with self._condition:
            self._closed = True
            self._condition.notify_all()
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)
        return worker is None or not worker.is_alive()

    def _current_line_number(self) -> int | None:
        index = self._active_index if self._active_index is not None else self._position
        return index + 1 if index >= 0 else None

    def _speech_chunk_locked(
        self, start: int, offset: int, *, allow_partial: bool = True
    ) -> tuple[str, int, int] | None:
        """Return speech, final visual row, and offset if that row continues."""
        parts: list[str] = []
        end = start
        budget = _MAX_UTTERANCE_CHARS
        for index in range(start, len(self._lines)):
            remainder = self._lines[index][offset:]
            text = remainder.strip()
            if not text:
                return " ".join(parts), end, 0
            boundary = _sentence_boundary(text)
            cut = boundary if boundary is not None else len(text)
            if cut > budget:
                cut = text.rfind(" ", 0, budget + 1)
                if cut < 1:
                    if parts:
                        return " ".join(parts), end, 0
                    cut = budget
            parts.append(text[:cut])
            end = index
            if cut < len(text):
                leading_space = len(remainder) - len(remainder.lstrip())
                return " ".join(parts), end, offset + leading_space + cut
            budget -= len(text) + 1
            if boundary is not None or budget <= 0:
                return " ".join(parts), end, 0
            offset = 0

        if self._capture_finished or (allow_partial and self._live and end > start):
            return " ".join(parts), end, 0
        return None

    def _move_to_index(self, target: int) -> tuple[int | None, bool]:
        target = max(0, target)
        if not self._lines:
            return None, False
        target = min(target, len(self._lines) - 1)
        self._paused = False
        self._generation += 1
        self._cursor = target
        self._cursor_offset = 0
        self._position = target
        interrupt = self._cancel_active_locked()
        self._condition.notify_all()
        return target + 1, interrupt

    def _move_to_end(self) -> bool:
        self._paused = False
        self._generation += 1
        self._cursor = len(self._lines)
        self._cursor_offset = 0
        interrupt = self._cancel_active_locked()
        self._condition.notify_all()
        return interrupt

    def _cancel_active_locked(self) -> bool:
        """Set cancellation while locked and gate dispatch during interruption."""
        if self._active_cancel is not None:
            self._active_cancel.set()
        if self._interrupt_speech is not None:
            self._interruptions_pending += 1
            return True
        return False

    def _interrupt(self, pending: bool = False) -> None:
        """Interrupt outside the condition lock, then unblock the worker."""
        if not pending or self._interrupt_speech is None:
            return
        try:
            self._interrupt_speech()
        except Exception:
            logger.exception("Could not interrupt the active speech backend")
        finally:
            with self._condition:
                self._interruptions_pending -= 1
                self._condition.notify_all()

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._closed:
                    if (
                        self._reading_enabled
                        and not self._paused
                        and self._cursor < len(self._lines)
                        and (self._live or self._capture_finished)
                        and self._interruptions_pending == 0
                    ):
                        index = self._cursor
                        chunk = self._speech_chunk_locked(index, self._cursor_offset)
                        if chunk is None:
                            self._condition.wait()
                            continue
                        line, end_index, next_offset = chunk
                        cancel = threading.Event()
                        generation = self._generation
                        self._active_index = index
                        self._active_end_index = end_index
                        self._active_end_offset = next_offset
                        self._active_cancel = cancel
                        self._position = index
                        break
                    self._condition.wait()
                else:
                    return

            if line.strip():
                try:
                    success = self._speak_line(line, cancel)
                    if not success and not cancel.is_set():
                        with self._condition:
                            self._last_error = f"Could not read line {index + 1}"
                except Exception as exc:
                    logger.exception("Could not read line %d", index + 1)
                    with self._condition:
                        self._last_error = str(exc)

            with self._condition:
                if self._active_cancel is cancel:
                    self._active_cancel = None
                    self._active_index = None
                    self._active_end_index = None
                if generation == self._generation and self._cursor == index:
                    self._cursor = min(end_index + (next_offset == 0), len(self._lines))
                    self._cursor_offset = next_offset
                    self._position = min(end_index, len(self._lines) - 1)
                self._condition.notify_all()


def _sentence_boundary(text: str) -> int | None:
    """Find a sentence ending without splitting at common abbreviations."""
    for match in _SENTENCE_END.finditer(text):
        if match.group() == "." and _ABBREVIATION.search(text, 0, match.end()):
            continue
        return match.end()
    return None
