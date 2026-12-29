"""Selbstdoku Stufe 1, Task 4: Einheiten des Aufbau-Schritts (Ausnahmen, Fingerabdruck, Bereich)."""
from __future__ import annotations

import hashlib
import os
import sys
from datetime import time
from pathlib import Path

import pytest

from selbstbild.doku.aufbau.einheiten import Einheit, bereich_von, einheiten, nicht_erfasst
from selbstbild.doku.aufbau.einstellung import AufbauEinstellung

WURZEL = "spaces/x"
# zusammengesetzt, damit in der Testdatei selbst nichts steht, was wie ein Schluessel aussieht
SCHEIN_SCHLUESSEL = "ghp" + "_" + "a" * 36


@pytest.fixture
def e() -> AufbauEinstellung:
    return AufbauEinstellung(
        aktiv=True, spaces=("x",), agent="doku-beschreiber", modell="haiku", von=time(22, 0), bis=time(0, 0),
        je_lauf=10, je_lauf_fenster=20, reserve=100,
        endungen=frozenset({".py", ".ts", ".tsx", ".js", ".sql", ".ps1", ".sh"}),
        ausschluss=("*seed*", "*fixture*", "*dump*", "*beispiel-daten*"), max_zeichen=24000, karte="hauptzweig")


@pytest.fixture
def baum(tmp_path: Path) -> Path:
    (tmp_path / WURZEL).mkdir(parents=True)
    return tmp_path


def _schreibe(baum: Path, rel: str, inhalt: bytes = b"x = 1\n") -> Path:
    pfad = baum / WURZEL / rel
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.write_bytes(inhalt)
    return pfad


def _lesen(baum: Path, e: AufbauEinstellung) -> dict[str, Einheit]:
    """Einheiten nach Pfad unterhalb der Space-Wurzel."""
    return {u.rel.removeprefix(f"{WURZEL}/"): u for u in einheiten(baum, "x", WURZEL, e)}


def _ausnahmen(baum: Path, e: AufbauEinstellung) -> dict[str, str | None]:
    return {rel: u.ausnahme for rel, u in _lesen(baum, e).items()}


def test_nur_code_endungen(baum, e):
    for name in ("a.py", "b.tsx", "c.md", "d.yml", "e.sh"):
        _schreibe(baum, name)
    assert set(_lesen(baum, e)) == {"a.py", "b.tsx", "e.sh"}


def test_felder_fingerabdruck_und_reihenfolge(baum, e):
    inhalt = "s = 'ä'\r\n".encode()
    _schreibe(baum, "claw/b.py", inhalt)
    _schreibe(baum, "claw-alt/a.py")
    _schreibe(baum, "z.py")
    (baum / "ausserhalb.py").write_bytes(b"x = 1\n")
    aus = einheiten(baum, "x", WURZEL, e)
    assert [u.rel for u in aus] == ["spaces/x/claw-alt/a.py", "spaces/x/claw/b.py", "spaces/x/z.py"]
    assert aus[1] == Einheit(rel="spaces/x/claw/b.py", space="x", bereich="claw",
                             fingerabdruck=hashlib.sha256(inhalt).hexdigest(), ausnahme=None)


def test_tests_und_erzeugtes_ausgenommen(baum, e):
    tests = ("tests/x.py", "test/x.sh", "ui/__tests__/x.js", "test_a.py", "a_test.py", "conftest.py", "x.spec.ts",
             "x.spec.tsx", "x.test.ts", "x.test.tsx", "tests/leer.py", "tests/typen.d.ts")
    for name in tests:
        _schreibe(baum, name)
    _schreibe(baum, "tests/leer.py", b"")
    for name in ("typen.d.ts", "lib.min.js", "attest.py", "contest.ts"):
        _schreibe(baum, name)
    assert _ausnahmen(baum, e) == {
        **dict.fromkeys(tests, "test"), "typen.d.ts": "erzeugt", "lib.min.js": "erzeugt", "attest.py": None,
        "contest.ts": None}


def test_pfad_oberhalb_des_space_zaehlt_nicht(tmp_path, e):
    datei = tmp_path / "tests" / "seed" / "x" / "a.py"
    datei.parent.mkdir(parents=True)
    datei.write_bytes(b"x = 1\n")
    assert [(u.rel, u.ausnahme) for u in einheiten(tmp_path, "x", "tests/seed/x", e)] == [("tests/seed/x/a.py", None)]


def test_leere_init_ausgenommen(baum, e):
    _schreibe(baum, "a/__init__.py", b"")
    _schreibe(baum, "b/__init__.py", b"\xef\xbb\xbf# nur Kommentar\r\n\r\n   # noch einer\r\n")
    _schreibe(baum, "c/__init__.py", b'"""Docstring."""\n')
    _schreibe(baum, "d/__init__.py", b"# Kommentar\nfrom .x import y\n")
    _schreibe(baum, "leer.sh", b"")
    _schreibe(baum, "kommentar.py", b"# nur Kommentar\n")
    aus = _lesen(baum, e)
    assert {rel: u.ausnahme for rel, u in aus.items()} == {
        "a/__init__.py": "leer", "b/__init__.py": "leer", "c/__init__.py": None, "d/__init__.py": None,
        "leer.sh": "leer", "kommentar.py": None}
    assert aus["leer.sh"].fingerabdruck == hashlib.sha256(b"").hexdigest()


def test_schluessel_im_inhalt_ist_geheimnis(baum, e):
    inhalt = f'TOKEN = "{SCHEIN_SCHLUESSEL}"\n'.encode()
    _schreibe(baum, "a.py", inhalt)
    einheit = _lesen(baum, e)["a.py"]
    assert einheit.ausnahme == "geheimnis"
    assert einheit.fingerabdruck == hashlib.sha256(inhalt).hexdigest()


def test_geheimer_dateiname_wird_nie_geoeffnet(baum, e, monkeypatch):
    for name in ("secrets.py", "Credentials.ts", "tests/secrets.py", "seed/secrets.py"):
        _schreibe(baum, name)
    _schreibe(baum, "offen.py")
    _schreibe(baum, "secrets_gross.js", b"x" * 1_500_000)
    geoeffnet: list[str] = []
    echt = Path.open

    def merken(self, *args, **kwargs):
        geoeffnet.append(self.name)
        return echt(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", merken)
    aus = _lesen(baum, e)
    assert geoeffnet == ["offen.py"]
    assert {rel: (u.ausnahme, u.fingerabdruck) for rel, u in aus.items() if rel != "offen.py"} == {
        "secrets.py": ("geheimnis", None), "Credentials.ts": ("geheimnis", None),
        "tests/secrets.py": ("test", None), "seed/secrets.py": ("daten", None),
        "secrets_gross.js": ("zu_gross", None)}


def test_ausschluss_muster_ist_daten(baum, e):
    for name in ("sql/seed_kunden.sql", "sql/SEED.sql", "Fixtures/a/b.py", "sql/schema.sql"):
        _schreibe(baum, name)
    _schreibe(baum, "dump.sql", b"x" * 1_500_000)
    assert _ausnahmen(baum, e) == {
        "sql/seed_kunden.sql": "daten", "sql/SEED.sql": "daten", "Fixtures/a/b.py": "daten", "sql/schema.sql": None,
        "dump.sql": "daten"}


def test_binaer_und_riesig_stuerzt_nicht(baum, e):
    _schreibe(baum, "binaer.py", b"\xff\xfe\x00")
    _schreibe(baum, "nul.py", b"x = 1\x00\n")
    gross = b"x" * 1_500_000
    _schreibe(baum, "riesig.js", gross)
    _schreibe(baum, "grenze.js", b"x" * (1024 * 1024))
    _schreibe(baum, "knapp.js", b"x" * (1024 * 1024 - 1))
    aus = _lesen(baum, e)
    assert (aus["binaer.py"].ausnahme, aus["binaer.py"].fingerabdruck) == ("nicht_lesbar", None)
    assert (aus["nul.py"].ausnahme, aus["nul.py"].fingerabdruck) == ("nicht_lesbar", None)
    assert (aus["riesig.js"].ausnahme, aus["riesig.js"].fingerabdruck) == (
        "zu_gross", hashlib.sha256(gross).hexdigest())
    assert (aus["grenze.js"].ausnahme, aus["knapp.js"].ausnahme) == ("zu_gross", None)


def test_lesefehler_ist_nicht_lesbar(baum, e, monkeypatch):
    _schreibe(baum, "a.py")
    _schreibe(baum, "tests/b.py")

    def scheitern(self, *args, **kwargs):
        raise PermissionError("gesperrt")

    monkeypatch.setattr(Path, "open", scheitern)
    assert {rel: (u.ausnahme, u.fingerabdruck) for rel, u in _lesen(baum, e).items()} == {
        "a.py": ("nicht_lesbar", None), "tests/b.py": ("test", None)}


def test_uebersprungene_ordner_erscheinen_nicht(baum, e):
    for ordner in (".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", "coverage"):
        _schreibe(baum, f"claw/{ordner}/tief/a.py")
    _schreibe(baum, "claw/a.py")
    assert set(_lesen(baum, e)) == {"claw/a.py"}


def test_ausschluss_namen_des_loops_werden_nicht_betreten(baum, e):
    for name in ("claw/a.py", "claw/fremdcode/b.py", "dist/c.py"):
        _schreibe(baum, name)
    aus = einheiten(baum, "x", WURZEL, e, ausschluss_namen=frozenset({"fremdcode"}))
    assert [u.rel for u in aus] == ["spaces/x/claw/a.py"]  # die eigene Liste (`dist`) gilt weiter


def test_ausschluss_pfade_des_loops_werden_nicht_betreten(baum, e, monkeypatch):
    for name in ("a.py", "fremd/b.py", "fremd/tief/c.py", "claw/fremd/d.py", "fremdling/e.py"):
        _schreibe(baum, name)
    betreten: list[str] = []
    echt = os.scandir

    def merken(pfad):
        betreten.append(Path(pfad).name)
        return echt(pfad)

    monkeypatch.setattr(os, "scandir", merken)
    aus = einheiten(baum, "x", WURZEL, e, ausschluss_pfade=frozenset({"spaces/x/fremd"}))
    assert [u.rel for u in aus] == ["spaces/x/a.py", "spaces/x/claw/fremd/d.py", "spaces/x/fremdling/e.py"]
    assert "tief" not in betreten and betreten.count("fremd") == 1  # nur `claw/fremd`


def test_js_tests_sind_tests(baum, e):
    for name in ("x.test.js", "x.spec.js", "x.js"):
        _schreibe(baum, name)
    assert _ausnahmen(baum, e) == {"x.test.js": "test", "x.spec.js": "test", "x.js": None}


def test_symlinks_werden_nicht_verfolgt(baum, e):
    _schreibe(baum, "a.py")
    ziel = baum / "fremd"
    ziel.mkdir()
    (ziel / "b.py").write_bytes(b"x = 1\n")
    try:
        os.symlink(ziel, baum / WURZEL / "ordner", target_is_directory=True)
        os.symlink(ziel / "b.py", baum / WURZEL / "datei.py")
        os.symlink(baum / "gibt_es_nicht", baum / WURZEL / "tot.py")
    except (OSError, NotImplementedError):
        pytest.skip("Symlink-Recht fehlt")
    assert set(_lesen(baum, e)) == {"a.py"}


@pytest.mark.skipif(sys.platform != "win32", reason="Junctions gibt es nur unter Windows")
def test_junctions_werden_nicht_verfolgt(baum, e):
    import _winapi

    _schreibe(baum, "a.py")
    ziel = baum / "fremd"
    ziel.mkdir()
    (ziel / "b.py").write_bytes(b"x = 1\n")
    _winapi.CreateJunction(str(ziel), str(baum / WURZEL / "ordner"))
    assert set(_lesen(baum, e)) == {"a.py"}


def test_fehlende_wurzel_gibt_leere_liste(baum, e):
    assert einheiten(baum, "y", "spaces/y", e) == []


def test_bereich():
    assert bereich_von("spaces/x/claw/a.py", "spaces/x") == "claw"
    assert bereich_von("spaces/x/claw/tief/a.py", "spaces/x/") == "claw"
    assert bereich_von("spaces/x/a.py", "spaces/x") == "(Wurzel)"
    assert bereich_von("claw/a.py", ".") == "claw"


# ---------- Nicht erfasste Dateien ----------

def test_nicht_erfasst_zaehlt_je_bereich_und_endung(baum, e):
    for rel in ("docs/a.md", "docs/tief/B.MD", "docs/bild.png", "docs/skript.py", "docs/LICENSE", "liesmich.md",
                "docs/.gitkeep", "node_modules/x.md", "docs/node_modules/y.md"):
        _schreibe(baum, rel)
    assert nicht_erfasst(baum, WURZEL, e) == {
        "docs": {".md": 2, ".png": 1, "": 1}, "(Wurzel)": {".md": 1}}
    assert nicht_erfasst(baum, WURZEL, e, ausschluss_namen={"tief"})["docs"][".md"] == 1
