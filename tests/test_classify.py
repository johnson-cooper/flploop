from flploop.classify import classify, override_key
from flploop.models import Arrangement, Channel, Clip, Melodic, Note, PluginRecord, ProjectInfo


def test_classification_uses_playlist_and_keeps_excluded_channels_visible():
    channels = [
        Channel(1, "Serum 2", "instrument", "Serum2", None, None, "Fruity Wrapper", 1, True),
        Channel(2, "808 low", "instrument", "Serum2", None, None, "Fruity Wrapper", 2, True),
        Channel(3, "Soft keys", "sampler", None, None, None, None, 3, True, r"P:\Loops\Soft.wav"),
        Channel(4, "FL Keys", "instrument", "FL Keys", None, None, None, 4, False),
        Channel(5, "Obscure take", "audio_clip", None, None, None, None, 0, True),
        Channel(6, "Unused lead", "instrument", "Serum2", None, None, None, 0, True),
        Channel(7, "Automation", "automation", None, None, None, None, 0, True),
        Channel(8, "Shout", "sampler", None, None, None, None, 0, True, r"C:\Packs\Tags\Shout.wav"),
        Channel(9, "FPC", "instrument", "FPC", None, None, "FPC", 0, True),
    ]
    notes = {1: [Note(iid, i * 24, 24, key, 90)
                 for iid in (1, 2, 3, 4, 9) for i, key in enumerate([60, 64, 67])],
             2: [Note(6, 200, 48, 64, 90)]}
    main = Arrangement(0, "Beat", [
        Clip(0, 400, 1, "pattern", 1, None, False, True),
        Clip(0, 100, 1, "pattern", 2, None, False, True, 0, 100),
        Clip(0, 400, 2, "channel", None, 5, False, True),
        Clip(0, 400, 3, "channel", None, 8, False, True),
    ])
    other = Arrangement(1, "loop", [Clip(0, 400, 1, "pattern", 2, None, False, True)])
    project = ProjectInfo("example.flp", "hash", "26", 150, 96, 4, 4,
                          channels, notes, {}, [main, other], 0)
    installed = PluginRecord("Serum 2", None, "vst3", "instrument")
    overrides = {override_key(channels[4]): Melodic.PROBABLE_MELODY.value}
    results = {item.channel_iid: item for item in classify(project, [installed], overrides)}
    assert set(results) == {1, 2, 3, 4, 5, 6, 8, 9}
    assert {iid for iid, item in results.items() if item.include} == {1, 3, 5}
    assert results[1].installed is True
    assert results[2].role == "drum"
    assert results[8].role == "tag"
    assert results[9].role == "drum"
    assert "Channel is disabled" in results[4].reasons
    assert any("main arrangement" in reason for reason in results[6].reasons)
    assert results[5].confidence == 1.0
    short_clip = {item.channel_iid: item for item in classify(project, [], {})}[5]
    # a one-bar audio clip can never qualify as a consolidated melody
    assert not short_clip.include and "shorter than 8 bars" in " ".join(short_clip.reasons)


def test_instrument_samples_inside_an_fx_kit_are_not_effects():
    from flploop.classify import _evidence
    from flploop.models import Channel, Note

    def judge(path):
        channel = Channel(1, path.rsplit("\\", 1)[1][:-4], "sampler", None, None, None, None, 1, True)
        channel.sample_path = path
        notes = [Note(1, i * 96, 96, 60 + i % 2, 100) for i in range(4)]
        return _evidence(channel, notes, False, None)[1]

    kit = "D:\\kits\\cyborg fx kit\\"
    for sound in ("PAD\\PAD - HILL", "LEAD\\LEAD - CALLING", "MISC\\BELL - KOMBAT", "SYNTH\\SYNTH - ROBOT"):
        assert judge(kit + sound + ".wav") >= 3, sound
    assert judge(kit + "MISC\\HIT - TRICKSTER.wav") < 0
    assert judge(kit + "FX\\LEAD - SWEEP.wav") < 0
