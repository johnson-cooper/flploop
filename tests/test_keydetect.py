from flploop.keydetect import detect_key
from flploop.models import Arrangement, Clip, Note, ProjectInfo


def test_filename_provides_strong_key_evidence():
    project = ProjectInfo(r"D:\beats\752026 150bpm b min.flp", "hash", "26", 150, 96, 4, 4,
                          [], {}, {}, [], 0)
    result = detect_key(project, set())
    assert (result.tonic, result.mode, result.source) == ("B", "minor", "filename")
    assert result.confidence > 0.9
    project.path = "beat_Ebmaj.flp"
    assert detect_key(project, set()).tonic == "D#"
    for name, tonic in (("154 fsharp min", "F#"), ("146bpm csharp min", "C#"), ("146bpm cmin", "C"),
                        ("160 b flat maj", "A#"), ("150 bmin", "B")):
        project.path = name + ".flp"
        assert detect_key(project, set()).tonic == tonic, name


def test_notes_from_sounding_selected_tracks_and_unknown_without_evidence():
    notes = [Note(1, index * 48, length, key, 100) for index, (key, length) in enumerate(
        [(60, 192), (64, 96), (67, 96), (65, 48), (62, 48), (71, 48), (60, 192)])]
    notes.extend([Note(2, 0, 96, 66, 100), Note(2, 98, 96, 66, 100)])
    project = ProjectInfo("example.flp", "hash", "26", 120, 96, 4, 4, [], {1: notes}, {}, [
        Arrangement(0, "Beat", [Clip(0, 500, 1, "pattern", 1, None, False, True)])
    ], 0)
    result = detect_key(project, {1})
    assert (result.tonic, result.mode, result.source) == ("C", "major", "notes")
    assert detect_key(project, {2}).tonic == "?"
