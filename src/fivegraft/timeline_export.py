"""Stream the project composite and mixed audio without creating editable frames."""

from .animation import MAX_FRAMES
from .animation_io import AnimationIoError, _save_apng_frames
from .media_io import MediaError, _save_mp4_frames
from .project import CLOCK_FPS, Project


def _visual_spans(project: Project) -> list[tuple[int, int]]:
    """Return visible-frame boundaries on the same integer clock as playback."""
    duration = project.duration_ticks
    boundaries = {0, duration}
    for track in project.visual_tracks:
        if track.enabled:
            interval = 0
            boundaries.add(track.start_tick)
            for frame in track.animation.frames:
                interval += frame.duration_frames
                boundaries.add(track.start_tick + (interval * CLOCK_FPS + track.animation.fps - 1)
                               // track.animation.fps)
    ordered = sorted(boundaries)
    spans = []
    for start, end in zip(ordered, ordered[1:]):
        # APNG delay numerators are unsigned 16-bit values.
        while start < end:
            length = min(end - start, 65535)
            spans.append((start, length))
            if len(spans) > MAX_FRAMES:
                raise AnimationIoError("Timeline APNG export exceeds 4096 frame intervals")
            start += length
    return spans


def save_timeline_apng(path, project: Project, *, loop: int = 1, progress=None) -> None:
    spans = _visual_spans(project)
    frames = ((project.composite(tick), length, CLOCK_FPS) for tick, length in spans)
    _save_apng_frames(path, project.width, project.height, len(spans), frames,
                      loop=loop, progress=progress)


def timeline_mp4_frame_count(project: Project, fps: int) -> int:
    if type(fps) is not int or not 1 <= fps <= CLOCK_FPS:
        raise MediaError("Timeline export FPS must be 1–120")
    count = (project.duration_ticks * fps + CLOCK_FPS - 1) // CLOCK_FPS
    if not 1 <= count <= MAX_FRAMES:
        raise MediaError("Timeline MP4 export requires 1–4096 frames; choose a lower export FPS")
    return count


def save_timeline_mp4(path, project: Project, *, fps: int = CLOCK_FPS,
                       background=(255, 255, 255), enlarge: int = 1, progress=None):
    count = timeline_mp4_frame_count(project, fps)
    frames = (project.composite(index * CLOCK_FPS // fps) for index in range(count))
    return _save_mp4_frames(path, project.width, project.height, fps, count, frames,
                            project.duration_ticks / CLOCK_FPS, background=background,
                            enlarge=enlarge, progress=progress, audio_tracks=project.audio_tracks)
