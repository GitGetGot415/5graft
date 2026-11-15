"""Bounded MP4 import/export through the wheel's bundled FFmpeg executable."""

from __future__ import annotations

from pathlib import Path
from fractions import Fraction
from dataclasses import replace
from contextlib import ExitStack
from io import BytesIO
from collections.abc import Iterable
import os
import re
import subprocess
import tempfile
import wave
from typing import Callable

from PIL import Image

from .animation import (AudioClip, MAX_AUDIO_BYTES, MAX_COSTUMES, Sprite,
                        Costume, new_id)
from .model import MAX_SIZE, PixelDocument
from .project import ScheduledSound, TICKS_PER_SECOND
from .audio_effects import audio_filter_graph
from .code import (Block, CodeStack, EventHat, Program,
                   NEXT_COSTUME, MAX_PROJECT_TICK, integer, make_block)

MAX_VIDEO_FILE_BYTES = 256 * 1024 * 1024
MAX_DECODED_BYTES = 256 * 1024 * 1024
MAX_EXPORT_TICKS = 120 * 60 * 60  # one streamed hour at the fixed clock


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


def verify_audio(path: str | Path) -> int:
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
    if source.suffix.lower() == ".wav":
        try:
            with wave.open(str(source), "rb") as stream:
                milliseconds = (stream.getnframes() * 1000 + stream.getframerate() - 1) // stream.getframerate()
            if not 1 <= milliseconds <= 86_400_000:
                raise MediaError("Audio duration is outside the 24 hour limit")
            return milliseconds
        except (wave.Error, EOFError, ZeroDivisionError):
            pass
    probe = subprocess.run([ffmpeg_executable(), "-hide_banner", "-i", str(source)],
                           capture_output=True, timeout=10, creationflags=_flags())
    report = probe.stderr.decode("utf-8", errors="replace")[:16384]
    duration = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", report)
    if duration is None:
        raise MediaError("Could not determine audio duration")
    milliseconds = round((int(duration[1]) * 3600 + int(duration[2]) * 60 + float(duration[3])) * 1000)
    if not 1 <= milliseconds <= 86_400_000:
        raise MediaError("Audio duration is outside the 24 hour limit")
    return milliseconds


def crop_audio(clip: AudioClip, start_ms: int, end_ms: int) -> AudioClip:
    """Keep an absolute source range, preserving asset identity and playback volume."""
    integer(start_ms, "Crop start", 0, clip.duration_ms)
    integer(end_ms, "Crop end", start_ms + 1, clip.duration_ms)
    if clip.media_type == "audio/wav":
        try:
            with wave.open(BytesIO(clip.data), "rb") as source:
                rate = source.getframerate()
                first = min(source.getnframes(), start_ms * rate // 1000)
                last = min(source.getnframes(), (end_ms * rate + 999) // 1000)
                if first >= last:
                    raise MediaError("The selected range contains no audio")
                source.setpos(first)
                frames = source.readframes(last - first)
                result = BytesIO()
                with wave.open(result, "wb") as output:
                    output.setparams(source.getparams())
                    output.writeframes(frames)
                data = result.getvalue()
                duration = (len(frames) // (source.getnchannels() * source.getsampwidth()) * 1000 + rate - 1) // rate
            return replace(clip, data=data, duration_ms=duration, trim_ms=0)
        except (wave.Error, EOFError):
            pass
    try:
        with tempfile.TemporaryDirectory(prefix="5graft-crop-") as folder:
            source, target = Path(folder) / "source.audio", Path(folder) / "cropped.wav"
            source.write_bytes(clip.data)
            result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-loglevel", "error",
                                     "-ss", str(start_ms / 1000), "-i", str(source),
                                     "-t", str((end_ms - start_ms) / 1000), "-map", "0:a:0", "-vn",
                                     "-c:a", "pcm_s16le", "-fs", str(MAX_AUDIO_BYTES + 1), str(target)],
                                    capture_output=True, timeout=120, creationflags=_flags())
            if result.returncode:
                raise MediaError("Audio could not be cropped: " + result.stderr[:1024].decode("utf-8", errors="replace"))
            if target.stat().st_size > MAX_AUDIO_BYTES:
                raise MediaError("Cropped sound exceeds the 64 MiB limit")
            with wave.open(str(target), "rb") as audio:
                duration = (audio.getnframes() * 1000 + audio.getframerate() - 1) // audio.getframerate()
            if duration < 1:
                raise MediaError("The selected range contains no audio")
            return replace(clip, media_type="audio/wav", data=target.read_bytes(), duration_ms=duration, trim_ms=0)
    except (OSError, subprocess.TimeoutExpired, wave.Error, EOFError) as error:
        raise MediaError(f"Audio could not be cropped: {error}") from error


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
        raise MediaError(f"MP4 dimensions must be 1–{MAX_SIZE} pixels")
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


def import_mp4_timing(sprite, sample_ticks, end, *, start_tick=0):
    """Build compact editable loops while preserving the sampled frame boundaries."""
    integer(start_tick, "Insertion tick", 0, MAX_PROJECT_TICK - 1)
    integer(sample_ticks, "Sampling interval", 1, TICKS_PER_SECOND)
    final_tick = min(round(Fraction(end) * TICKS_PER_SECOND), sprite.costume_count * sample_ticks)
    integer(start_tick + final_tick, "Final hide tick", start_tick, MAX_PROJECT_TICK - 1)
    commands = [make_block("graphics", mode="show")]
    if final_tick:
        # The first Next selects frame one immediately at the event tick.
        commands.append(Block(new_id(), "switch_costume", {"costume_id": sprite.costumes[-1].id}))
        count, tail = divmod(final_tick, sample_ticks)
        if count:
            loop = make_block("repeat", count=count)
            # Loop completion already yields one tick, including after the final
            # iteration. Account for it rather than slowing the imported video.
            loop.bodies["body"] = [Block(new_id(), "switch_costume", {"costume_id": NEXT_COSTUME}),
                                   Block(new_id(), "wait", {"ticks": sample_ticks - 1})]
            commands.append(loop)
        if tail:
            commands.extend([Block(new_id(), "switch_costume", {"costume_id": NEXT_COSTUME}), Block(new_id(), "wait", {"ticks": tail})])
    commands.append(make_block("graphics", mode="hide"))
    stack = CodeStack(new_id(), event=EventHat(new_id(), start_tick), commands=commands)
    stacks, order = [stack], [stack.id]
    if start_tick:
        # A sprite now starts visible in its first costume. Keep imported
        # video hidden until its chosen insertion tick.
        hide = CodeStack(new_id(), x=350, event=EventHat(new_id()),
                         commands=[make_block("graphics", mode="hide")])
        stacks.append(hide)
        order.insert(0, hide.id)
    sprite.program = Program(stacks, order)
    sprite.validate()


def _check_decoded_limits(count: int, width: int, height: int, *, estimated: bool = False,
                          format: str = "MP4") -> None:
    problems = []
    qualifier = "Estimated " if estimated else ""
    if count > MAX_COSTUMES:
        problems.append(f"{qualifier}frame count: {count:,}; limit: {MAX_COSTUMES:,} frames.")
    decoded_bytes = count * width * height * 4
    if decoded_bytes > MAX_DECODED_BYTES:
        problems.append(
            f"{qualifier}decoded pixels: {decoded_bytes:,} bytes ({decoded_bytes / 1024**2:,.2f} MiB) "
            f"for {count:,} frames at {width} x {height}; "
            f"limit: {MAX_DECODED_BYTES / 1024**2:g} MiB.")
    if problems:
        raise MediaError(f"{format} import exceeds these limits:\n" + "\n".join(problems))


def load_mp4(path: str | Path, *, sample_ticks: int = 1, start_tick: int = 0, width: int | None = None,
             height: int | None = None,
             progress: Callable[[int, int], bool] | None = None) -> tuple[Sprite, AudioClip | None]:
    metadata = probe_mp4(path)
    if type(sample_ticks) is not int or not 1 <= sample_ticks <= 120:
        raise MediaError("Sampling interval must be 1–120 ticks")
    fps = Fraction(TICKS_PER_SECOND, sample_ticks)
    width = width or int(metadata["width"])
    height = height or int(metadata["height"])
    PixelDocument._validate_size(width, height)
    estimated = round(float(metadata["duration"]) * fps)
    _check_decoded_limits(estimated, width, height, estimated=True)
    command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-i", str(path),
               "-map", "0:v:0", "-vf",
               f"fps={fps},scale={width}:{height}:flags=neighbor:force_original_aspect_ratio=decrease,"
               f"format=rgba,pad={width}:{height}:0:0:color=black@0",
               "-frames:v", str(MAX_COSTUMES + 1), "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]
    frame_bytes = width * height * 4
    sprite = Sprite(new_id(), Path(path).stem or "Imported video", width, height)
    sprite.costumes.clear()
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
                _check_decoded_limits(index + 1, width, height)
                sprite.costumes.append(Costume(new_id(), PixelDocument(width, height, payload), f"Costume {index + 1}"))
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
    if not sprite.costumes:
        raise MediaError("MP4 contains no decoded video frames")
    sprite.active_costume_id = sprite.costumes[0].id
    audio = None
    if metadata["has_audio"]:
        with tempfile.TemporaryDirectory() as folder:
            audio_path = Path(folder) / "audio.wav"
            result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-loglevel", "error",
                                     "-i", str(path), "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000",
                                     "-c:a", "pcm_s16le", "-fs", str(MAX_AUDIO_BYTES + 1),
                                     str(audio_path)],
                                    capture_output=True, timeout=60, creationflags=_flags())
            if result.returncode != 0:
                raise MediaError("MP4 audio decode failed: " + result.stderr[:4096].decode(errors="replace"))
            if audio_path.stat().st_size > MAX_AUDIO_BYTES:
                raise MediaError("Decoded audio exceeds the 64 MiB project limit")
            duration_ms = verify_audio(audio_path)
            audio = AudioClip(new_id(), "audio/wav", audio_path.read_bytes(), duration_ms)
    end = min(Fraction(str(metadata["duration"])), Fraction(len(sprite.costumes) * sample_ticks, TICKS_PER_SECOND))
    import_mp4_timing(sprite, sample_ticks, end, start_tick=start_tick)
    return sprite, audio


def _check_encoder() -> None:
    result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-encoders"],
                            capture_output=True, timeout=10, creationflags=_flags())
    encoders = result.stdout.decode(errors="replace")
    if result.returncode != 0 or "libx264" not in encoders or " aac " not in encoders:
        raise MediaError("Bundled FFmpeg lacks H.264 or AAC encoding")


def _sprite_visible_range(sprite, duration, project, progress, *, format="MP4"):
    """Find the outer visible interval while retaining hidden gaps inside it."""
    from .runtime import ProjectEvaluator
    evaluator = project.evaluator(fresh=True) if project is not None else ProjectEvaluator.for_sprite(sprite, duration)
    evaluator.end = duration
    first, end, visible = None, 0, False
    scan_tick = 0
    cancel = (lambda: not progress(scan_tick, duration)) if progress is not None else None
    for tick in evaluator.change_ticks(cancel=cancel):
        scan_tick = tick
        if progress is not None and not progress(tick, duration):
            raise MediaError(f"{format} export was canceled")
        if visible:
            end = tick
        state = evaluator.evaluate(tick, cancel=cancel).sprites[sprite.id]
        visible = state.visible and state.costume_id is not None and state.opacity_effect < 100
        if visible and first is None:
            first = tick
    if first is None:
        raise MediaError("Sprite is never visible during the project interval")
    return first, duration if visible else end


def save_mp4(path: str | Path, sprite: Sprite,
             *, duration_ticks: int | None = None, project=None, background: tuple[int, int, int] = (255, 255, 255),
             enlarge: int = 1, trim_visible: bool = False,
             progress: Callable[[int, int], bool] | None = None) -> tuple[int, int]:
    if duration_ticks is None and project is None and not sprite.program.is_static:
        raise MediaError("Dynamic sprite export requires the project's End (duration_ticks)")
    duration = (project.duration_ticks if project is not None else max(1, sprite.program.schedule().end_tick)) if duration_ticks is None else duration_ticks
    if type(duration) is not int or not 1 <= duration <= MAX_EXPORT_TICKS:
        raise MediaError("MP4 export is limited to one hour (432000 ticks)")
    start, end = _sprite_visible_range(sprite, duration, project, progress) if trim_visible else (0, duration)
    if project is not None:
        sounds = [replace(s, enabled=True) for s in project.sound_schedule() if s.sprite_id == sprite.id]
    else:
        from .runtime import ProjectEvaluator
        evaluator = ProjectEvaluator.for_sprite(sprite, duration)
        evaluator.evaluate(duration - 1)
        clips = {s.id: s for s in sprite.sounds}
        sounds = [ScheduledSound(str(s.id), sprite.id, clips[s.sound_id].name, clips[s.sound_id],
                                 s.start_tick, s.end_tick, source_offset=s.source_offset,
                                 changes=s.changes) for s in evaluator.state.sounds]
    return _save_mp4_frames(path, sprite.width, sprite.height, TICKS_PER_SECOND,
                            end - start, (project.render_sprite_ticks(sprite, range(start, end)) if project is not None else sprite.render_ticks(range(start, end))),
                            (end - start) / TICKS_PER_SECOND, background=background, enlarge=enlarge, progress=progress,
                            audio_tracks=sounds, start_tick=start)


def render_sound_audio(sound: ScheduledSound, path: str | Path):
    """Render one complete automated voice for seeking and timeline preview."""
    try:
        with tempfile.TemporaryDirectory(prefix="5graft-sound-effects-") as directory:
            folder = Path(directory)
            inputs, filters = audio_filter_graph([sound], folder, sound.start_tick, sound.end_tick)
            command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y"]
            if filters:
                graph = folder / "mix.txt"
                graph.write_text(";".join(filters), encoding="utf-8")
                command += inputs + ["-filter_complex_script", str(graph), "-map", "[mix]"]
            else:
                command += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            command += ["-t", str(sound.duration_ticks / TICKS_PER_SECOND),
                        "-c:a", "pcm_s16le", "-ar", "48000", str(path)]
            with tempfile.TemporaryFile() as errors:
                result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=errors,
                                        timeout=120, creationflags=_flags())
                if result.returncode:
                    raise MediaError(f"Sound effects could not be rendered: {_bounded_error(errors)}")
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MediaError(f"Sound effects could not be rendered: {error}") from error


def _save_mp4_frames(path: str | Path, stage_width: int, stage_height: int, fps: int,
                     frame_count: int, frames: Iterable[PixelDocument], duration: float,
                     *, background: tuple[int, int, int], enlarge: int,
                     progress: Callable[[int, int], bool] | None = None,
                     audio_tracks: Iterable[ScheduledSound] = (), start_tick: int = 0) -> tuple[int, int]:
    if not 1 <= frame_count <= MAX_EXPORT_TICKS:
        raise MediaError("MP4 export is limited to one hour (432000 ticks)")
    if type(enlarge) is not int or not 1 <= enlarge <= 8:
        raise MediaError("Video enlargement must be an integer from 1 to 8")
    if len(background) != 3 or any(type(value) is not int or not 0 <= value <= 255 for value in background):
        raise MediaError("Background must be an opaque RGB color")
    width, height = stage_width * enlarge, stage_height * enlarge
    output_size = width + width % 2, height + height % 2
    destination = Path(path)
    temporary = None
    resources = ExitStack()
    try:
        _check_encoder()
        descriptor, temporary = tempfile.mkstemp(prefix=".mp4-save-", suffix=".mp4", dir=destination.parent)
        os.close(descriptor)
        command = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
                   "-r", str(fps), "-i", "pipe:0"]
        audio_tracks = [track for track in audio_tracks
                        if track.enabled and track.duration_ticks > 0 and track.clip.volume > 0
                        and track.end_tick > start_tick and track.start_tick < start_tick + frame_count]
        if audio_tracks:
            audio_folder = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="5graft-export-audio-")))
            inputs, filters = audio_filter_graph(audio_tracks, audio_folder, start_tick, start_tick + frame_count,
                                                input_start=1)
            if filters:
                command += inputs
                filter_path = audio_folder / "mix.txt"
                filter_path.write_text(";".join(filters), encoding="utf-8")
                command += ["-filter_complex_script", str(filter_path), "-map", "[mix]", "-c:a", "aac"]
        command += ["-map", "0:v:0"]
        command += ["-vf", f"pad={output_size[0]}:{output_size[1]}:0:0:black",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                    "-pix_fmt", "yuv420p"]
        command += ["-t", str(duration), "-movflags", "+faststart", temporary]
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                       stderr=errors, creationflags=_flags())
            try:
                assert process.stdin is not None
                for tick, frame in enumerate(frames):
                    rgba = Image.frombytes("RGBA", (stage_width, stage_height),
                                           bytes(frame.pixels))
                    opaque = Image.new("RGBA", rgba.size, (*background, 255))
                    opaque.alpha_composite(rgba)
                    if enlarge != 1:
                        opaque = opaque.resize((width, height), Image.Resampling.NEAREST)
                    process.stdin.write(opaque.convert("RGB").tobytes())
                    if progress is not None and not progress(tick + 1, frame_count):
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
        resources.close()
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
