"""Selbstdoku Stufe 1, Task 5: Antwort-Speicher, Stand je Space und Abgleich."""
from __future__ import annotations

import dataclasses
import json
import stat
from pathlib import Path

import pytest
from doku_vm import laden

from selbstbild.doku.aufbau import speicher
from selbstbild.doku.aufbau.einheiten import Einheit
from selbstbild.doku.aufbau.speicher import (
    Abgleich,
    Eintrag,
    abgleichen,
    antwort_holen,
    antwort_merken,
    antwort_schluessel,
    antworten_pruefen,
    schluessel,
    stand_laden,
    stand_pfad,
    stand_text,
)
from selbstbild.doku.konfig import Konfig

PRUEFPUNKT = "aufbau_viele_dateien_fehlen"


@pytest.fixture
def konfig(tmp_path: Path) -> Konfig:
    return dataclasses.replace(laden(), marker=tmp_path / "lokal" / "anstoss")


def _antworten(konfig: Konfig) -> Path:
    return konfig.marker.parent / "aufbau-antworten.jsonl"


def _einheit(rel: str, fingerabdruck: str | None = "A", ausnahme: str | None = None) -> Einheit:
    return Einheit(rel, "x", "(Wurzel)", fingerabdruck, ausnahme)


def _fertige(anzahl: int) -> dict[str, Eintrag]:
    return {f"f{i:02}.py": Eintrag("fertig", "A", f"Datei {i}.") for i in range(anzahl)}


def _einheiten_ohne(stand: dict[str, Eintrag], fehlend: int) -> list[Einheit]:
    """Einheiten zu allen Eintraegen ausser den ersten `fehlend`."""
    return [_einheit(rel) for rel in sorted(stand)[fehlend:]]


# ---------- Antwort-Speicher ----------

def test_schluessel_trennt_art_fingerabdruck_und_fassung(monkeypatch):
    vorher = schluessel("datei", "A")
    assert vorher == schluessel("datei", "A")
    assert len({vorher, schluessel("stufe", "A"), schluessel("datei", "B")}) == 3
    monkeypatch.setattr(speicher, "FASSUNG", "2")
    assert schluessel("datei", "A") != vorher


def test_antwort_ueberlebt_neustart(konfig):
    text = 'Zeile 1\nZeile "2" mit ä und \u2028 Trenner'
    antwort_merken(konfig, schluessel("datei", "A"), text)
    # nichts wird im Prozess gehalten: die Datei allein traegt die Antwort
    zeilen = _antworten(konfig).read_bytes().split(b"\n")
    assert len(zeilen) == 2 and zeilen[1] == b""
    assert antwort_holen(konfig, schluessel("datei", "A")) == text
    assert antwort_holen(konfig, schluessel("datei", "B")) is None


def test_antwort_ohne_datei(konfig):
    assert antwort_holen(konfig, schluessel("datei", "A")) is None


def test_spaetere_antwort_gewinnt(konfig):
    for text in ("alt", "neu"):
        antwort_merken(konfig, "s", text)
    assert antwort_holen(konfig, "s") == "neu"


def test_kaputte_zeilen_werden_uebergangen(konfig):
    antwort_merken(konfig, "s", "gut")
    with _antworten(konfig).open("ab") as f:
        f.write(b'\xff\xfe\n[1]\n\n{"schluessel": "s", "antwort": 7}\n{"schluessel": "s"}\n')
    assert antwort_holen(konfig, "s") == "gut"


def test_antwort_nach_abgerissener_zeile_geht_nicht_verloren(konfig):
    antwort_merken(konfig, "s", "gut")
    with _antworten(konfig).open("ab") as f:
        f.write(b'{"antwort": "abgeris')
    antwort_merken(konfig, "t", "danach")
    assert antwort_holen(konfig, "s") == "gut"
    assert antwort_holen(konfig, "t") == "danach"


def test_unlesbarer_antwort_speicher_ist_kein_leerer(konfig):
    """Sonst gaelte jede bezahlte Antwort als nie gekauft. Ein Ordner an der Stelle laesst sich nicht lesen."""
    assert antwort_schluessel(konfig) == frozenset()
    _antworten(konfig).mkdir(parents=True)
    for lesen in (lambda: antwort_holen(konfig, "s"), lambda: antwort_schluessel(konfig),
                  lambda: antworten_pruefen(konfig)):
        with pytest.raises(OSError):
            lesen()


def test_antworten_pruefen_aendert_keine_antwort(konfig):
    antworten_pruefen(konfig)  # noch keine Datei, auch kein Ordner
    antwort_merken(konfig, "s", "gut")
    vorher = _antworten(konfig).read_bytes()
    antworten_pruefen(konfig)
    assert _antworten(konfig).read_bytes() == vorher


def test_antworten_pruefen_bemerkt_den_schreibschutz(konfig):
    antwort_merken(konfig, "s", "gut")
    _antworten(konfig).chmod(stat.S_IREAD)
    try:
        with pytest.raises(OSError):
            antworten_pruefen(konfig)
        assert antwort_holen(konfig, "s") == "gut"
    finally:
        _antworten(konfig).chmod(stat.S_IREAD | stat.S_IWRITE)


# ---------- Stand im Repo ----------

def test_stand_text_ist_stabil():
    a, b = Eintrag("fertig", "A", "Liest Körbe."), Eintrag("offen", "B", fehlversuche=2)
    text = stand_text({"b.py": b, "a.py": a})
    assert text == stand_text({"a.py": a, "b.py": b})
    assert text == (
        '{"fingerabdruck": "A", "kennung": "a.py", "kurz": "Liest Körbe.", "zustand": "fertig"}\n'
        '{"fehlversuche": 2, "fingerabdruck": "B", "kennung": "b.py", "zustand": "offen"}\n')
    assert stand_text({}) == ""


def test_stand_hin_und_zurueck(tmp_path):
    stand = {
        "a.py": Eintrag("fertig", "A", "Kurz \u2028 Text.", lauf="7", commit="abc"),
        "b.py": Eintrag("zurueckgestellt", "B", grund="ungueltig", fehlversuche=3),
        "c.py": Eintrag("ausgenommen", grund="geheimnis"),
    }
    pfad = stand_pfad(tmp_path, "x")
    assert pfad == tmp_path / "docs" / "selbstdoku" / "x.jsonl"
    pfad.parent.mkdir(parents=True)
    pfad.write_bytes(stand_text(stand).encode("utf-8"))
    assert stand_laden(tmp_path, "x") == stand
    pfad.write_bytes(pfad.read_bytes().replace(b"\n", b"\r\n"))  # Auschecken mit autocrlf
    assert stand_laden(tmp_path, "x") == stand


def test_stand_ohne_datei(tmp_path):
    assert stand_laden(tmp_path, "_stufen") == {}


@pytest.mark.parametrize("kaputt", [
    b"<<<<<<< HEAD", b"\xff", b"[]", b'{"zustand": "offen"}', b'{"kennung": "b.py"}',
    b'{"kennung": "b.py", "zustand": "quatsch"}',
    b'{"kennung": "b.py", "zustand": "offen", "kurz": 3}',
    b'{"kennung": "b.py", "zustand": "offen", "fehlversuche": "3"}',
])
def test_kaputte_standzeile_wird_uebergangen(tmp_path, kaputt):
    pfad = stand_pfad(tmp_path, "x")
    pfad.parent.mkdir(parents=True)
    gut = json.dumps({"kennung": "a.py", "zustand": "fertig", "unbekannt": 1}).encode()
    pfad.write_bytes(kaputt + b"\n" + gut + b"\n")
    assert stand_laden(tmp_path, "x") == {"a.py": Eintrag("fertig")}


# ---------- Abgleich ----------

def test_neue_dateien_werden_offen_und_sortiert():
    stand: dict[str, Eintrag] = {}
    ergebnis = abgleichen(stand, [_einheit("b.py"), _einheit("a.py")], baum_leer=False)
    assert ergebnis == Abgleich(("a.py", "b.py"), frozenset(), (), None)
    assert stand == {"a.py": Eintrag("offen", "A"), "b.py": Eintrag("offen", "A")}


def test_geaenderte_datei_wird_offen_und_behaelt_kurz():
    stand = {"a.py": Eintrag("fertig", "A", "x")}
    ergebnis = abgleichen(stand, [_einheit("a.py", "B")], baum_leer=False)
    assert stand == {"a.py": Eintrag("offen", "B", "x")}
    assert ergebnis == Abgleich(("a.py",), frozenset({"a.py"}), (), None)


@pytest.mark.parametrize("zustand", ["offen", "zurueckgestellt"])
def test_geaenderte_datei_beginnt_neu_zu_zaehlen(zustand):
    stand = {"a.py": Eintrag(zustand, "A", "x", grund="ungueltig", fehlversuche=3)}
    ergebnis = abgleichen(stand, [_einheit("a.py", "B")], baum_leer=False)
    assert stand == {"a.py": Eintrag("offen", "B", "x")}
    assert ergebnis == Abgleich(("a.py",), frozenset(), (), None)


@pytest.mark.parametrize(("zustand", "offen"), [("fertig", ()), ("zurueckgestellt", ()), ("offen", ("a.py",))])
def test_gleicher_fingerabdruck_bleibt(zustand, offen):
    def eintrag() -> Eintrag:
        return Eintrag(zustand, "A", "x", lauf="7", commit="abc", grund="g", fehlversuche=2)
    stand = {"a.py": eintrag()}
    ergebnis = abgleichen(stand, [_einheit("a.py")], baum_leer=False)
    assert stand == {"a.py": eintrag()}
    assert ergebnis == Abgleich(offen, frozenset(), (), None)


@pytest.mark.parametrize("fingerabdruck", ["A", None])
def test_ausnahme_verdraengt_beschreibung(fingerabdruck):
    stand = {"a.py": Eintrag("fertig", "A", "x", lauf="7", commit="abc")}
    ergebnis = abgleichen(stand, [_einheit("a.py", fingerabdruck, "geheimnis")], baum_leer=False)
    assert stand == {"a.py": Eintrag("ausgenommen", fingerabdruck, grund="geheimnis")}
    assert ergebnis == Abgleich((), frozenset(), (), None)


def test_ausnahme_entfallen_wird_offen():
    """Auch bei gleichem Fingerabdruck, z. B. nach einer Aenderung der Ausschluss-Muster."""
    stand = {"a.py": Eintrag("ausgenommen", "A", grund="daten")}
    ergebnis = abgleichen(stand, [_einheit("a.py")], baum_leer=False)
    assert stand == {"a.py": Eintrag("offen", "A")}
    assert ergebnis == Abgleich(("a.py",), frozenset(), (), None)


def test_fehlende_datei_wird_entfernt():
    stand = _fertige(10)
    ergebnis = abgleichen(stand, _einheiten_ohne(stand, 1), baum_leer=False)
    assert ergebnis == Abgleich((), frozenset(), ("f00.py",), None)
    assert len(stand) == 9 and "f00.py" not in stand


def test_genau_zwanzig_prozent_werden_entfernt():
    """Neue Dateien zaehlen nicht zur Bezugsgroesse."""
    stand = _fertige(10)
    ergebnis = abgleichen(stand, [*_einheiten_ohne(stand, 2), _einheit("neu.py")], baum_leer=False)
    assert ergebnis == Abgleich(("neu.py",), frozenset(), ("f00.py", "f01.py"), None)


def test_viele_fehlen_entfernt_nichts():
    """3 von 10 fehlen; die neuen Dateien duerfen den Anteil nicht unter die Grenze druecken."""
    stand = _fertige(10)
    neue = [_einheit(f"neu{i}.py") for i in range(10)]
    ergebnis = abgleichen(stand, [*_einheiten_ohne(stand, 3), *neue], baum_leer=False)
    assert ergebnis.entfernt == () and ergebnis.pruefpunkt == PRUEFPUNKT
    assert _fertige(10).items() <= stand.items()
    assert len(ergebnis.offen) == 10  # neue Dateien werden trotz Sperre aufgenommen


def test_leerer_baum_entfernt_nichts():
    stand = _fertige(3)
    ergebnis = abgleichen(stand, [], baum_leer=True)
    assert ergebnis == Abgleich((), frozenset(), (), PRUEFPUNKT)
    assert stand == _fertige(3)


def test_leerer_baum_sperrt_unabhaengig_vom_anteil():
    stand = _fertige(10)
    ergebnis = abgleichen(stand, _einheiten_ohne(stand, 1), baum_leer=True)
    assert ergebnis == Abgleich((), frozenset(), (), PRUEFPUNKT)
    assert stand == _fertige(10)
