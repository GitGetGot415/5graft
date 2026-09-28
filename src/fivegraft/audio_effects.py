"""Qt-free gamut automation and shared FFmpeg processing for playback/export."""

from dataclasses import dataclass

SAMPLE_RATE = 48000
MAX_SOUND_CHANGES = 4096


@dataclass(frozen=True)
class SoundEffects:
    volume: float = 100
    pitch: float = 0
    highpass: float = 0
    lowpass: float = 0
    highpass_peak: float = .707
    lowpass_peak: float = .707

    @property
    def rate(self):
        # FFmpeg's asetrate uses an integer sample rate. Scheduling uses the same rate.
        return round(SAMPLE_RATE * 2 ** (self.pitch / 12))

    @property
    def speed(self):
        return self.rate / SAMPLE_RATE


@dataclass(frozen=True)
class SoundChange:
    tick: int
    source_offset: float
    effects: SoundEffects = SoundEffects()


def sound_changes(sound):
    return sound.changes or (SoundChange(sound.start_tick, sound.source_offset),)


def needs_processing(sound):
    return sound.clip.volume > 100 or any(c.effects != SoundEffects() for c in sound_changes(sound))


def audio_filter_graph(sounds, folder, first_tick, end_tick, *, input_start=0):
    """Write each source once and return input arguments and a sample-aligned mix.

    Changes divide voices into constant-effect spans without restarting source time.
    The same graph renders preview WAVs and all MP4 exports.
    """
    parts = []
    for sound in sounds:
        if not sound.enabled or sound.clip.volume <= 0:
            continue
        changes = sound_changes(sound)
        for index, change in enumerate(changes):
            first = max(first_tick, change.tick)
            end = min(end_tick, sound.end_tick,
                      changes[index + 1].tick if index + 1 < len(changes) else sound.end_tick)
            if first >= end or change.effects.volume <= 0:
                continue
            offset = (sound.clip.trim_ms / 1000 + change.source_offset +
                      (first - change.tick) / 120 * change.effects.speed)
            parts.append((sound.clip, first, end, offset, change.effects))
    if not parts:
        return [], []
    sources = {}
    for index, part in enumerate(parts, 1):
        sources.setdefault(part[0].id, []).append((index, part))
    command, filters, labels, offsets = [], [], {}, {}
    for input_index, events in enumerate(sources.values(), input_start):
        source = folder / f"{input_index}.audio"
        source.write_bytes(events[0][1][0].data)
        offset = min(part[3] for _, part in events)
        command += ["-ss", str(offset), "-i", str(source)]
        offsets.update((index, offset) for index, _ in events)
        if len(events) == 1:
            labels[events[0][0]] = f"[{input_index}:a:0]"
        else:
            for index, _ in events:
                labels[index] = f"[source{index}]"
            filters.append(f"[{input_index}:a:0]asplit={len(events)}" +
                           "".join(labels[index] for index, _ in events))
    for index, (clip, first, end, offset, effects) in enumerate(parts, 1):
        duration = (end - first) / 120
        chain = [f"atrim=start={max(0, offset - offsets[index])}:duration={duration * effects.speed}",
                 "asetpts=PTS-STARTPTS", f"aresample={SAMPLE_RATE}"]
        if effects.pitch:
            chain += [f"asetrate={effects.rate}", f"aresample={SAMPLE_RATE}"]
        for kind in ("highpass", "lowpass"):
            frequency = getattr(effects, kind)
            if frequency:
                chain.append(f"{kind}=f={frequency}:t=q:w={getattr(effects, kind + '_peak')}")
        chain += [f"volume={clip.volume * effects.volume / 10000}",
                  "aformat=sample_fmts=fltp", "apad",
                  f"atrim=end_sample={(end - first) * (SAMPLE_RATE // 120)}",
                  "asetpts=N/SR/TB",
                  f"adelay={(first - first_tick) * (SAMPLE_RATE // 120)}S:all=1"]
        filters.append(labels[index] + ",".join(chain) + f"[a{index}]")
    inputs = "".join(f"[a{index}]" for index in range(1, len(parts) + 1))
    filters.append(f"{inputs}amix=inputs={len(parts)}:normalize=0,asetpts=N/SR/TB,apad,"
                   f"atrim=end_sample={(end_tick - first_tick) * (SAMPLE_RATE // 120)}[mix]")
    return command, filters
