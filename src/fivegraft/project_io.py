"""Validated, atomic persistence for portable ``.5graft`` projects."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import struct
import tempfile
import zipfile

from PIL import Image, UnidentifiedImageError

from .animation import AudioClip, Frame, ID_PATTERN, MAX_AUDIO_BYTES, MAX_FRAMES, ProjectAnimation, new_id
from .model import MAX_SIZE, PixelDocument
from .project import Project, utc_timestamp

FORMAT_ID = "5graft-project"
SCHEMA_VERSION = 6
MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 1_000_000
MAX_PNG_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 4 * 1024 * 1024 * 1024


class ProjectError(ValueError):
    """Base class for a project error suitable for display to a user."""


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
    if not isinstance(value, str) or not value or "\\" in value:
        raise ProjectFormatError("The project contains an invalid archive path.")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or "\x00" in value:
        raise ProjectFormatError("The project contains an unsafe archive path.")
    return value


def _required_int(data: dict[str, object], key: str, minimum: int, maximum: int) -> int:
    value = data.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise ProjectFormatError(f"Manifest field '{key}' must be an integer from {minimum} to {maximum}.")
    return value


def _required_name(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 255:
        raise ProjectFormatError(f"Manifest field '{key}' must be a non-empty name up to 255 characters.")
    return value.strip()


def _decode_rgba_png(payload: bytes, width: int, height: int, label: str) -> PixelDocument:
    if len(payload) < 29 or payload[:8] != b"\x89PNG\r\n\x1a\n" or payload[12:16] != b"IHDR":
        raise ProjectFormatError(f"{label} is not a valid PNG image.")
    png_width, png_height = struct.unpack(">II", payload[16:24])
    if (png_width, png_height) != (width, height):
        raise ProjectFormatError(f"{label} does not match its declared dimensions.")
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
    if len(pixels) != width * height * 4:
        raise ProjectFormatError(f"{label} has an invalid pixel payload.")
    return PixelDocument(width, height, pixels)


def _validate_manifest(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ProjectFormatError("The project manifest must be a JSON object.")
    if value.get("format") != FORMAT_ID:
        raise ProjectFormatError("This is not a 5graft project file.")
    version = value.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProjectFormatError("The project schema version is missing or invalid.")
    if version != SCHEMA_VERSION:
        qualifier = "newer " if version > SCHEMA_VERSION else ""
        raise ProjectFormatError(f"This project uses an unsupported {qualifier}schema version ({version}).")
    _required_name(value, "name")
    if "animations" in value or "active_animation_id" in value:
        raise ProjectFormatError("A project must contain exactly one animation")
    return value


def _object_without_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = {}
    for key, item in pairs:
        if key in value:
            raise ProjectFormatError(f"Duplicate manifest field: {key}")
        value[key] = item
    return value


def load_project(path: str | Path) -> Project:
    source = Path(path)
    project_name = _project_name_from_path(source, ProjectFormatError)
    try:
        with zipfile.ZipFile(source, "r") as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_FRAMES + 2:
                raise ProjectFormatError("The project archive contains an unreasonable number of entries.")
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)):
                raise ProjectFormatError("The project archive contains duplicate member paths.")
            for entry in entries:
                _member_path(entry.filename)
                if entry.is_dir():
                    raise ProjectFormatError("The project archive must not contain directory entries.")
                limit = (MAX_MANIFEST_BYTES if entry.filename == MANIFEST_NAME else
                         MAX_AUDIO_BYTES if entry.filename.startswith("audio/") else MAX_PNG_BYTES)
                if entry.file_size < 0 or entry.file_size > limit:
                    raise ProjectFormatError(f"Archive member '{entry.filename}' is too large.")
            if sum(entry.file_size for entry in entries) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ProjectFormatError("The project archive is too large.")
            if MANIFEST_NAME not in names:
                raise ProjectFormatError("The project archive is missing manifest.json.")
            manifest_bytes = archive.read(MANIFEST_NAME)
            if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                raise ProjectFormatError("The project manifest is too large.")
            try:
                manifest_value = json.loads(manifest_bytes.decode("utf-8"),
                                            object_pairs_hook=_object_without_duplicate_keys)
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
                raise ProjectFormatError(f"The project manifest is invalid JSON: {error}") from error
            manifest = _validate_manifest(manifest_value)
            animation, extra_members = _load_animation(archive, manifest, set(names), project_name)
            expected_members = {MANIFEST_NAME, *extra_members}
            if set(names) != expected_members:
                raise ProjectFormatError("The project archive contains unexpected files.")
            project = Project(project_name, animation,
                              manifest.get("created_at") if isinstance(manifest.get("created_at"), str) else None,
                              manifest.get("modified_at") if isinstance(manifest.get("modified_at"), str) else None,
                              initially_saved=True)
            return project
    except ProjectFormatError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError, TypeError, ValueError, KeyError) as error:
        raise ProjectFormatError(f"Could not open project: {error}") from error


def _load_animation(archive: zipfile.ZipFile, manifest: dict[str, object],
                    names: set[str], project_name: str) -> tuple[ProjectAnimation, set[str]]:
    value = manifest.get("animation")
    if not isinstance(value, dict):
        raise ProjectFormatError("A project must contain exactly one animation")
    if any(key in value for key in ("shots", "sources", "instances")):
        raise ProjectFormatError("Frame animations cannot contain sprite or shot data")
    width = _required_int(value, "width", 1, MAX_SIZE)
    height = _required_int(value, "height", 1, MAX_SIZE)
    frame_values = value.get("frames")
    if not isinstance(frame_values, list) or not 1 <= len(frame_values) <= MAX_FRAMES:
        raise ProjectFormatError("Animation must contain 1?4096 frames")
    if len(frame_values) * width * height * 4 > 512 * 1024 * 1024:
        raise ProjectFormatError("Animation frames exceed 512 MiB")
    members: set[str] = set()

    def read_member(path: object, expected: str) -> bytes:
        if _member_path(path) != expected or path in members or path not in names:
            raise ProjectFormatError(f"Missing, duplicate, or invalid animation member: {path}")
        members.add(path)
        return archive.read(path)

    frames = []
    for frame_value in frame_values:
        if not isinstance(frame_value, dict) or not isinstance(frame_value.get("id"), str):
            raise ProjectFormatError("Frame entry is invalid")
        frame_id = frame_value["id"]
        if not ID_PATTERN.fullmatch(frame_id):
            raise ProjectFormatError("Frame ID is invalid")
        payload = read_member(frame_value.get("path"), f"frames/{frame_id}.png")
        frames.append(Frame(frame_id, _decode_rgba_png(payload, width, height, f"Frame {frame_id}")))
    audio = None
    audio_value = value.get("audio")
    if audio_value is not None:
        if not isinstance(audio_value, dict) or not isinstance(audio_value.get("id"), str):
            raise ProjectFormatError("Audio entry is invalid")
        audio_id = audio_value["id"]
        if not ID_PATTERN.fullmatch(audio_id):
            raise ProjectFormatError("Audio ID is invalid")
        data = read_member(audio_value.get("path"), f"audio/{audio_id}.bin")
        if len(data) != _required_int(audio_value, "byte_length", 1, MAX_AUDIO_BYTES):
            raise ProjectFormatError("Audio byte length does not match manifest")
        audio = AudioClip(audio_id, audio_value.get("media_type"), data,
                          audio_value.get("start_tick", 0), audio_value.get("trim_ms", 0),
                          audio_value.get("volume", 100), audio_value.get("muted", False))
    animation = ProjectAnimation(new_id(), project_name, width, height,
                                 _required_int(value, "fps", 1, 120),
                                 _required_int(value, "loop", 0, 65535), frames, audio,
                                 value.get("active_frame_id"))
    return animation, members


def _png_bytes(document: PixelDocument) -> bytes:
    output = BytesIO()
    Image.frombytes("RGBA", (document.width, document.height), bytes(document.pixels)).save(output, "PNG")
    return output.getvalue()


def _manifest(project: Project, modified_at: str, project_name: str) -> dict[str, object]:
    animation = project.animation
    return {
        "format": FORMAT_ID,
        "schema_version": SCHEMA_VERSION,
        "name": project_name,
        "created_at": project.created_at,
        "modified_at": modified_at,
        "animation": {
            "width": animation.width, "height": animation.height,
            "fps": animation.fps, "loop": animation.loop,
            "active_frame_id": animation.active_frame_id,
            "frames": [{"id": frame.id, "path": f"frames/{frame.id}.png"}
                       for frame in animation.frames],
            "audio": (None if animation.audio is None else
                      {"id": animation.audio.id, "media_type": animation.audio.media_type,
                       "path": f"audio/{animation.audio.id}.bin",
                       "byte_length": len(animation.audio.data),
                       "start_tick": animation.audio.start_tick, "trim_ms": animation.audio.trim_ms,
                       "volume": animation.audio.volume, "muted": animation.audio.muted}),
        },
    }


def _validate_project_for_save(project: Project) -> None:
    try:
        project.animation.validate()
    except (AttributeError, ValueError) as error:
        raise ProjectSaveError(f"Invalid project animation: {error}") from error


def save_project(path: str | Path, project: Project) -> None:
    destination = Path(path)
    project_name = _project_name_from_path(destination, ProjectSaveError)
    _validate_project_for_save(project)
    if destination.parent and not destination.parent.exists():
        raise ProjectSaveError(f"Project folder does not exist: {destination.parent}")
    modified_at = utc_timestamp()
    temporary: str | None = None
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
            animation = project.animation
            for frame in animation.frames:
                archive.writestr(f"frames/{frame.id}.png", _png_bytes(frame.drawing))
            if animation.audio is not None:
                archive.writestr(f"audio/{animation.audio.id}.bin", animation.audio.data)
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
    project.animation.name = project_name
    project.modified_at = modified_at
    project.mark_saved()
