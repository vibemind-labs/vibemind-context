"""Kindprozesse mit einer Zeitgrenze: `run_mit_baumende` in der Aufrufform von `subprocess.run`."""
from __future__ import annotations

import subprocess
import sys
import time

import pytest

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


# Der direkte Prozess endet sofort, sein Enkel erbt alle drei Pipes und haelt sie 30 s offen
VERWAIST = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
            "sys.stdout.write('fertig')")


@pytest.mark.parametrize("eingabe", [None, b"x" * 1_000_000], ids=["ohne_eingabe", "volle_eingabe"])
def test_verwaister_enkel_haelt_die_grenze_nicht_auf(eingabe):
    """Ohne den direkten Prozess findet niemand mehr den Enkel. Die Grenze gilt trotzdem, auch wenn die Eingabe nicht
    in die Pipe passt und keiner sie liest; der Text sagt, dass etwas weiterlaeuft."""
    beginn = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as gefangen:
        run_mit_baumende([sys.executable, "-c", VERWAIST], input=eingabe, timeout=2)
    assert time.monotonic() - beginn < 10
    assert gefangen.value.timeout == 2 and "aufgegeben" in str(gefangen.value)


def test_haengender_baum_wird_beendet_und_nicht_als_verwaist_gemeldet():
    haengt = VERWAIST + "; sys.stdout.flush(); import time; time.sleep(30)"
    beginn = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as gefangen:
        run_mit_baumende([sys.executable, "-c", haengt], timeout=2)
    assert time.monotonic() - beginn < 10
    if sys.platform == "win32":  # nur dort wird der ganze Baum beendet
        assert "aufgegeben" not in str(gefangen.value)


def test_grosse_ein_und_ausgabe_kommt_ganz_an():
    daten = b"y" * 3_000_000
    fertig = run_mit_baumende([sys.executable, "-c", "import sys; d = sys.stdin.buffer.read(); "
                               "sys.stderr.buffer.write(d); sys.stdout.buffer.write(d)"], input=daten, timeout=60)
    assert fertig.returncode == 0 and fertig.stdout == daten and fertig.stderr == daten


def test_prozess_ohne_interesse_an_der_eingabe_ist_kein_fehler():
    fertig = run_mit_baumende([sys.executable, "-c", "print('ok')"], input=b"z" * 1_000_000, text=True, timeout=60)
    assert fertig.returncode == 0 and fertig.stdout == "ok\n"
