# Build natively from the repository root with PyInstaller.
from pathlib import Path
import sys

root = Path(SPECPATH).parent
analysis = Analysis(
    [str(root / "scripts" / "package_entry.py")],
    pathex=[str(root / "src")],
    hiddenimports=[
        "keyring.backends.macOS" if sys.platform == "darwin" else "keyring.backends.Windows",
    ],
)
modules = PYZ(analysis.pure)
program = EXE(
    modules, analysis.scripts, [], exclude_binaries=True,
    name="AUTopilot", console=False, argv_emulation=False,
)
collection = COLLECT(program, analysis.binaries, analysis.datas, name="AUTopilot")
if sys.platform == "darwin":
    application = BUNDLE(collection, name="AUTopilot.app", bundle_identifier="org.autopilot.desktop")
