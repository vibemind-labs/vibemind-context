"""Abgelaufene Anmeldung der Claude-CLI: erkennen, merken, melden, von selbst wieder vergessen."""

import dataclasses
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from doku_vm import laden  # noqa: E402
from selbstbild.doku import anmeldung, rowboat_seiten
from selbstbild.doku import judge as jg
from test_doku_aufbau_seiten import _anstoss, _doku, _tick, bereit, fx  # noqa: F401
from test_doku_judge import NOCH_WAHR, FakeBudget, FakeLaufzeit, _frage

JETZT = datetime(2026, 12, 29, 22, 3, tzinfo=timezone(timedelta(hours=1)))
ABGELAUFEN = ("Failed to authenticate: OAuth session expired and could not be refreshed. Run `claude auth login` in a "
              "terminal")
AUS = json.dumps({"is_error": True, "result": ABGELAUFEN})


@pytest.fixture
def konfig(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lokal"))
    monkeypatch.setattr(anmeldung, "ANMELDEDATEI", tmp_path / "heim" / ".credentials.json")
    return dataclasses.replace(laden(), marker=tmp_path / "lokal" / "anstoss")


def _status(angemeldet, gesehen=None):
    def lauf(argv, **_kw):
        if gesehen is not None:
            gesehen.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0 if angemeldet else 1, json.dumps({"loggedIn": angemeldet}), "")
    return lauf


def _anmelden(zeit):
    """Die CLI hat ihre Anmeldedatei zu `zeit` geschrieben."""
    anmeldung.ANMELDEDATEI.parent.mkdir(parents=True, exist_ok=True)
    anmeldung.ANMELDEDATEI.write_text("{}", encoding="utf-8")
    os.utime(anmeldung.ANMELDEDATEI, (zeit.timestamp(), zeit.timestamp()))


# ---------- erkennen ----------

@pytest.mark.parametrize("stdout, stderr", [
    (AUS, ""), (json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}), ""),
    (ABGELAUFEN, ""), ("", ABGELAUFEN)])
def test_erkennt_die_fehlende_anmeldung(stdout, stderr):
    assert anmeldung.fehlt(stdout, stderr)


@pytest.mark.parametrize("stdout, stderr", [
    ("", ""), (None, None), (json.dumps({"is_error": True, "result": "API Error: 529 Overloaded"}), ""),
    (json.dumps({"is_error": False, "result": ABGELAUFEN}), ""),  # Text des Modells, keine Meldung der CLI
    ("[]", "")])
def test_anderer_fehler_ist_keine_fehlende_anmeldung(stdout, stderr):
    assert not anmeldung.fehlt(stdout, stderr)


# ---------- der Aufruf ----------

def test_aufruf_nennt_den_grund_und_merkt_den_beginn(konfig):
    for minuten in (0, 15):
        antwort = jg.befragen(_frage(), konfig, laufzeit=FakeLaufzeit("", returncode=1, stdout=AUS),
                              budget=FakeBudget(), jetzt=JETZT + timedelta(minutes=minuten))
        assert antwort == (None, "exit:1:anmeldung")
    assert anmeldung.lesen(konfig) == (JETZT, JETZT + timedelta(minutes=15))


def test_anderer_exit_code_bleibt_wie_er_ist(konfig):
    lauf = FakeLaufzeit("", returncode=1, stdout="kaputt")
    assert jg.befragen(_frage(), konfig, laufzeit=lauf, budget=FakeBudget()) == (None, "exit:1")
    assert anmeldung.lesen(konfig) is None


def test_gelungener_aufruf_vergisst_sie(konfig):
    anmeldung.merken(konfig, JETZT)
    assert jg.befragen(_frage(), konfig, laufzeit=FakeLaufzeit(NOCH_WAHR), budget=FakeBudget())[1] == "ok"
    assert anmeldung.lesen(konfig) is None


def test_nicht_schreibbare_merkdatei_bricht_nichts_ab(konfig):
    anmeldung.pfad(konfig).mkdir(parents=True)
    lauf = FakeLaufzeit("", returncode=1, stdout=AUS)
    assert jg.befragen(_frage(), konfig, laufzeit=lauf, budget=FakeBudget()) == (None, "exit:1:anmeldung")


@pytest.mark.parametrize("inhalt", ["", "[]", '{"seit": 5}', '{"seit": "gestern", "zuletzt": "heute"}'])
def test_kaputte_merkdatei_gilt_als_keine(konfig, inhalt):
    anmeldung.pfad(konfig).parent.mkdir(parents=True)
    anmeldung.pfad(konfig).write_text(inhalt, encoding="utf-8")
    assert anmeldung.lesen(konfig) is None and anmeldung.hinweise(konfig) == []


# ---------- nachsehen ----------

def test_neue_anmeldung_wird_ohne_modellaufruf_bemerkt(konfig):
    anmeldung.merken(konfig, JETZT)
    _anmelden(JETZT + timedelta(minutes=55))
    gesehen = []
    anmeldung.nachsehen(konfig, laufzeit=_status(True, gesehen))
    assert anmeldung.lesen(konfig) is None and gesehen == [["auth", "status", "--json"]]


def test_status_allein_genuegt_nicht(konfig):
    """`auth status` meldet auch eine nicht mehr erneuerbare Anmeldung als angemeldet: Erst eine nach dem Fehler neu
    geschriebene Anmeldedatei zaehlt."""
    anmeldung.merken(konfig, JETZT)
    gesehen = []
    anmeldung.nachsehen(konfig, laufzeit=_status(True, gesehen))  # Datei fehlt
    _anmelden(JETZT - timedelta(minutes=1))
    anmeldung.nachsehen(konfig, laufzeit=_status(True, gesehen))
    assert anmeldung.lesen(konfig) is not None and gesehen == []


def test_geleerte_anmeldedatei_ist_keine_anmeldung(konfig):
    anmeldung.merken(konfig, JETZT)
    _anmelden(JETZT + timedelta(minutes=1))
    anmeldung.nachsehen(konfig, laufzeit=_status(False))
    assert anmeldung.lesen(konfig) is not None


def test_nachsehen_wirft_nie_und_kostet_ohne_merkdatei_nichts(konfig):
    def wirft(*_a, **_kw):
        raise subprocess.TimeoutExpired("claude", 1)

    anmeldung.nachsehen(konfig, laufzeit=wirft)
    anmeldung.merken(konfig, JETZT)
    _anmelden(JETZT + timedelta(minutes=1))
    anmeldung.nachsehen(konfig, laufzeit=wirft)
    assert anmeldung.lesen(konfig) is not None


# ---------- Seite und Tick ----------

def test_hinweis_steht_oben_auf_der_zustandsseite(konfig, tmp_path):
    from test_doku_rowboat_seiten import _graph

    anmeldung.merken(konfig, JETZT)
    (zeile,) = anmeldung.hinweise(konfig)
    assert "29.12.2026 22:03" in zeile and "claude auth login" in zeile and ABGELAUFEN not in zeile
    ohne = rowboat_seiten.seite_zustand(_graph(), None, {"offen": []})
    mit = rowboat_seiten.seite_zustand(_graph(), None, {"offen": []}, hinweise=[zeile])
    assert mit.index(zeile) < mit.index("## Ketten") and mit.replace(f"{zeile}\n\n", "") == ohne


def test_tick_schreibt_den_hinweis_und_nimmt_ihn_wieder_weg(bereit, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(anmeldung, "ANMELDEDATEI", tmp_path / "heim" / ".credentials.json")
    seite, meldungen = _doku(bereit) / "Zustand.md", []
    anmeldung.merken(bereit.konfig, JETZT)
    assert _tick(bereit, melden=meldungen.append).uebersprungen == "keine_aenderung"
    assert "claude auth login" in seite.read_text(encoding="utf-8")
    assert [m for m in meldungen if m.startswith("Anmeldung:")] == [f"Anmeldung: {anmeldung.satz(bereit.konfig)}"]
    anmeldung.vergessen(bereit.konfig)
    meldungen.clear()
    _anstoss(bereit)
    _tick(bereit, melden=meldungen.append)
    assert "claude auth login" not in seite.read_text(encoding="utf-8")
    assert not any(m.startswith("Anmeldung:") for m in meldungen)


def test_uebersprungener_tick_meldet_sie_trotzdem(bereit):  # noqa: F811
    _tick(bereit)
    anmeldung.merken(bereit.konfig, JETZT)
    meldungen = []
    assert _tick(bereit, melden=meldungen.append).uebersprungen == "kein_anstoss"
    assert any(m.startswith("Anmeldung:") for m in meldungen)
