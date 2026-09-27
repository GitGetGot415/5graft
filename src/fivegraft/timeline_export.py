"""Stream the project composite and mixed audio without creating costume assets."""

from .animation import MAX_COSTUMES
from .animation_io import SpriteIoError, _save_apng_frames
from .media_io import MediaError, MAX_EXPORT_TICKS, _save_mp4_frames
from .project import TICKS_PER_SECOND, Project
from .runtime import ProjectEvaluator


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
    spans = (_visual_spans(project) if all(t.sprite.program.is_static for t in project.visual_tracks)
             else evaluated_spans(project, progress=progress))
    drawings = project.render_ticks(tick for tick, _ in spans)
    frames = ((drawing, length, TICKS_PER_SECOND) for drawing, (_, length) in zip(drawings, spans))
    _save_apng_frames(path, project.width, project.height, len(spans), frames,
                      loop=loop, progress=progress)


def evaluated_spans(project, *, sprite=None, duration=None, progress=None):
    """Sample execution boundaries, merging identical neighboring pixels, bounded to 4096 spans."""
    duration = project.duration_ticks if project is not None else duration
    evaluator = project.evaluator(fresh=True) if project is not None else ProjectEvaluator.for_sprite(sprite, duration)
    previous, starts = None, []
    cancel = (lambda: not progress(evaluator.state.tick, duration)) if progress else None
    from .model import PixelDocument
    for tick in evaluator.change_ticks(cancel=cancel):
        if project is not None and sprite is None:
            drawing = project.composite(tick, _evaluation=evaluator.evaluate(tick))
        else:
            state = evaluator.evaluate(tick).sprites[sprite.id]
            drawing = (sprite.costumes[sprite.costume_index(state.costume_id)].drawing if state.visible and state.costume_id else
                       PixelDocument(sprite.width, sprite.height))
        pixels = bytes(drawing.pixels)
        if previous != pixels:
            starts.append(tick)
            previous = pixels
            if len(starts) > MAX_COSTUMES:
                raise SpriteIoError("APNG export exceeds 4096 frame intervals")
    return split_spans([*starts, duration])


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
                            enlarge=enlarge, progress=progress, audio_tracks=project.sound_schedule())
