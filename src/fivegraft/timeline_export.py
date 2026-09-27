"""Stream the project composite and mixed audio without creating costume assets."""

from .animation import MAX_COSTUMES
from .animation_io import SpriteIoError, _save_apng_frames
from .media_io import MediaError, MAX_EXPORT_TICKS, _save_mp4_frames
from .project import TICKS_PER_SECOND, Project


def _visual_spans(project: Project) -> list[tuple[int, int]]:
    """Return visible-frame boundaries on the same integer clock as playback."""
    return split_spans(project.visual_boundaries())


def split_spans(ordered):
    spans = []
    for start, end in zip(ordered, ordered[1:]):
        # APNG delay numerators are unsigned 16-bit values.
        while start < end:
            length = min(end - start, 65535)
            spans.append((start, length))
            if len(spans) > MAX_COSTUMES:
                raise SpriteIoError("Timeline APNG export exceeds 4096 frame intervals")
            start += length
    return spans


def save_timeline_apng(path, project: Project, *, loop: int = 1, progress=None) -> None:
    spans = _visual_spans(project)
    drawings = project.render_ticks(tick for tick, _ in spans)
    frames = ((drawing, length, TICKS_PER_SECOND) for drawing, (_, length) in zip(drawings, spans))
    _save_apng_frames(path, project.width, project.height, len(spans), frames,
                      loop=loop, progress=progress)


def timeline_mp4_frame_count(project: Project) -> int:
    count = project.duration_ticks
    if not 1 <= count <= MAX_EXPORT_TICKS:
        raise MediaError("Timeline MP4 export is limited to one hour (432000 ticks)")
    return count


def save_timeline_mp4(path, project: Project, *,
                       background=(255, 255, 255), enlarge: int = 1, progress=None):
    count = timeline_mp4_frame_count(project)
    frames = project.render_ticks(range(count))
    return _save_mp4_frames(path, project.width, project.height, TICKS_PER_SECOND, count, frames,
                            project.duration_ticks / TICKS_PER_SECOND, background=background,
                            enlarge=enlarge, progress=progress, audio_tracks=project.audio_tracks)
