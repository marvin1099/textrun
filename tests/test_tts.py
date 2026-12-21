"""Tests for TTS result type and native speech routing."""

from __future__ import annotations

from textrun.backends import tts
from textrun.runner import BackendResult


def test_native_speech_result_is_not_treated_as_audio_file(
    monkeypatch, tmp_path
) -> None:
    def direct_speech(_chain, _backends, _context, _skip):
        return BackendResult(
            success=True,
            output="already spoken",
            backend_name="speechd",
            direct_audio=True,
        )

    monkeypatch.setattr(tts, "run_chain", direct_speech)
    result = tts.synthesize(
        {"chain": ["speechd"], "backends": {}},
        {"text": "hello", "tts_output_path": str(tmp_path / "voice.wav")},
    )

    assert result.success
    assert result.direct_audio
    assert result.output == "already spoken"


def test_file_based_tts_uses_output_path_when_backend_has_no_output(
    monkeypatch, tmp_path
) -> None:
    output_path = str(tmp_path / "voice.wav")

    def file_synthesis(_chain, _backends, _context, _skip):
        return BackendResult(success=True, backend_name="piper")

    monkeypatch.setattr(tts, "run_chain", file_synthesis)
    result = tts.synthesize(
        {"chain": ["piper"], "backends": {}},
        {"text": "hello", "tts_output_path": output_path},
    )

    assert result.output == output_path
    assert not result.direct_audio
