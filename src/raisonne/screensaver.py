"""The Windows screensaver (SPEC: Screensaver).

    python -m raisonne screensaver            -> site/Raisonné.scr (next to index.html)

Compiles `screensaver/Raisonne.cs` with the C# compiler that comes with Windows (.NET Framework 4,
csc.exe). The .scr opens the explorer's slideshow (`index.html#play=1&...`) in Microsoft Edge's kiosk mode and
closes it at the first input; its settings file (`Raisonné.ini`) is written next to it on first use.
The compiled program is a build output like `site/`, never committed.
"""
from __future__ import annotations

import base64
import os
import subprocess
from pathlib import Path

from . import catalog

SOURCE = catalog.ROOT / "screensaver" / "Raisonne.cs"
NAME = "Raisonné.scr"


def find_csc() -> Path | None:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for fw in ("Framework64", "Framework"):
        csc = windir / "Microsoft.NET" / fw / "v4.0.30319" / "csc.exe"
        if csc.exists():
            return csc
    return None


def compile_args(csc: Path, out: Path, source: Path = SOURCE) -> list[str]:
    return [str(csc), "/nologo", "/target:winexe", "/optimize+", f"/out:{out}",
            "/reference:System.Management.dll", "/reference:System.Windows.Forms.dll", str(source)]


def build(out_dir: Path) -> Path:
    csc = find_csc()
    if csc is None:
        raise SystemExit("The C# compiler of .NET Framework 4 (csc.exe) was not found; the screensaver is built on Windows.")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / NAME
    r = subprocess.run(compile_args(csc, out), capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"csc failed:\n{r.stdout}\n{r.stderr}")
    # The explorer's "Save as screensaver" appends a slideshow's playlist to this program in the browser; it
    # loads the program from screensaver.js only when asked (SPEC: Screensaver, saved slideshows).
    (out_dir / "screensaver.js").write_text(
        "window.MX_SCR = \"" + base64.b64encode(out.read_bytes()).decode("ascii") + "\";\n", encoding="ascii")
    return out
