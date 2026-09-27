"""Validated, atomic schema 10 persistence for portable .5graft projects."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import struct
import tempfile
import zipfile

from PIL import Image, UnidentifiedImageError

from .animation import (AudioClip, Frame, ID_PATTERN, MAX_ANIMATION_RGBA_BYTES, MAX_AUDIO_BYTES, MAX_FRAMES,
                        MAX_FRAME_DURATION, MIN_POSITION, MAX_POSITION, ProjectAnimation, new_id)
from .model import MAX_SIZE, PixelDocument
from .code import Program, MAX_PROJECT_TICK
from .project import (AnimationTrack, AudioTrack, MAX_AUDIO_TRACKS, MAX_PROJECT_AUDIO_BYTES,
                      MAX_PROJECT_RGBA_BYTES, MAX_START_TICK, MAX_VISUAL_TRACKS, Project,
                      utc_timestamp)

FORMAT_ID = "5graft-project"
SCHEMA_VERSION = 10
MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 1_000_000
MAX_PNG_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024


class ProjectError(ValueError):
    """Project error suitable for display to a user."""


class ProjectFormatError(ProjectError):
    pass


class ProjectSaveError(ProjectError):
    pass


def _project_name_from_path(path: Path, error_type: type[ProjectError]) -> str:
    name = path.stem.strip()
    if not name or len(name) > 255:
        raise error_type("Project filename must contain a name of up to 255 characters.")
    return name


def _member_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ProjectFormatError("The project contains an invalid archive path.")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value:
        raise ProjectFormatError("The project contains an unsafe archive path.")
    return value


def _required_int(data: dict, key: str, minimum: int, maximum: int) -> int:
    value = data.get(key)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ProjectFormatError(f"Manifest field '{key}' must be an integer from {minimum} to {maximum}.")
    return value


def _required_name(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 255:
        raise ProjectFormatError(f"Manifest field '{key}' must be a non-empty name up to 255 characters.")
    return value.strip()


def _required_id(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ProjectFormatError(f"Manifest field '{key}' has an invalid ID.")
    return value


def _required_bool(data: dict, key: str) -> bool:
    value = data.get(key)
    if type(value) is not bool:
        raise ProjectFormatError(f"Manifest field '{key}' must be boolean.")
    return value


def _decode_rgba_png(payload: bytes, width: int, height: int, label: str) -> PixelDocument:
    if len(payload) < 29 or payload[:8] != b"\x89PNG\r\n\x1a\n" or payload[12:16] != b"IHDR":
        raise ProjectFormatError(f"{label} is not a valid PNG image.")
    if struct.unpack(">II", payload[16:24]) != (width, height):
        raise ProjectFormatError(f"{label} does not match animation dimensions.")
    if payload[24] != 8 or payload[25] != 6:
        raise ProjectFormatError(f"{label} must be an 8-bit RGBA PNG image.")
    try:
        with Image.open(BytesIO(payload)) as image:
            if image.format != "PNG" or image.mode != "RGBA" or getattr(image, "n_frames", 1) != 1:
                raise ProjectFormatError(f"{label} must be one 8-bit RGBA PNG image.")
            image.load()
            pixels = image.tobytes()
    except (OSError, UnidentifiedImageError) as error:
        raise ProjectFormatError(f"{label} is corrupt: {error}") from error
    return PixelDocument(width, height, pixels)


def _object_without_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProjectFormatError(f"Duplicate manifest field: {key}")
        result[key] = value
    return result


def _manifest_root(value: object) -> dict:
    if not isinstance(value, dict):
        raise ProjectFormatError("The project manifest must be a JSON object.")
    if value.get("format") != FORMAT_ID:
        raise ProjectFormatError("This is not a 5graft project file.")
    version = value.get("schema_version")
    if type(version) is not int:
        raise ProjectFormatError("The project schema version is missing or invalid.")
    if version != SCHEMA_VERSION:
        qualifier = "newer " if version > SCHEMA_VERSION else ""
        raise ProjectFormatError(f"This project uses an unsupported {qualifier}schema version ({version}).")
    _required_name(value, "name")
    for key in ("created_at", "modified_at"):
        timestamp = value.get(key)
        if not isinstance(timestamp, str) or not timestamp or len(timestamp) > 64:
            raise ProjectFormatError(f"Manifest field '{key}' must be a timestamp string.")
    return value


def load_project(path: str | Path) -> Project:
    source = Path(path)
    project_name = _project_name_from_path(source, ProjectFormatError)
    try:
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_VISUAL_TRACKS * MAX_FRAMES + MAX_AUDIO_TRACKS + 1:
                raise ProjectFormatError("The project archive contains too many entries.")
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)):
                raise ProjectFormatError("The project archive contains duplicate member paths.")
            total_size = 0
            for entry in entries:
                _member_path(entry.filename)
                if entry.is_dir():
                    raise ProjectFormatError("The project archive must not contain directory entries.")
                limit = (MAX_MANIFEST_BYTES if entry.filename == MANIFEST_NAME else
                         MAX_AUDIO_BYTES if entry.filename.startswith("audio/") else MAX_PNG_BYTES)
                if entry.file_size < 0 or entry.file_size > limit:
                    raise ProjectFormatError(f"Archive member '{entry.filename}' is too large.")
                total_size += entry.file_size
                if total_size > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise ProjectFormatError("The project archive exceeds 4 GiB uncompressed.")
            if MANIFEST_NAME not in names:
                raise ProjectFormatError("The project archive is missing manifest.json.")
            manifest = _manifest_root(json.loads(archive.read(MANIFEST_NAME).decode("utf-8"),
                                                 object_pairs_hook=_object_without_duplicate_keys))
            stage = manifest.get("stage")
            if not isinstance(stage, dict):
                raise ProjectFormatError("Project stage is missing.")
            width = _required_int(stage, "width", 1, MAX_SIZE)
            height = _required_int(stage, "height", 1, MAX_SIZE)
            visual_data = manifest.get("visual_tracks")
            audio_data = manifest.get("audio_tracks")
            if not isinstance(visual_data, list) or not 1 <= len(visual_data) <= MAX_VISUAL_TRACKS:
                raise ProjectFormatError("Project needs 1–64 visual tracks.")
            if not isinstance(audio_data, list) or len(audio_data) > MAX_AUDIO_TRACKS:
                raise ProjectFormatError("Project exceeds the 64 audio track limit.")
            ids = set()
            members = {MANIFEST_NAME}
            frame_specs = []
            audio_specs = []
            rgba_size = audio_size = 0

            def claim_id(value):
                if value in ids:
                    raise ProjectFormatError("Duplicate project ID.")
                ids.add(value)

            def claim_path(value, expected):
                if _member_path(value) != expected or value in members or value not in names:
                    raise ProjectFormatError(f"Missing, duplicate, or invalid archive member: {value}")
                members.add(value)

            for row in visual_data:
                if not isinstance(row, dict):
                    raise ProjectFormatError("Visual track entry is invalid.")
                track_id = _required_id(row, "id")
                claim_id(track_id)
                _required_name(row, "name")
                _required_bool(row, "enabled")
                _required_int(row, "start_tick", 0, MAX_START_TICK)
                _required_int(row, "fps", 1, 120)
                _required_int(row, "loop", 0, 65535)
                row_width = _required_int(row, "width", 1, MAX_SIZE)
                row_height = _required_int(row, "height", 1, MAX_SIZE)
                _required_int(row, "x", MIN_POSITION, MAX_POSITION)
                _required_int(row, "y", MIN_POSITION, MAX_POSITION)
                program = Program.from_payload(row.get("program"))
                for code_id in program.ids():
                    claim_id(code_id)
                frames = row.get("frames")
                if not isinstance(frames, list) or not 1 <= len(frames) <= MAX_FRAMES:
                    raise ProjectFormatError("Visual track needs 1–4096 frames.")
                row_size = len(frames) * row_width * row_height * 4
                if row_size > MAX_ANIMATION_RGBA_BYTES:
                    raise ProjectFormatError("Animation RGBA frames exceed 512 MiB.")
                rgba_size += row_size
                if rgba_size > MAX_PROJECT_RGBA_BYTES:
                    raise ProjectFormatError("Project RGBA frames exceed 512 MiB.")
                for frame in frames:
                    if not isinstance(frame, dict):
                        raise ProjectFormatError("Frame entry is invalid.")
                    frame_id = _required_id(frame, "id")
                    _required_int(frame, "duration_frames", 1, MAX_FRAME_DURATION)
                    claim_id(frame_id)
                    member = frame.get("path")
                    claim_path(member, f"tracks/{track_id}/frames/{frame_id}.png")
                frame_specs.append(row)
            for row in audio_data:
                if not isinstance(row, dict):
                    raise ProjectFormatError("Audio track entry is invalid.")
                track_id = _required_id(row, "id")
                clip_id = _required_id(row, "clip_id")
                claim_id(track_id)
                claim_id(clip_id)
                _required_name(row, "name")
                _required_bool(row, "enabled")
                _required_int(row, "start_tick", 0, MAX_START_TICK)
                _required_int(row, "duration_ms", 1, 86_400_000)
                _required_int(row, "trim_ms", 0, 86_400_000)
                _required_int(row, "volume", 0, 200)
                length = _required_int(row, "byte_length", 1, MAX_AUDIO_BYTES)
                audio_size += length
                if audio_size > MAX_PROJECT_AUDIO_BYTES:
                    raise ProjectFormatError("Project embedded audio exceeds 64 MiB.")
                claim_path(row.get("path"), f"audio/{clip_id}.bin")
                audio_specs.append(row)
            if set(names) != members:
                raise ProjectFormatError("The project archive contains unexpected files.")
            visual_tracks = []
            for row in frame_specs:
                frames = [Frame(frame["id"], _decode_rgba_png(archive.read(frame["path"]), row["width"], row["height"],
                                                               f"Frame {frame['id']}"), frame["duration_frames"])
                          for frame in row["frames"]]
                animation = ProjectAnimation(new_id(), row["name"], row["width"], row["height"], row["fps"],
                                             row["loop"], frames, frames[0].id, x=row["x"], y=row["y"],
                                             program=Program.from_payload(row["program"]))
                visual_tracks.append(AnimationTrack(row["id"], row["name"], animation,
                                                    enabled=row["enabled"], start_tick=row["start_tick"]))
            audio_tracks = []
            for row in audio_specs:
                data = archive.read(row["path"])
                if len(data) != row["byte_length"]:
                    raise ProjectFormatError("Audio byte length does not match manifest.")
                clip = AudioClip(row["clip_id"], row.get("media_type"), data, row["duration_ms"],
                                 row["trim_ms"], row["volume"])
                audio_tracks.append(AudioTrack(row["id"], row["name"], clip,
                                               row["enabled"], row["start_tick"]))
            active_id = _required_id(manifest, "active_visual_track_id")
            active_frame = _required_id(manifest, "active_frame_id")
            selected = next((track for track in visual_tracks if track.id == active_id), None)
            if selected is None or active_frame not in {frame.id for frame in selected.animation.frames}:
                raise ProjectFormatError("Active track or frame reference is invalid.")
            selected.animation.active_frame_id = active_frame
            timeline_order = manifest.get("timeline_order")
            if "timeline_order" in manifest and not isinstance(timeline_order, list):
                raise ProjectFormatError("Timeline order must be a list.")
            project = Project(project_name, width, height, visual_tracks, audio_tracks, active_id,
                              _required_int(manifest, "playhead_tick", 0,
                                            MAX_PROJECT_TICK),
                              manifest.get("created_at"), manifest.get("modified_at"),
                              initially_saved=True, timeline_order=timeline_order)
            return project
    except ProjectFormatError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError, TypeError, ValueError, KeyError,
            UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ProjectFormatError(f"Could not open project: {error}") from error


def _png_bytes(document: PixelDocument) -> bytes:
    output = BytesIO()
    Image.frombytes("RGBA", (document.width, document.height), bytes(document.pixels)).save(output, "PNG")
    return output.getvalue()


def _manifest(project: Project, modified_at: str, project_name: str) -> dict:
    return {
        "format": FORMAT_ID, "schema_version": SCHEMA_VERSION, "name": project_name,
        "created_at": project.created_at, "modified_at": modified_at,
        "stage": {"width": project.width, "height": project.height},
        "active_visual_track_id": project.active_visual_track_id,
        "active_frame_id": project.active_track.animation.active_frame_id,
        "playhead_tick": project.playhead_tick,
        "timeline_order": project.timeline_order,
        "visual_tracks": [
            {"id": track.id, "name": track.name,
             "enabled": track.enabled, "start_tick": track.start_tick,
             "fps": track.animation.fps, "loop": track.animation.loop,
             "width": track.animation.width, "height": track.animation.height,
             "x": track.animation.x, "y": track.animation.y,
             "program": track.animation.program.payload(),
             "frames": [{"id": frame.id, "path": f"tracks/{track.id}/frames/{frame.id}.png",
                         "duration_frames": frame.duration_frames}
                        for frame in track.animation.frames]}
            for track in project.visual_tracks],
        "audio_tracks": [
            {"id": track.id, "name": track.name, "enabled": track.enabled,
             "start_tick": track.start_tick, "clip_id": track.clip.id,
             "media_type": track.clip.media_type, "path": f"audio/{track.clip.id}.bin",
             "byte_length": len(track.clip.data), "duration_ms": track.clip.duration_ms,
             "trim_ms": track.clip.trim_ms, "volume": track.clip.volume}
            for track in project.audio_tracks],
    }


def save_project(path: str | Path, project: Project) -> None:
    destination = Path(path)
    project_name = _project_name_from_path(destination, ProjectSaveError)
    try:
        project.validate()
    except (AttributeError, ValueError) as error:
        raise ProjectSaveError(f"Invalid project: {error}") from error
    if not destination.parent.exists():
        raise ProjectSaveError(f"Project folder does not exist: {destination.parent}")
    modified_at = utc_timestamp()
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix=f".{destination.stem}-", suffix=".tmp",
                                                  dir=destination.parent)
        os.close(descriptor)
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6, strict_timestamps=False) as archive:
            manifest_bytes = json.dumps(_manifest(project, modified_at, project_name), indent=2,
                                        ensure_ascii=False).encode("utf-8") + b"\n"
            if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                raise ProjectSaveError("Project manifest exceeds the 1 MiB limit")
            archive.writestr(MANIFEST_NAME, manifest_bytes)
            total_size = len(manifest_bytes)
            for track in project.visual_tracks:
                for frame in track.animation.frames:
                    payload = _png_bytes(frame.drawing)
                    if len(payload) > MAX_PNG_BYTES:
                        raise ProjectSaveError("Frame PNG exceeds the 128 MiB member limit")
                    total_size += len(payload)
                    archive.writestr(f"tracks/{track.id}/frames/{frame.id}.png", payload)
            for track in project.audio_tracks:
                total_size += len(track.clip.data)
                archive.writestr(f"audio/{track.clip.id}.bin", track.clip.data)
            if total_size > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ProjectSaveError("Project archive exceeds 4 GiB uncompressed")
        with open(temporary, "rb+") as stream:
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = None
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        raise ProjectSaveError(f"Could not save project: {error}") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    project.name = project_name
    project.modified_at = modified_at
    project.mark_saved()
