"""Qt-free sound automation and shared FFmpeg processing for playback/export."""

from dataclasses import dataclass

from .code import TICKS_PER_SECOND

SAMPLE_RATE = 48000
SAMPLES_PER_TICK = SAMPLE_RATE // TICKS_PER_SECOND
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


@dataclass(frozen=True)
class _PitchSpan:
    index: int
    offset: float
    ticks: int
    rate: int


def _changes_in_range(changes, first, end):
    active = changes[0]
    for change in changes:
        if change.tick > first:
            break
        active = change
    offset = active.source_offset + (first - active.tick) * active.effects.speed / TICKS_PER_SECOND
    return (SoundChange(first, offset, active.effects),
            *(change for change in changes if first < change.tick < end))


def _voice_effects(changes, clip_volume, voice):
    """Apply timed parameter changes to persistent filters on a continuous stream."""
    initial = changes[0].effects
    commands = {}
    filters = []
    for kind in ("highpass", "lowpass"):
        frequency = next((getattr(c.effects, kind) for c in changes if getattr(c.effects, kind)), 0)
        if not frequency:
            continue
        name = f"{kind}@voice{voice}"
        peak = kind + "_peak"
        width, mix = getattr(initial, peak), int(bool(getattr(initial, kind)))
        filters.append(f"{name}=f={frequency}:t=q:w={width}:m={mix}:a=zdf")
        previous = frequency, width, mix
        for change in changes[1:]:
            cutoff = getattr(change.effects, kind)
            # A zero mix bypasses the filter while keeping its history up to date.
            current = cutoff or previous[0], getattr(change.effects, peak), int(bool(cutoff))
            for key, amount, old in zip(("frequency", "width", "mix"), current, previous):
                if amount != old:
                    commands.setdefault(change.tick, []).append(f"{name} {key} {amount}")
            previous = current

    name = f"volume@voice{voice}"
    gain = clip_volume * initial.volume / 10000
    filters.append(f"{name}={gain}")
    for change in changes[1:]:
        volume = clip_volume * change.effects.volume / 10000
        if volume != gain:
            commands.setdefault(change.tick, []).append(f"{name} volume {volume}")
            gain = volume
    if commands:
        # FFmpeg dispatches commands on frame boundaries and parses times in microseconds.
        script = ";".join(f"{(tick - changes[0].tick) * 1_000_000 // TICKS_PER_SECOND}us " + ",".join(commands[tick])
                          for tick in sorted(commands))
        filters[:0] = [f"asetnsamples=n={SAMPLES_PER_TICK}:p=0", f"asendcmd=c='{script}'"]
    return filters


def audio_filter_graph(sounds, folder, first_tick, end_tick, *, input_start=0):
    """Write each source once and build a sample-aligned mix for preview and export."""
    sources = {}
    voice_filters = []
    outputs = []
    span_count = 0
    for sound in sounds:
        first = max(first_tick, sound.start_tick)
        end = min(end_tick, sound.end_tick)
        if not sound.enabled or sound.clip.volume <= 0 or first >= end:
            continue
        changes = sound_changes(sound)
        voice_changes = _changes_in_range(changes, first, end)
        if not any(c.effects.volume > 0 for c in voice_changes):
            continue
        # Carry filter history into a trimmed export when a voice started earlier.
        origin = first
        if sound.start_tick < first and any(c.tick < end and (c.effects.highpass or c.effects.lowpass)
                                            for c in changes):
            origin = sound.start_tick
            voice_changes = _changes_in_range(changes, origin, end)

        pitch = [voice_changes[0]]
        for change in voice_changes[1:]:
            if change.effects.rate != pitch[-1].effects.rate:
                pitch.append(change)
        _, spans = sources.setdefault(sound.clip.id, (sound.clip, []))
        inputs = []
        for change, next_tick in zip(pitch, [c.tick for c in pitch[1:]] + [end]):
            span_count += 1
            spans.append(_PitchSpan(span_count, sound.clip.trim_ms / 1000 + change.source_offset,
                                    next_tick - change.tick, change.effects.rate))
            inputs.append(f"[span{span_count}]")

        voice = len(outputs)
        chain = [f"concat=n={len(inputs)}:v=0:a=1"] if len(inputs) > 1 else []
        chain += [f"asettb=1/{SAMPLE_RATE}", "asetpts=N", *_voice_effects(voice_changes, sound.clip.volume, voice)]
        if origin < first:
            chain += [f"atrim=start_sample={(first - origin) * SAMPLES_PER_TICK}", "asetpts=N"]
        if first > first_tick:
            chain.append(f"adelay={(first - first_tick) * SAMPLES_PER_TICK}S:all=1")
        outputs.append(f"[voice{voice}]")
        voice_filters.append("".join(inputs) + ",".join(chain) + outputs[-1])

    if not outputs:
        return [], []
    command, filters = [], []
    for input_index, (clip, spans) in enumerate(sources.values(), input_start):
        source = folder / f"{input_index}.audio"
        source.write_bytes(clip.data)
        offset = min(span.offset for span in spans)
        command += ["-ss", str(offset), "-i", str(source)]
        labels = [f"[source{span.index}]" for span in spans] if len(spans) > 1 else [f"[{input_index}:a:0]"]
        if len(spans) > 1:
            filters.append(f"[{input_index}:a:0]asplit={len(spans)}" + "".join(labels))
        for span, label in zip(spans, labels):
            # Read past the boundary before resampling. Rounding the source trim
            # can otherwise leave short spans a sample short, inserting silence.
            duration = (span.ticks + 1) / TICKS_PER_SECOND * span.rate / SAMPLE_RATE
            chain = [f"atrim=start={max(0, span.offset - offset)}:duration={duration}",
                     "asetpts=PTS-STARTPTS", f"aresample={SAMPLE_RATE}"]
            if span.rate != SAMPLE_RATE:
                chain += [f"asetrate={span.rate}", f"aresample={SAMPLE_RATE}"]
            chain += ["aformat=sample_fmts=fltp", "apad", f"atrim=end_sample={span.ticks * SAMPLES_PER_TICK}",
                      "asetpts=N/SR/TB"]
            filters.append(label + ",".join(chain) + f"[span{span.index}]")

    filters += voice_filters
    filters.append(f"{''.join(outputs)}amix=inputs={len(outputs)}:normalize=0,asetpts=N/SR/TB,apad,"
                   f"atrim=end_sample={(end_tick - first_tick) * SAMPLES_PER_TICK}[mix]")
    return command, filters
