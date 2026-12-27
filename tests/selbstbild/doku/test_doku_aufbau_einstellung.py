"""Selbstdoku Stufe 1, Task 1: Abschnitt `doku.aufbau` der Regeldatei (Vorgaben, Fenster, Pruefung)."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest
from doku_vm import VORLAGE

from selbstbild.doku.aufbau.einstellung import AufbauEinstellung, einstellung, im_fenster
from selbstbild.doku.konfig import Konfig, KonfigFehler, aus_regeln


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
