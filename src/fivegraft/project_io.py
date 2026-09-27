"""Validated, atomic schema 13 persistence for portable .5graft projects."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import struct
import tempfile
import zipfile

from PIL import Image, UnidentifiedImageError

from .animation import (AudioClip, Costume, ID_PATTERN, MAX_SPRITE_RGBA_BYTES, MAX_AUDIO_BYTES, MAX_COSTUMES,
                        MIN_POSITION, MAX_POSITION, Sprite)
from .model import MAX_SIZE, PixelDocument
from .code import Program, MAX_PROJECT_TICK, MAX_PROJECT_CODE_BYTES, node_inputs
from .values import definitions_from_payload
from .project import (SpriteTrack, AudioTrack, MAX_AUDIO_TRACKS, MAX_PROJECT_AUDIO_BYTES,
                      MAX_PROJECT_RGBA_BYTES, MAX_START_TICK, MAX_VISUAL_TRACKS, Project,
                      utc_timestamp)

FORMAT_ID = "5graft-project"
SCHEMA_VERSION = 13
MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 16_000_000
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


def _fields(value, expected):
    if type(value) is not dict or set(value) != set(expected):
        raise ProjectFormatError(f"Invalid manifest fields for schema {SCHEMA_VERSION}: expected {sorted(expected)}.")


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
        raise ProjectFormatError(f"{label} does not match sprite dimensions.")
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
    _fields(value, ("format", "schema_version", "name", "created_at", "modified_at", "stage",
                    "active_visual_track_id", "playhead_tick", "duration_ticks", "timeline_order", "visual_tracks", "audio_tracks",
                    "definitions", "execution_order", "random_seed"))
    _required_int(value, "duration_ticks", 1, MAX_PROJECT_TICK)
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
            if not entries or len(entries) > MAX_VISUAL_TRACKS * MAX_COSTUMES + MAX_AUDIO_TRACKS + 1:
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
            definitions = definitions_from_payload(manifest["definitions"], messages=True)
            random_seed = _required_int(manifest, "random_seed", 0, 2 ** 63 - 1)
            stage = manifest.get("stage")
            if not isinstance(stage, dict):
                raise ProjectFormatError("Project stage is missing.")
            _fields(stage, ("width", "height"))
            width = _required_int(stage, "width", 1, MAX_SIZE)
            height = _required_int(stage, "height", 1, MAX_SIZE)
            visual_data = manifest.get("visual_tracks")
            audio_data = manifest.get("audio_tracks")
            if not isinstance(visual_data, list) or not 1 <= len(visual_data) <= MAX_VISUAL_TRACKS:
                raise ProjectFormatError("Project needs 1–64 visual tracks.")
            if not isinstance(audio_data, list) or len(audio_data) > MAX_AUDIO_TRACKS:
                raise ProjectFormatError("Project exceeds the 64 audio track limit.")
            ids = {d.id for d in definitions}
            members = {MANIFEST_NAME}
            costume_specs = []
            audio_specs = []
            rgba_size = audio_size = 0
            programs = {}
            code_size = 0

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
                _fields(row, ("id", "sprite_id", "name", "enabled", "width", "height", "x", "y", "program", "costumes", "active_costume_id"))
                claim_id(_required_id(row, "sprite_id"))
                _required_id(row, "active_costume_id")
                row_width = _required_int(row, "width", 1, MAX_SIZE)
                row_height = _required_int(row, "height", 1, MAX_SIZE)
                _required_int(row, "x", MIN_POSITION, MAX_POSITION)
                _required_int(row, "y", MIN_POSITION, MAX_POSITION)
                program = Program.from_payload(row.get("program"))
                code_size += program.byte_size()
                if code_size > MAX_PROJECT_CODE_BYTES:
                    raise ProjectFormatError("Project code exceeds the manifest code limit")
                programs[row["sprite_id"]] = program
                scope = {d.id: d.kind for d in [*definitions, *program.definitions]}
                for stack in program.stacks:
                    if stack.event and stack.event.message_id is not None and scope.get(stack.event.message_id) != "message":
                        raise ProjectFormatError("Receiver references a missing message")
                for node in program.nodes():
                    for name, ref in node_inputs(node).items():
                        expected = {"variable_id": "variable", "list_id": "list", "message_id": "message"}.get(name)
                        if expected and (not isinstance(ref, str) or scope.get(ref) != expected):
                            raise ProjectFormatError(f"Block references a missing {expected} in this scope")
                for code_id in program.ids():
                    claim_id(code_id)
                costumes = row.get("costumes")
                if not isinstance(costumes, list) or not 1 <= len(costumes) <= MAX_COSTUMES:
                    raise ProjectFormatError("Visual track needs 1–4096 costumes.")
                row_size = len(costumes) * row_width * row_height * 4
                if row_size > MAX_SPRITE_RGBA_BYTES:
                    raise ProjectFormatError("Sprite RGBA costumes exceed 512 MiB.")
                rgba_size += row_size
                if rgba_size > MAX_PROJECT_RGBA_BYTES:
                    raise ProjectFormatError("Project RGBA costumes exceed 512 MiB.")
                for costume in costumes:
                    if not isinstance(costume, dict):
                        raise ProjectFormatError("Costume entry is invalid.")
                    costume_id = _required_id(costume, "id")
                    _fields(costume, ("id", "name", "path"))
                    _required_name(costume, "name")
                    claim_id(costume_id)
                    member = costume.get("path")
                    claim_path(member, f"tracks/{track_id}/costumes/{costume_id}.png")
                program.validate({c["id"] for c in costumes})
                costume_specs.append(row)
            for row in audio_data:
                _fields(row, ("id", "name", "enabled", "start_tick", "clip_id", "media_type", "path",
                              "byte_length", "duration_ms", "trim_ms", "volume"))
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
            execution_order = manifest["execution_order"]
            if (type(execution_order) is not list or len(execution_order) != len(programs)
                    or any(type(ref) is not str for ref in execution_order) or set(execution_order) != set(programs)):
                raise ProjectFormatError("Invalid project execution order")
            visual_tracks = []
            for row in costume_specs:
                costumes = [Costume(costume["id"], _decode_rgba_png(archive.read(costume["path"]), row["width"], row["height"],
                                                               f"Costume {costume['id']}"), costume["name"])
                          for costume in row["costumes"]]
                sprite = Sprite(row["sprite_id"], row["name"], row["width"], row["height"],
                                             costumes, row["active_costume_id"], x=row["x"], y=row["y"],
                                             program=programs[row["sprite_id"]])
                visual_tracks.append(SpriteTrack(row["id"], row["name"], sprite,
                                                    enabled=row["enabled"]))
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
            selected = next((track for track in visual_tracks if track.id == active_id), None)
            if selected is None:
                raise ProjectFormatError("Active track or costume reference is invalid.")
            timeline_order = manifest.get("timeline_order")
            if "timeline_order" in manifest and not isinstance(timeline_order, list):
                raise ProjectFormatError("Timeline order must be a list.")
            project = Project(project_name, width, height, visual_tracks, audio_tracks, active_id,
                              _required_int(manifest, "playhead_tick", 0,
                                            MAX_PROJECT_TICK),
                              manifest.get("created_at"), manifest.get("modified_at"),
                              initially_saved=True, timeline_order=timeline_order,
                              duration_ticks=manifest["duration_ticks"],
                              definitions=definitions, execution_order=execution_order, random_seed=random_seed)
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
        "playhead_tick": project.playhead_tick,
        "duration_ticks": project.duration_ticks,
        "timeline_order": project.timeline_order,
        "execution_order": project.execution_order,
        "random_seed": project.random_seed,
        "definitions": [d.payload() for d in project.definitions],
        "visual_tracks": [
            {"id": track.id, "sprite_id": track.sprite.id, "name": track.name,
             "enabled": track.enabled, "active_costume_id": track.sprite.active_costume_id,
             "width": track.sprite.width, "height": track.sprite.height,
             "x": track.sprite.x, "y": track.sprite.y,
             "program": track.sprite.program.payload(),
             "costumes": [{"id": costume.id, "path": f"tracks/{track.id}/costumes/{costume.id}.png",
                         "name": costume.name}
                        for costume in track.sprite.costumes]}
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
                                        ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
            if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                raise ProjectSaveError("Project manifest exceeds the 16 MiB limit")
            archive.writestr(MANIFEST_NAME, manifest_bytes)
            total_size = len(manifest_bytes)
            for track in project.visual_tracks:
                for costume in track.sprite.costumes:
                    payload = _png_bytes(costume.drawing)
                    if len(payload) > MAX_PNG_BYTES:
                        raise ProjectSaveError("Costume PNG exceeds the 128 MiB member limit")
                    total_size += len(payload)
                    archive.writestr(f"tracks/{track.id}/costumes/{costume.id}.png", payload)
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
