@echo off
rem Build rec2sop.exe on Windows (PyInstaller cannot cross-compile).
cd /d %~dp0..
python -m pip install --quiet pyinstaller Pillow
python -m PyInstaller --noconfirm packaging\rec2sop.spec
echo built: dist\rec2sop.exe (ffmpeg must be on PATH at runtime)
