import argparse
import asyncio
from importlib.util import find_spec
from pathlib import Path
import re
from shutil import which
import sys
from time import perf_counter
from urllib.parse import parse_qs, urlsplit

from downloader import download_video, extract_audio
from exporter import export_dub, video_duration
from synthesizer import load_texts, synthesize
from transcriber import translate_audio


YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
INPUT_DIR = Path(__file__).resolve().parent / "input"


def youtube_video_url(value: str) -> str:
    error = argparse.ArgumentTypeError("expected a YouTube URL that identifies one video")
    if any(character.isspace() or ord(character) < 32 for character in value):
        raise error
    try:
        url = urlsplit(value)
    except ValueError:
        raise error from None
    if url.scheme not in {"https", "http"}:
        raise error

    host = url.netloc.lower()
    path = url.path.removesuffix("/")
    video_id = ""
    if host == "youtu.be":
        video_id = path.removeprefix("/")
    elif host in YOUTUBE_HOSTS:
        if path == "/watch":
            ids = parse_qs(url.query, keep_blank_values=True).get("v", [])
            if len(ids) == 1:
                video_id = ids[0]
        elif path.count("/") == 2 and path.startswith(("/shorts/", "/live/", "/embed/")):
            video_id = path.rsplit("/", 1)[1]
    elif host in {"youtube-nocookie.com", "www.youtube-nocookie.com"}:
        if path.startswith("/embed/"):
            video_id = path.removeprefix("/embed/")

    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise error
    return f"https://www.youtube.com/watch?v={video_id}"


def main() -> int:
    start = perf_counter()
    parser = argparse.ArgumentParser(description="Download one YouTube video and export an English-dubbed MP4.")
    parser.add_argument("url", type=youtube_video_url, help="YouTube video URL")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu", help="Whisper device (default: cpu)")
    args = parser.parse_args()

    try:
        if sys.version_info < (3, 11):
            raise RuntimeError("Python 3.11 or later is required.")
        missing = [name for name in ("ffmpeg", "ffprobe") if which(name) is None]
        if missing:
            raise RuntimeError(f"Missing from PATH: {', '.join(missing)}. Install FFmpeg and reopen PowerShell.")
        if find_spec("yt_dlp") is None:
            raise RuntimeError("yt-dlp is missing. Install requirements.txt in the local .venv.")
        if find_spec("faster_whisper") is None:
            raise RuntimeError("faster-whisper is missing. Install requirements.txt in the local .venv.")
        if find_spec("edge_tts") is None:
            raise RuntimeError("edge-tts is missing. Install requirements.txt in the local .venv.")

        print("Downloading video...", flush=True)
        video = download_video(args.url, INPUT_DIR)
        duration = video_duration(video)
        print(f"Video: {video}", flush=True)
        print("Extracting 16 kHz mono PCM audio...", flush=True)
        audio = extract_audio(video)
        print(f"WAV:   {audio}", flush=True)
        transcript = translate_audio(audio, args.device, duration)
        print(f"JSON:  {transcript}", flush=True)
        clips = asyncio.run(synthesize(transcript, load_texts(transcript)))
        print(f"Clips: {clips}", flush=True)
        print(f"Dubbed MP4: {export_dub(video, transcript, clips, duration)}")
        return 0
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    finally:
        print(f"Elapsed: {perf_counter() - start:.2f} s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
