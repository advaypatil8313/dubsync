from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def download_video(url: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temp_dir:
        path_report = Path(temp_dir) / "video-path.txt"
        result = subprocess.run([
            sys.executable, "-m", "yt_dlp",
            "--ignore-config", "--no-playlist", "--no-simulate", "--progress",
            "--no-overwrites", "--windows-filenames", "--socket-timeout", "15",
            "--js-runtimes", "node",
            "--format", "bv*+ba/b", "--paths", str(output_dir),
            "--output", "%(id)s.%(ext)s",
            "--print-to-file", "after_move:%(filepath)s", str(path_report).replace("%", "%%"),
            url,
        ])
        if result.returncode:
            raise RuntimeError(f"yt-dlp download failed (exit {result.returncode}).")
        if not path_report.is_file():
            raise RuntimeError("yt-dlp did not report the downloaded video path.")
        paths = path_report.read_text(encoding="utf-8").splitlines()

    if len(paths) != 1 or not paths[0] or not Path(paths[0]).is_file():
        raise RuntimeError("yt-dlp did not report exactly one existing video file.")
    return Path(paths[0])


def extract_audio(video: Path) -> Path:
    audio = video.with_suffix(".wav")
    with TemporaryDirectory(dir=video.parent) as temp_dir:
        temporary_audio = Path(temp_dir) / audio.name
        result = subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-nostdin",
            "-i", str(video), "-map", "0:a:0",
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(temporary_audio),
        ])
        if result.returncode:
            raise RuntimeError(f"FFmpeg audio extraction failed (exit {result.returncode}).")
        temporary_audio.replace(audio)
    return audio
