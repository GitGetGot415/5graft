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

from .model import MAX_SIZE, PixelDocument
from .project import IMAGE_ID_PATTERN, MAX_IMAGES, Project, ProjectImage, utc_timestamp

FORMAT_ID = "5graft-project"
SCHEMA_VERSION = 2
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


def _member_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ProjectFormatError("The project contains an invalid archive path.")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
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
    if version not in (1, SCHEMA_VERSION):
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


def load_project(path: str | Path) -> Project:
    source = Path(path)
    try:
        with zipfile.ZipFile(source, "r") as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_IMAGES + 1:
                raise ProjectFormatError("The project archive contains an unreasonable number of entries.")
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)):
                raise ProjectFormatError("The project archive contains duplicate member paths.")
            for entry in entries:
                _member_path(entry.filename)
                if entry.is_dir():
                    raise ProjectFormatError("The project archive must not contain directory entries.")
                if entry.file_size < 0 or entry.file_size > (MAX_MANIFEST_BYTES if entry.filename == MANIFEST_NAME
                                                             else MAX_PNG_BYTES):
                    raise ProjectFormatError(f"Archive member '{entry.filename}' is too large.")
            if sum(entry.file_size for entry in entries) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ProjectFormatError("The project archive is too large.")
            if MANIFEST_NAME not in names:
                raise ProjectFormatError("The project archive is missing manifest.json.")
            manifest_bytes = archive.read(MANIFEST_NAME)
            if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                raise ProjectFormatError("The project manifest is too large.")
            try:
                manifest_value = json.loads(manifest_bytes.decode("utf-8"))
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
            expected_members = {MANIFEST_NAME, *image_paths}
            if set(names) != expected_members:
                raise ProjectFormatError("The project archive contains unexpected files.")
            active_id = manifest.get("active_image_id")
            if not isinstance(active_id, str) or active_id not in image_ids:
                raise ProjectFormatError("The active image ID does not identify a project image.")
            active_document = next(image.document for image in images if image.id == active_id)
            project = Project(_required_name(manifest, "name"), active_document.width,
                              active_document.height, images, active_id,
                              manifest.get("created_at") if isinstance(manifest.get("created_at"), str) else None,
                              manifest.get("modified_at") if isinstance(manifest.get("modified_at"), str) else None,
                              initially_saved=True)
            return project
    except ProjectFormatError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError) as error:
        raise ProjectFormatError(f"Could not open project: {error}") from error


def _png_bytes(document: PixelDocument) -> bytes:
    output = BytesIO()
    Image.frombytes("RGBA", (document.width, document.height), bytes(document.pixels)).save(output, "PNG")
    return output.getvalue()


def _manifest(project: Project, modified_at: str) -> dict[str, object]:
    return {
        "format": FORMAT_ID,
        "schema_version": SCHEMA_VERSION,
        "name": project.name,
        "active_image_id": project.active_image_id,
        "created_at": project.created_at,
        "modified_at": modified_at,
        "images": [
            {"id": image.id, "name": image.name, "visible": image.visible,
             "width": image.document.width, "height": image.document.height,
             "path": f"images/{image.id}.png"}
            for image in project.images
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


def save_project(path: str | Path, project: Project) -> None:
    destination = Path(path)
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
            manifest_bytes = json.dumps(_manifest(project, modified_at), indent=2,
                                        ensure_ascii=False).encode("utf-8") + b"\n"
            archive.writestr(MANIFEST_NAME, manifest_bytes)
            for image in project.images:
                archive.writestr(f"images/{image.id}.png", _png_bytes(image.document))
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
    project.modified_at = modified_at
    project.mark_saved()
