#!/usr/bin/env python
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

import imageio_ffmpeg
from faster_whisper import WhisperModel


SENTENCE_END_RE = re.compile(r"[。！？!?；;…]+")
INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1F]')
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}
MODEL_CACHE: dict[tuple[str, str, str], WhisperModel] = {}


@dataclass
class SentenceChunk:
    start: float
    end: float
    text: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Long dubbing/audio to sentence-level clips with filenames from recognized text."
    )
    parser.add_argument("--input", required=True, help="Input audio path")
    parser.add_argument(
        "--output-dir",
        required=False,
        help="Output folder path. Default: ./output/<input_filename>/",
    )
    parser.add_argument(
        "--model",
        default="medium",
        help="faster-whisper model size/name, e.g. small, medium, large-v3",
    )
    parser.add_argument(
        "--language",
        default="zh",
        help="Language code. e.g. zh / en / ja. Use auto to let model detect.",
    )
    parser.add_argument("--beam-size", type=int, default=5, help="Beam size for ASR")
    parser.add_argument(
        "--device",
        default="auto",
        choices=["auto", "cpu", "cuda"],
        help="Inference device",
    )
    parser.add_argument(
        "--compute-type",
        default="auto",
        help="CTranslate2 compute_type. e.g. int8 / float16 / auto",
    )
    parser.add_argument(
        "--min-segment-seconds",
        type=float,
        default=0.35,
        help="Drop clips shorter than this threshold",
    )
    parser.add_argument(
        "--padding",
        type=float,
        default=0.05,
        help="Padding seconds added to both sides of each sentence",
    )
    parser.add_argument(
        "--format",
        choices=["wav", "mp3", "flac"],
        default="wav",
        help="Export audio format",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=24000,
        help="Output sample rate (Hz), set 0 to keep source sample rate",
    )
    parser.add_argument(
        "--filename-max-length",
        type=int,
        default=50,
        help="Max filename text length before extension",
    )
    parser.add_argument(
        "--no-vad",
        action="store_true",
        help="Disable VAD filter for ASR",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only run ASR and generate metadata without exporting clips",
    )
    return parser.parse_args()


def pick_device(device_arg: str) -> str:
    if device_arg != "auto":
        return device_arg
    try:
        import torch  # type: ignore

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def pick_compute_type(compute_type_arg: str, device: str) -> str:
    if compute_type_arg != "auto":
        return compute_type_arg
    return "float16" if device == "cuda" else "int8"


def normalize_text(text: str) -> str:
    text = text.replace("\u3000", " ")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,，。！？!?；;：:])", r"\1", text)
    text = re.sub(r"([（【《“‘])\s+", r"\1", text)
    text = re.sub(r"\s+([）】》”’])", r"\1", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    return text.strip()


def sanitize_filename_text(text: str, max_len: int) -> str:
    value = normalize_text(text)
    value = INVALID_FILENAME_RE.sub("", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    if not value:
        value = "segment"
    if len(value) > max_len:
        value = value[:max_len].rstrip(" .")
    if value.upper() in RESERVED_WINDOWS_NAMES:
        value = f"_{value}"
    return value or "segment"


def should_split_at_token(token: str) -> bool:
    return bool(SENTENCE_END_RE.search(token))


def split_whisper_segment(segment) -> List[SentenceChunk]:
    words = getattr(segment, "words", None)
    if not words:
        text = normalize_text(segment.text or "")
        if not text:
            return []
        return [SentenceChunk(float(segment.start), float(segment.end), text)]

    chunks: List[SentenceChunk] = []
    bucket = []
    for word in words:
        bucket.append(word)
        token = (word.word or "").strip()
        if should_split_at_token(token):
            chunk = build_chunk_from_words(bucket, segment)
            if chunk:
                chunks.append(chunk)
            bucket = []

    if bucket:
        chunk = build_chunk_from_words(bucket, segment)
        if chunk:
            chunks.append(chunk)

    return chunks


def build_chunk_from_words(words, segment) -> SentenceChunk | None:
    if not words:
        return None
    start = words[0].start if words[0].start is not None else segment.start
    end = words[-1].end if words[-1].end is not None else segment.end
    text = "".join((w.word or "") for w in words)
    text = normalize_text(text)
    if not text:
        return None
    return SentenceChunk(float(start), float(end), text)


def get_or_create_model(model_name: str, device: str, compute_type: str) -> WhisperModel:
    key = (model_name, device, compute_type)
    cached = MODEL_CACHE.get(key)
    if cached is not None:
        return cached
    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    MODEL_CACHE[key] = model
    return model


def transcribe_to_chunks(
    input_audio: Path,
    model_name: str,
    language: str,
    device: str,
    compute_type: str,
    beam_size: int,
    use_vad: bool,
) -> List[SentenceChunk]:
    model = get_or_create_model(model_name, device, compute_type)

    transcribe_kwargs = {
        "beam_size": beam_size,
        "word_timestamps": True,
        "vad_filter": use_vad,
        "condition_on_previous_text": False,
    }
    if language.lower() != "auto":
        transcribe_kwargs["language"] = language

    segments, info = model.transcribe(str(input_audio), **transcribe_kwargs)

    print(
        f"[ASR] detected_language={info.language}, probability={info.language_probability:.4f}"
    )

    chunks: List[SentenceChunk] = []
    for seg in segments:
        chunks.extend(split_whisper_segment(seg))
    return chunks


def post_process_chunks(
    chunks: Iterable[SentenceChunk], min_seconds: float, padding: float
) -> List[SentenceChunk]:
    out: List[SentenceChunk] = []
    for chunk in chunks:
        start = max(0.0, chunk.start - padding)
        end = max(start, chunk.end + padding)
        if end - start < min_seconds:
            continue
        text = normalize_text(chunk.text)
        if not text:
            continue
        out.append(SentenceChunk(start=start, end=end, text=text))
    return out


def export_clip(
    ffmpeg_exe: str,
    input_audio: Path,
    output_audio: Path,
    start: float,
    end: float,
    fmt: str,
    sample_rate: int,
) -> None:
    duration = max(0.001, end - start)
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(input_audio),
        "-vn",
    ]

    if sample_rate > 0:
        cmd += ["-ar", str(sample_rate)]

    if fmt == "wav":
        cmd += ["-acodec", "pcm_s16le"]
    elif fmt == "mp3":
        cmd += ["-acodec", "libmp3lame", "-q:a", "2"]
    elif fmt == "flac":
        cmd += ["-acodec", "flac"]

    cmd.append(str(output_audio))
    subprocess.run(cmd, check=True)


def ensure_unique_path(base: Path, used_lower: set[str]) -> Path:
    candidate = base
    suffix = 2
    while candidate.name.lower() in used_lower or candidate.exists():
        candidate = base.with_name(f"{base.stem}_{suffix}{base.suffix}")
        suffix += 1
    used_lower.add(candidate.name.lower())
    return candidate


def write_metadata(
    output_dir: Path, rows: List[dict], transcript_lines: List[str], total_chunks: int
) -> None:
    json_path = output_dir / "segments.json"
    csv_path = output_dir / "segments.csv"
    transcript_path = output_dir / "transcript.txt"
    summary_path = output_dir / "summary.txt"

    with json_path.open("w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["index", "start", "end", "duration", "text", "file_name"]
        )
        writer.writeheader()
        writer.writerows(rows)

    with transcript_path.open("w", encoding="utf-8") as f:
        f.write("\n".join(transcript_lines))

    with summary_path.open("w", encoding="utf-8") as f:
        f.write(f"Exported sentence clips: {total_chunks}\n")
        f.write(f"Metadata JSON: {json_path.name}\n")
        f.write(f"Metadata CSV: {csv_path.name}\n")
        f.write(f"Transcript: {transcript_path.name}\n")


def main() -> int:
    args = parse_args()

    input_audio = Path(args.input).expanduser().resolve()
    if not input_audio.exists():
        print(f"[ERROR] Input audio not found: {input_audio}", file=sys.stderr)
        return 1

    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else (Path.cwd() / "output" / input_audio.stem).resolve()
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"[INFO] Input : {input_audio}")
    print(f"[INFO] Output: {output_dir}")

    device = pick_device(args.device)
    compute_type = pick_compute_type(args.compute_type, device)
    use_vad = not args.no_vad

    print(
        f"[INFO] ASR model={args.model}, device={device}, compute_type={compute_type}, language={args.language}, vad={use_vad}"
    )

    raw_chunks = transcribe_to_chunks(
        input_audio=input_audio,
        model_name=args.model,
        language=args.language,
        device=device,
        compute_type=compute_type,
        beam_size=args.beam_size,
        use_vad=use_vad,
    )

    chunks = post_process_chunks(
        raw_chunks, min_seconds=args.min_segment_seconds, padding=args.padding
    )
    if not chunks:
        print("[WARN] No sentence chunks generated.", file=sys.stderr)
        return 2

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    print(f"[INFO] ffmpeg binary: {ffmpeg_exe}")

    metadata_rows: List[dict] = []
    transcript_lines: List[str] = []
    used_names: set[str] = set()

    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        text_for_name = sanitize_filename_text(chunk.text, args.filename_max_length)
        file_name = f"{idx:04d}_{text_for_name}.{args.format}"
        output_path = ensure_unique_path(output_dir / file_name, used_names)

        if not args.dry_run:
            export_clip(
                ffmpeg_exe=ffmpeg_exe,
                input_audio=input_audio,
                output_audio=output_path,
                start=chunk.start,
                end=chunk.end,
                fmt=args.format,
                sample_rate=args.sample_rate,
            )

        duration = max(0.0, chunk.end - chunk.start)
        metadata_rows.append(
            {
                "index": idx,
                "start": round(chunk.start, 3),
                "end": round(chunk.end, 3),
                "duration": round(duration, 3),
                "text": chunk.text,
                "file_name": output_path.name,
            }
        )
        transcript_lines.append(chunk.text)
        print(f"[{idx}/{total}] {output_path.name}")

    write_metadata(output_dir, metadata_rows, transcript_lines, total_chunks=total)
    print(f"[DONE] Exported {total} clips into: {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
