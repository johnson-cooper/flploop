from flploop.models import Instrument, Melodic
from flploop.naming import project_folder_name, safe_filename, stem_filename


def test_windows_reserved_names_and_unicode():
    assert safe_filename("CON.txt") == "_CON.txt"
    assert safe_filename("LPT¹.log") == "_LPT¹.log"
    assert safe_filename(" Béat/名前: . ") == "Béat_名前_"
    assert safe_filename("...") == "Untitled"
    assert len(safe_filename("😺" * 200).encode("utf-16-le")) <= 360


def test_pack_and_stem_titles():
    assert project_folder_name("{project} - {bpm} BPM - {key}", project="Beat", bpm=150, key="B Minor") == (
        "Beat - 150 BPM - B Minor"
    )
    instrument = Instrument(3, "Lead", "Serum 2", "lead", Melodic.CONFIRMED_MELODY, 1)
    assert stem_filename(1, instrument, ".wav") == "01 - Serum 2 - Lead.wav"
    instrument.label = "Serum 2 - " + "X" * 250
    name = stem_filename(9, instrument, "flac")
    assert name.startswith("09 - Serum 2 - X") and name.endswith(".flac") and len(name) <= 180
