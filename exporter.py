import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave

from synthesizer import clip_filename


SAMPLE_RATE = 24000
SAMPLE_BYTES = 2
SILENCE = bytes(SAMPLE_RATE * SAMPLE_BYTES)
MAX_TEMPO = 2.0


def fit_segments(segments: list[dict], duration: float) -> list[dict]:
    def fits(segment: dict, limit: float) -> bool:
        text = segment["text"]
        speech_seconds = 0.35 + max(len(text) / 12, len(text.split()) / 2.2)
        return limit - segment["start"] >= max(0.5, speech_seconds / 1.75)

    def merge(first: dict, second: dict) -> dict:
        return {
            "start": first["start"],
            "end": min(duration, max(first["end"], second["end"])),
            "text": f'{first["text"]} {second["text"]}',
        }

    scheduled = []
    pending = dict(segments[0])
    for segment in segments[1:]:
        limit = min(duration, segment["start"])
        if pending["end"] > limit or not fits(pending, limit):
            pending = merge(pending, segment)
        else:
            scheduled.append(pending)
            pending = dict(segment)
    while scheduled and not fits(pending, duration):
        pending = merge(scheduled.pop(), pending)
    if not fits(pending, duration):
        raise RuntimeError(f'Cannot fit speech at {pending["start"]:.2f} s before {duration:.2f} s: {pending["text"]}')
    pending["end"] = min(duration, pending["end"])
    scheduled.append(pending)
    if len(scheduled) != len(segments):
        print(f"Merged {len(segments)} transcript segments into {len(scheduled)} speech slots.", flush=True)
    return scheduled


def probe(path: Path) -> dict:
    result = subprocess.run([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
    ], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(f"FFprobe failed for {path.name}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def video_duration(video: Path) -> float:
    data = probe(video)
    stream = next((stream for stream in data["streams"] if stream["codec_type"] == "video"), None)
    if stream is None:
        raise RuntimeError(f"No video stream in {video.name}.")
    duration = stream.get("duration")
    if duration in (None, "N/A"):
        tag = stream.get("tags", {}).get("DURATION")
        if tag:
            hours, minutes, seconds = map(float, tag.split(":"))
            duration = hours * 3600 + minutes * 60 + seconds
        else:
            duration = data.get("format", {}).get("duration", "nan")
    seconds = float(duration)
    if not math.isfinite(seconds) or seconds <= 0:
        raise RuntimeError(f"Could not determine the duration of {video.name}.")
    return seconds


def ffmpeg(*args: str) -> None:
    result = subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args,
    ], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"FFmpeg exited with code {result.returncode}.")


def tempo_filter(speed: float) -> str:
    # Keep each stage within the range supported by older FFmpeg builds.
    stages = math.ceil(math.log2(speed))
    return ",".join([f"atempo={speed ** (1 / stages):.10f}"] * stages)


def write_silence(track: wave.Wave_write, frames: int) -> None:
    while frames >= SAMPLE_RATE:
        track.writeframesraw(SILENCE)
        frames -= SAMPLE_RATE
    track.writeframesraw(SILENCE[:frames * SAMPLE_BYTES])


def assemble_audio(transcript: Path, clips: Path, duration: float, target: Path) -> None:
    segments = json.loads(transcript.read_text(encoding="utf-8"))["segments"]
    starts = [round(segment["start"] * SAMPLE_RATE) for segment in segments]
    total = round(duration * SAMPLE_RATE)
    raw = target.with_name("clip.pcm")
    fitted = target.with_name("fitted.pcm")
    pcm = ["-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le"]
    cursor = 0
    with wave.open(str(target), "wb") as track:
        track.setparams((1, SAMPLE_BYTES, SAMPLE_RATE, total, "NONE", "not compressed"))
        for index, (start, limit) in enumerate(zip(starts, starts[1:] + [total]), start=1):
            if not 0 <= cursor <= start < limit <= total:
                raise RuntimeError(f"Segment {index} has no valid time slot in the video.")
            clip = clips / clip_filename(index, len(starts))
            try:
                ffmpeg("-i", str(clip), "-map", "0:a:0", *pcm, str(raw))
                frames = raw.stat().st_size // SAMPLE_BYTES
                audio = raw
                speed = frames / (limit - start)
                if speed > 1:
                    audio = fitted
                    speed = min(speed, MAX_TEMPO)
                    for _ in range(4):
                        ffmpeg(*pcm, "-i", str(raw), "-af", tempo_filter(speed), *pcm, str(fitted))
                        frames = fitted.stat().st_size // SAMPLE_BYTES
                        if frames <= limit - start or speed == MAX_TEMPO:
                            break
                        speed = min(MAX_TEMPO, speed * frames / (limit - start) * 1.02)
                if not 0 < frames <= limit - start:
                    raise RuntimeError(f'Cannot fit speech at {start / SAMPLE_RATE:.2f} s at up to {MAX_TEMPO:g}x: {segments[index - 1]["text"]}')
            except (OSError, RuntimeError) as error:
                raise RuntimeError(f"Could not place segment {index}: {error}") from error
            if speed >= 1.5:
                print(f"Review segment {index} at {start / SAMPLE_RATE:.2f} s (sped up {speed:.2f}x).", file=sys.stderr)
            write_silence(track, start - cursor)
            with audio.open("rb") as source:
                while chunk := source.read(len(SILENCE)):
                    track.writeframesraw(chunk)
            cursor = start + frames
        write_silence(track, total - cursor)


def export_dub(video: Path, transcript: Path, clips: Path, duration: float | None = None) -> Path:
    if duration is None:
        duration = video_duration(video)
    output = video.with_name(f"{video.stem}_dubbed.mp4")
    with TemporaryDirectory(dir=video.parent) as temporary:
        track = Path(temporary) / "english.wav"
        mp4 = Path(temporary) / output.name
        print("Assembling timed English audio...", flush=True)
        assemble_audio(transcript, clips, duration, track)
        print("Exporting the dubbed MP4...", flush=True)
        inputs = ["-i", str(video), "-i", str(track), "-map", "0:v:0", "-map", "1:a:0"]
        options = ["-c:a", "aac", "-metadata:s:a:0", "language=eng", "-movflags", "+faststart", str(mp4)]
        try:
            ffmpeg(*inputs, "-c:v", "copy", *options)
            print("Copied the source video stream.", flush=True)
        except RuntimeError as error:
            print(f"MP4 stream copy failed. Encoding H.264. {error}", file=sys.stderr, flush=True)
            ffmpeg(*inputs, "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p", *options)

        streams = probe(mp4)["streams"]
        video_streams = [stream for stream in streams if stream["codec_type"] == "video"]
        audio = [stream for stream in streams if stream["codec_type"] == "audio"]
        if not video_streams or len(audio) != 1 or audio[0].get("tags", {}).get("language") != "eng":
            raise RuntimeError("Export verification failed. Expected video and one English audio track.")
        for stream in (video_streams[0], audio[0]):
            seconds = float(stream.get("duration", "nan").replace("N/A", "nan"))
            if not math.isfinite(seconds) or abs(seconds - duration) > 0.5:
                raise RuntimeError(
                    f'Exported {stream["codec_type"]} duration {seconds:.3f} s differs from source {duration:.3f} s.'
                )
        return mp4.replace(output)
