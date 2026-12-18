# PyInstaller spec for the rec2sop desktop build.
#   pip install pyinstaller
#   pyinstaller packaging/rec2sop.spec
# Produces dist/rec2sop(.exe): double-click starts the local UI and
# opens the browser (see rec2sop/__main__.py `desktop`). ffmpeg must
# still be on PATH (or shipped next to the binary); the vision model
# stays BYOK via environment variables.
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent

a = Analysis(
    [str(ROOT / "packaging" / "desktop_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "examples" / "demo.mp4"), "examples")],
    hiddenimports=["rec2sop.web", "rec2sop.quality", "rec2sop.plugins"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="rec2sop",
    debug=False,
    strip=False,
    upx=False,
    console=sys.platform != "darwin",
    disable_windowed_traceback=False,
)
if sys.platform == "darwin":
    app = BUNDLE(exe, name="rec2sop.app",
                 bundle_identifier="dev.rec2sop.app")
