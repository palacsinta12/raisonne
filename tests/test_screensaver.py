import subprocess
from pathlib import Path

import pytest

from raisonne import screensaver


def test_compile_arguments_reference_what_the_program_uses():
    args = screensaver.compile_args(Path("csc.exe"), Path("out/Raisonné.scr"))
    assert "/target:winexe" in args and "/reference:System.Management.dll" in args
    assert args[-1].endswith("Raisonne.cs")


@pytest.mark.skipif(screensaver.find_csc() is None, reason="the screensaver is built on Windows")
def test_the_screensaver_builds_and_its_preview_mode_only_writes_the_settings(tmp_path):
    scr = screensaver.build(tmp_path)
    assert scr.name == "Raisonné.scr" and scr.stat().st_size > 0
    # /p (the settings dialog's little preview) opens nothing; the first run writes the settings file next to it
    assert subprocess.run([str(scr), "/p", "0"], timeout=20).returncode == 0
    ini = (tmp_path / "Raisonné.ini").read_text()
    assert "collection = random" in ini and "seconds = 20" in ini


@pytest.mark.skipif(screensaver.find_csc() is None, reason="the screensaver is built on Windows")
def test_a_saved_slideshow_is_read_back_from_the_end_of_the_program(tmp_path):
    scr = screensaver.build(tmp_path / "build")
    site = tmp_path / "explorer"
    site.mkdir()
    (site / "index.html").write_text("<!doctype html>")
    payload = (f"\n#MODERNISME-PLAYLIST#\nsite={site}\ncol=impressionism\nname=Monet · Rouen\ncount=2\n"
               '{"v":1,"name":"Monet · Rouen","ids":["wd-Q1","wd-Q2"],"secs":20,"order":"view"}')
    saved = tmp_path / "Raisonné - Monet.scr"
    saved.write_bytes(scr.read_bytes() + payload.encode("utf-8"))
    out = tmp_path / "url.txt"
    assert subprocess.run([str(saved), "/url", str(out)], timeout=20).returncode == 0
    url = out.read_text()
    assert url.startswith(site.as_uri() + "/index.html#col=impressionism&play=1&list=file")
    assert not (tmp_path / "Raisonné.ini").exists()   # a saved slideshow carries its own settings
