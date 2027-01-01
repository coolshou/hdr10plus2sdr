# hdr10plus2sdr
HDR10+ to SDR video converter


# build stand-along exe
```
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install pyinstaller
pip install PyQt6
python3 -m PyInstaller --clean --onefile --windowed hdr10plus2sdr.py
# windows
python -m PyInstaller --clean --onefile --windowed --icon=image\hdr10plus2sdr.ico hdr10plus2sdr.py
```
output will be in ./dist/


