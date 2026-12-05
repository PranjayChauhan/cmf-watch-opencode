"""Local Speech-to-Text (STT) and IMA ADPCM decoder for CMF Watch Pro 2 voice prompts."""

from __future__ import annotations

import asyncio
import io
import logging
import struct
import wave
from typing import Protocol

import numpy as np

logger = logging.getLogger(__name__)

# Standard IMA/DVI ADPCM tables (matches cmf-watch-sdk adpcm.py and cmf-wp2-app/src/adpcm.rs)
_STEPS = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97,
    107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871,
    5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623,
    27086, 29794, 32767,
]
_INDEX_ADJ = [-1, -1, -1, -1, 2, 4, 6, 8]
_ADPCM_HEADER_LEN = 3


def decode_adpcm_block(block: bytes) -> list[int]:
    """Decode one self-contained IMA ADPCM block (predictor i16 LE, index u8, nibble codes)."""
    if len(block) < _ADPCM_HEADER_LEN:
        return []
    predictor, index = struct.unpack_from("<hB", block)
    if index > 88:
        return []
    out: list[int] = []
    for byte in block[_ADPCM_HEADER_LEN:]:
        for code in (byte & 0x0F, (byte >> 4) & 0x0F):
            step = _STEPS[index]
            diff = step >> 3
            if code & 4:
                diff += step
            if code & 2:
                diff += step >> 1
            if code & 1:
                diff += step >> 2
            predictor += -diff if (code & 8) else diff
            predictor = max(-32768, min(32767, predictor))
            index = max(0, min(88, index + _INDEX_ADJ[code & 7]))
            out.append(predictor)
    return out


def adpcm_blocks_to_float32_16k(blocks: list[bytes]) -> np.ndarray:
    """Decode 8 kHz IMA ADPCM blocks and upsample 2x to 16 kHz float32 [-1.0, 1.0] for Whisper."""
    samples: list[int] = []
    for blk in blocks:
        samples.extend(decode_adpcm_block(blk))
    if not samples:
        return np.zeros((0,), dtype=np.float32)

    pcm_8k = np.asarray(samples, dtype=np.float32) / 32768.0
    # Linear 2x upsampling from 8 kHz -> 16 kHz
    x_old = np.arange(len(pcm_8k), dtype=np.float64)
    x_new = np.linspace(0.0, max(0, len(pcm_8k) - 1), num=len(pcm_8k) * 2, dtype=np.float64)
    pcm_16k = np.interp(x_new, x_old, pcm_8k).astype(np.float32)
    return pcm_16k


class SpeechTranscriber(Protocol):
    """Interface for transcribing watch ADPCM blocks or browser WAV audio to text."""

    async def transcribe_adpcm(self, blocks: list[bytes]) -> str:
        """Decode ADPCM blocks and return clean transcribed text."""

    async def transcribe_wav(self, wav_bytes: bytes) -> str:
        """Decode PCM16 WAV bytes and return clean transcribed text."""


class FasterWhisperTranscriber:
    """Lazy-loaded local CPU faster-whisper transcriber."""

    def __init__(self, model_name: str = "tiny.en", device: str = "cpu") -> None:
        self.model_name = model_name
        self.device = device
        self._model = None

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            logger.info("Loading faster-whisper model %r on %s...", self.model_name, self.device)
            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type="int8",
            )
        return self._model

    def _transcribe_sync(self, blocks: list[bytes]) -> str:
        audio = adpcm_blocks_to_float32_16k(blocks)
        # Require at least ~0.125s of audio
        if audio.size < 2000:
            return ""
        peak = float(np.max(np.abs(audio)))
        if 0.001 < peak < 0.4:
            audio = np.clip(audio * (0.6 / peak), -1.0, 1.0)
        model = self._get_model()
        segments, _info = model.transcribe(
            audio,
            language="en",
            beam_size=1,
            vad_filter=True,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())
        if not text:
            # Retry without VAD in case watch microphone audio was quiet or short
            segments, _info = model.transcribe(
                audio,
                language="en",
                beam_size=1,
                vad_filter=False,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())
        return " ".join(text.split())

    async def transcribe_adpcm(self, blocks: list[bytes]) -> str:
        return await asyncio.to_thread(self._transcribe_sync, blocks)

    def _transcribe_wav_sync(self, wav_bytes: bytes) -> str:
        if not wav_bytes:
            return ""
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                rate = wf.getframerate()
                raw = wf.readframes(wf.getnframes())
        except Exception as exc:
            logger.warning("Invalid WAV upload for STT: %s", exc)
            return ""
        if sampwidth != 2 or not raw or rate <= 0:
            return ""
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            pcm = pcm.reshape(-1, channels).mean(axis=1)
        if rate != 16000 and pcm.size > 1:
            new_len = max(1, int(round(pcm.size * (16000.0 / float(rate)))))
            x_old = np.arange(pcm.size, dtype=np.float64)
            x_new = np.linspace(0.0, pcm.size - 1, num=new_len, dtype=np.float64)
            pcm = np.interp(x_new, x_old, pcm).astype(np.float32)
        if pcm.size < 2000:
            return ""
        peak = float(np.max(np.abs(pcm)))
        if 0.001 < peak < 0.4:
            pcm = np.clip(pcm * (0.7 / peak), -1.0, 1.0)
        model = self._get_model()
        segments, _ = model.transcribe(
            pcm,
            beam_size=1,
            language="en",
            vad_filter=False,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
        return " ".join(text.split())

    async def transcribe_wav(self, wav_bytes: bytes) -> str:
        return await asyncio.to_thread(self._transcribe_wav_sync, wav_bytes)
