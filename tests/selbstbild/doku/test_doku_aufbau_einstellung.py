"""Selbstdoku Stufe 1, Task 1: Abschnitt `doku.aufbau` der Regeldatei (Vorgaben, Fenster, Pruefung)."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from doku_vm import VORLAGE

from selbstbild.doku.aufbau.einstellung import AufbauEinstellung, einstellung, fuer_aufbau, im_fenster, zweig_fuer
from selbstbild.doku.konfig import Konfig, KonfigFehler, SpaceKonfig, aus_regeln

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "aufbau_regeln" / "selbstbild.yaml"
STUFE7 = Path(__file__).resolve().parents[3] / "docs" / "selbstbild" / "STUFE7.md"


def _laden(tmp_path: Path, aufbau: str | None = None) -> Konfig:
    """Konfig aus einer Regeldatei mit der Vorlage als `doku:`; `aufbau` ist der YAML-Wert des Abschnitts."""
    text = VORLAGE.read_text(encoding="utf-8") + (f"\naufbau: {aufbau}\n" if aufbau is not None else "")
    doku = "".join(f"  {z}\n" if z.strip() else "\n" for z in text.splitlines())
    (tmp_path / "selbstbild.yaml").write_text("name: probe\ndoku:\n" + doku, encoding="utf-8")
    return aus_regeln(tmp_path)


@pytest.fixture
def konfig(tmp_path: Path) -> Konfig:
    return _laden(tmp_path)


def test_vorgaben_ohne_abschnitt(konfig):
    assert konfig.aufbau == {}
    assert einstellung(konfig) == AufbauEinstellung(
        aktiv=False, spaces=(), agent="doku-beschreiber", modell="haiku", von=time(22, 0), bis=time(0, 0),
        je_lauf=10, je_lauf_fenster=20, reserve=100,
        endungen=frozenset({".py", ".ts", ".tsx", ".js", ".sql", ".ps1", ".sh"}),
        ausschluss=("*seed*", "*fixture*", "*dump*", "*beispiel-daten*"), max_zeichen=24000, karte="hauptzweig")


def test_vorgaben_ohne_doku_abschnitt(tmp_path):
    konfig = aus_regeln(tmp_path)
    assert konfig.aufbau == {} and einstellung(konfig).aktiv is False


def test_eigene_werte(tmp_path):
    konfig = _laden(tmp_path, '{aktiv: true, spaces: [a, b], agent: x, modell: sonnet, von: "01:30", bis: "05:00", '
                              'je_lauf: 1, je_lauf_fenster: 2, reserve: 3, endungen: [.py], ausschluss: [], '
                              'max_zeichen: 500, karte: loop}')
    assert einstellung(konfig) == AufbauEinstellung(
        aktiv=True, spaces=("a", "b"), agent="x", modell="sonnet", von=time(1, 30), bis=time(5, 0), je_lauf=1,
        je_lauf_fenster=2, reserve=3, endungen=frozenset({".py"}), ausschluss=(), max_zeichen=500, karte="loop")


def test_fenster_bis_mitternacht(konfig):
    e = einstellung(konfig)
    assert im_fenster(e, datetime(2026, 12, 27, 22, 0))
    assert im_fenster(e, datetime(2026, 12, 27, 23, 59))
    assert not im_fenster(e, datetime(2026, 12, 28, 0, 0))
    assert not im_fenster(e, datetime(2026, 12, 27, 21, 59))


def test_fenster_zaehlt_in_ortszeit(konfig):
    e = einstellung(konfig)
    ort = datetime(2026, 12, 27, 22, 0).astimezone()
    assert im_fenster(e, ort.astimezone(timezone.utc))
    assert not im_fenster(e, (ort - timedelta(minutes=1)).astimezone(timezone.utc))


def test_unbekannter_schluessel_ist_konfigfehler(tmp_path):
    with pytest.raises(KonfigFehler, match="aufbau: unbekannte Schluessel aktv"):
        _laden(tmp_path, "{aktv: true}")


def test_karte_nur_zwei_werte(tmp_path):
    with pytest.raises(KonfigFehler, match="aufbau.karte"):
        _laden(tmp_path, "{karte: sonstwas}")


@pytest.mark.parametrize(("wert", "meldung"), [
    ("[a]", "aufbau muss eine Zuordnung"),
    ("{aktiv: vielleicht}", "aufbau.aktiv"),
    ("{spaces: a}", "aufbau.spaces"),
    ("{spaces: null}", "aufbau.spaces"),
    ('{ausschluss: [""]}', "aufbau.ausschluss"),
    ("{endungen: [py]}", "aufbau.endungen"),
    ('{agent: " "}', "aufbau.agent"),
    ("{modell: 5}", "aufbau.modell"),
    ('{von: "24:00"}', "aufbau.von"),
    ("{von: 22:00}", "aufbau.von"),  # ohne Anfuehrungszeichen liest YAML eine Zahl
    ('{bis: "22:00"}', "von und bis"),  # gleich der Vorgabe von `von`
    ('{von: "00:00"}', "von und bis"),  # gleich der Vorgabe von `bis`
    ("{je_lauf: 0}", "aufbau.je_lauf "),
    ("{je_lauf_fenster: true}", "aufbau.je_lauf_fenster"),
    ("{reserve: -1}", "aufbau.reserve"),
    ("{max_zeichen: viel}", "aufbau.max_zeichen"),
    ("{karte: [loop]}", "aufbau.karte"),
])
def test_falsche_werte_nennen_den_schluessel(tmp_path, wert, meldung):
    with pytest.raises(KonfigFehler, match=meldung):
        _laden(tmp_path, wert)


# ---------- Bezugszweig je Repo (Task 2b) ----------

def test_zweige_aus_regeldatei(tmp_path):
    e = einstellung(_laden(tmp_path, '{zweige: {sub: feat/x, "": v1.2_a, vibemind-os/spaces/b: main}}'))
    assert e.zweige == (("sub", "feat/x"), ("", "v1.2_a"), ("vibemind-os/spaces/b", "main"))
    assert zweig_fuer(e, "sub") == "feat/x" and zweig_fuer(e, "") == "v1.2_a"
    assert zweig_fuer(e, "sub/innen") is None


def test_ohne_zweige_kein_bezug(konfig):
    e = einstellung(konfig)
    assert e.zweige == () and zweig_fuer(e, "") is None


def test_laengster_zweigname_ist_gueltig(tmp_path):
    assert zweig_fuer(einstellung(_laden(tmp_path, f"{{zweige: {{sub: {'x' * 200}}}}}")), "sub") == "x" * 200


@pytest.mark.parametrize("name", ["-x", "a..b", "a b", "", "x" * 201, "a//b", "a/", "a.lock", "/a", "a:b", "+a", "a\n",
                                  "HEAD", "head"])
def test_ungueltiger_zweigname_ist_konfigfehler(tmp_path, name):
    with pytest.raises(KonfigFehler, match="aufbau.zweige"):
        _laden(tmp_path, json.dumps({"zweige": {"sub": name}}))


@pytest.mark.parametrize("pfad", ["../x", "/x", "x/", "a/../b", "a//b", "./a", "a\\b", "C:/x", " "])
def test_ungueltiger_repo_pfad_ist_konfigfehler(tmp_path, pfad):
    with pytest.raises(KonfigFehler, match="aufbau.zweige"):
        _laden(tmp_path, json.dumps({"zweige": {pfad: "main"}}))


@pytest.mark.parametrize("wert", ["{zweige: [a]}", "{zweige: null}", "{zweige: {sub: 7}}", "{zweige: {7: main}}"])
def test_zweige_ist_eine_zuordnung_von_texten(tmp_path, wert):
    with pytest.raises(KonfigFehler, match="aufbau.zweige"):
        _laden(tmp_path, wert)


# ---------- Vorlage fuer die Regeldatei (Task 11) ----------

def _aufbau_zeilen(datei: Path) -> list[str]:
    zeilen = (z.strip() for z in datei.read_text(encoding="utf-8").splitlines())
    return [z for z in zeilen if z.startswith("aufbau: {")]


def test_regeldatei_mit_aufbau_block_laedt(tmp_path):
    shutil.copy(FIXTURE, tmp_path / "selbstbild.yaml")
    konfig = aus_regeln(tmp_path)
    e = einstellung(konfig)
    assert e.spaces == ("sales-claw",) and set(e.spaces) <= set(konfig.spaces)
    assert e.aktiv is False
    assert e.reserve == 100


def test_schnipsel_in_stufe7_ist_der_getestete_block():
    schnipsel = _aufbau_zeilen(STUFE7)
    assert len(schnipsel) == 1
    assert schnipsel == _aufbau_zeilen(FIXTURE)


# ---------- Eigene Spaces und Ausschluesse des Aufbau-Schritts ----------

def test_wurzeln_gelten_nur_fuer_den_aufbau_schritt(tmp_path):
    konfig = _laden(tmp_path, "{wurzeln: {neu: x/neu}, ausschluss_pfade: [x/neu/fremd]}")
    assert "neu" not in konfig.spaces and "x/neu/fremd" not in konfig.ausschluss_pfade
    eigen = fuer_aufbau(konfig)
    assert eigen.spaces["neu"] == SpaceKonfig("neu", "x/neu", "decorator")
    assert {n: s for n, s in eigen.spaces.items() if n != "neu"} == konfig.spaces
    assert eigen.ausschluss_pfade == konfig.ausschluss_pfade | {"x/neu/fremd"}
    assert fuer_aufbau(eigen) == eigen


def test_ohne_eigene_spaces_bleibt_die_konfig(konfig):
    assert fuer_aufbau(konfig) == konfig


def test_wurzel_eines_konfigurierten_space_ist_konfigfehler(tmp_path):
    vorhanden = next(iter(_laden(tmp_path).spaces))
    with pytest.raises(KonfigFehler, match=f"aufbau.wurzeln.*{vorhanden}"):
        _laden(tmp_path, f"{{wurzeln: {{{vorhanden}: x/y}}}}")


@pytest.mark.parametrize("wert", ["[a]", "null", "{neu: ''}", "{neu: ../x}", "{neu: /x}", "{neu: 7}", "{7: x}",
                                  "{'': x}", "{../neu: x}", "{_stufen: x}"])
def test_ungueltige_wurzeln_sind_konfigfehler(tmp_path, wert):
    with pytest.raises(KonfigFehler, match="aufbau.wurzeln"):
        _laden(tmp_path, f"{{wurzeln: {wert}}}")


@pytest.mark.parametrize("wert", ["a", "['']", "[../x]", "[7]", "null"])
def test_ungueltige_ausschluss_pfade_sind_konfigfehler(tmp_path, wert):
    with pytest.raises(KonfigFehler, match="aufbau.ausschluss_pfade"):
        _laden(tmp_path, f"{{ausschluss_pfade: {wert}}}")
