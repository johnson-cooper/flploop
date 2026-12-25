# Test results (2026-12-24, Windows 11, FL Studio 2026 26.1.6)

## Automated
`python -m pytest -q`: 19 passed, 1 skipped (the hard-link test needs `FLPLOOP_FIXTURES`; with it set, all passed).

## Real renders, three beats
| Pack | Source | Status | Stems | Combined |
| --- | --- | --- | --- | --- |
| Daydream - 150 BPM - B Minor | 752026 | success | 9 | 152 bars |
| Bramble - 145 BPM - F# Minor | 762026 | success | 6 | 104 bars |
| Cinder - 154 BPM - B Minor | 772026 | needs review (missing effect SPITFISH, not on an exported instrument) | 8 | 136 bars |

Checked independently (`research/verify_packs.py`): 24-bit 44.1 kHz; lengths exact to the bar; every silence
block is all zeros; every stem has sound in all 8 bars; no two stems identical; MP3 copies present.

- Source FLP SHA-256 unchanged after all runs.
- FL export setting restored after each run.
- A render with every instrument switched off is bit-silent (no drum or tag leakage).
- Master bypass: a repeat render with identical settings differs by 0.177 (relative RMS, free-running synths),
  a master-on test render differs by the same 0.177 and master-off by 0.214, so the bypass hits the master.
- Temporary renders beside the FLP: rendered, and the source folder listing was identical afterwards.
- Instrument selection matches the producer's hand-made `loop` arrangements.

## Not tested
Listening tests; comparison with manual FL exports; batch run started from the app's queue with real renders;
audio playback in the app; see KNOWN_ISSUES.md.

## 2026-12-24 - batch and in-app runs
- Unit tests: 29 passed, 1 skipped.
- CLI batch (`--mp3 --tag @yourname`), 9 beats: all have packs. One FL crash (Infiltrator.vst3) on the first
  pass; that beat succeeded on re-run. Independent pack check: exact bar lengths, exact-zero silence, no
  identical stems.
- In-app "Render a whole folder", Full automation + Skip stems + MP3, 9 beats: 9/9 success in 324 s. Each pack is
  one 8.0000-bar 24-bit 44.1 kHz WAV plus MP3. A second folder pass queued nothing. Source SHA-256 unchanged,
  FL export setting restored.
- Not tested: packaged exe, Windows 10, listening comparison with manual FL exports.
- Packaged exe (PyInstaller, 174 MB): one beat rendered with stems and MP3 through the exe (success, sources
  unchanged); window opens and closes cleanly. Buttons were not clicked inside the packaged window.
