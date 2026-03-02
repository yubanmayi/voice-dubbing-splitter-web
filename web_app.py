#!/usr/bin/env python
from __future__ import annotations

import argparse
import shutil
import socket
import traceback
from datetime import datetime
from pathlib import Path
from typing import Tuple
from zipfile import ZIP_DEFLATED, ZipFile

import gradio as gr
import imageio_ffmpeg

from split_voice import (
    ensure_unique_path,
    export_clip,
    pick_compute_type,
    pick_device,
    post_process_chunks,
    sanitize_filename_text,
    transcribe_to_chunks,
    write_metadata,
)


PROJECT_ROOT = Path(__file__).resolve().parent
WEB_OUTPUT_ROOT = PROJECT_ROOT / "web_output"


def parse_launch_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Web UI for splitting long dubbing audio.")
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Bind host. Use 0.0.0.0 for LAN access.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=7860,
        help="Bind port.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not auto-open browser on startup.",
    )
    return parser.parse_args()


def detect_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def port_is_available(host: str, port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def resolve_port(host: str, preferred_port: int, max_probe: int = 30) -> int:
    if port_is_available(host, preferred_port):
        return preferred_port
    for next_port in range(preferred_port + 1, preferred_port + max_probe + 1):
        if port_is_available(host, next_port):
            print(f"[WEB] Port {preferred_port} is busy, switched to {next_port}.")
            return next_port
    raise OSError(f"No free port found in {preferred_port}-{preferred_port + max_probe}.")


def zip_folder(folder: Path) -> Path:
    zip_path = folder.with_suffix(".zip")
    if zip_path.exists():
        zip_path.unlink()
    with ZipFile(zip_path, mode="w", compression=ZIP_DEFLATED) as zf:
        for path in folder.rglob("*"):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(folder))
    return zip_path


def build_output_dir(input_audio: Path) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_name = sanitize_filename_text(input_audio.stem, max_len=40)
    output_dir = WEB_OUTPUT_ROOT / f"{timestamp}_{base_name}"
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def process_audio(
    audio_file: str,
    model: str,
    language: str,
    export_format: str,
    beam_size: int,
    min_segment_seconds: float,
    padding: float,
    sample_rate: int,
    filename_max_length: int,
    use_vad: bool,
    device_choice: str,
    compute_type: str,
) -> Tuple[str, str | None]:
    if not audio_file:
        return "请先上传音频文件。", None

    input_audio = Path(audio_file).resolve()
    if not input_audio.exists():
        return f"找不到上传文件: {input_audio}", None

    WEB_OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    output_dir = build_output_dir(input_audio)

    try:
        device = pick_device(device_choice)
        selected_compute_type = pick_compute_type(compute_type, device)

        raw_chunks = transcribe_to_chunks(
            input_audio=input_audio,
            model_name=model,
            language=language,
            device=device,
            compute_type=selected_compute_type,
            beam_size=int(beam_size),
            use_vad=bool(use_vad),
        )

        chunks = post_process_chunks(
            raw_chunks,
            min_seconds=float(min_segment_seconds),
            padding=float(padding),
        )
        if not chunks:
            return "没有识别到可导出的句子片段，请尝试关闭 VAD 或调小最小时长。", None

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        metadata_rows = []
        transcript_lines = []
        used_names: set[str] = set()

        total = len(chunks)
        for idx, chunk in enumerate(chunks, start=1):
            text_for_name = sanitize_filename_text(chunk.text, int(filename_max_length))
            file_name = f"{idx:04d}_{text_for_name}.{export_format}"
            output_path = ensure_unique_path(output_dir / file_name, used_names)

            export_clip(
                ffmpeg_exe=ffmpeg_exe,
                input_audio=input_audio,
                output_audio=output_path,
                start=chunk.start,
                end=chunk.end,
                fmt=export_format,
                sample_rate=int(sample_rate),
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

        write_metadata(
            output_dir=output_dir,
            rows=metadata_rows,
            transcript_lines=transcript_lines,
            total_chunks=total,
        )

        zip_path = zip_folder(output_dir)
        first_preview = "\n".join(transcript_lines[:8])
        status = (
            f"处理完成\n"
            f"输入文件: {input_audio.name}\n"
            f"句子数量: {total}\n"
            f"输出目录: {output_dir}\n"
            f"下载文件: {zip_path.name}\n\n"
            f"前几句预览:\n{first_preview}"
        )
        return status, str(zip_path)
    except Exception as exc:
        traceback_path = output_dir / "error_traceback.txt"
        traceback_path.write_text(traceback.format_exc(), encoding="utf-8")
        return f"处理失败: {exc}\n错误详情已写入: {traceback_path}", None


def clear_output_folder() -> str:
    if WEB_OUTPUT_ROOT.exists():
        shutil.rmtree(WEB_OUTPUT_ROOT)
    return "已清空 web_output。"


def create_demo() -> gr.Blocks:
    with gr.Blocks(title="配音自动拆分 Web") as demo:
        gr.Markdown(
            """
# 配音自动拆分（有问题找我改进）
上传一段长配音，自动识别逐句并导出切片，文件名使用识别文本。处理结果会打包成 ZIP 下载。
"""
        )
        with gr.Row():
            with gr.Column(scale=3):
                audio_file = gr.Audio(
                    label="上传长配音",
                    type="filepath",
                    sources=["upload"],
                )
            with gr.Column(scale=2):
                model = gr.Dropdown(
                    choices=["small", "medium", "large-v3"],
                    value="medium",
                    label="模型",
                )
                language = gr.Textbox(value="zh", label="语言 (zh/en/ja/auto)")
                export_format = gr.Dropdown(
                    choices=["wav", "mp3", "flac"],
                    value="wav",
                    label="导出格式",
                )
                beam_size = gr.Slider(1, 10, value=5, step=1, label="Beam Size")
                min_segment_seconds = gr.Slider(
                    0.1, 2.0, value=0.35, step=0.05, label="最短片段时长 (秒)"
                )
                padding = gr.Slider(0.0, 0.3, value=0.05, step=0.01, label="切片前后补偿 (秒)")
                sample_rate = gr.Dropdown(
                    choices=[0, 16000, 22050, 24000, 44100, 48000],
                    value=24000,
                    label="输出采样率 (0=保持原采样率)",
                )
                filename_max_length = gr.Slider(
                    12, 120, value=50, step=1, label="文件名最大长度"
                )
                use_vad = gr.Checkbox(value=True, label="启用 VAD")
                device_choice = gr.Dropdown(
                    choices=["auto", "cpu", "cuda"],
                    value="auto",
                    label="设备",
                )
                compute_type = gr.Dropdown(
                    choices=["auto", "int8", "float16", "float32"],
                    value="auto",
                    label="Compute Type",
                )

        with gr.Row():
            run_btn = gr.Button("开始处理", variant="primary")
            clear_btn = gr.Button("清理缓存输出")

        status = gr.Textbox(label="处理日志", lines=14)
        zip_file = gr.File(label="下载结果 ZIP")

        run_btn.click(
            fn=process_audio,
            inputs=[
                audio_file,
                model,
                language,
                export_format,
                beam_size,
                min_segment_seconds,
                padding,
                sample_rate,
                filename_max_length,
                use_vad,
                device_choice,
                compute_type,
            ],
            outputs=[status, zip_file],
        )
        clear_btn.click(fn=clear_output_folder, outputs=[status])
    return demo


if __name__ == "__main__":
    args = parse_launch_args()
    selected_port = resolve_port(args.host, args.port)
    local_url = f"http://127.0.0.1:{selected_port}"
    print(f"[WEB] Local URL: {local_url}")
    if args.host in {"0.0.0.0", "::"}:
        print(f"[WEB] LAN URL:   http://{detect_lan_ip()}:{selected_port}")
        print("[WEB] If LAN cannot connect, allow this port in Windows Firewall.")

    demo = create_demo()
    demo.queue()
    demo.launch(
        server_name=args.host,
        server_port=selected_port,
        share=False,
        inbrowser=not args.no_browser,
        theme=gr.themes.Soft(),
    )
