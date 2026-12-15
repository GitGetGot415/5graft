from script_helpers import script_sound
import unittest
from unittest.mock import patch

from fivegraft.animation import AudioClip, Sprite, new_id
from fivegraft.model import PixelDocument
from fivegraft.project import SpriteTrack, Project
from script_helpers import script_costumes


class ProjectTests(unittest.TestCase):
    def test_duplicate_sprite_copies_costumes_settings_and_mixed_row_placement(self):
        project = Project.create(width=4, height=3)
        source = project.active_track
        sprite = source.sprite
        sprite.resize_canvas(2, 1)
        sprite.set_position(-2, 5)
        sprite.active_costume.drawing.set_pixel(0, 0, (7, 8, 9, 0))
        sprite.add_costume(duplicate=True)
        script_costumes(sprite, [3, 4], start=11)
        source.enabled = False
        script_sound(project, AudioClip(new_id(), "audio/wav", b"data", 1000))
        project.mark_saved()
        duplicate = project.duplicate_sprite(source.id)
        copied = duplicate.sprite
        self.assertEqual(project.timeline_order, [duplicate.id, source.id])
        self.assertEqual(project.active_visual_track_id, duplicate.id)
        self.assertFalse(duplicate.enabled)
        self.assertEqual(duplicate.sprite.program.stacks[0].event.tick, 11)
        self.assertEqual((copied.width, copied.height, copied.x, copied.y), (2, 1, 0, 0))
        self.assertEqual([f.name for f in copied.costumes], [f.name for f in sprite.costumes])
        self.assertEqual(copied.active_costume_id, copied.costumes[1].id)
        original_ids = {source.id, sprite.id, *(f.id for f in sprite.costumes)}
        self.assertFalse(original_ids & {duplicate.id, copied.id, *(f.id for f in copied.costumes)})
        for original, new in zip(sprite.costumes, copied.costumes):
            self.assertEqual(bytes(original.drawing.pixels), bytes(new.drawing.pixels))
            self.assertIsNot(original.drawing, new.drawing)
        copied.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        self.assertEqual(sprite.active_costume.drawing.pixel(0, 0), (7, 8, 9, 0))
        self.assertEqual(copied.costumes[0].drawing.pixel(0, 0), (7, 8, 9, 0))
        another = project.duplicate_sprite(source.id)
        self.assertNotEqual(another.name, duplicate.name)
        self.assertTrue(project.dirty)
        self.assertEqual(len(copied.sounds), 1)
        project.validate()

    def test_duplicate_sprite_checks_limits_before_copying(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        source = project.active_track
        for limit, value in (("MAX_VISUAL_TRACKS", 1), ("MAX_PROJECT_RGBA_BYTES", 16)):
            with patch(f"fivegraft.project.{limit}", value), patch("fivegraft.project.PixelDocument") as document:
                with self.assertRaises(ValueError):
                    project.duplicate_sprite(source.id)
                document.assert_not_called()
            self.assertEqual(project.visual_tracks, [source])
            self.assertEqual(project.timeline_order, [source.id])
            self.assertEqual(project.active_visual_track_id, source.id)
            self.assertFalse(project.dirty)

    def test_composite_clips_positioned_rows_on_every_edge_without_changing_pixels(self):
        project = Project.create(width=3, height=3)
        project.active_track.sprite.active_costume.drawing = PixelDocument(3, 3, bytes((255, 0, 0, 255)) * 9)
        sprite = Sprite(new_id(), "Overlay", 2, 2)
        sprite.active_costume.drawing = PixelDocument(2, 2, bytes((0, 0, 255, 128)) * 4)
        script_costumes(project.active_track.sprite)
        script_costumes(sprite, start=2)
        track = SpriteTrack(new_id(), "Overlay", sprite)
        project.add_visual_track(track)
        original = bytes(sprite.active_costume.drawing.pixels)
        for x, y in ((-1, -1), (2, 2), (1, -1), (-1, 1), (-2, 0), (3, 0), (0, -2), (0, 3),
                     (-2147483648, 2147483647)):
            with self.subTest(x=x, y=y):
                sprite.set_position(x, y)
                project.validate()
                result = project.composite(2)
                for py in range(3):
                    for px in range(3):
                        expected = (127, 0, 128, 255) if x <= px < x + 2 and y <= py < y + 2 else (255, 0, 0, 255)
                        self.assertEqual(result.pixel(px, py), expected)
                self.assertEqual(project.composite(0).pixel(0, 0),
                                 (127, 0, 128, 255) if x <= 0 < x + 2 and y <= 0 < y + 2 else (255, 0, 0, 255))
                self.assertEqual(bytes(sprite.active_costume.drawing.pixels), original)
        sprite.set_position(-1, -1)
        sprite.resize_canvas(5, 5)
        sprite.active_costume.drawing.set_pixel(3, 3, (1, 2, 3, 255))
        self.assertEqual(project.composite(2).pixel(2, 2), (1, 2, 3, 255))

    def test_stage_resize_preserves_sprite_and_geometry_is_dirty_and_undoable(self):
        project = Project.create(width=3, height=2, initially_saved=True)
        track = project.active_track
        track.sprite.active_costume.drawing.set_pixel(2, 1, (7, 8, 9, 0))
        track.sprite.set_position(-1, 2)
        project.mark_saved()
        snapshot = project.snapshot()
        project.resize_stage(1, 1)
        self.assertEqual((track.sprite.width, track.sprite.height, track.sprite.x, track.sprite.y),
                         (3, 2, -1, 2))
        self.assertEqual(track.sprite.active_costume.drawing.pixel(2, 1), (7, 8, 9, 0))
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        self.assertFalse(project.dirty)
        project.active_track.sprite.set_position(10, -20)
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        # Identical RGBA byte lengths with different shapes must still be dirty.
        project.active_track.sprite.resize_canvas(2, 3)
        self.assertTrue(project.dirty)

    def test_actual_sprite_sizes_determine_memory_limits_and_failed_resize_is_atomic(self):
        project = Project.create(width=2, height=2)
        track = project.active_track
        other = SpriteTrack(new_id(), "Small", Sprite(new_id(), "Small", 1, 1))
        project.add_visual_track(other)
        with patch("fivegraft.project.MAX_PROJECT_RGBA_BYTES", 36):
            project.resize_stage(4096, 4096)
            project.validate()
            self.assertTrue(project.resize_sprite(track.id, 4, 2))
            self.assertEqual(project.rgba_bytes, 36)
            with self.assertRaisesRegex(ValueError, "RGBA costumes exceed"):
                project.resize_sprite(track.id, 4, 3)
            self.assertEqual((track.sprite.width, track.sprite.height), (4, 2))
            with self.assertRaisesRegex(ValueError, "RGBA costumes exceed"):
                project.add_visual_track(SpriteTrack(new_id(), "Extra", Sprite(new_id(), "Extra", 1, 1)))
            self.assertEqual(len(project.visual_tracks), 2)

    def test_stage_crop_accounts_for_positions_and_preserves_all_costume_pixels(self):
        project = Project.create(width=8, height=6)
        sprite = project.active_track.sprite
        sprite.resize_canvas(4, 4)
        sprite.set_position(2, 1)
        sprite.active_costume.drawing.set_pixel(1, 1, (1, 2, 3, 255))
        sprite.add_costume().drawing.set_pixel(3, 3, (4, 5, 6, 128))
        outside = Sprite(new_id(), "Outside", 1, 1)
        outside.set_position(-10, 100)
        outside.active_costume.drawing.set_pixel(0, 0, (9, 8, 7, 255))
        project.add_visual_track(SpriteTrack(new_id(), "Outside", outside))
        script_costumes(sprite)
        before = [bytes(f.drawing.pixels) for f in sprite.costumes]
        self.assertEqual(project.visible_bounds(), (3, 2, 5, 4))
        self.assertTrue(project.crop_to_content())
        self.assertEqual((project.width, project.height), (3, 3))
        self.assertEqual((sprite.width, sprite.height, sprite.x, sprite.y), (4, 4, -1, -1))
        self.assertEqual([bytes(f.drawing.pixels) for f in sprite.costumes], before)
        self.assertEqual((outside.x, outside.y), (-13, 98))
        self.assertEqual(project.composite(0).pixel(0, 0), (1, 2, 3, 255))
        self.assertEqual(project.composite(10).pixel(2, 2), (4, 5, 6, 128))
        self.assertFalse(project.crop_to_content())
        sprite.set_position(20, 20)
        self.assertIsNone(project.visible_bounds())
        project.crop_to_content()
        self.assertEqual((project.width, project.height), (1, 1))
        self.assertEqual((sprite.x, sprite.y), (20, 20))

    def test_sprite_crop_uses_all_costumes_and_preserves_stage_pixels(self):
        project = Project.create(width=8, height=6)
        track = project.active_track
        sprite = track.sprite
        sprite.resize_canvas(4, 4)
        sprite.set_position(2, 1)
        sprite.active_costume.drawing.set_pixel(1, 1, (1, 2, 3, 255))
        sprite.add_costume().drawing.set_pixel(3, 3, (4, 5, 6, 128))
        script_costumes(sprite)
        before = [bytes(project.composite(tick).pixels) for tick in (0, 10)]

        self.assertTrue(project.crop_sprite_to_content(track.id))
        self.assertEqual((project.width, project.height), (8, 6))
        self.assertEqual((sprite.width, sprite.height, sprite.x, sprite.y), (3, 3, 3, 2))
        self.assertEqual(sprite.costumes[0].drawing.pixel(0, 0), (1, 2, 3, 255))
        self.assertEqual(sprite.costumes[1].drawing.pixel(2, 2), (4, 5, 6, 128))
        self.assertEqual([bytes(project.composite(tick).pixels) for tick in (0, 10)], before)
        self.assertFalse(project.crop_sprite_to_content(track.id))

    def test_sprite_crop_of_transparent_costumes_uses_one_pixel(self):
        project = Project.create(width=8, height=6)
        sprite = project.active_track.sprite
        sprite.resize_canvas(4, 3)
        sprite.add_costume()
        self.assertTrue(project.crop_sprite_to_content(project.active_track.id))
        self.assertEqual((sprite.width, sprite.height, sprite.x, sprite.y), (1, 1, 0, 0))
        self.assertTrue(all(costume.drawing.pixel(0, 0) == (0, 0, 0, 0)
                            for costume in sprite.costumes))

    def test_waits_use_cumulative_ticks_and_initial_costume_follows_order(self):
        for length in (0, 1, 7, 120, 4097):
            project = Project.create(width=1, height=1)
            track = project.active_track
            sprite = track.sprite
            first = sprite.active_costume
            second = sprite.add_costume()
            script_costumes(sprite, [length, 2], start=3)
            self.assertIs(track.costume_at_tick(2), first)
            self.assertIs(track.costume_at_tick(3 + length), second)
            if length:
                self.assertIs(track.costume_at_tick(3 + length - 1), first)
            before = [track.costume_at_tick(t) for t in (2, 3, 3 + length, 3 + length + 2)]
            sprite.move_costume(second.id, -1)
            sprite.rename_costume(first.id, "Idle")
            sprite.add_costume(duplicate=True)
            self.assertEqual(track.duration_ticks, 3 + length + 2)
            self.assertEqual(project.duration_ticks, 600)
            self.assertIs(track.costume_at_tick(2), second)
            self.assertEqual(before[1:], [track.costume_at_tick(t) for t in (3, 3 + length, 3 + length + 2)])


    def test_tracks_composite_order_visibility_and_timing(self):
        project = Project.create("Layers", 1, 1, initially_saved=True)
        bottom = project.active_track
        script_costumes(bottom.sprite, [18])
        bottom.sprite.active_costume.drawing.set_pixel(0, 0, (255, 0, 0, 255))
        top_sprite = Sprite(new_id(), "Top", 1, 1)
        top_sprite.active_costume.drawing.set_pixel(0, 0, (0, 0, 255, 128))
        script_costumes(top_sprite, [10], start=3, hide=True)
        top = SpriteTrack(new_id(), "Top", top_sprite)
        project.add_visual_track(top)
        self.assertEqual(project.composite(0).pixel(0, 0), (127, 0, 128, 255))
        self.assertEqual(project.composite(3).pixel(0, 0), (127, 0, 128, 255))
        self.assertEqual(project.composite(13).pixel(0, 0), (255, 0, 0, 255))
        top.enabled = False
        self.assertEqual(project.composite(3).pixel(0, 0), (255, 0, 0, 255))
        self.assertEqual(top_sprite.active_costume.drawing.pixel(0, 0), (0, 0, 255, 128))
        top.enabled = True
        project.move_track(bottom.id, 0)
        self.assertEqual(project.composite(3).pixel(0, 0), (255, 0, 0, 255))
        self.assertTrue(project.dirty)
        project.select_visual_track(bottom.id)
        project.playhead_tick = 4
        project.mark_saved()
        project.playhead_tick = 8
        project.select_visual_track(top.id)
        self.assertFalse(project.dirty)

    def test_costume_boundaries_project_end_and_audio(self):
        project = Project.create(width=1, height=1)
        clip = AudioClip(new_id(), "audio/wav", b"RIFFdata", 1001, 1)
        script_sound(project, clip, start=200)
        self.assertEqual(project.sound_schedule()[0].duration_ticks, 120)
        self.assertEqual(project.duration_ticks, 600)

    def test_validation_removal_snapshots_and_dirty(self):
        project = Project.create(width=2, height=2, initially_saved=True)
        with self.assertRaisesRegex(ValueError, "final sprite"):
            project.remove_visual_track(project.active_track.id)
        with self.assertRaises(ValueError):
            Project.create(width=True)
        with self.assertRaises(ValueError):
            SpriteTrack("bad/id", "Bad", Sprite(new_id(), "A", 2, 2))
        self.assertFalse(hasattr(project, "set_start_tick"))
        with self.assertRaises(ValueError):
            project.set_enabled(project.active_track.id, 1)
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
        sprite = Sprite(new_id(), "Overlay", 1, 1)
        overlay = SpriteTrack(new_id(), "Overlay", sprite)
        project.add_visual_track(overlay)
        clip = AudioClip(new_id(), "audio/wav", b"RIFFdata", 1000)
        project.add_sound(sprite, clip)
        project.mark_saved()
        snapshot = project.snapshot()
        project.rename_track(overlay.id, "Changed")
        project.set_enabled(overlay.id, False)
        clip.volume = 55
        clip.trim_ms = 50
        overlay.sprite.active_costume.drawing.set_pixel(0, 0, (1, 2, 3, 4))
        self.assertTrue(project.dirty)
        project.restore(snapshot)
        self.assertEqual((project.visual_tracks[1].name, project.visual_tracks[1].enabled), ("Overlay", True))
        self.assertEqual((project.visual_tracks[1].sprite.sounds[0].volume, project.visual_tracks[1].sprite.sounds[0].trim_ms),
                         (100, 0))
        self.assertEqual(project.visual_tracks[1].sprite.active_costume.drawing.pixel(0, 0),
                         (0, 0, 0, 0))
        self.assertFalse(project.dirty)

    def test_two_mp4_rows_animate_from_same_project_tick(self):
        project = Project.create(width=1, height=1)
        first = Sprite(new_id(), "First", 1, 1)
        first.costumes[0].drawing.set_pixel(0, 0, (255, 0, 0, 255))
        first.add_costume()
        first.costumes[1].drawing.set_pixel(0, 0, (0, 255, 0, 255))
        second = Sprite(new_id(), "Second", 1, 1)
        second.costumes[0].drawing.set_pixel(0, 0, (0, 0, 255, 255))
        second.add_costume()
        script_costumes(first, [10, 10])
        script_costumes(second, [5, 5], hide=True)
        project.add_visual_track(SpriteTrack(new_id(), "First", first))
        project.add_visual_track(SpriteTrack(new_id(), "Second", second))
        self.assertEqual(project.composite(0).pixel(0, 0), (0, 0, 255, 255))
        self.assertEqual(project.composite(5).pixel(0, 0), (255, 0, 0, 255))
        self.assertEqual(project.composite(10).pixel(0, 0), (0, 255, 0, 255))
        self.assertEqual(project.duration_ticks, 600)

    def test_track_count_limits_and_broken_active_reference(self):
        project = Project.create(width=1, height=1)
        with self.assertRaises(ValueError):
            SpriteTrack(new_id(), "x" * 256, Sprite(new_id(), "A", 1, 1))
        for index in range(63):
            project.add_visual_track(SpriteTrack(new_id(), f"Visual {index}",
                                                    Sprite(new_id(), "A", 1, 1)))
        with self.assertRaisesRegex(ValueError, "64 sprite"):
            project.add_visual_track(SpriteTrack(new_id(), "Extra",
                                                    Sprite(new_id(), "A", 1, 1)))
        for index in range(64):
            project.add_sound(project.active_track.sprite, AudioClip(new_id(), "audio/wav", b"x", 1000))
        with self.assertRaisesRegex(ValueError, "64 sounds"):
            project.add_sound(project.active_track.sprite, AudioClip(new_id(), "audio/wav", b"x", 1000))
        project.active_visual_track_id = "missing"
        with self.assertRaisesRegex(ValueError, "Active visual track"):
            project.validate()


if __name__ == "__main__":
    unittest.main()
