"""Kindprozesse mit einer Zeitgrenze: `run_mit_baumende` in der Aufrufform von `subprocess.run`."""
from __future__ import annotations

import sys

from selbstbild.doku.prozesse import run_mit_baumende

ECHO = "import os, sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(os.getcwd().encode() + b'\\r\\n' + d)"


def test_text_eingabe_ordner_und_antwort_als_text(tmp_path):
    """So ruft der Judge: Prompt ueber stdin, Antwort als Text mit einheitlichen Umbruechen."""
    fertig = run_mit_baumende([sys.executable, "-c", ECHO], input="Prüfe\nZeile 2", capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60, cwd=str(tmp_path))
    ordner, _, rest = fertig.stdout.partition("\n")
    assert fertig.returncode == 0 and rest == "Prüfe\nZeile 2" and fertig.stderr == ""
    assert ordner.casefold() == str(tmp_path).casefold()


def test_ungueltige_bytes_werden_ersetzt():
    fertig = run_mit_baumende([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'a\\xff')"], text=True,
                              encoding="utf-8", errors="replace", timeout=60)
    assert fertig.stdout == "a\ufffd"


def test_ohne_text_bleiben_es_bytes_und_stdin_leer():
    fertig = run_mit_baumende([sys.executable, "-c", ECHO], timeout=60)
    assert isinstance(fertig.stdout, bytes) and fertig.stdout.endswith(b"\r\n")
