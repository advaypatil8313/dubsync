# DubSync

DubSync takes a YouTube video URL and exports an MP4 with English dubbed audio. It runs on Windows from PowerShell or a local web page.

The Python CLI uses yt-dlp to download the video and FFmpeg to extract a 16 kHz mono WAV. Faster Whisper translates the speech to English with timestamps, and edge-tts generates one MP3 per speech segment. DubSync places the clips on the source timeline, fills gaps with silence, and adjusts clips that would otherwise overlap. FFmpeg muxes the English track with the video, copying the video stream when MP4 supports it. The source video, WAV, transcript, clips and dubbed MP4 are saved under `input/`.

## Setup

Install Python 3.11 and FFmpeg, with both `ffmpeg` and `ffprobe` on PATH. Node.js or Deno helps yt-dlp handle YouTube, and the web UI needs Node.js 22.12 or newer. The first transcription run downloads the multilingual Whisper `small` model. Speech synthesis uses the online edge-tts service.

From the project folder in PowerShell, create the Python environment and install the dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run

For the CLI, run the following and replace the URL with the video you want to dub. CPU is the default. To use a compatible NVIDIA CUDA setup, append `--device cuda`.

```powershell
.\.venv\Scripts\python.exe main.py 'https://www.youtube.com/watch?v=hWnkR4ZmCUE'
```

For the React web UI, install the Node dependencies and build the page once.

```powershell
npm ci
npm run build
```

Then double-click `Start DUBSYNC.bat` and leave its window open. Express serves the page at [127.0.0.1:3210](http://127.0.0.1:3210/), runs the Python CLI in the local environment and streams its progress to the browser. You can play or download the finished MP4 there.

If FFmpeg is installed under `.venv\ffmpeg`, the web launcher picks it up automatically. For CLI runs, add it to the current shell with `$env:Path = "$(Resolve-Path .\.venv\ffmpeg);$env:Path"`.
