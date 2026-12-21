from array import array
from io import BytesIO
import math
import struct
import wave

import pytest

from fivegraft.audio_capture import pcm16, recording_clip, recording_peaks


@pytest.mark.parametrize("format,data,expected", [
    ("UInt8", bytes([0, 128, 255]), [-32768, 0, 32512]),
    ("Int16", array("h", [-32768, 0, 32767]).tobytes(), [-32768, 0, 32767]),
    ("Int32", array("i", [-2147483648, 0, 2147483647]).tobytes(), [-32768, 0, 32767]),
    ("Float", array("f", [-2, -.5, 0, .5, 2, math.nan]).tobytes(), [-32768, -16384, 0, 16384, 32767, 0]),
])
def test_microphone_formats_convert_to_little_endian_pcm(format, data, expected):
    import struct
    result = pcm16(data, format)
    assert list(struct.unpack("<" + "h" * len(expected), result)) == expected


def test_recording_wav_preserves_channels_samples_rate_and_duration():
    pcm = b"\x01\x00\xff\xff" * 4411
    clip = recording_clip(pcm, 44100, 2)
    assert clip.duration_ms == 101
    assert clip.media_type == "audio/wav"
    with wave.open(BytesIO(clip.data), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (44100, 2, 2)
        assert audio.readframes(audio.getnframes()) == pcm


@pytest.mark.parametrize("samples", [(-32768, 0, 1), (-32768, 32767, 0, -1500, 2800) * 589])
def test_recording_peaks_keep_signed_extrema_and_bucket_boundaries(samples):
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    count = len(samples)
    expected = [max(map(abs, samples[i * count // 1024:(i + 1) * count // 1024]), default=0) / 32768
                for i in range(1024)]
    assert recording_peaks(pcm) == expected


@pytest.mark.parametrize("pcm,rate,channels", [(b"", 48000, 1), (b"\x01", 48000, 1),
                                              (b"\x00\x00", 0, 1), (b"\x00\x00", 48000, 0)])
def test_empty_invalid_or_partial_recording_cannot_be_saved(pcm, rate, channels):
    with pytest.raises(ValueError):
        recording_clip(pcm, rate, channels)
