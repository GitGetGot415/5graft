"""Qt-free conversion of native microphone samples to portable PCM WAV audio."""

from array import array
from io import BytesIO
import math
import sys
import wave

from .values import size_text
from .animation import AudioClip, MAX_AUDIO_BYTES, new_id


def pcm16(data, sample_format):
    """Convert complete native-endian samples; callers retain incomplete frames."""
    if sample_format == "UInt8":
        samples = [(sample - 128) * 256 for sample in data]
    else:
        samples = array({"Int16": "h", "Int32": "i", "Float": "f"}[sample_format])
        samples.frombytes(data)
        if sample_format == "Int32":
            samples = [sample >> 16 for sample in samples]
        elif sample_format == "Float":
            samples = [max(-32768, min(32767, round(sample * 32768))) if math.isfinite(sample) else 0
                       for sample in samples]
    result = array("h", samples)
    if sys.byteorder != "little":
        result.byteswap()
    return result.tobytes()


def recording_clip(pcm, rate, channels, name="Recording"):
    frame_size = channels * 2
    if rate <= 0 or channels <= 0 or not pcm or len(pcm) % frame_size:
        raise ValueError("No complete audio frames were recorded")
    if len(pcm) + 44 > MAX_AUDIO_BYTES:
        raise ValueError(f"Recording exceeds the {size_text(MAX_AUDIO_BYTES)} sound limit")
    output = BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(pcm)
    duration = (len(pcm) // frame_size * 1000 + rate - 1) // rate
    return AudioClip(new_id(), "audio/wav", output.getvalue(), duration, name=name)
