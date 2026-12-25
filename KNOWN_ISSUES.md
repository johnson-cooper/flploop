# Known issues and limitations

## Sound
- Isolated stems will not always sum to the full mix: shared nonlinear effects, master clippers and sidechain
  from muted drums behave differently when an instrument plays alone.
- Free-running oscillators and random modulation differ between renders.
- MP3 copies are not sample-accurate (encoder padding). WAV/FLAC are the masters.
- `PCM_16` output is converted without dither.

## Projects
- Consolidated (audio) melodies count only when a playlist clip is 8 bars or longer and obviously melodic
  (clearly pitched, or named after an instrument or part). Sparse, reverb-heavy plucks under a generic name can
  be judged "not obviously a melody": they are listed for review and can be ticked in the app.
- Time-stretched audio clips are not verified.
- Projects saved before FL Studio 12.9 are rejected (different playlist layout).
- Tempo automation recorded as a linked automation clip is flagged, not handled. Tempo events recorded inside
  patterns are not detected.
- Layer channels are flagged for review.
- One arrangement per project is used: the one with the most material. There is no arrangement picker yet.
- Only the spec's "original processed" mode (and optional insert / master bypass) exists. No separate tail export.
- Samples missing from FL's search folders can raise a dialog that stalls until the render timeout.

## Operation
- FL Studio opens visibly while rendering and must not be in use. A few minutes per beat; large libraries take
  many hours.
- Cancel stops the current FL process; there is no pause inside a project.
- Disk space is checked before each project; there is no overall library size limit.

## Not yet verified
- Stems compared by ear or sample against manual FL exports.
- Kontakt, audio-clip melodies, send effects, tempo automation, missing samples, pre-26 projects.
- 48 kHz rendering, FLAC, 16-bit output through a real FL render.
- Windows 10. No standalone build yet.
