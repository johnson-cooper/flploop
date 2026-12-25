from flploop import pipeline
from flploop.classify import classify
from flploop.models import Arrangement, Channel, Clip, Note, ProjectInfo


def test_full_automation_includes_played_unclear_synths_only():
    channels = [Channel(i, f"Thing {i}", "instrument", "Serum2", None, None, "Fruity Wrapper", i, True)
                for i in (1, 2)] + [Channel(3, "Audio", "audio_clip", None, None, None, None, 0, True)]
    notes = {1: [Note(1, 0, 384, 60, 100)]}  # one long note: not clearly a melody
    clips = [Clip(0, 16 * 384, 1, "pattern", 1, None, False, True),
             Clip(0, 16 * 384, 2, "channel", None, 3, False, True)]
    info = ProjectInfo("x.flp", "0", "26", 140.0, 96, 4, 4, channels, notes, {}, [Arrangement(0, "a", clips)], 0)
    instruments = classify(info, [], {})
    assert not any(i.include for i in instruments)
    pipeline.decide_automatically(info, instruments)
    assert [i.include for i in instruments] == [True, False, False]  # unplayed synth and unclear audio stay out


def test_full_automation_only_holds_timing_problems():
    review = ["uncertain instrument left out: x", "FL Studio reported a missing plugin", "TEMPO AUTOMATION: x"]
    assert pipeline.hold_reasons(review, False) == (review, [])
    assert pipeline.hold_reasons(review, True) == (review[2:], review[:2])
