# FLPloop

<img src="logo.png" width="96" alt="FLPloop logo">

**Download:** get the Windows zip from [Releases](https://github.com/johnson-cooper/flploop/releases), unzip it
anywhere and run `FLPloop.exe`. Keep the folder together. FL Studio and the plugins your projects use must be installed.

Turns a folder of FL Studio beats into melody loop packs: full melody and each instrument, 8 bars each with
8 bars of silence between, plus separate stems. Original projects are only ever read.

## Needs
Windows, FL Studio (the version your projects were saved in, or newer) with your plugins, and
[uv](https://docs.astral.sh/uv/).

## Set up
```powershell
uv venv -p 3.12 .venv
uv pip install -p .venv\Scripts\python.exe -r requirements.txt
```

## Use
```powershell
.venv\Scripts\python.exe -m flploop            # desktop app
.venv\Scripts\python.exe -m flploop scan "D:\beats"                          # analyse only
.venv\Scripts\python.exe -m flploop run  "D:\beats" --out "E:\Loops" --mp3   # whole folder
```
In the app: choose an output folder in **Settings**, then **Render a whole folder** on the dashboard.
The dashboard field **Name added to every loop and stem** (CLI: `--tag "@you"`) tags every folder and file.

**Full automation** (tick box on the dashboard, or `--auto`) never asks: unclear synth channels are included,
unclear audio is left out, parts with a missing plugin or sample are skipped, and notes go to `metadata.json`.
Only projects with tempo or time-signature changes are still set aside, because their loops may be cut wrongly.

**Skip stems** (dashboard tick box, or `--no-stems`) renders only the full melody: one seamless 8-bar loop per
beat, with one FL render instead of one per instrument.

**MP3 only** (dashboard tick box, or `--mp3-only`) saves 320 kbps MP3s and no WAV. FL still renders WAV while
working. MP3 can add a tiny gap at a loop point, so keep WAV for loops that must repeat exactly.

**Keep FLP names** (dashboard tick box, or `--keep-names`) names each pack and file after its project file, for
example `my beat.wav` and `my beat - 01 - Serum 2 - Lead.wav`, with no generated name, BPM or key added.

On the **Projects** page, **Refresh list** drops beats you have moved or deleted (and ones outside your source
folders) and rescans; **Clear list** empties it. Neither touches any file.

Close FL Studio first. It opens by itself while rendering.

## Results
```
<output>\Midnight - 150 BPM - F# Minor\     ready
<output>\_needs_review\...                  listen first; reasons are in metadata.json
<output>\_failed\...                        failed validation
    <name>.wav   Full Melody.wav   Stems\   MP3\ (if enabled)   metadata.json
```
`run` exits 0 when everything passed, 2 when something needs review, 1 on failures.

## Building the exe

`build.ps1` builds `dist\FLPloop\FLPloop.exe` with PyInstaller (install it into `.venv` first).

## License

GPL-3.0 (see `LICENSE`). FLPloop reads projects with [pyflp-community](https://pypi.org/project/pyflp-community/),
which is GPL-3.0. FL Studio is a product of Image-Line; this project is not affiliated with them.
