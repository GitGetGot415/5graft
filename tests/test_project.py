import unittest
from unittest.mock import patch

from fivegraft.animation import AudioClip, ProjectAnimation, new_id
from fivegraft.model import PixelDocument
from fivegraft.project import (AnimationTrack, AudioTrack, Project, frame_at_tick,
                               frame_start_tick)


class ProjectTests(unittest.TestCase):
    def test_duplicate_animation_copies_frames_settings_and_mixed_row_placement(self):
        project = Project.create(width=4, height=3)
        source = project.active_track
        animation = source.animation
        animation.resize_canvas(2, 1)
        animation.set_position(-2, 5)
        animation.fps, animation.loop = 7, 3
        animation.active_frame.drawing.set_pixel(0, 0, (7, 8, 9, 0))
        animation.add_frame(duplicate=True).duration_frames = 4
        source.start_tick, source.enabled = 11, False
        audio = AudioTrack(new_id(), "Sound", AudioClip(new_id(), "audio/wav", b"data", 1000))
        project.add_audio_track(audio)
        project.move_track(audio.id, 0)
        project.mark_saved()
        duplicate = project.duplicate_animation(source.id)
        copied = duplicate.animation
        self.assertEqual(project.timeline_order, [audio.id, duplicate.id, source.id])
        self.assertEqual(project.active_visual_track_id, duplicate.id)
        self.assertEqual((duplicate.enabled, duplicate.start_tick), (False, 11))
        self.assertEqual((copied.width, copied.height, copied.x, copied.y, copied.fps, copied.loop), (2, 1, -2, 5, 7, 3))
        self.assertEqual([f.duration_frames for f in copied.frames], [1, 4])
        self.assertEqual(copied.active_frame_id, copied.frames[1].id)
        original_ids = {source.id, animation.id, *(f.id for f in animation.frames)}
        self.assertFalse(original_ids & {duplicate.id, copied.id, *(f.id for f in copied.frames)})
        for original, new in zip(animation.frames, copied.frames):
            self.assertEqual(bytes(original.drawing.pixels), bytes(new.drawing.pixels))
            self.assertIsNot(original.drawing.pixels, new.drawing.pixels)
        copied.active_frame.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        self.assertEqual(animation.active_frame.drawing.pixel(0, 0), (7, 8, 9, 0))
        self.assertEqual(copied.frames[0].drawing.pixel(0, 0), (7, 8, 9, 0))
        another = project.duplicate_animation(source.id)
        self.assertNotEqual(another.name, duplicate.name)
        self.assertTrue(project.dirty)
        self.assertEqual(len(project.audio_tracks), 1)
        project.validate()

    def test_duplicate_animation_checks_limits_before_copying(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        source = project.active_track
        for limit, value in (("MAX_VISUAL_TRACKS", 1), ("MAX_PROJECT_RGBA_BYTES", 16)):
            with patch(f"fivegraft.project.{limit}", value), patch("fivegraft.project.PixelDocument") as document:
                with self.assertRaises(ValueError):
                    project.duplicate_animation(source.id)
                document.assert_not_called()
            self.assertEqual(project.visual_tracks, [source])
            self.assertEqual(project.timeline_order, [source.id])
            self.assertEqual(project.active_visual_track_id, source.id)
            self.assertFalse(project.dirty)

    def test_composite_clips_positioned_rows_on_every_edge_without_changing_pixels(self):
        project = Project.create(width=3, height=3)
        project.active_track.animation.active_frame.drawing = PixelDocument(3, 3, bytes((255, 0, 0, 255)) * 9)
        animation = ProjectAnimation(new_id(), "Overlay", 2, 2)
        animation.active_frame.drawing = PixelDocument(2, 2, bytes((0, 0, 255, 128)) * 4)
        track = AnimationTrack(new_id(), "Overlay", animation, start_tick=2)
        project.add_visual_track(track)
        original = bytes(animation.active_frame.drawing.pixels)
        for x, y in ((-1, -1), (2, 2), (1, -1), (-1, 1), (-2, 0), (3, 0), (0, -2), (0, 3),
                     (-2147483648, 2147483647)):
            with self.subTest(x=x, y=y):
                animation.set_position(x, y)
                project.validate()
                result = project.composite(2)
                for py in range(3):
                    for px in range(3):
                        expected = (127, 0, 128, 255) if x <= px < x + 2 and y <= py < y + 2 else (255, 0, 0, 255)
                        self.assertEqual(result.pixel(px, py), expected)
                self.assertEqual(project.composite(0).pixel(0, 0), (255, 0, 0, 255))
                self.assertEqual(bytes(animation.active_frame.drawing.pixels), original)
        animation.set_position(-1, -1)
        animation.resize_canvas(5, 5)
        animation.active_frame.drawing.set_pixel(3, 3, (1, 2, 3, 255))
        self.assertEqual(project.composite(2).pixel(2, 2), (1, 2, 3, 255))

    def test_stage_resize_preserves_animation_and_geometry_is_dirty_and_undoable(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        track = project.active_track
        track.animation.active_frame.drawing.set_pixel(2, 1, (7, 8, 9, 0))
        track.animation.set_position(-1, 2)
        project.mark_saved()
        snapshot = project.snapshot()
        project.resize_stage(1, 1)
        self.assertEqual((track.animation.width, track.animation.height, track.animation.x, track.animation.y),
                         (3, 2, -1, 2))
        self.assertEqual(track.animation.active_frame.drawing.pixel(2, 1), (7, 8, 9, 0))
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        self.assertFalse(project.dirty)
        project.active_track.animation.set_position(10, -20)
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        # Identical RGBA byte lengths with different shapes must still be dirty.
        project.active_track.animation.resize_canvas(2, 3)
        self.assertTrue(project.dirty)

    def test_actual_animation_sizes_determine_memory_limits_and_failed_resize_is_atomic(self):
        project = Project.create(width=2, height=2)
        track = project.active_track
        other = AnimationTrack(new_id(), "Small", ProjectAnimation(new_id(), "Small", 1, 1))
        project.add_visual_track(other)
        with patch("fivegraft.project.MAX_PROJECT_RGBA_BYTES", 36):
            project.resize_stage(4096, 4096)
            project.validate()
            self.assertTrue(project.resize_animation(track.id, 4, 2))
            self.assertEqual(project.rgba_bytes, 36)
            with self.assertRaisesRegex(ValueError, "512 MiB"):
                project.resize_animation(track.id, 4, 3)
            self.assertEqual((track.animation.width, track.animation.height), (4, 2))
            with self.assertRaisesRegex(ValueError, "512 MiB"):
                project.add_visual_track(AnimationTrack(new_id(), "Extra", ProjectAnimation(new_id(), "Extra", 1, 1)))
            self.assertEqual(len(project.visual_tracks), 2)

    def test_stage_crop_accounts_for_positions_and_preserves_all_frame_pixels(self):
        project = Project.create(width=8, height=6)
        animation = project.active_track.animation
        animation.resize_canvas(4, 4)
        animation.set_position(2, 1)
        animation.active_frame.drawing.set_pixel(1, 1, (1, 2, 3, 255))
        animation.add_frame().drawing.set_pixel(3, 3, (4, 5, 6, 128))
        outside = ProjectAnimation(new_id(), "Outside", 1, 1, x=-10, y=100)
        outside.active_frame.drawing.set_pixel(0, 0, (9, 8, 7, 255))
        project.add_visual_track(AnimationTrack(new_id(), "Outside", outside))
        before = [bytes(f.drawing.pixels) for f in animation.frames]
        self.assertEqual(project.visible_bounds(), (3, 2, 5, 4))
        self.assertTrue(project.crop_to_content())
        self.assertEqual((project.width, project.height), (3, 3))
        self.assertEqual((animation.width, animation.height, animation.x, animation.y), (4, 4, -1, -1))
        self.assertEqual([bytes(f.drawing.pixels) for f in animation.frames], before)
        self.assertEqual((outside.x, outside.y), (-13, 98))
        self.assertEqual(project.composite(0).pixel(0, 0), (1, 2, 3, 255))
        self.assertEqual(project.composite(10).pixel(2, 2), (4, 5, 6, 128))
        self.assertFalse(project.crop_to_content())
        animation.set_position(20, 20)
        self.assertIsNone(project.visible_bounds())
        project.crop_to_content()
        self.assertEqual((project.width, project.height), (1, 1))
        self.assertEqual((animation.x, animation.y), (20, 20))

    def test_held_frames_use_cumulative_intervals_at_every_row_fps(self):
        for fps in (1, 7, 12, 24, 60, 120):
            project = Project.create(width=1, height=1)
            track = project.active_track
            track.start_tick = 3
            animation = track.animation
            animation.fps = fps
            first = animation.active_frame
            second = animation.add_frame()
            project.mark_saved()
            animation.set_frame_duration(first.id, 3)
            animation.set_frame_duration(second.id, 2)
            self.assertTrue(project.dirty)
            self.assertEqual(animation.duration_frames, 5)
            self.assertEqual(animation.frame_start(1), 3)
            self.assertEqual(animation.duration, 5 / fps)
            for tick in range(track.duration_ticks):
                expected = first if tick * fps // 120 < 3 else second
                self.assertIs(track.frame_at_tick(track.start_tick + tick), expected)
            self.assertIsNone(track.frame_at_tick(track.start_tick + track.duration_ticks))
            for value in (0, -1, 4097, True, 1.5):
                with self.assertRaises(ValueError):
                    animation.set_frame_duration(first.id, value)
            animation.active_frame_id = first.id
            duplicate = animation.add_frame(duplicate=True)
            self.assertEqual(duplicate.duration_frames, 3)
            duplicate.drawing.set_pixel(0, 0, (255, 0, 0, 255))
            self.assertNotEqual(duplicate.drawing.pixel(0, 0), first.drawing.pixel(0, 0))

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
        project.add_visual_track(AnimationTrack(new_id(), "First", first))
        project.add_visual_track(AnimationTrack(new_id(), "Second", second))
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
