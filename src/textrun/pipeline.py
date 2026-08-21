"""Pipeline orchestrator: capture -> scroll -> diff -> ocr -> tts."""

from __future__ import annotations

import logging
import shutil
import threading
from copy import deepcopy
from pathlib import Path

from textrun.adapters import crop_to_region
from textrun.backends import audio, ocr, screenshot, scroll, tts
from textrun.config import Config
from textrun.diff import images_differ
from textrun.speaker import ChunkSpeaker, StreamSpeaker
from textrun.stitcher import LiveStitcher, stitch_text

logger = logging.getLogger(__name__)


class Pipeline:
    """Orchestrates the full textrun pipeline."""

    def __init__(self, config: Config, cancel_event: threading.Event | None = None):
        self.config = config
        self.ctx = config.build_context()
        # Set externally (or via stop()) to stop the capture loop; text
        # gathered so far is still stitched and read out.
        self.cancel_event = cancel_event or threading.Event()
        # Per-run record of failed backends so we don't retry them every attempt
        self._failed: dict[str, set[str]] = {
            "screenshot": set(),
            "scroll": set(),
            "ocr": set(),
            "tts": set(),
            "audio": set(),
        }

    def stop(self) -> None:
        """Request cancellation of a running capture."""
        self.cancel_event.set()

    def _inject_region_backend(self, ss_cfg: dict, ctx: dict) -> dict:
        """Inject grim-region backend at the front of the screenshot chain."""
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
        # Replace the plain grim entry (full-screen only) with the region
        # variant instead of forcing it to the front — grim never works on
        # KWin, so it must not jump ahead of working backends.
        if "grim" in chain:
            chain[chain.index("grim")] = "grim-region"
        else:
            chain.append("grim-region")
        backends["grim-region"] = grim_region_cfg
        ss_cfg["chain"] = chain
        ss_cfg["backends"] = backends
        return ss_cfg

    def _setup_live_speakers(
        self, tts_cfg: dict, tts_path: str
    ) -> tuple[StreamSpeaker | None, ChunkSpeaker | None, LiveStitcher | None]:
        """Create live reading infrastructure if the config allows it.

        Preference order: a streaming backend (persistent process pair),
        then chunked playback in a background thread; if neither is
        possible the caller falls back to batch synthesis.
        """
        backends = tts_cfg.get("backends", {})
        stream_name = next(
            (
                n
                for n in tts_cfg.get("chain", [])
                if (b := backends.get(n))
                and (b.get("type") == "stream" or b.get("streaming"))
            ),
            None,
        )
        speaker: StreamSpeaker | None = None
        chunk_speaker: ChunkSpeaker | None = None

        if stream_name:
            speaker = StreamSpeaker(stream_name, backends[stream_name])
            if not speaker.start(self.ctx):
                speaker = None
        if speaker is None and tts_cfg.get("live_queue_chunks", True):
            chunk_speaker = ChunkSpeaker(
                tts.synthesize, tts_cfg, {**self.ctx, "tts_output_path": tts_path}
            )
            chunk_speaker.start()

        if speaker or chunk_speaker:
            logger.info("Live reading enabled (%s)", "stream" if speaker else "chunks")
        else:
            logger.info(
                "Live reading requested but no capable backend; falling back to batch"
            )
        return (
            speaker,
            chunk_speaker,
            (LiveStitcher() if (speaker or chunk_speaker) else None),
        )

    def run(self) -> str:
        """Execute the full pipeline. Returns the extracted text."""
        output_dir = Path(self.ctx["output_dir"])
        output_dir.mkdir(parents=True, exist_ok=True)

        screenshot_path = str(output_dir / "screenshot.png")
        prev_screenshot = str(output_dir / "screenshot_prev.png")
        tts_path = str(output_dir / "tts_output.wav")

        frames: list[str] = []
        attempt = 0
        max_attempts = self.ctx["max_scroll_attempts"]

        # Live reading setup: stream backend -> persistent process pair;
        # otherwise chunked playback in a background thread; otherwise batch.
        tts_cfg = self.config.get_section("tts")
        live_mode = self.ctx.get("tts_enabled", True) and tts_cfg.get("live", False)
        speaker, chunk_speaker, live_stitcher = (
            self._setup_live_speakers(tts_cfg, tts_path)
            if live_mode
            else (None, None, None)
        )
        played_live = False

        logger.info("Starting capture loop (max %d attempts)", max_attempts)

        while attempt < max_attempts:
            if self.cancel_event.is_set():
                logger.info("Capture cancelled by request")
                break
            attempt += 1
            logger.info("--- Attempt %d/%d ---", attempt, max_attempts)

            ctx = {
                **self.ctx,
                "output_path": screenshot_path,
                "tts_output_path": tts_path,
            }

            # 1. Capture screenshot
            ss_cfg = self.config.get_section("screenshot")
            # If region is set, inject grim-region backend into chain.
            # Skip injection once it has failed in this run (e.g. grim not
            # installed) so the fallback chain runs without the noise.
            if (
                ctx.get("region")
                and "grim-region" not in ss_cfg.get("backends", {})
                and "grim-region" not in self._failed["screenshot"]
            ):
                ss_cfg = self._inject_region_backend(ss_cfg, ctx)
            result = screenshot.capture(ss_cfg, ctx, skip=self._failed["screenshot"])
            if not result.success:
                logger.error("Screenshot failed: %s", result.error)
                break
            logger.info("Screenshot captured: %s", screenshot_path)

            # Crop to region if set (backends that captured natively are
            # detected by size and left untouched)
            if ctx.get("region"):
                crop_to_region(
                    screenshot_path,
                    ctx["region"],
                    self.ctx.get("screen_size"),
                    self.ctx.get("config_monitors"),
                )

            # 2. Check if content changed from previous frame
            if attempt > 1 and Path(prev_screenshot).is_file():
                diff_threshold = self.ctx.get("diff_threshold", 5)
                if not images_differ(prev_screenshot, screenshot_path, diff_threshold):
                    logger.info("No change detected, stopping capture loop")
                    break

            # 3. OCR the screenshot
            ocr_cfg = self.config.get_section("ocr")
            ocr_ctx = {**ctx, "image_path": screenshot_path}
            ocr_result = ocr.extract_text(ocr_cfg, ocr_ctx, skip=self._failed["ocr"])
            if ocr_result.success and ocr_result.output:
                frames.append(ocr_result.output)
                frame_file = output_dir / f"frame_{attempt:02d}.txt"
                frame_file.write_text(ocr_result.output, encoding="utf-8")
                logger.info(
                    "OCR extracted %d chars / %d lines (saved to %s)",
                    len(ocr_result.output),
                    len(ocr_result.output.splitlines()),
                    frame_file,
                )
                logger.debug("Frame %d text:\n%s", attempt, ocr_result.output)

                # Live: hand newly confirmed text to the speaker right away
                if live_stitcher is not None and not self.cancel_event.is_set():
                    delta = live_stitcher.add_frame(ocr_result.output.splitlines())
                    if delta.strip():
                        logger.info("Live: feeding %d chars", len(delta))
                        if speaker is not None:
                            if speaker.feed(delta):
                                played_live = True
                            else:
                                logger.warning(
                                    "Live stream died; remaining text read at end"
                                )
                                speaker = None
                        elif chunk_speaker is not None:
                            chunk_speaker.feed(delta)
                            played_live = True
            else:
                logger.warning("OCR failed or returned empty: %s", ocr_result.error)

            # 4. Save current as previous for next diff
            if Path(screenshot_path).is_file():
                shutil.copy2(screenshot_path, prev_screenshot)

            # 5. Scroll
            scroll_cfg = self.config.get_section("scroll")
            scroll_result = scroll.scroll(scroll_cfg, ctx, skip=self._failed["scroll"])
            if not scroll_result.success:
                logger.error("Scroll failed: %s", scroll_result.error)
                break

            # 6. Wait for content to settle (interruptible by stop request)
            delay = self.ctx.get("scroll_delay", 1.0)
            logger.debug("Waiting %.1fs for scroll", delay)
            if self.cancel_event.wait(delay):
                logger.info("Capture cancelled during settle wait")
                break

        logger.info("Capture loop finished after %d attempts", attempt)

        # 7. Stitch all frames together
        if not frames:
            logger.warning("No text frames collected")
            return ""

        final_text = stitch_text(frames)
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

        # 8. TTS — cancelled runs stop reading instead of finishing it
        cancelled = self.cancel_event.is_set()
        flushed_tail = self._finish_live_speakers(
            speaker, chunk_speaker, live_stitcher, cancelled
        )

        if (
            not cancelled
            and self.ctx.get("tts_enabled", True)
            and final_text.strip()
            and not played_live
            and not flushed_tail
        ):
            # Batch path (or fallback when live playback never produced audio)
            batch_ctx = {
                **self.ctx,
                "output_path": screenshot_path,
                "tts_output_path": tts_path,
                "text": final_text,
            }
            self._speak_batch(batch_ctx)

        return final_text

    def _finish_live_speakers(
        self,
        speaker: StreamSpeaker | None,
        chunk_speaker: ChunkSpeaker | None,
        live_stitcher: LiveStitcher | None,
        cancelled: bool,
    ) -> bool:
        """Wind down live playback. Returns True if a tail was flushed.

        Cancelled runs are silenced immediately (stream killed, queued
        chunks dropped); normal runs first receive the stitcher's
        held-back tail — capture is over, so no frame will correct it
        anymore.
        """
        flushed_tail = False
        if live_stitcher is None:
            return False

        if not cancelled:
            tail = live_stitcher.flush_tail()
            if tail.strip() and (speaker is not None or chunk_speaker is not None):
                logger.info("Live: flushing %d held-back chars", len(tail))
                if speaker is not None:
                    speaker.feed(tail)
                else:
                    chunk_speaker.feed(tail)
                flushed_tail = True

        if speaker is not None:
            if cancelled:
                speaker.kill()
            else:
                codes = speaker.finish()
                if codes != (0, 0):
                    logger.warning("Live stream ended with errors: %s", codes)
        if chunk_speaker is not None:
            if cancelled:
                chunk_speaker.stop()
            failures = chunk_speaker.finish()
            if failures:
                logger.warning("%d live chunks failed to play", failures)
        return flushed_tail

    def _speak_batch(self, ctx: dict) -> None:
        """Synthesize the full text once and play it."""
        tts_cfg = self.config.get_section("tts")
        tts_result = tts.synthesize(tts_cfg, ctx, skip=self._failed["tts"])

        if not tts_result.success:
            logger.error("TTS failed: %s", tts_result.error)
            return

        audio_path = tts_result.output or ctx["tts_output_path"]
        audio_ctx = {**ctx, "audio_path": audio_path}
        audio_cfg = self.config.get_section("audio")
        audio_result = audio.play(audio_cfg, audio_ctx, skip=self._failed["audio"])
        if not audio_result.success:
            logger.error("Audio playback failed: %s", audio_result.error)
