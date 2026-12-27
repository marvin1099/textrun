"""Pipeline orchestration with overlapped capture, OCR, and readback stages."""

from __future__ import annotations

import logging
import queue
import shutil
import tempfile
import threading
import uuid
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from textrun.adapters import crop_to_region, stop_active_speech
from textrun.backends import audio, ocr, screenshot, scroll, tts
from textrun.config import Config
from textrun.diff import images_differ
from textrun.reader import ReaderSession, ReaderUtterance, UtteranceToken
from textrun.runner import BackendResult
from textrun.stitcher import LiveStitcher, stitch_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _CapturedFrame:
    """Immutable screenshot job passed from capture to OCR."""

    attempt: int
    image_path: str
    context: dict


@dataclass
class _PrefetchedSpeech:
    """One file-based TTS result being prepared for the next utterance."""

    utterance: ReaderUtterance
    backend_name: str
    path: Path
    cancel_event: threading.Event
    done_event: threading.Event
    result: BackendResult | None = None


class Pipeline:
    """Orchestrate capture/scroll, ordered OCR, and independent readback."""

    def __init__(self, config: Config, cancel_event: threading.Event | None = None):
        self.config = config
        self.ctx = config.build_context()
        self._legacy_cancel_event = cancel_event
        self._stop_all_event = threading.Event()
        self._failed: dict[str, set[str]] = {
            "screenshot": set(),
            "scroll": set(),
            "ocr": set(),
            "tts": set(),
            "audio": set(),
        }
        self.last_error: str | None = None
        output_dir = Path(self.ctx["output_dir"])
        self._tts_path = str(output_dir / "tts_output.wav")
        self._screenshot_path = str(output_dir / "screenshot.png")
        self._run_dir: Path | None = None
        self._prefetch_lock = threading.Lock()
        self._prefetched: dict[UtteranceToken, _PrefetchedSpeech] = {}
        self._prefetch_workers: set[threading.Thread] = set()
        depth = config.get_section("tts").get("prefetch_depth", 3)
        self._prefetch_depth = max(0, min(depth, 8)) if type(depth) is int else 3
        self._capture_worker: threading.Thread | None = None
        self.reader = ReaderSession(
            self._speak_line,
            interrupt_speech=self._interrupt_speech,
        )

    def stop_capture(self) -> bool:
        """Stop capture and finish reading the text gathered so far."""
        return self.reader.stop_capture()

    def stop_reading(self) -> bool:
        """Stop current and queued readback without stopping capture."""
        return self.reader.stop_reading()

    def stop_all(self) -> bool:
        """Stop capture and readback immediately."""
        self._stop_all_event.set()
        return self.reader.stop_all()

    def stop(self) -> bool:
        """Backward-compatible alias for stopping the whole session."""
        return self.stop_all()

    def close(self) -> None:
        """Close a finished run's reader and release its capture artifacts."""
        reader_stopped = self.reader.close()
        with self._prefetch_lock:
            workers = list(self._prefetch_workers)
        for worker in workers:
            worker.join(timeout=2)
        if self._run_dir is None or self.config.get("keep_artifacts", False):
            return
        if (
            not reader_stopped
            or any(worker.is_alive() for worker in workers)
            or (self._capture_worker is not None and self._capture_worker.is_alive())
        ):
            logger.warning("Capture artifacts still in use: %s", self._run_dir)
            return
        try:
            shutil.rmtree(self._run_dir)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Could not remove capture artifacts: %s", exc)

    def _inject_region_backend(self, ss_cfg: dict, ctx: dict) -> dict:
        """Inject a grim region backend at the existing grim chain position."""
        ss_cfg = deepcopy(ss_cfg)
        region = ctx["region"]
        x, y, w, h = region["x"], region["y"], region["width"], region["height"]
        grim_region_cfg = {
            "type": "command",
            "program": "grim",
            "args": ["-g", f"{x},{y} {w}x{h}", "{output_path}"],
            "stdout": False,
            "stderr": True,
            "env": {},
        }
        chain = ss_cfg.get("chain", [])
        backends = ss_cfg.get("backends", {})
        if "grim" in chain:
            chain[chain.index("grim")] = "grim-region"
        else:
            chain.append("grim-region")
        backends["grim-region"] = grim_region_cfg
        ss_cfg["chain"] = chain
        ss_cfg["backends"] = backends
        return ss_cfg

    def run(self) -> str:
        """Capture, stitch, and optionally read text; return the transcript."""
        base_output_dir = Path(self.ctx["output_dir"])
        base_output_dir.mkdir(parents=True, exist_ok=True)
        output_dir = Path(
            tempfile.mkdtemp(prefix="run-", dir=str(base_output_dir))
        )
        self._run_dir = output_dir
        self._screenshot_path = str(output_dir / "screenshot.png")
        self._tts_path = str(output_dir / "tts_output.wav")
        prev_screenshot = str(output_dir / "screenshot_prev.png")

        frames: list[str] = []
        final_text = ""
        max_attempts = self.ctx["max_scroll_attempts"]
        tts_cfg = self.config.get_section("tts")
        tts_enabled = bool(self.ctx.get("tts_enabled", True))
        live_reading = bool(
            tts_enabled
            and tts_cfg.get("live", False)
            and tts_cfg.get("live_queue_chunks", True)
        )
        self.reader.start(live=live_reading, reading_enabled=tts_enabled)
        live_stitcher = LiveStitcher()
        watcher_done = threading.Event()
        watcher: threading.Thread | None = None
        if self._legacy_cancel_event is not None:
            def watch_legacy_cancel() -> None:
                while not watcher_done.wait(0.05):
                    if self._legacy_cancel_event.is_set():
                        self.stop_all()
                        return

            watcher = threading.Thread(target=watch_legacy_cancel, daemon=True)
            watcher.start()

        logger.info("Starting capture loop (max %d attempts)", max_attempts)
        jobs: queue.Queue[_CapturedFrame] = queue.Queue(maxsize=1)
        producer_done = threading.Event()
        producer_error: list[BaseException] = []
        producer_attempts = [0]

        def produce_frames() -> None:
            try:
                producer_attempts[0] = self._capture_frames(
                    jobs,
                    output_dir=output_dir,
                    prev_screenshot=prev_screenshot,
                    max_attempts=max_attempts,
                )
            except BaseException as exc:
                producer_error.append(exc)
            finally:
                producer_done.set()

        producer = threading.Thread(
            target=produce_frames,
            name="textrun-capture",
            daemon=True,
        )
        self._capture_worker = producer
        try:
            producer.start()
            while True:
                if self._stop_all_event.is_set():
                    break
                try:
                    frame = jobs.get(timeout=0.05)
                except queue.Empty:
                    if producer_done.is_set():
                        break
                    continue
                if self._stop_all_event.is_set():
                    break

                ocr_cfg = self.config.get_section("ocr")
                ocr_ctx = {
                    **frame.context,
                    "image_path": frame.image_path,
                    "cancel_event": self._stop_all_event,
                }
                ocr_result = ocr.extract_text(
                    ocr_cfg, ocr_ctx, skip=self._failed["ocr"]
                )
                if ocr_result.success and ocr_result.output:
                    frames.append(ocr_result.output)
                    frame_file = output_dir / f"frame_{frame.attempt:02d}.txt"
                    frame_file.write_text(ocr_result.output, encoding="utf-8")
                    logger.info(
                        "OCR extracted %d chars / %d lines (saved to %s)",
                        len(ocr_result.output),
                        len(ocr_result.output.splitlines()),
                        frame_file,
                    )
                    logger.debug(
                        "Frame %d text:\n%s", frame.attempt, ocr_result.output
                    )
                    delta = live_stitcher.add_frame(ocr_result.output.splitlines())
                    if delta:
                        self.reader.append_text(delta)
                elif not ocr_result.cancelled:
                    if not ocr_result.success:
                        self.last_error = (
                            f"OCR failed on frame {frame.attempt}: {ocr_result.error}"
                        )
                    logger.warning(
                        "OCR failed or returned empty: %s", ocr_result.error
                    )

            producer.join()
            if producer_error:
                raise producer_error[0]
            attempt = producer_attempts[0]
            logger.info("Capture loop finished after %d attempts", attempt)
            if frames:
                final_text = live_stitcher.final_text() if live_reading else stitch_text(frames)
                stitched_file = output_dir / "stitched.txt"
                stitched_file.write_text(final_text, encoding="utf-8")
                logger.info(
                    "Stitched text: %d chars, %d lines (frames: %s, saved to %s)",
                    len(final_text),
                    len(final_text.splitlines()),
                    [f"{len(f.splitlines())} lines" for f in frames],
                    stitched_file,
                )
                logger.debug("Final text:\n%s", final_text)
            else:
                logger.warning("No text frames collected")

            self.reader.finish_capture(final_text)
            self.reader.wait_until_finished()
            return final_text
        except BaseException:
            # Ensure no active readback survives an exceptional or interrupted run.
            self.stop_all()
            if producer.is_alive():
                producer.join(timeout=2)
            self.reader.finish_capture(final_text)
            self.reader.wait_until_finished(timeout=2)
            raise
        finally:
            watcher_done.set()
            if watcher is not None:
                watcher.join(timeout=0.2)

    def _capture_frames(
        self,
        jobs: queue.Queue[_CapturedFrame],
        *,
        output_dir: Path,
        prev_screenshot: str,
        max_attempts: int,
    ) -> int:
        """Capture, diff, scroll, and enqueue immutable frames in order."""
        attempt = 0
        while attempt < max_attempts:
            if self.reader.capture_stop_requested or self._stop_all_event.is_set():
                logger.info("Capture stopped by request")
                break
            attempt += 1
            logger.info("--- Attempt %d/%d ---", attempt, max_attempts)

            image_path = str(output_dir / f"screenshot_{attempt:02d}.png")
            ctx = {
                **self.ctx,
                "output_path": image_path,
                "tts_output_path": self._tts_path,
                "cancel_event": self.reader.capture_stop_event,
            }

            ss_cfg = self.config.get_section("screenshot")
            if (
                ctx.get("region")
                and "grim-region" not in ss_cfg.get("backends", {})
                and "grim-region" not in self._failed["screenshot"]
            ):
                ss_cfg = self._inject_region_backend(ss_cfg, ctx)
            result = screenshot.capture(
                ss_cfg, ctx, skip=self._failed["screenshot"]
            )
            if not result.success:
                if not result.cancelled:
                    self.last_error = f"Screenshot failed: {result.error}"
                    logger.error("%s", self.last_error)
                break
            if self._stop_all_event.is_set():
                break
            logger.info("Screenshot captured: %s", image_path)

            if ctx.get("region"):
                crop_to_region(
                    image_path,
                    ctx["region"],
                    self.ctx.get("screen_size"),
                    self.ctx.get("config_monitors"),
                )

            if attempt > 1 and Path(prev_screenshot).is_file():
                diff_threshold = self.ctx.get("diff_threshold", 5)
                if not images_differ(prev_screenshot, image_path, diff_threshold):
                    logger.info("No change detected, stopping capture loop")
                    break

            if Path(image_path).is_file():
                shutil.copy2(image_path, prev_screenshot)

            # Only publish accepted, fully cropped captures to concurrent readback.
            self._screenshot_path = image_path
            frame = _CapturedFrame(attempt, image_path, ctx)
            while not self._stop_all_event.is_set():
                try:
                    jobs.put(frame, timeout=0.05)
                    break
                except queue.Full:
                    continue
            else:
                break

            # A completed screenshot is queued even if Stop Capture arrives
            # during the capture; no new scroll is started after the request.
            if (
                self.reader.capture_stop_requested
                or self._stop_all_event.is_set()
                or attempt >= max_attempts
            ):
                break

            scroll_cfg = self.config.get_section("scroll")
            scroll_result = scroll.scroll(
                scroll_cfg, ctx, skip=self._failed["scroll"]
            )
            if not scroll_result.success:
                if not scroll_result.cancelled:
                    self.last_error = f"Scroll failed: {scroll_result.error}"
                    logger.error("%s", self.last_error)
                break
            if self.reader.capture_stop_requested or self._stop_all_event.is_set():
                break
            delay = self.ctx.get("scroll_delay", 1.0)
            logger.debug("Waiting %.1fs for scroll", delay)
            if self.reader.wait_for_capture_stop(delay):
                logger.info("Capture stopped during settle wait")
                break
        return attempt

    def _speak_line(self, text: str, cancel_event: threading.Event) -> bool:
        """Speak one reader utterance via the configured TTS/audio chains."""
        context = {
            **self.ctx,
            "output_path": self._screenshot_path,
            "tts_output_path": self._tts_path,
            "text": text,
            "cancel_event": cancel_event,
        }
        current_token = self.reader.active_utterance_token()
        prepared = self._take_prefetched(current_token, text, cancel_event)
        if prepared is None:
            if cancel_event.is_set():
                return False
            tts_result = tts.synthesize(
                self.config.get_section("tts"),
                context,
                skip=self._failed["tts"],
            )
            prepared_path = None
        else:
            tts_result, prepared_path = prepared

        if cancel_event.is_set() or tts_result.cancelled:
            self._remove_audio_file(prepared_path)
            return False
        if not tts_result.success:
            logger.error("TTS failed for utterance: %s", tts_result.error)
            self._remove_audio_file(prepared_path)
            return False
        if tts_result.direct_audio:
            self._cancel_prefetch()
            self._remove_audio_file(prepared_path)
            return True

        audio_path = tts_result.output or str(prepared_path or self._tts_path)
        lookahead_done = threading.Event()
        lookahead: threading.Thread | None = None
        if (
            self._prefetch_depth
            and tts_result.backend_name
            and self._prefetchable_backend(tts_result.backend_name)
        ):
            lookahead = threading.Thread(
                target=self._prefetch_lookahead,
                args=(
                    current_token,
                    tts_result.backend_name,
                    cancel_event,
                    lookahead_done,
                ),
                name="textrun-tts-prefetch",
                daemon=True,
            )
            lookahead.start()

        try:
            audio_result = audio.play(
                self.config.get_section("audio"),
                {**context, "audio_path": audio_path},
                skip=self._failed["audio"],
            )
            if cancel_event.is_set() or audio_result.cancelled:
                return False
            if not audio_result.success:
                logger.error("Audio playback failed: %s", audio_result.error)
                return False
            return True
        finally:
            lookahead_done.set()
            if lookahead is not None and lookahead is not threading.current_thread():
                lookahead.join(timeout=0.2)
            self._remove_audio_file(prepared_path)

    def _interrupt_speech(self) -> None:
        """Cancel speculative synthesis and interrupt the active audio."""
        self._cancel_prefetch()
        stop_active_speech()

    def _prefetchable_backend(self, backend_name: str) -> bool:
        """Only pre-synthesize backends that produce a file without playing it."""
        backend = self.config.get_section("tts").get("backends", {}).get(backend_name)
        if not backend or backend.get("type") == "stream" or backend.get("direct_audio"):
            return False
        if (
            backend.get("type") == "adapter"
            and backend.get("adapter", "textrun.adapters") == "textrun.adapters"
            and backend.get("function") in {"speechd_say", "pyttsx3_say"}
        ):
            return False
        return True

    def _prefetch_lookahead(
        self,
        current_token: UtteranceToken | None,
        backend_name: str,
        cancel_event: threading.Event,
        done_event: threading.Event,
    ) -> None:
        """Fill the bounded queue in reading order, one synthesis at a time."""
        if current_token is None:
            return
        while not done_event.is_set():
            if (
                cancel_event.is_set()
                or self.reader.active_utterance_token() != current_token
            ):
                return
            with self._prefetch_lock:
                pending = self.reader.lookahead_utterances(
                    current_token, self._prefetch_depth
                )
                if (
                    done_event.is_set()
                    or self.reader.active_utterance_token() != current_token
                ):
                    return
                wanted = {utterance.token: utterance for utterance in pending}
                for token, record in list(self._prefetched.items()):
                    if (
                        wanted.get(token) != record.utterance
                        or record.backend_name != backend_name
                    ):
                        del self._prefetched[token]
                        self._discard_prefetch_locked(record)
                if not self._prefetch_workers:
                    for utterance in pending:
                        if utterance.token not in self._prefetched:
                            self._start_prefetch_locked(utterance, backend_name)
                            break
                if len(pending) == self._prefetch_depth and not self._prefetch_workers:
                    return
            done_event.wait(0.05)

    def _start_prefetch_locked(
        self, utterance: ReaderUtterance, backend_name: str
    ) -> None:
        """Register and start the next file synthesis under the queue lock."""
        output_dir = self._run_dir or Path(self._tts_path).parent
        prefetch_dir = output_dir / "tts-prefetch"
        prefetch_dir.mkdir(parents=True, exist_ok=True)
        path = prefetch_dir / f"utterance-{uuid.uuid4().hex}.wav"
        record = _PrefetchedSpeech(
            utterance=utterance,
            backend_name=backend_name,
            path=path,
            cancel_event=threading.Event(),
            done_event=threading.Event(),
        )

        worker = threading.Thread(
            target=self._run_prefetch,
            args=(record,),
            name="textrun-tts-prefetch-job",
            daemon=True,
        )
        self._prefetched[utterance.token] = record
        self._prefetch_workers.add(worker)
        try:
            worker.start()
        except RuntimeError as exc:
            self._prefetch_workers.remove(worker)
            del self._prefetched[utterance.token]
            logger.warning("Could not start TTS prefetch: %s", exc)

    def _run_prefetch(self, record: _PrefetchedSpeech) -> None:
        """Run one configured file backend without touching the live TTS chain."""
        try:
            if record.cancel_event.is_set():
                return
            tts_config = self.config.get_section("tts")
            backend = tts_config["backends"][record.backend_name]
            config = {
                **tts_config,
                "chain": [record.backend_name],
                "backends": {record.backend_name: deepcopy(backend)},
            }
            context = {
                **self.ctx,
                "output_path": str(record.path),
                "tts_output_path": str(record.path),
                "text": record.utterance.text,
                "cancel_event": record.cancel_event,
            }
            result = tts.synthesize(config, context, skip=set())
            record.result = result
        except Exception as exc:
            logger.warning("Could not pre-synthesize next utterance: %s", exc)
            record.result = BackendResult(
                success=False,
                error=str(exc),
                backend_name=record.backend_name,
            )
        finally:
            with self._prefetch_lock:
                result = record.result
                if (
                    record.cancel_event.is_set()
                    or result is None
                    or not result.success
                    or result.cancelled
                    or result.direct_audio
                ):
                    self._remove_audio_file(record.path)
                record.done_event.set()
                self._prefetch_workers.discard(threading.current_thread())

    def _take_prefetched(
        self,
        current_token: UtteranceToken | None,
        text: str,
        cancel_event: threading.Event,
    ) -> tuple[BackendResult, Path] | None:
        """Wait for and take only the result matching the active reader cursor."""
        if current_token is None:
            return None
        with self._prefetch_lock:
            for token in list(self._prefetched):
                if token < current_token:
                    self._discard_prefetch_locked(self._prefetched.pop(token))
            record = self._prefetched.get(current_token)
            if record is not None and record.utterance.text != text:
                self._discard_prefetch_locked(self._prefetched.pop(current_token))
                return None
        if record is None:
            return None

        while not record.done_event.wait(0.05):
            if cancel_event.is_set():
                return None

        still_current = (
            not cancel_event.is_set()
            and self.reader.active_utterance_token() == current_token
        )
        with self._prefetch_lock:
            if self._prefetched.get(current_token) is not record:
                return None
            del self._prefetched[current_token]
            if not still_current:
                self._discard_prefetch_locked(record)
                return None

        result = record.result
        if (
            result is None
            or not result.success
            or result.cancelled
            or result.direct_audio
            or not record.path.is_file()
        ):
            self._remove_audio_file(record.path)
            return None
        logger.debug(
            "Using pre-synthesized utterance %d from %s",
            record.utterance.start_index + 1,
            record.backend_name,
        )
        return result, record.path

    def _cancel_prefetch(self) -> None:
        """Invalidate all queued speech, including any running synthesis."""
        with self._prefetch_lock:
            for record in self._prefetched.values():
                self._discard_prefetch_locked(record)
            self._prefetched.clear()

    def _discard_prefetch_locked(self, record: _PrefetchedSpeech) -> None:
        record.cancel_event.set()
        if record.done_event.is_set():
            self._remove_audio_file(record.path)

    @staticmethod
    def _remove_audio_file(path: Path | None) -> None:
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Could not remove temporary TTS file %s: %s", path, exc)
