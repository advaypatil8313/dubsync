import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import wave

from exporter import fit_segments


CHUNK_SECONDS = 300
RATE = 16000


def audio_chunks(audio: Path):
    import numpy as np
    from faster_whisper.vad import get_speech_timestamps

    with wave.open(str(audio), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError("Whisper requires a 16 kHz mono signed 16-bit PCM WAV.")
        total = wav.getnframes()
        start = 0
        left_context = 0
        window = min(15 * RATE, CHUNK_SECONDS * RATE // 4)
        margin = 3 * RATE // 20
        context = 3 * RATE
        while start < total:
            end = min(start + CHUNK_SECONDS * RATE, total)
            right_context = 0
            if total - end <= window:
                end = total
            else:
                wav.setpos(end - window)
                nearby = np.frombuffer(wav.readframes(2 * window), dtype="<i2").astype(np.float32) / 32768
                speech = get_speech_timestamps(nearby, min_silence_duration_ms=300, speech_pad_ms=0)
                gap_starts = [0] + [part["end"] for part in speech]
                gap_ends = [part["start"] for part in speech] + [len(nearby)]
                pauses = [
                    min(max(window, left + margin), right - margin)
                    for left, right in zip(gap_starts, gap_ends) if right - left >= 2 * margin
                ]
                if pauses:
                    end += min(pauses, key=lambda pause: abs(pause - window)) - window
                else:
                    right_context = context
            read_start = max(0, start - left_context)
            wav.setpos(read_start)
            frames = wav.readframes(min(total, end + right_context) - read_start)
            samples = np.frombuffer(frames, dtype="<i2").astype(np.float32)
            samples /= 32768
            yield start / RATE, end / RATE, read_start / RATE, bool(left_context or right_context), samples
            start, left_context = end, right_context


def translate_audio(audio: Path, device: str = "cpu", video_seconds: float | None = None) -> Path:
    compute_type = "int8" if device == "cpu" else "int8_float16"
    print(f"Loading multilingual Whisper small model on {device.upper()} ({compute_type})...", flush=True)
    segments = []
    language = None
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel("small", device=device, compute_type=compute_type)
        for start, end, offset, has_context, samples in audio_chunks(audio):
            print(f"Translating audio {start:.2f} to {end:.2f} s...", flush=True)
            if not samples.any():
                continue
            results, info = model.transcribe(
                samples, language=language, task="translate", vad_filter=True,
                word_timestamps=has_context, log_progress=sys.stderr.isatty(),
            )
            for segment in results:
                left = offset + segment.start
                right = offset + min(segment.end, info.duration)
                text = segment.text
                if has_context and (left < start or right > end):
                    # Shared context is decoded twice, but each timed word belongs to one chunk.
                    if segment.words:
                        words = [word for word in segment.words if start <= offset + (word.start + word.end) / 2 < end]
                        if not words:
                            continue
                        left, right = offset + words[0].start, offset + words[-1].end
                        text = "".join(word.word for word in words)
                    elif not start <= (left + right) / 2 < end:
                        continue
                text = text.strip()
                left, right = max(start, left), min(end, right)
                if text and left < right:
                    segments.append({"start": left, "end": right, "text": text})
                    language = language or info.language
            del results, samples
    except Exception as error:
        message = f"Whisper failed on {device.upper()}: {error}"
        if device == "cuda":
            message += "\nRerun the same command with --device cpu."
        raise RuntimeError(message) from error

    if not segments:
        raise RuntimeError("No usable speech segments found in the extracted audio.")

    segments.sort(key=lambda segment: segment["start"])
    if video_seconds is not None:
        segments = fit_segments(segments, video_seconds)
    data = {"source_language": language, "segments": segments}
    transcript = audio.with_suffix(".json")
    with TemporaryDirectory(dir=audio.parent) as temp_dir:
        temporary_json = Path(temp_dir) / transcript.name
        temporary_json.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary_json.replace(transcript)

    print(f"Detected {language} and prepared {len(segments)} segments.", flush=True)
    return transcript
