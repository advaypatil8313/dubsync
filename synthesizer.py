import argparse
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


VOICE = "en-US-AriaNeural"


def clip_filename(index: int, count: int) -> str:
    return f"{index:0{max(4, len(str(count)))}d}.mp3"


def load_texts(transcript: Path) -> list[str]:
    data = json.loads(transcript.read_text(encoding="utf-8-sig"))
    segments = data.get("segments") if isinstance(data, dict) else None
    if not isinstance(segments, list) or not segments:
        raise ValueError("Expected a Phase 2 JSON file with a nonempty segments list.")

    texts = []
    for index, segment in enumerate(segments, start=1):
        text = segment.get("text") if isinstance(segment, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Segment {index} has no usable text.")
        texts.append(text.strip())
    return texts


async def synthesize(transcript: Path, texts: list[str]) -> Path:
    try:
        from aiohttp import ClientConnectionError, ClientPayloadError, ClientResponseError
        from edge_tts import Communicate
        from edge_tts.exceptions import NoAudioReceived
    except ImportError as error:
        raise RuntimeError(f"Could not import edge-tts. Install requirements.txt in .venv. {error}") from error

    base = transcript.with_name(f"{transcript.stem}_clips")
    with TemporaryDirectory(dir=transcript.parent) as temporary:
        clips = Path(temporary) / "clips"
        clips.mkdir()
        for index, text in enumerate(texts, start=1):
            clip = clips / clip_filename(index, len(texts))
            print(f"Synthesizing segment {index}/{len(texts)} with {VOICE}...", flush=True)
            for attempt in range(3):
                try:
                    await Communicate(text, VOICE).save(str(clip))
                    if clip.stat().st_size == 0:
                        raise NoAudioReceived("edge-tts returned an empty MP3")
                    break
                except Exception as error:
                    transient = isinstance(error, (TimeoutError, ClientConnectionError, ClientPayloadError, NoAudioReceived))
                    if isinstance(error, ClientResponseError):
                        transient = error.status in (408, 429) or 500 <= error.status < 600
                    if not transient or attempt == 2:
                        raise RuntimeError(f"Synthesis failed for segment {index}/{len(texts)}: {error}") from error
                    print(f"Retrying segment {index}/{len(texts)} after a temporary TTS failure.", file=sys.stderr, flush=True)
                    await asyncio.sleep(2 ** attempt)

        output = base
        suffix = 2
        while output.exists():
            output = base.with_name(f"{base.name}_{suffix}")
            suffix += 1
        return clips.rename(output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate one English MP3 per Phase 2 transcript segment.")
    parser.add_argument("transcript", type=Path, help="Path to an existing Phase 2 JSON file")
    args = parser.parse_args()

    start = perf_counter()
    try:
        transcript = args.transcript.resolve()
        texts = load_texts(transcript)
        output = asyncio.run(synthesize(transcript, texts))
        print(f"Saved {len(texts)} MP3 clips to {output}")
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    finally:
        print(f"Elapsed: {perf_counter() - start:.2f} s", flush=True)


if __name__ == "__main__":
    sys.exit(main())
