# Builds dist\FLPloop\FLPloop.exe. Needs: .venv with requirements.txt and pyinstaller.
Set-Location $PSScriptRoot
$env:PYINSTALLER_CONFIG_DIR = "$PSScriptRoot\work\pyinstaller"
& .venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed --name FLPloop `
    --icon "$PSScriptRoot\flploop\ui\logo.ico" --add-data "$PSScriptRoot\flploop\ui\logo.ico;flploop/ui" `
    --paths . --collect-submodules pyflp --copy-metadata pyflp-community `
    --distpath dist --workpath work\build --specpath work\build packaging\launch.py
exit $LASTEXITCODE
