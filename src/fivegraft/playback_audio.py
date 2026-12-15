"""Sound voices for timeline playback: temporary files, Qt players, and processed effects."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from .audio_effects import needs_processing
from .loading_ui import run_loading
from .media_io import render_sound_audio
from .project import TICKS_PER_SECOND


class AudioPlayback:
    """One Qt player per active scheduled sound, kept in step with the window's playhead."""

    def __init__(self, window):
        self.window = window
        self.players = {}
        self.pending = {}
        self.processed = {}
        self.failed = set()

    def prepare(self, schedule, tick):
        """Render processed sound effects for voices still ahead, before the clock starts."""
        self.prune(schedule)
        pending = [s for s in schedule if s.enabled and s.end_tick > tick and needs_processing(s)
                   and s.id not in self.processed]
        if pending:
            run_loading(self.window, "Preparing sound effects…", lambda: [self.render(s) for s in pending])

    def stop(self):
        self.pending.clear()
        for player, output, path, signature in self.players.values():
            player.stop()

    def release(self):
        """Dispose of every player and processed file."""
        for voice_id in list(self.players):
            self.dispose(voice_id)
        self.prune([])

    def dispose(self, track_id):
        player, output, path, signature = self.players.pop(track_id)
        self.pending.pop(track_id, None)
        self.failed.discard(track_id)
        player.stop()
        player.setSource(QUrl())
        player.deleteLater()
        output.deleteLater()
        if not any(entry[1] == path for entry in self.processed.values()):
            self.remove_file(path)


    @staticmethod
    def remove_file(path, attempts=8):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Qt releases the decoder asynchronously, so Windows may still hold the file.
            if attempts:
                QTimer.singleShot(250, lambda: AudioPlayback.remove_file(path, attempts - 1))


    @staticmethod
    def signature(sound):
        return (sound.clip.id, sound.clip.data, sound.clip.trim_ms, sound.clip.volume,
                sound.start_tick, sound.end_tick, sound.source_offset, sound.changes)

    def prune(self, schedule):
        wanted = {s.id: self.signature(s) for s in schedule if s.enabled and needs_processing(s)}
        for voice_id, (signature, path) in list(self.processed.items()):
            if wanted.get(voice_id) != signature:
                if voice_id in self.players:
                    self.dispose(voice_id)
                self.remove_file(path)
                del self.processed[voice_id]

    def render(self, sound):
        descriptor, filename = tempfile.mkstemp(prefix="5graft-sound-processed-", suffix=".wav")
        os.close(descriptor)
        path = Path(filename)
        try:
            render_sound_audio(sound, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        self.processed[sound.id] = self.signature(sound), path
        return path

    def sync(self):
        playing = self.window._play_timer.isActive()
        # Defer uncached effects while editing paused code. Preparing effects
        # belongs to playback or an explicit seek, not a dropdown's signal.
        self.seek(play=playing, prepare=playing)

    def position(self, voice_id, position, *, play=False):
        player = self.players[voice_id][0]
        if player.mediaStatus() in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            # Qt ignores seeks before loading finishes. Keep the latest explicit request.
            self.pending[voice_id] = position, self.window._play_tick, play
            return
        self.pending.pop(voice_id, None)
        player.setPosition(position)
        if play and player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            player.play()
        elif not play and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            player.pause()

    def media_status(self, voice_id, status):
        if status != QMediaPlayer.MediaStatus.LoadedMedia:
            return
        # Leave Qt's loading state transition before seeking or starting the decoder.
        if voice_id in self.pending:
            QTimer.singleShot(0, lambda: self.ready(voice_id))

    def ready(self, voice_id):
        pending = self.pending.pop(voice_id, None)
        if pending is None or voice_id not in self.players or voice_id in self.failed:
            return
        position, tick, play = pending
        if play:
            position += max(0, self.window._play_tick - tick) * 1000 // TICKS_PER_SECOND
        self.position(voice_id, position, play=play)

    def seek(self, *, play=False, drift_only=False, prepare=True):
        try:
            schedule = self.window.project.sound_schedule()
        except ValueError as error:
            schedule = []
            self.window.statusBar().showMessage(str(error), 8000)
        if not drift_only:
            self.prune(schedule)
        wanted = {s.id: s for s in schedule if s.enabled and s.start_tick <= self.window._play_tick < s.end_tick
                  and self.window._play_tick < self.window.project.duration_ticks}
        for voice_id in list(self.players):
            sound = wanted.get(voice_id)
            if sound is None or self.players[voice_id][3] != self.signature(sound):
                self.dispose(voice_id)
        for voice_id, sound in wanted.items():
            created = voice_id not in self.players
            if created:
                extension = {"audio/wav": ".wav", "audio/mpeg": ".mp3",
                             "audio/mp4": ".m4a", "audio/aac": ".aac"}[sound.clip.media_type]
                path = None
                try:
                    if needs_processing(sound):
                        cached = self.processed.get(voice_id)
                        if cached is None and not prepare:
                            continue
                        path = str(cached[1] if cached else run_loading(
                            self.window, "Preparing sound effects…", lambda: self.render(sound)))
                    else:
                        descriptor, path = tempfile.mkstemp(prefix="5graft-sound-", suffix=extension)
                        with os.fdopen(descriptor, "wb") as stream:
                            stream.write(sound.clip.data)
                except (OSError, ValueError) as error:
                    if path is not None:
                        Path(path).unlink(missing_ok=True)
                    self.window.statusBar().showMessage(f"Sound {sound.name}: {error}", 8000)
                    continue
                player, output = QMediaPlayer(self.window), QAudioOutput(self.window)
                player.setAudioOutput(output)
                player.errorOccurred.connect(lambda error, message, vid=voice_id: self.error(vid, message))
                player.mediaStatusChanged.connect(lambda status, vid=voice_id: self.media_status(vid, status))
                self.players[voice_id] = (player, output, Path(path), self.signature(sound))
                player.setSource(QUrl.fromLocalFile(path))
            player, output, path, signature = self.players[voice_id]
            if voice_id in self.failed:
                continue
            processed = needs_processing(sound)
            output.setVolume(1 if processed else sound.clip.volume / 100)
            position = (self.window._play_tick - sound.start_tick) * 1000 // TICKS_PER_SECOND
            if not processed:
                position += sound.clip.trim_ms + round(sound.source_offset * 1000)
            # Qt reports position periodically, behind the audio device's clock.
            # Chasing those reports with seeks interrupts buffered audio on every update.
            if created or not drift_only:
                self.position(voice_id, position, play=play)
            elif not play:
                player.pause()

    def error(self, track_id, message):
        self.failed.add(track_id)
        self.pending.pop(track_id, None)
        if track_id in self.players:
            self.players[track_id][0].stop()
        self.window.statusBar().showMessage(f"Sound playback: {message}", 8000)
