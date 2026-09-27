"""Stream the project composite and mixed audio to MP4."""

from .media_io import MediaError, MAX_EXPORT_TICKS, _save_mp4_frames
from .project import TICKS_PER_SECOND, Project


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
