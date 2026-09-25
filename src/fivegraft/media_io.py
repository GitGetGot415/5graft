"""Bounded MP4 import/export through the wheel's bundled FFmpeg executable."""

from __future__ import annotations

from pathlib import Path
import os
import re
import subprocess
import tempfile
from typing import Callable

from PIL import Image

from .animation import (AudioClip, MAX_AUDIO_BYTES, MAX_SHOTS, ProjectAnimation,
                        Shot, SpriteInstance, new_id)
from .model import MAX_SIZE, PixelDocument

MAX_VIDEO_FILE_BYTES = 256 * 1024 * 1024
MAX_DECODED_BYTES = 256 * 1024 * 1024
MAX_EXPORT_TICKS = 4096


class MediaError(ValueError):
    pass


def ffmpeg_executable() -> str:
    """Require the packaged binary; never silently use a system executable."""
    try:
        import imageio_ffmpeg
        package = Path(imageio_ffmpeg.__file__).resolve().parent
        binary = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve()
        if binary.parent != package / "binaries" or not binary.is_file():
            raise MediaError("Bundled FFmpeg binary is missing")
        return str(binary)
    except (ImportError, RuntimeError, OSError) as error:
        raise MediaError(f"Bundled FFmpeg is unavailable: {error}") from error


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _bounded_error(stream) -> str:
    stream.seek(0)
    return stream.read(4096).decode("utf-8", errors="replace").strip()


def verify_audio(path: str | Path) -> None:
    """Reject unsupported or corrupt audio before embedding it in a project."""
    source = Path(path)
    if not source.is_file() or not 0 < source.stat().st_size <= MAX_AUDIO_BYTES:
        raise MediaError("Audio must be an existing file of at most 64 MiB")
    try:
        result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-loglevel", "error",
                                 "-xerror", "-i", str(source), "-map", "0:a:0",
                                 "-t", "0.1", "-f", "null", "-"],
                                capture_output=True, timeout=15, creationflags=_flags())
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MediaError(f"Audio could not be checked: {error}") from error
    if result.returncode != 0:
        reason = result.stderr[:1024].decode("utf-8", errors="replace").strip()
        raise MediaError(f"Audio could not be decoded: {reason or 'unsupported audio format'}")


def probe_mp4(path: str | Path) -> dict[str, object]:
    source = Path(path)
    if not source.is_file() or source.stat().st_size > MAX_VIDEO_FILE_BYTES:
        raise MediaError("MP4 input must be an existing file of at most 256 MiB")
    result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-i", str(source)],
                            capture_output=True, timeout=10, creationflags=_flags())
    report = result.stderr.decode("utf-8", errors="replace")[:16384]
    if "Input #0, mov," not in report and "Input #0, mp4," not in report:
        raise MediaError("File is not a readable MP4 container")
    video = next((line for line in report.splitlines() if "Video:" in line and "Stream #" in line), None)
    if video is None:
        raise MediaError("MP4 has no video stream")
    dimensions = re.search(r",\s*(\d{1,4})x(\d{1,4})(?:\s|,)", video)
    duration = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", report)
    fps_match = re.search(r"(\d+(?:\.\d+)?) fps", video)
    if dimensions is None or duration is None:
        raise MediaError("Could not probe MP4 dimensions or duration")
    width, height = map(int, dimensions.groups())
    if not 1 <= width <= MAX_SIZE or not 1 <= height <= MAX_SIZE:
        raise MediaError("MP4 dimensions must be 1–4096 pixels")
    seconds = int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])
    if seconds <= 0 or seconds > 256:
        raise MediaError("MP4 duration must be between 0 and 256 seconds")
    return {"width": width, "height": height, "duration": seconds,
            "fps": float(fps_match[1]) if fps_match else 12.0,
            "has_audio": any("Audio:" in line and "Stream #" in line for line in report.splitlines())}


def _read_exact(stream, count: int) -> bytes:
    parts = []
    received = 0
    while received < count:
        chunk = stream.read(count - received)
        if not chunk:
            break
        parts.append(chunk)
        received += len(chunk)
    return b"".join(parts)


def load_mp4(path: str | Path, *, fps: int, width: int | None = None,
             height: int | None = None, include_audio: bool = True,
             progress: Callable[[int, int], bool] | None = None) -> ProjectAnimation:
    metadata = probe_mp4(path)
    if type(fps) is not int or not 1 <= fps <= 120:
        raise MediaError("FPS must be 1–120")
    width = width or int(metadata["width"])
    height = height or int(metadata["height"])
    PixelDocument._validate_size(width, height)
    estimated = round(float(metadata["duration"]) * fps)
    if estimated > MAX_SHOTS or estimated * width * height * 4 > MAX_DECODED_BYTES:
        raise MediaError("Chosen FPS and stage exceed 256 shots or 256 MiB of decoded pixels")
    command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-i", str(path),
               "-map", "0:v:0", "-vf", f"fps={fps},scale={width}:{height}:flags=neighbor",
               "-frames:v", str(MAX_SHOTS + 1), "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]
    frame_bytes = width * height * 4
    animation = ProjectAnimation(new_id(), Path(path).stem or "Imported video", width, height, fps)
    animation.shots.clear()
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors,
                                   creationflags=_flags())
        try:
            assert process.stdout is not None
            index = 0
            while True:
                payload = _read_exact(process.stdout, frame_bytes)
                if not payload:
                    break
                if len(payload) != frame_bytes:
                    raise MediaError("MP4 decoded an incomplete frame")
                if index >= MAX_SHOTS or (index + 1) * frame_bytes > MAX_DECODED_BYTES:
                    raise MediaError("MP4 exceeds the decoded frame limit")
                animation.shots.append(Shot(new_id(), PixelDocument(width, height)))
                source = animation.add_source(f"Frame {index + 1}",
                                              document=PixelDocument(width, height, payload))
                animation.instances.append(SpriteInstance(new_id(), source.id, index, index + 1,
                                                          layer=index))
                index += 1
                if progress is not None and not progress(index, max(estimated, index)):
                    raise MediaError("MP4 import was canceled")
            process.stdout.close()
            if process.wait(timeout=20) != 0:
                raise MediaError(f"MP4 decoder failed: {_bounded_error(errors)}")
        finally:
            if process.stdout is not None and not process.stdout.closed:
                process.stdout.close()
            if process.poll() is None:
                process.kill()
                process.wait()
    if not animation.shots:
        raise MediaError("MP4 contains no decoded video frames")
    animation.active_shot_id = animation.shots[0].id
    if include_audio and metadata["has_audio"]:
        with tempfile.TemporaryDirectory() as folder:
            audio_path = Path(folder) / "audio.wav"
            result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-loglevel", "error",
                                     "-i", str(path), "-map", "0:a:0", "-vn", "-t",
                                     str(animation.duration), "-ac", "2", "-ar", "48000",
                                     "-c:a", "pcm_s16le", str(audio_path)],
                                    capture_output=True, timeout=60, creationflags=_flags())
            if result.returncode != 0:
                raise MediaError("MP4 audio decode failed: " + result.stderr[:4096].decode(errors="replace"))
            if audio_path.stat().st_size > MAX_AUDIO_BYTES:
                raise MediaError("Decoded audio exceeds the 64 MiB project limit")
            animation.audio = AudioClip(new_id(), "audio/wav", audio_path.read_bytes())
    animation.validate()
    return animation


def _check_encoder() -> None:
    result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-encoders"],
                            capture_output=True, timeout=10, creationflags=_flags())
    encoders = result.stdout.decode(errors="replace")
    if result.returncode != 0 or "libx264" not in encoders or " aac " not in encoders:
        raise MediaError("Bundled FFmpeg lacks H.264 or AAC encoding")


def save_mp4(path: str | Path, animation: ProjectAnimation, project: object,
             *, background: tuple[int, int, int] = (255, 255, 255),
             enlarge: int = 1, include_audio: bool = True,
             progress: Callable[[int, int], bool] | None = None) -> tuple[int, int]:
    if animation.total_ticks > MAX_EXPORT_TICKS:
        raise MediaError("MP4 export is limited to 4096 rendered ticks")
    if type(enlarge) is not int or not 1 <= enlarge <= 8:
        raise MediaError("Video enlargement must be an integer from 1 to 8")
    if len(background) != 3 or any(type(value) is not int or not 0 <= value <= 255 for value in background):
        raise MediaError("Background must be an opaque RGB color")
    _check_encoder()
    width, height = animation.width * enlarge, animation.height * enlarge
    output_size = width + width % 2, height + height % 2
    destination = Path(path)
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=".mp4-save-", suffix=".mp4", dir=destination.parent)
        os.close(descriptor)
        with tempfile.TemporaryDirectory() as folder:
            command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y",
                       "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
                       "-r", str(animation.fps), "-i", "pipe:0"]
            audio = animation.audio if include_audio else None
            if audio is not None:
                audio_path = Path(folder) / "audio.bin"
                audio_path.write_bytes(audio.data)
                if audio.start_tick:
                    command += ["-itsoffset", str(audio.start_tick / animation.fps)]
                if audio.trim_ms:
                    command += ["-ss", str(audio.trim_ms / 1000)]
                command += ["-i", str(audio_path), "-map", "0:v:0", "-map", "1:a:0"]
            else:
                command += ["-map", "0:v:0"]
            command += ["-vf", f"pad={output_size[0]}:{output_size[1]}:0:0:black",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                        "-pix_fmt", "yuv420p"]
            if audio is not None:
                command += ["-af", f"volume={audio.volume / 100 if not audio.muted else 0},apad",
                            "-c:a", "aac", "-b:a", "192k"]
            command += ["-t", str(animation.duration), "-movflags", "+faststart", temporary]
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                           stderr=errors, creationflags=_flags())
                try:
                    assert process.stdin is not None
                    for tick in range(animation.total_ticks):
                        frame = animation.render(project, tick)
                        rgba = Image.frombytes("RGBA", (animation.width, animation.height),
                                               bytes(frame.pixels))
                        opaque = Image.new("RGBA", rgba.size, (*background, 255))
                        opaque.alpha_composite(rgba)
                        if enlarge != 1:
                            opaque = opaque.resize((width, height), Image.Resampling.NEAREST)
                        process.stdin.write(opaque.convert("RGB").tobytes())
                        if progress is not None and not progress(tick + 1, animation.total_ticks):
                            raise MediaError("MP4 export was canceled")
                    process.stdin.close()
                    if process.wait(timeout=120) != 0:
                        raise MediaError(f"MP4 encoder failed: {_bounded_error(errors)}")
                finally:
                    if process.stdin is not None and not process.stdin.closed:
                        try:
                            process.stdin.close()
                        except OSError:
                            pass
                    if process.poll() is None:
                        process.kill()
                        process.wait()
        os.replace(temporary, destination)
        temporary = None
        return output_size
    except (OSError, BrokenPipeError, subprocess.TimeoutExpired) as error:
        raise MediaError(f"MP4 export failed: {error}") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
