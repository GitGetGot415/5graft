import unittest

from fivegraft.animation import AudioClip, ProjectAnimation, new_id
from fivegraft.project import (AnimationTrack, AudioTrack, Project, frame_at_tick,
                               frame_start_tick)


class ProjectTests(unittest.TestCase):
    def test_audio_crossing_visual_rows_is_dirty_and_preserves_pixels(self):
        project = Project.create(width=1, height=1)
        project.active_document.set_pixel(0, 0, (1, 2, 3, 255))
        audio = AudioTrack(new_id(), "Sound", AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000))
        project.add_audio_track(audio)
        project.mark_saved()
        snapshot = project.snapshot()
        pixels = bytes(project.composite(0).pixels)
        self.assertTrue(project.move_track(audio.id, 0))
        self.assertTrue(project.dirty)
        self.assertEqual(bytes(project.composite(0).pixels), pixels)
        self.assertFalse(project.move_track(audio.id, 0))
        project.validate()
        project.restore(snapshot)
        self.assertFalse(project.dirty)
        project.remove_audio_track(audio.id)
        project.validate()
        self.assertEqual(project.timeline_order, [project.active_track.id])

    def test_tracks_composite_order_visibility_and_timing(self):
        project = Project.create("Layers", 1, 1, initially_saved=True)
        bottom = project.active_track
        bottom.animation.fps = 7
        bottom.animation.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        top_animation = ProjectAnimation(new_id(), "Top", 1, 1, fps=12)
        top_animation.active_frame.drawing.set_pixel(0, 0, (0, 0, 255, 128))
        top = AnimationTrack(new_id(), "Top", top_animation, start_tick=3)
        project.add_visual_track(top)
        self.assertEqual(project.composite(0).pixel(0, 0), (255, 0, 0, 255))
        self.assertEqual(project.composite(3).pixel(0, 0), (127, 0, 128, 255))
        self.assertEqual(project.composite(13).pixel(0, 0), (255, 0, 0, 255))
        top.enabled = False
        self.assertEqual(project.composite(3).pixel(0, 0), (255, 0, 0, 255))
        self.assertEqual(top_animation.active_frame.drawing.pixel(0, 0), (0, 0, 255, 128))
        top.enabled = True
        project.move_visual_track(bottom.id, 1)
        self.assertEqual(project.composite(3).pixel(0, 0), (255, 0, 0, 255))
        self.assertTrue(project.dirty)
        project.select_visual_track(bottom.id)
        project.playhead_tick = 4
        project.mark_saved()
        project.playhead_tick = 8
        project.select_visual_track(top.id)
        self.assertFalse(project.dirty)

    def test_frame_boundaries_project_end_and_audio(self):
        for fps in (1, 7, 12, 24, 60, 120):
            animation = ProjectAnimation(new_id(), "A", 1, 1, fps=fps)
            animation.add_frame()
            track = AnimationTrack(new_id(), "A", animation)
            for index in range(2):
                tick = frame_start_tick(index, fps)
                expected = tick * fps // 120
                self.assertEqual(frame_at_tick(tick, fps), expected)
                self.assertIs(track.frame_at_tick(tick), animation.frames[expected])
            self.assertIsNone(track.frame_at_tick(track.duration_ticks))
        project = Project.create(width=1, height=1)
        clip = AudioClip(new_id(), "audio/wav", b"RIFFdata", 1001, 1)
        audio = AudioTrack(new_id(), "Sound", clip, start_tick=200)
        project.add_audio_track(audio)
        self.assertEqual(audio.duration_ticks, 120)
        self.assertEqual(project.duration_ticks, 320)

    def test_validation_removal_snapshots_and_dirty(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        with self.assertRaisesRegex(ValueError, "final visual"):
            project.remove_visual_track(project.active_track.id)
        with self.assertRaises(ValueError):
            Project.create(width=True)
        with self.assertRaises(ValueError):
            AnimationTrack("bad/id", "Bad", ProjectAnimation(new_id(), "A", 2, 2))
        with self.assertRaises(ValueError):
            AnimationTrack(new_id(), "A", ProjectAnimation(new_id(), "A", 2, 2), "video")
        with self.assertRaises(ValueError):
            AnimationTrack(new_id(), "A", ProjectAnimation(new_id(), "A", 2, 2), start_tick=-1)
        with self.assertRaises(ValueError):
            project.set_enabled(project.active_track.id, 1)
        with self.assertRaises(ValueError):
            project.set_start_tick(project.active_track.id, -1)
        with self.assertRaises(ValueError):
            project.rename_track(project.active_track.id, "")
        first = project.active_document
        snapshot = project.snapshot()
        first.set_pixel(0, 0, (1, 2, 3, 4))
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        self.assertEqual(project.active_document.pixel(0, 0), (0, 0, 0, 0))
        self.assertIsNot(project.active_document, first)
        self.assertFalse(project.dirty)

    def test_snapshot_restores_audio_visual_settings_and_independent_pixels(self):
        project = Project.create(width=1, height=1, initially_saved=True)
        animation = ProjectAnimation(new_id(), "Overlay", 1, 1)
        overlay = AnimationTrack(new_id(), "Overlay", animation)
        project.add_visual_track(overlay)
        clip = AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000)
        audio = AudioTrack(new_id(), "Sound", clip)
        project.add_audio_track(audio)
        project.mark_saved()
        snapshot = project.snapshot()
        project.rename_track(overlay.id, "Changed")
        project.set_enabled(overlay.id, False)
        project.set_start_tick(overlay.id, 10)
        project.set_audio_volume(audio.id, 55)
        project.set_audio_trim(audio.id, 50)
        overlay.animation.active_frame.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        self.assertEqual((project.visual_tracks[1].name, project.visual_tracks[1].enabled,
                          project.visual_tracks[1].start_tick), ("Overlay", True, 0))
        self.assertEqual((project.audio_tracks[0].clip.volume, project.audio_tracks[0].clip.trim_ms),
                         (100, 0))
        self.assertEqual(project.visual_tracks[1].animation.active_frame.drawing.pixel(0, 0),
                         (0, 0, 0, 0))
        self.assertFalse(project.dirty)

    def test_two_mp4_rows_animate_from_same_project_tick(self):
        project = Project.create(width=1, height=1)
        first = ProjectAnimation(new_id(), "First", 1, 1, fps=12)
        first.frames[0].drawing.set_pixel(0, 0, (255, 0, 0, 255))
        first.add_frame()
        first.frames[1].drawing.set_pixel(0, 0, (0, 255, 0, 255))
        second = ProjectAnimation(new_id(), "Second", 1, 1, fps=24)
        second.frames[0].drawing.set_pixel(0, 0, (0, 0, 255, 255))
        second.add_frame()
        project.add_visual_track(AnimationTrack(new_id(), "First", first, "mp4"))
        project.add_visual_track(AnimationTrack(new_id(), "Second", second, "mp4"))
        self.assertEqual(project.composite(0).pixel(0, 0), (0, 0, 255, 255))
        self.assertEqual(project.composite(5).pixel(0, 0), (255, 0, 0, 255))
        self.assertEqual(project.composite(10).pixel(0, 0), (0, 255, 0, 255))
        self.assertEqual(project.duration_ticks, 20)

    def test_track_count_limits_and_broken_active_reference(self):
        project = Project.create(width=1, height=1)
        with self.assertRaises(ValueError):
            AnimationTrack(new_id(), "x" * 256, ProjectAnimation(new_id(), "A", 1, 1))
        for index in range(63):
            project.add_visual_track(AnimationTrack(new_id(), f"Visual {index}",
                                                    ProjectAnimation(new_id(), "A", 1, 1)))
        with self.assertRaisesRegex(ValueError, "64 visual"):
            project.add_visual_track(AnimationTrack(new_id(), "Extra",
                                                    ProjectAnimation(new_id(), "A", 1, 1)))
        for index in range(64):
            project.add_audio_track(AudioTrack(new_id(), f"Audio {index}",
                                               AudioClip(new_id(), "audio/wav", b"x", 1000)))
        with self.assertRaisesRegex(ValueError, "64 audio"):
            project.add_audio_track(AudioTrack(new_id(), "Extra",
                                               AudioClip(new_id(), "audio/wav", b"x", 1000)))
        project.active_visual_track_id = "missing"
        with self.assertRaisesRegex(ValueError, "Active visual track"):
            project.validate()


if __name__ == "__main__":
    unittest.main()
