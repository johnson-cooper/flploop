import numpy as np
import pytest
import soundfile as sf

from flploop.classify import classify
from flploop.models import Arrangement, Channel, Clip, ProjectInfo
from flploop.naming import with_tag
from flploop.section import rank_sections

RATE, BAR = 44100, 384
BAR_SECONDS = 240 / 140


def _melody(path, bars, silent_until=0):
    seconds = bars * BAR_SECONDS
    t = np.arange(int(seconds * RATE)) / RATE
    notes = np.array([220.0, 261.63, 329.63, 392.0])[(t // (BAR_SECONDS / 4)).astype(int) % 4]
    x = 0.3 * np.sin(2 * np.pi * notes * t)
    x[t < silent_until * BAR_SECONDS] = 0
    sf.write(path, x.astype(np.float32), RATE)


def _noise(path, bars):
    sf.write(path, 0.3 * np.random.default_rng(0).standard_normal(int(bars * BAR_SECONDS * RATE)), RATE)


def _project(tmp_path, name, bars, clip_bars=None):
    channel = Channel(1, name, "audio_clip", None, None, None, None, 0, True, str(tmp_path / f"{name}.wav"))
    clip = Clip(0, (clip_bars or bars) * BAR, 1, "channel", None, 1, False, True)
    return ProjectInfo(str(tmp_path / "x.flp"), "0", "26", 140.0, 96, 4, 4, [channel], {}, {},
                       [Arrangement(0, "a", [clip])], 0)


@pytest.mark.parametrize("name,maker,bars,included", [
    ("Audio 1", _melody, 16, True),          # consolidated melody, generic name
    ("Audio 2", _melody, 4, False),          # too short
    ("Audio 3", _noise, 16, False),          # not a melody
    ("risr breath", _melody, 16, False),     # effects are recognised by name first
])
def test_only_long_obvious_audio_melodies_are_included(tmp_path, name, maker, bars, included):
    maker(tmp_path / f"{name}.wav", bars)
    instrument, = classify(_project(tmp_path, name, bars), [], {})
    assert instrument.include is included, instrument.reasons


def test_section_skips_the_silent_start_of_a_consolidated_stem(tmp_path):
    _melody(tmp_path / "Audio 1.wav", 24, silent_until=8)
    assert rank_sections(_project(tmp_path, "Audio 1", 24), {1})[0].start_tick == 8 * BAR


def test_tag_is_added_once_before_the_extension():
    assert with_tag("Full Melody.wav", "@yourname") == "Full Melody @yourname.wav"
    assert with_tag("01 - Serum 2 - Lead.flac", " yourname ") == "01 - Serum 2 - Lead yourname.flac"
    assert with_tag("Halo - 140 BPM @yourname", "@yourname") == "Halo - 140 BPM @yourname"
    assert with_tag("a.wav", "  ") == "a.wav"
    assert with_tag("a.wav", "x/y") == "a x_y.wav"
