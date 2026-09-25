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

from .animation import AudioClip, Frame, MAX_ANIMATIONS, MAX_AUDIO_BYTES, MAX_FRAMES, ProjectAnimation, new_id
from .legacy_animation import (Keyframe, MAX_INSTANCES, MAX_SHOTS, MAX_SOURCES,
                               ProjectAnimation as LegacyAnimation, PropertyTrack, Shot,
                               SpriteInstance, SpriteSource)
from .model import MAX_SIZE, PixelDocument
from .project import (IMAGE_ID_PATTERN, MAX_IMAGES, MAX_PROJECT_ANIMATION_RGBA_BYTES,
                      Project, ProjectImage, animation_artwork_bytes, utc_timestamp)

FORMAT_ID = "5graft-project"
SCHEMA_VERSION = 4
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


def _validate_manifest(value: object) -> tuple[dict[str, object], list[dict[str, object]]]:
    if not isinstance(value, dict):
        raise ProjectFormatError("The project manifest must be a JSON object.")
    if value.get("format") != FORMAT_ID:
        raise ProjectFormatError("This is not a 5graft project file.")
    version = value.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProjectFormatError("The project schema version is missing or invalid.")
    if version not in (1, 2, 3, SCHEMA_VERSION):
        qualifier = "newer " if version > SCHEMA_VERSION else ""
        raise ProjectFormatError(f"This project uses an unsupported {qualifier}schema version ({version}).")
    _required_name(value, "name")
    if version == 1:
        _required_int(value, "width", 1, MAX_SIZE)
        _required_int(value, "height", 1, MAX_SIZE)
    images = value.get("images")
    if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES:
        raise ProjectFormatError(f"A project must contain from 1 to {MAX_IMAGES} images.")
    if not all(isinstance(item, dict) for item in images):
        raise ProjectFormatError("Every manifest image entry must be an object.")
    return value, images  # type: ignore[return-value]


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
            if not entries or len(entries) > MAX_IMAGES + MAX_ANIMATIONS * (MAX_FRAMES + MAX_SOURCES + 2) + 1:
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
            manifest, image_entries = _validate_manifest(manifest_value)
            legacy_size = None
            if manifest["schema_version"] == 1:
                legacy_size = (_required_int(manifest, "width", 1, MAX_SIZE),
                               _required_int(manifest, "height", 1, MAX_SIZE))
            image_ids: set[str] = set()
            image_paths: set[str] = set()
            images: list[ProjectImage] = []
            for index, entry in enumerate(image_entries, 1):
                image_id = entry.get("id")
                if not isinstance(image_id, str) or not IMAGE_ID_PATTERN.fullmatch(image_id):
                    raise ProjectFormatError(f"Image {index} has an invalid ID.")
                if image_id in image_ids:
                    raise ProjectFormatError("The project contains duplicate image IDs.")
                image_ids.add(image_id)
                name = _required_name(entry, "name")
                visible = entry.get("visible")
                if not isinstance(visible, bool):
                    raise ProjectFormatError(f"Image '{name}' has invalid visibility.")
                image_path = _member_path(entry.get("path"))
                expected_path = f"images/{image_id}.png"
                if image_path != expected_path:
                    raise ProjectFormatError(f"Image '{name}' uses an unexpected archive path.")
                if image_path in image_paths:
                    raise ProjectFormatError("The project contains duplicate image paths.")
                image_paths.add(image_path)
                if image_path not in names:
                    raise ProjectFormatError(f"The project is missing image data for '{name}'.")
                payload = archive.read(image_path)
                width, height = legacy_size or (_required_int(entry, "width", 1, MAX_SIZE),
                                                _required_int(entry, "height", 1, MAX_SIZE))
                document = _decode_rgba_png(payload, width, height, f"Image '{name}'")
                images.append(ProjectImage(image_id, name, visible, document))
            animations: list[ProjectAnimation] = []
            extra_members: set[str] = set()
            if manifest["schema_version"] == 3:
                animations, extra_members = _load_legacy_animations(
                    archive, manifest, image_ids, set(names), images)
            elif manifest["schema_version"] == SCHEMA_VERSION:
                animations, extra_members = _load_frames(archive, manifest, set(names))
            expected_members = {MANIFEST_NAME, *image_paths, *extra_members}
            if set(names) != expected_members:
                raise ProjectFormatError("The project archive contains unexpected files.")
            active_id = manifest.get("active_image_id")
            if not isinstance(active_id, str) or active_id not in image_ids:
                raise ProjectFormatError("The active image ID does not identify a project image.")
            active_document = next(image.document for image in images if image.id == active_id)
            project = Project(project_name, active_document.width,
                              active_document.height, images, active_id,
                              manifest.get("created_at") if isinstance(manifest.get("created_at"), str) else None,
                              manifest.get("modified_at") if isinstance(manifest.get("modified_at"), str) else None,
                              initially_saved=True, animations=animations,
                              active_animation_id=manifest.get("active_animation_id"))
            return project
    except ProjectFormatError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError, TypeError, ValueError, KeyError) as error:
        raise ProjectFormatError(f"Could not open project: {error}") from error


def _load_legacy_animations(archive: zipfile.ZipFile, manifest: dict[str, object],
                            image_ids: set[str], names: set[str],
                            images: list[ProjectImage]) -> tuple[list[ProjectAnimation], set[str]]:
    values = manifest.get("animations", [])
    if not isinstance(values, list) or len(values) > MAX_ANIMATIONS:
        raise ProjectFormatError("Animation list exceeds the limit of 32")
    declared_artwork = 0
    for item in values:
        if not isinstance(item, dict):
            raise ProjectFormatError("Animation entry must be an object")
        width = _required_int(item, "width", 1, MAX_SIZE)
        height = _required_int(item, "height", 1, MAX_SIZE)
        shots = item.get("shots")
        sources = item.get("sources", [])
        if not isinstance(shots, list) or not 1 <= len(shots) <= MAX_SHOTS or not isinstance(sources, list):
            raise ProjectFormatError("Animation shot or source list is invalid")
        artwork = len(shots) * width * height * 4
        for source in sources:
            if not isinstance(source, dict):
                raise ProjectFormatError("Source entry is invalid")
            if source.get("image_id") is None:
                artwork += (_required_int(source, "width", 1, MAX_SIZE) *
                            _required_int(source, "height", 1, MAX_SIZE) * 4)
        if artwork > 512 * 1024 * 1024:
            raise ProjectFormatError("Animation artwork exceeds 512 MiB")
        declared_artwork += artwork
    if declared_artwork > MAX_PROJECT_ANIMATION_RGBA_BYTES:
        raise ProjectFormatError("Project animation artwork exceeds 1 GiB")
    result: list[LegacyAnimation] = []
    members: set[str] = set()
    for item in values:
        if not isinstance(item, dict):
            raise ProjectFormatError("Animation entry must be an object")
        animation_id = item.get("id")
        if not isinstance(animation_id, str) or not IMAGE_ID_PATTERN.fullmatch(animation_id):
            raise ProjectFormatError("Animation ID is invalid")
        width = _required_int(item, "width", 1, MAX_SIZE)
        height = _required_int(item, "height", 1, MAX_SIZE)
        shot_values = item.get("shots")
        source_values = item.get("sources", [])
        instance_values = item.get("instances", [])
        if not isinstance(shot_values, list) or not 1 <= len(shot_values) <= MAX_SHOTS:
            raise ProjectFormatError("Animation must contain 1–256 shots")
        if not isinstance(source_values, list) or len(source_values) > MAX_SOURCES:
            raise ProjectFormatError("Animation source limit exceeded")
        if not isinstance(instance_values, list) or len(instance_values) > MAX_INSTANCES:
            raise ProjectFormatError("Animation instance limit exceeded")

        def read_member(path: str, expected: str) -> bytes:
            if _member_path(path) != expected or path in members or path not in names:
                raise ProjectFormatError(f"Missing, duplicate, or invalid animation member: {path}")
            members.add(path)
            return archive.read(path)

        shots = []
        for value in shot_values:
            if not isinstance(value, dict) or not isinstance(value.get("id"), str):
                raise ProjectFormatError("Shot entry is invalid")
            shot_id = value["id"]
            path = value.get("path")
            payload = read_member(path, f"animations/{animation_id}/shots/{shot_id}.png")
            shots.append(Shot(shot_id, _decode_rgba_png(payload, width, height, f"Shot {shot_id}"),
                              _required_int(value, "hold_ticks", 1, 4096)))
        sources = []
        for value in source_values:
            if not isinstance(value, dict) or not isinstance(value.get("id"), str):
                raise ProjectFormatError("Source entry is invalid")
            source_id = value["id"]
            linked_id = value.get("image_id")
            if linked_id is not None:
                if linked_id not in image_ids or "path" in value:
                    raise ProjectFormatError("Linked sprite source is invalid")
                sources.append(SpriteSource(source_id, _required_name(value, "name"), linked_id))
            else:
                sw = _required_int(value, "width", 1, MAX_SIZE)
                sh = _required_int(value, "height", 1, MAX_SIZE)
                path = value.get("path")
                payload = read_member(path, f"animations/{animation_id}/sources/{source_id}.png")
                sources.append(SpriteSource(source_id, _required_name(value, "name"),
                                            document=_decode_rgba_png(payload, sw, sh, f"Source {source_id}")))
        instances = []
        for value in instance_values:
            if not isinstance(value, dict):
                raise ProjectFormatError("Instance entry is invalid")
            track_values = value.get("tracks", {})
            if not isinstance(track_values, dict):
                raise ProjectFormatError("Instance tracks are invalid")
            tracks = {}
            for property_name, keys in track_values.items():
                if not isinstance(keys, list):
                    raise ProjectFormatError("Keyframes must be a list")
                tracks[property_name] = PropertyTrack(property_name, [
                    Keyframe(_required_int(key, "tick", 0, 32767), key.get("value"), key.get("easing", "linear"))
                    for key in keys if isinstance(key, dict)])
                if len(tracks[property_name].keyframes) != len(keys):
                    raise ProjectFormatError("Invalid keyframe entry")
            instances.append(SpriteInstance(
                id=value.get("id"), source_id=value.get("source_id"),
                first_tick=value.get("first_tick", 0), last_tick=value.get("last_tick"),
                x=value.get("x", 0), y=value.get("y", 0),
                pivot_x=value.get("pivot_x", 0), pivot_y=value.get("pivot_y", 0),
                scale=value.get("scale", 1), rotation=value.get("rotation", 0),
                flip_x=value.get("flip_x", False), flip_y=value.get("flip_y", False),
                opacity=value.get("opacity", 255), visible=value.get("visible", True),
                layer=value.get("layer", 0), tracks=tracks))
        audio = None
        audio_value = item.get("audio")
        if audio_value is not None:
            if not isinstance(audio_value, dict) or not isinstance(audio_value.get("id"), str):
                raise ProjectFormatError("Audio entry is invalid")
            audio_id = audio_value["id"]
            path = audio_value.get("path")
            data = read_member(path, f"audio/{animation_id}/{audio_id}.bin")
            if len(data) != _required_int(audio_value, "byte_length", 1, MAX_AUDIO_BYTES):
                raise ProjectFormatError("Audio byte length does not match manifest")
            audio = AudioClip(audio_id, audio_value.get("media_type"), data,
                              audio_value.get("start_tick", 0), audio_value.get("trim_ms", 0),
                              audio_value.get("volume", 100), audio_value.get("muted", False))
        result.append(LegacyAnimation(animation_id, _required_name(item, "name"), width, height,
                                      _required_int(item, "fps", 1, 120),
                                      _required_int(item, "loop", 0, 65535), shots, sources,
                                      instances, audio, item.get("active_shot_id")))
        result[-1].validate(image_ids)
    ids = [item.id for item in result]
    if len(ids) != len(set(ids)):
        raise ProjectFormatError("Duplicate animation IDs")
    active = manifest.get("active_animation_id")
    if active is not None and active not in ids:
        raise ProjectFormatError("Active animation ID is invalid")
    image_lookup = {image.id: image for image in images}

    class LegacyImages:
        def image_by_id(self, image_id: str) -> ProjectImage:
            return image_lookup[image_id]

    converted: list[ProjectAnimation] = []
    for old in result:
        if old.total_ticks > MAX_FRAMES or old.total_ticks * old.width * old.height * 4 > 512 * 1024 * 1024:
            raise ProjectFormatError(
                "This older animation has too many rendered frames to convert (limit: 4096 frames or 512 MiB).")
        active_index = old.shot_start(old.active_shot_id)
        frames = [Frame(new_id(), old.render(LegacyImages(), tick)) for tick in range(old.total_ticks)]
        converted.append(ProjectAnimation(old.id, old.name, old.width, old.height,
                                          old.fps, old.loop, frames, old.audio,
                                          frames[active_index].id))
    if sum(animation_artwork_bytes(item) for item in converted) > MAX_PROJECT_ANIMATION_RGBA_BYTES:
        raise ProjectFormatError("Converted project frames exceed 1 GiB")
    return converted, members


def _load_frames(archive: zipfile.ZipFile, manifest: dict[str, object],
                 names: set[str]) -> tuple[list[ProjectAnimation], set[str]]:
    values = manifest.get("animations", [])
    if not isinstance(values, list) or len(values) > MAX_ANIMATIONS:
        raise ProjectFormatError("Animation list exceeds the limit of 32")
    declared_bytes = 0
    for item in values:
        if not isinstance(item, dict):
            raise ProjectFormatError("Animation entry must be an object")
        width = _required_int(item, "width", 1, MAX_SIZE)
        height = _required_int(item, "height", 1, MAX_SIZE)
        frames = item.get("frames")
        if not isinstance(frames, list) or not 1 <= len(frames) <= MAX_FRAMES:
            raise ProjectFormatError("Animation must contain 1–4096 frames")
        artwork = len(frames) * width * height * 4
        if artwork > 512 * 1024 * 1024:
            raise ProjectFormatError("Animation frames exceed 512 MiB")
        declared_bytes += artwork
    if declared_bytes > MAX_PROJECT_ANIMATION_RGBA_BYTES:
        raise ProjectFormatError("Project animation frames exceed 1 GiB")

    result: list[ProjectAnimation] = []
    members: set[str] = set()

    def read_member(path: object, expected: str) -> bytes:
        if _member_path(path) != expected or path in members or path not in names:
            raise ProjectFormatError(f"Missing, duplicate, or invalid animation member: {path}")
        members.add(path)
        return archive.read(path)

    for item in values:
        animation_id = item.get("id")
        if not isinstance(animation_id, str) or not IMAGE_ID_PATTERN.fullmatch(animation_id):
            raise ProjectFormatError("Animation ID is invalid")
        if any(key in item for key in ("shots", "sources", "instances")):
            raise ProjectFormatError("Frame animations cannot contain sprite or shot data")
        width = _required_int(item, "width", 1, MAX_SIZE)
        height = _required_int(item, "height", 1, MAX_SIZE)
        frames = []
        for value in item["frames"]:
            if not isinstance(value, dict) or not isinstance(value.get("id"), str):
                raise ProjectFormatError("Frame entry is invalid")
            frame_id = value["id"]
            payload = read_member(value.get("path"), f"animations/{animation_id}/frames/{frame_id}.png")
            frames.append(Frame(frame_id, _decode_rgba_png(payload, width, height, f"Frame {frame_id}")))
        audio = None
        audio_value = item.get("audio")
        if audio_value is not None:
            if not isinstance(audio_value, dict) or not isinstance(audio_value.get("id"), str):
                raise ProjectFormatError("Audio entry is invalid")
            audio_id = audio_value["id"]
            data = read_member(audio_value.get("path"), f"audio/{animation_id}/{audio_id}.bin")
            if len(data) != _required_int(audio_value, "byte_length", 1, MAX_AUDIO_BYTES):
                raise ProjectFormatError("Audio byte length does not match manifest")
            audio = AudioClip(audio_id, audio_value.get("media_type"), data,
                              audio_value.get("start_tick", 0), audio_value.get("trim_ms", 0),
                              audio_value.get("volume", 100), audio_value.get("muted", False))
        result.append(ProjectAnimation(animation_id, _required_name(item, "name"), width, height,
                                       _required_int(item, "fps", 1, 120),
                                       _required_int(item, "loop", 0, 65535), frames, audio,
                                       item.get("active_frame_id")))
    ids = [item.id for item in result]
    if len(ids) != len(set(ids)):
        raise ProjectFormatError("Duplicate animation IDs")
    active = manifest.get("active_animation_id")
    if active is not None and active not in ids:
        raise ProjectFormatError("Active animation ID is invalid")
    return result, members


def _png_bytes(document: PixelDocument) -> bytes:
    output = BytesIO()
    Image.frombytes("RGBA", (document.width, document.height), bytes(document.pixels)).save(output, "PNG")
    return output.getvalue()


def _manifest(project: Project, modified_at: str, project_name: str) -> dict[str, object]:
    return {
        "format": FORMAT_ID,
        "schema_version": SCHEMA_VERSION,
        "name": project_name,
        "active_image_id": project.active_image_id,
        "active_animation_id": project.active_animation_id,
        "created_at": project.created_at,
        "modified_at": modified_at,
        "images": [
            {"id": image.id, "name": image.name, "visible": image.visible,
             "width": image.document.width, "height": image.document.height,
             "path": f"images/{image.id}.png"}
            for image in project.images
        ],
        "animations": [
            {"id": animation.id, "name": animation.name,
             "width": animation.width, "height": animation.height,
             "fps": animation.fps, "loop": animation.loop,
             "active_frame_id": animation.active_frame_id,
             "frames": [{"id": frame.id,
                         "path": f"animations/{animation.id}/frames/{frame.id}.png"}
                        for frame in animation.frames],
             "audio": (None if animation.audio is None else
                       {"id": animation.audio.id, "media_type": animation.audio.media_type,
                        "path": f"audio/{animation.id}/{animation.audio.id}.bin",
                        "byte_length": len(animation.audio.data),
                        "start_tick": animation.audio.start_tick, "trim_ms": animation.audio.trim_ms,
                        "volume": animation.audio.volume, "muted": animation.audio.muted})}
            for animation in project.animations
        ],
    }


def _validate_project_for_save(project: Project) -> None:
    if not 1 <= len(project.images) <= MAX_IMAGES:
        raise ProjectSaveError(f"A project must contain from 1 to {MAX_IMAGES} images.")
    ids: set[str] = set()
    for image in project.images:
        if not IMAGE_ID_PATTERN.fullmatch(image.id) or image.id in ids:
            raise ProjectSaveError("Every image must have a unique, valid ID.")
        ids.add(image.id)
        try:
            PixelDocument._validate_size(image.document.width, image.document.height)
        except ValueError as error:
            raise ProjectSaveError(str(error)) from error
        if len(image.document.pixels) != image.document.width * image.document.height * 4:
            raise ProjectSaveError(f"Image '{image.name}' has an invalid RGBA pixel payload.")
    if project.active_image_id not in ids:
        raise ProjectSaveError("The active image ID does not identify a project image.")
    if len(project.animations) > MAX_ANIMATIONS or len({item.id for item in project.animations}) != len(project.animations):
        raise ProjectSaveError("Animation limit or ID validation failed")
    if project.active_animation_id is not None and project.active_animation_id not in {item.id for item in project.animations}:
        raise ProjectSaveError("Active animation is missing")
    for animation in project.animations:
        try:
            animation.validate()
        except ValueError as error:
            raise ProjectSaveError(str(error)) from error
    if sum(animation_artwork_bytes(item) for item in project.animations) > MAX_PROJECT_ANIMATION_RGBA_BYTES:
        raise ProjectSaveError("Project animations exceed 1 GiB of RGBA artwork")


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
            for image in project.images:
                archive.writestr(f"images/{image.id}.png", _png_bytes(image.document))
            for animation in project.animations:
                for frame in animation.frames:
                    archive.writestr(f"animations/{animation.id}/frames/{frame.id}.png",
                                     _png_bytes(frame.drawing))
                if animation.audio is not None:
                    archive.writestr(f"audio/{animation.id}/{animation.audio.id}.bin",
                                     animation.audio.data)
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
