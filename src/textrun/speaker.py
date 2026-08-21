"""Live TTS speaker: persistent streaming process pair or chunked queue.

StreamSpeaker keeps one producer|player process pair alive (e.g.
piper-tts --output-raw | paplay) and accepts text incrementally, so
playback starts while synthesis of later text is still running.

ChunkSpeaker plays text chunks through the normal backend chain in a
background thread, so capture continues while audio plays. Chunks are
serialized, which introduces a short pause between them — this is the
best any non-streaming backend can do.
"""

from __future__ import annotations

import logging
import queue
import shutil
import subprocess
import threading
from typing import Any

from textrun.runner import resolve_value

logger = logging.getLogger(__name__)


class StreamSpeaker:
    """Persistent producer|player pair fed text incrementally."""

    def __init__(self, name: str, config: dict[str, Any]):
        self.name = name
        self.config = config
        self._prod: subprocess.Popen | None = None
        self._cons: subprocess.Popen | None = None
        self._err_chunks: list[bytes] = []
        self._err_thread: threading.Thread | None = None

    def start(self, context: dict[str, Any]) -> bool:
        """Spawn the process pair. Returns False if binaries are missing."""
        program = self.config.get("program", "")
        binary = shutil.which(program)
        player = self.config.get("player", "")
        player_bin = shutil.which(player)
        if binary is None or player_bin is None:
            logger.warning(
                "[%s] Cannot start stream: %s",
                self.name,
                f"'{program}' not found" if binary is None else f"'{player}' not found",
            )
            return False

        args = [str(a) for a in resolve_value(self.config.get("args", []), context)]
        player_args = [
            str(a) for a in resolve_value(self.config.get("player_args", []), context)
        ]

        try:
            self._prod = subprocess.Popen(
                [binary] + args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._cons = subprocess.Popen(
                [player_bin] + player_args,
                stdin=self._prod.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            self._prod.stdout.close()
        except Exception as exc:
            logger.warning("[%s] Failed to start stream: %s", self.name, exc)
            self._prod = None
            self._cons = None
            return False

        self._err_chunks = []
        self._err_thread = threading.Thread(
            target=lambda: self._err_chunks.append(self._prod.stderr.read())
        )
        self._err_thread.start()
        logger.info("[%s] Live stream started", self.name)
        return True

    @property
    def alive(self) -> bool:
        return (
            self._prod is not None
            and self._cons is not None
            and self._prod.poll() is None
            and self._cons.poll() is None
        )

    def feed(self, text: str) -> bool:
        """Push text to the producer. Returns False if the stream died."""
        if not self.alive or self._prod is None or self._prod.stdin is None:
            return False
        try:
            self._prod.stdin.write(text.encode())
            self._prod.stdin.flush()
            return True
        except (BrokenPipeError, ValueError, OSError) as exc:
            logger.warning("[%s] Stream feed failed: %s", self.name, exc)
            return False

    def kill(self) -> None:
        """Terminate both processes immediately (stops audio right away)."""
        procs = [p for p in (self._prod, self._cons) if p is not None]
        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
        for proc in procs:
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        self._err_chunks = []
        logger.info("[%s] Live stream stopped", self.name)

    def finish(self, timeout: float = 1800) -> tuple[int, int]:
        """Close stdin and wait for both processes. Returns their exit codes."""
        codes = (-1, -1)
        if self._prod is None or self._cons is None:
            return codes
        try:
            if self._prod.stdin and not self._prod.stdin.closed:
                self._prod.stdin.close()
            rc_prod = self._prod.wait(timeout=timeout)
            rc_cons = self._cons.wait(timeout=timeout)
            codes = (rc_prod, rc_cons)
        except subprocess.TimeoutExpired:
            logger.warning("[%s] Stream finish timed out, killing", self.name)
            self._prod.kill()
            self._cons.kill()
            self._prod.wait()
            self._cons.wait()
        finally:
            if self._err_thread is not None:
                self._err_thread.join(timeout=5)
        stderr_text = b"".join(self._err_chunks).decode(errors="replace").strip()
        if codes != (0, 0):
            logger.warning(
                "[%s] Stream finished with errors (%s): %s",
                self.name,
                codes,
                stderr_text,
            )
        else:
            logger.info("[%s] Stream finished cleanly", self.name)
        return codes


class ChunkSpeaker:
    """Plays text chunks through the normal TTS chain in a background thread."""

    def __init__(self, synthesize, tts_cfg: dict[str, Any], base_ctx: dict[str, Any]):
        self._synthesize = synthesize
        self._tts_cfg = tts_cfg
        self._base_ctx = base_ctx
        self._queue: queue.Queue[str] = queue.Queue()
        self._failures = 0
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def _worker(self) -> None:
        while True:
            chunk = self._queue.get()
            if chunk is None or self._stopped.is_set():
                break
            ctx = {**self._base_ctx, "text": chunk}
            result = self._synthesize(self._tts_cfg, ctx)
            if not result.success:
                self._failures += 1
                logger.warning("Chunk playback failed: %s", result.error)

    def feed(self, text: str) -> None:
        if not self._stopped.is_set():
            self._queue.put(text)

    def stop(self) -> None:
        """Stop playback: drop queued chunks; the current chunk finishes."""
        if self._stopped.is_set():
            return
        self._stopped.set()
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def finish(self, timeout: float = 1800) -> int:
        """Stop accepting input and wait until all queued chunks played."""
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        return self._failures
