@ECHO OFF

python -m PyInstaller --clean --onefile --windowed --icon=image\hdr10plus2sdr.ico hdr10plus2sdr.py

echo "%PATH%" | findstr /c:"NSIS" >nul
if "%errorlevel%"=="1" (
    echo setting NSIS PATH
    set "PATH=C:\Program Files (x86)\NSIS\;%PATH%"
)

echo "makensis.exe hdr10plus2sdr.nsi"
makensis.exe hdr10plus2sdr.nsi