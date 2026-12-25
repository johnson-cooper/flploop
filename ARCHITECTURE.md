# Architecture

```
FLP (read only)
  -> flp/project.py   pyflp for channels/notes/mixer, own decoder for playlist, automation, markers
  -> classify.py      melody vs drums (plugins.py supplies installed-plugin metadata), keydetect.py
  -> section.py       best whole 8-bar phrase of the main arrangement
  -> flp/variant.py   temporary copies: one per stem + one full melody
  -> render/fl.py     FL64 /R /Ewav /F<copies> /O<out>  (one launch per project)
  -> audio.py         slice, assemble, validate, MP3 copies
  -> pipeline.py      orchestration, status, metadata.json
ui/ + db.py           PySide6 app, SQLite catalogue and persistent queue
```

## Render copies
`flp/events.py` rewrites the FLP event stream losslessly (byte-identical when nothing changes). A copy differs
from its source only in: channel enable flags, the chosen arrangement's playlist, the current arrangement and,
optionally, insert "effects enabled" bits. All plugin state, mixer and automation data is untouched.

The playlist of a copy holds the 8-bar section twice, then a one-bar clip of a silenced pattern. The second pass
is the exported one (`tail_mode = wrap`), so reverb and delay tails from the end of the loop are already present
at its start.

## Decisions
| Decision | Reason |
| --- | --- |
| FL's own renderer, never external VST hosting | identical sound |
| Solo by channel, not by mixer track | handles shared inserts and several instruments per track |
| One FL process, one render at a time, cross-process lock | FL and its export settings are shared state |
| Temporary copies in `.flploop_work` beside each FLP, deleted after | producer's choice; setting `temp_location` |
| Render 32-bit float, convert here | exact conversion, clipping is detectable |
| FL export settings forced, then restored (backup on disk first) | the command line has no switches for them |
| Master chain kept by default | loops sound like the beat (`master_processing` turns it off) |
| Instruments missing from the main section come from their own phrase | chosen by the producer |
| A `loop` arrangement is never relied on | most beats do not have one |

## FL facts found by experiment (FL Studio 2026, 26.1.6)
- Playlist records are 88 bytes; pattern-clip offsets are int ticks, audio-clip offsets float milliseconds.
- A clip with offsets `-1` in a generated playlist plays its pattern's full length; always write explicit offsets.
- The "new channel" event id also occurs in an earlier section; a channel definition is that id followed by
  "channel type". Editing the other occurrences corrupts the song and can render forever.
- `WAVRenderForm\WFBox`: 0 = 16 bit, 1 = 24 bit, 2 = 32-bit float.
- A missing plugin raises the modal `TMissingPluginsForm`; closing it lets the render continue.
