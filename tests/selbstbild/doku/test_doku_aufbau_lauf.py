"""Selbstdoku Stufe 1, Task 10: der Aufbau-Schritt als Ganzes, sein Platz im Tick und die Befehle `--status` und
`--einmal`. Echte kleine Git-Repos (aussen -> sub, je mit Gegenstelle); Modell und Budget sind Ersatz."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from doku_vm import VORLAGE
from test_doku_aufbau_hauptbaum import _commit, _einrichten, _git, _neu, _sha

from selbstbild.doku import __main__ as cli
from selbstbild.doku import konfig as konfig_modul
from selbstbild.doku import stand as st
from selbstbild.doku import tick as tk
from selbstbild.doku import judge, umschreiben
from selbstbild.doku.aufbau import baum, beschreiber, hauptbaum, karte, lauf, seiten, speicher, stoerungen
from selbstbild.doku.aufbau.einstellung import einstellung
from selbstbild.doku.aufbau.lauf import AufbauErgebnis, schritt
from selbstbild.doku.konfig import Konfig

TAG = datetime(2026, 12, 27, 21, 0)  # Ortszeit, ausserhalb des Fensters 22:00 bis 00:00
ABEND = datetime(2026, 12, 27, 22, 30)
AGENT = "doku-beschreiber"
FREIER_SPEICHER = karte.freier_speicher_mb  # vor dem Ersatz in `conftest.py`
KLIENT = "from kern.dienst import helfer\n\n\ndef start():\n    return helfer()\n"
DIENST = "def helfer():\n    return 1\n"
DATEIEN = {"kern/dienst.py": DIENST, "kern/klient.py": KLIENT, "rand/x.py": "def x():\n    return 2\n"}
STAND_A = "docs/selbstdoku/a.jsonl"


class Modell:
    """Ersatz fuer `subprocess.run`: beantwortet nur den claude-Befehl, mit festem JSON, und zaehlt."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.antwort: str | None = None  # None: gueltige Antwort je nach Prompt
        self.code = 0
        self.regel: Callable[[str], str | Exception | None] = lambda _prompt: None  # Antwort oder Fehler je Prompt

    def __call__(self, argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        assert "-p" in argv and argv[argv.index("--model") + 1] == "haiku"
        self.prompts.append(kw["input"])
        besonders = self.regel(kw["input"])
        if isinstance(besonders, Exception):
            raise besonders
        inhalt = {"kurz": "Tut etwas."}
        if "<<<STUFE" in kw["input"]:
            inhalt = {"kurz": "Teil des Systems.", "text": "Dieser Teil leistet etwas."}
        text = besonders or (self.antwort if self.antwort is not None else json.dumps(inhalt))
        return subprocess.CompletedProcess(argv, self.code, stdout=json.dumps({"result": text}), stderr="")

    @property
    def dateien(self) -> list[str]:
        """Beschriebene Dateien (Pfad-Block der Datei-Prompts), in der Reihenfolge der Aufrufe."""
        return [p.split("<<<PFAD\n", 1)[1].split("\n", 1)[0] for p in self.prompts if "<<<PFAD" in p]

    @property
    def stufen(self) -> list[str]:
        """Angefragte Stufen (`Bereich kern im Space a`, `Space a`, `System`), in der Reihenfolge der Aufrufe."""
        return [p.split("<<<STUFE\n", 1)[1].split("\n", 1)[0] for p in self.prompts if "<<<STUFE" in p]


class Budget:
    def __init__(self, grenze: int = 600, heute: int = 0) -> None:
        self.grenze, self.heute = grenze, heute
        self.agenten = [AGENT]
        self.buchungen: list[tuple[str, str]] = []

    def pruefen(self, agent: str, *, jetzt: Any = None) -> SimpleNamespace:
        if self.heute >= self.grenze:
            return SimpleNamespace(erlaubt=False, grund="tagesgrenze")
        self.heute += 1
        return SimpleNamespace(erlaubt=True, grund="ok")

    def buchen(self, agent: str, ergebnis: str, dauer_s: float, *, jetzt: Any = None) -> None:
        self.buchungen.append((agent, ergebnis))

    def tagesstand(self, *, jetzt: Any = None) -> dict[str, Any]:
        return {"agenten": [{"agent": a, "grenze": self.grenze, "heute": self.heute} for a in self.agenten]}


@dataclasses.dataclass
class Welt:
    konfig: Konfig
    aussen: Path
    sub: Path
    gegenstelle: Path  # `origin` von `sub`
    modell: Modell
    budget: Budget
    meldungen: list[str]
    zeit: datetime = ABEND

    def schritt(self, jetzt: datetime | None = None, **kw: Any) -> AufbauErgebnis:
        """Ein Schritt; ohne `jetzt` eine Sekunde nach dem vorigen und mit neuem Holen (Abholzeiten vergessen)."""
        if jetzt is None:
            jetzt = self.zeit = self.zeit + timedelta(seconds=1)
            (hauptbaum._wurzel(self.konfig).with_name(
                f"{hauptbaum._wurzel(self.konfig).name}.geholt.json")).unlink(missing_ok=True)
        return schritt(self.konfig, jetzt=jetzt, laufzeit=self.modell, budget=self.budget,
                       melden=self.meldungen.append, **kw)

    def aufbau(self, **neu: Any) -> None:
        self.konfig = dataclasses.replace(self.konfig, aufbau={**self.konfig.aufbau, **neu})

    def stand(self, kennung: str = "a") -> dict[str, speicher.Eintrag]:
        return speicher.stand_laden(self.aussen, kennung)

    def zustaende(self) -> dict[str, str]:
        return {rel.removeprefix("sub/"): e.zustand for rel, e in self.stand().items()}

    def status(self) -> str:
        return _git(self.aussen, "status", "--porcelain", "--ignore-submodules=all", "--untracked-files=all")


@pytest.fixture
def welt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Welt:
    lokal = tmp_path / "lokal"
    monkeypatch.setenv("LOCALAPPDATA", str(lokal))
    gegenstelle = _neu(tmp_path / "gegenstelle", "README.md", "sub\n")
    for name, text in DATEIEN.items():
        _commit(gegenstelle, name, text)
    aussen = _neu(tmp_path / "aussen", "README.md", "aussen\n")
    hooks = tmp_path / "keine_hooks"
    hooks.mkdir()
    _git(aussen, "config", "core.hooksPath", hooks.as_posix())
    _git(aussen, "submodule", "add", "-q", str(gegenstelle), "sub")
    sub = aussen / "sub"
    _einrichten(sub)
    _git(sub, "remote", "set-head", "origin", "-a")
    roh = yaml.safe_load(VORLAGE.read_text(encoding="utf-8"))
    roh.update({
        "spaces": {"a": {"wurzel": "sub", "mcp_muster": "werkzeuge"}}, "zweig": None, "weitere_doku": [],
        "marker": str(lokal / "VibeMind" / "doku_loop" / "anstoss"), "waechter_zustandsdatei": "logs/w.json",
        "rowboat_wissen": str(lokal / "rowboat"), "claude_bin": "C:/nirgends/claude.exe",
        "budget_modul": "scripts/kein_budget.py", "aufbau": {"aktiv": True, "spaces": ["a"]}})
    _commit(aussen, "config/dienste.yaml", "dienste: {}\n")
    _commit(aussen, "config/doku_loop.yaml", yaml.safe_dump(roh, allow_unicode=True))
    bar = tmp_path / "aussen.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(aussen), str(bar)], check=True, capture_output=True, timeout=60)
    _git(aussen, "remote", "add", "origin", str(bar))
    _git(aussen, "fetch", "-q", "origin")
    _git(aussen, "remote", "set-head", "origin", "-a")
    konfig = konfig_modul.laden(aussen / "config" / "doku_loop.yaml")
    assert konfig.repo == aussen.resolve() and konfig.marker.is_relative_to(tmp_path)
    return Welt(konfig, aussen, sub, gegenstelle, Modell(), Budget(), [])


@pytest.fixture
def leser(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Zaehlt die Aufrufe des Einlesers der Dateien (je Aufruf der Space)."""
    echt, aufrufe = lauf.einheiten, []

    def gezaehlt(baum: Path, space: str, *a: Any, **kw: Any) -> Any:
        aufrufe.append(space)
        return echt(baum, space, *a, **kw)

    monkeypatch.setattr(lauf, "einheiten", gezaehlt)
    return aufrufe


def _seiten_hash(konfig: Konfig) -> tuple[tuple[str, str], ...]:
    zeiger = seiten._zeiger_lesen(seiten.zeiger_pfad(konfig))
    assert zeiger is not None
    return zeiger.seiten


# ---------- Ablauf ----------

def test_inaktiv_tut_nichts(welt):
    welt.aufbau(aktiv=False)
    vorher = _sha(welt.aussen)
    assert welt.schritt(ABEND) == AufbauErgebnis(0, 0, 0, 0, None, None)
    assert welt.modell.prompts == [] and _sha(welt.aussen) == vorher and welt.status() == ""
    assert not st.lokaler_ordner(welt.konfig).exists()


def test_erstlauf_nur_im_fenster(welt):
    erg = welt.schritt(TAG)
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (0, 3, None) and welt.modell.prompts == []
    assert _git(welt.aussen, "log", "-1", "--format=%s").strip() == (
        "docs(selbstdoku): 0 Dateien beschrieben, 3 offen")
    erg = welt.schritt(ABEND)
    # drei Dateien, zwei Bereiche, Space, System
    assert (erg.beschrieben, erg.aus_speicher, erg.stufen, erg.offen, erg.abbruch) == (3, 0, 4, 0, None)
    assert len(welt.modell.prompts) == 7 and welt.budget.buchungen == [(AGENT, "ok")] * 7
    assert erg.commit == _sha(welt.aussen) and welt.status() == ""
    assert set(_git(welt.aussen, "show", "--name-only", "--format=", "HEAD").split()) == {
        STAND_A, "docs/selbstdoku/_stufen.jsonl"}
    assert _git(welt.aussen, "log", "-1", "--format=%B").strip() == "docs(selbstdoku): 3 Dateien beschrieben, 0 offen"
    assert b"\r" not in (welt.aussen / STAND_A).read_bytes()


def test_reihenfolge_und_aufruflisten_kommen_aus_der_karte(welt):
    welt.schritt(ABEND)
    assert welt.modell.dateien == ["sub/kern/dienst.py", "sub/kern/klient.py", "sub/rand/x.py"]
    dienst, klient = welt.modell.prompts[:2]
    assert "<<<WIRD_GERUFEN\n- sub/kern/klient.py (start)" in dienst and "<<<RUFT" not in dienst
    assert "<<<RUFT\n- sub/kern/dienst.py (helfer)" in klient
    bereich = next(p for p in welt.modell.prompts if "Bereich kern im Space a" in p)
    assert "<<<KANTEN\nsub/kern/klient.py ruft sub/kern/dienst.py (1)" in bereich


def test_eintrag_traegt_lauf_und_commit(welt):
    st.stand_schreiben(welt.konfig, st.Stand(lauf_nr=4, letzter_tick="2026-12-27T22:00:00"))
    welt.schritt(ABEND)
    e = welt.stand()["sub/rand/x.py"]
    assert (e.zustand, e.kurz, e.commit, e.grund, e.fehlversuche) == (
        "fertig", "Tut etwas.", _sha(welt.gegenstelle), None, 0)
    assert e.lauf == "2026-12-27T22:30:00#5"


def test_lauf_kennung_ist_die_des_ticks(welt):
    """Im Tick ist der Stand schon mit der Nummer dieses Laufs gespeichert."""
    st.stand_schreiben(welt.konfig, st.Stand(lauf_nr=5, letzter_tick=ABEND.isoformat()))
    assert lauf._lauf_kennung(welt.konfig, ABEND) == "2026-12-27T22:30:00#5"


def test_zweiter_lauf_ohne_aenderung_ruft_nichts(welt, leser, monkeypatch):
    welt.schritt()
    kopf, anzahl = _sha(welt.aussen), len(welt.modell.prompts)
    assert leser == ["a"]
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None)
    assert leser == ["a"]  # frueher Ausstieg: nichts eingelesen
    # auch ohne fruehen Ausstieg entsteht nichts
    lauf._merker_pfad(welt.konfig).unlink()
    abgelegt: list[bool] = []
    echt = seiten.ablegen
    monkeypatch.setattr(seiten, "ablegen", lambda *a: abgelegt.append(echt(*a)) or abgelegt[-1])
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None)
    assert leser == ["a", "a"] and abgelegt == [False]
    assert len(welt.modell.prompts) == anzahl and _sha(welt.aussen) == kopf


@pytest.mark.parametrize("modul, name", [(karte, "KARTEN_FASSUNG"), (karte, "PYTHON"), (seiten, "SEITEN_FASSUNG")])
def test_neue_fassung_von_karte_oder_seiten_beendet_den_fruehen_ausstieg(welt, leser, monkeypatch, modul, name):
    """Sonst blieben nach einer Code-Aenderung die alten Seiten stehen, bis sich im Space etwas aendert."""
    welt.schritt()
    anzahl = len(welt.modell.prompts)
    monkeypatch.setattr(modul, name, "neu")
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None)
    assert leser == ["a", "a"] and len(welt.modell.prompts) == anzahl


def test_seite_nennt_dateien_ohne_code(welt):
    _commit(welt.gegenstelle, "kern/liesmich.md", "Text\n")
    welt.schritt()
    text = {n.rel: n.text for n in seiten.laden(welt.konfig)[0]}["Aufbau/a/kern.md"]
    assert "Nicht erfasst, weil kein Code: 1 (.md: 1)" in text


@pytest.mark.parametrize("zeit", [ABEND, TAG + timedelta(days=1)])
def test_aenderung_im_hauptzweig_beschreibt_genau_diese_datei(welt, zeit):
    welt.schritt(ABEND - timedelta(minutes=20))
    vorher, anzahl = welt.stand(), len(welt.modell.prompts)
    sha = _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    erg = welt.schritt(zeit + timedelta(minutes=20))
    # die Kurzfassung bleibt gleich: keine Stufe wird faellig
    assert (erg.beschrieben, erg.stufen, erg.offen) == (1, 0, 0)
    assert welt.modell.dateien[3:] == ["sub/rand/x.py"] and len(welt.modell.prompts) == anzahl + 1
    assert "<<<KURZ_BISHER\nTut etwas." in welt.modell.prompts[-1]
    nachher = welt.stand()
    assert {rel for rel in nachher if nachher[rel] != vorher[rel]} == {"sub/rand/x.py"}
    assert nachher["sub/rand/x.py"].commit == sha


def test_neue_kurzfassung_reicht_nach_oben(welt):
    welt.schritt()
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    anzahl = len(welt.modell.prompts)
    echt = welt.modell.__call__

    def anders(argv: list[str], **kw: Any) -> Any:
        welt.modell.antwort = '{"kurz": "Neu."}' if "<<<PFAD" in kw["input"] else None
        return echt(argv, **kw)

    erg = schritt(welt.konfig, jetzt=ABEND + timedelta(minutes=40), laufzeit=anders, budget=welt.budget)
    # nur der Bereich `rand`; seine Kurzfassung bleibt gleich, also werden Space und System nicht faellig
    assert (erg.beschrieben, erg.stufen) == (1, 1) and len(welt.modell.prompts) == anzahl + 2
    assert "Bereich rand im Space a" in welt.modell.prompts[-1]


def test_commit_nur_auf_arbeitszweig_loest_nichts_aus(welt, leser):
    welt.schritt()
    anzahl = len(welt.modell.prompts)
    _git(welt.sub, "checkout", "-q", "-b", "arbeit")
    _commit(welt.sub, "rand/x.py", "def x():\n    return 9\n")
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None)
    assert len(welt.modell.prompts) == anzahl and len(leser) == 1


def test_zuruecknehmen_kommt_aus_dem_speicher(welt):
    welt.schritt()
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    welt.schritt()
    anzahl = len(welt.modell.prompts)
    _commit(welt.gegenstelle, "rand/x.py", DATEIEN["rand/x.py"])
    erg = welt.schritt()
    assert (erg.beschrieben, erg.aus_speicher, erg.offen) == (0, 1, 0) and erg.commit is not None
    assert len(welt.modell.prompts) == anzahl


def test_neuer_commit_ohne_neue_beschreibung_laesst_die_seiten_stehen(welt):
    welt.schritt()
    vorher, zustand = _seiten_hash(welt.konfig), seiten.laden(welt.konfig)[2]
    sha = _commit(welt.gegenstelle, "README.md", "anders\n")
    welt.schritt()
    assert _seiten_hash(welt.konfig) == vorher
    neu = seiten.laden(welt.konfig)[2]
    assert zustand != neu and f"- Dokumentierter Stand sub: Hauptzweig {sha[:7]}" in neu
    assert any(z.startswith("- sub – PC-Stand weicht vom Hauptzweig ab: ja") for z in neu)
    systemseite = next(n for n in seiten.laden(welt.konfig)[0] if n.rel == seiten.SYSTEM_REL)
    assert "\nStand: Hauptzweig\n" in systemseite.text


@pytest.mark.parametrize(("karte", "seite"), [
    ("Hauptzweig 1a2b3c4", "Hauptzweig"),
    ("Hauptzweig 1a2b3c4, unvollständig", "Hauptzweig, unvollständig"),
    ("Zweig feat/x 1a2b3c4", "Zweig feat/x"),
    ("Zweig deadbee 1a2b3c4, unvollständig", "Zweig deadbee, unvollständig"),
    ("HEAD 1a2b3c4", "HEAD"),
    ("Stand des Loops 1a2b3c4", "Stand des Loops"),
    ("keine Karte verfügbar", "keine Karte verfügbar"),
])
def test_seiten_hinweis_ohne_commit(karte, seite):
    assert lauf.seiten_hinweis(karte) == seite


def test_jede_seite_nennt_den_stand_ihres_space(welt):
    _git(welt.gegenstelle, "branch", "arbeit")
    _commit(welt.aussen, "extern/z.py", "def z():\n    return 1\n")
    _git(welt.aussen, "push", "-q", "origin", "HEAD")
    welt.aufbau(spaces=["a", "b"], wurzeln={"b": "extern"}, zweige={"sub": "arbeit"})
    assert welt.schritt().beschrieben == 4
    stand = {n.rel: next(z for z in n.text.split("\n") if z.startswith("Stand: "))
             for n in seiten.laden(welt.konfig)[0]}
    assert stand.pop(seiten.SYSTEM_REL) == "Stand: Hauptzweig, außer a (Zweig arbeit)"
    assert {s for rel, s in stand.items() if rel.startswith("Aufbau/a")} == {"Stand: Zweig arbeit"}
    assert {s for rel, s in stand.items() if rel.startswith("Aufbau/b")} == {"Stand: Hauptzweig"}


def test_ohne_eigene_karte_gilt_deren_hinweis_fuer_alle_seiten(welt, monkeypatch):
    def kaputt(*a: Any, **kw: Any) -> Any:
        raise RuntimeError("kein Bau")

    monkeypatch.setattr(lauf.karte, "neu_bauen", kaputt)
    welt.schritt()
    staende = {z for n in seiten.laden(welt.konfig)[0] for z in n.text.split("\n") if z.startswith("Stand: ")}
    assert len(staende) == 1 and staende <= {"Stand: keine Karte verfügbar", "Stand: Stand des Loops"}


def test_alte_sperre_wegen_einer_adresse_wird_einmal_wieder_geoeffnet(welt):
    welt.modell.antwort = '{"kurz": "Ruft 192.0.2.5 auf."}'
    for _ in range(lauf.MAX_FEHLVERSUCHE):
        welt.schritt()
    assert {(e.zustand, e.grund) for e in welt.stand().values()} == {("zurueckgestellt", "unsauber:fremdadresse")}
    anzahl = len(welt.modell.prompts)
    welt.schritt()
    assert len(welt.modell.prompts) == anzahl  # der neue Grund bleibt zurueckgestellt
    pfad = welt.aussen / STAND_A
    alt = pfad.read_text(encoding="utf-8").replace("unsauber:fremdadresse", "unsauber:adresse")
    _commit(welt.aussen, STAND_A, alt)
    welt.modell.antwort = '{"kurz": "Lauscht auf 127.0.0.1."}'
    welt.schritt()
    assert {(e.zustand, e.kurz) for e in welt.stand().values()} == {("fertig", "Lauscht auf 127.0.0.1.")}


# ---------- Budget und Grenzen ----------

def test_reserve_bleibt_stehen(welt):
    welt.budget.heute = 500
    erg = welt.schritt()
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (0, 3, None) and welt.modell.prompts == []
    welt.budget.heute = 0
    welt.schritt()
    welt.budget.heute = 500
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    _commit(welt.gegenstelle, "rand/neu.py", "def neu():\n    return 3\n")
    erg = welt.schritt()
    assert (erg.beschrieben, erg.offen) == (1, 1) and welt.modell.dateien[3:] == ["sub/rand/x.py"]


def test_reserve_zaehlt_die_aufrufe_des_schritts_mit(welt):
    welt.budget.heute = 498
    erg = welt.schritt()
    assert (erg.beschrieben, erg.offen) == (2, 1)


def test_budget_endet_mitten_im_lauf(welt):
    welt.aufbau(reserve=1)
    _commit(welt.gegenstelle, "rand/y.py", "def y():\n    return 4\n")
    echt = welt.budget.tagesstand
    welt.budget.tagesstand = lambda **kw: {"agenten": [{"agent": AGENT, "grenze": 600, "heute": 0}]}
    welt.budget.grenze = 3
    erg = welt.schritt()
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (3, 1, "budget") and len(welt.modell.prompts) == 3
    assert erg.commit is not None and all(e.fehlversuche == 0 for e in welt.stand().values())
    assert len(speicher.antwort_schluessel(welt.konfig)) == 3
    # selbst wenn der Stand verloren geht, werden die drei nicht neu gekauft
    _git(welt.aussen, "rm", "-q", "-r", "docs/selbstdoku")
    _git(welt.aussen, "commit", "-q", "-m", "weg")
    welt.budget.tagesstand, welt.budget.grenze = echt, 600
    erg = welt.schritt()
    assert (erg.beschrieben, erg.aus_speicher, erg.offen, erg.abbruch) == (1, 3, 0, None)


def test_unbekannter_agent_ruft_nichts(welt):
    welt.budget.agenten = ["anderer"]
    erg = welt.schritt()
    assert (erg.abbruch, erg.beschrieben, erg.offen) == ("budget:unbekannter_agent", 0, 3)
    assert welt.modell.prompts == [] and welt.budget.buchungen == []


def test_ohne_budget_modul_kein_aufruf(welt):
    welt.budget = None
    assert welt.schritt().abbruch == "budget:modul_fehlt" and welt.modell.prompts == []


def test_je_lauf_zaehlt_dateien_und_stufen(welt):
    welt.aufbau(je_lauf=2, je_lauf_fenster=4)
    erg = welt.schritt()
    assert (erg.beschrieben, erg.stufen, erg.abbruch) == (3, 1, None) and len(welt.modell.prompts) == 4
    erg = welt.schritt(TAG + timedelta(days=1))  # offene Stufen auch ausserhalb des Fensters, mit der kleineren Grenze
    assert (erg.stufen, len(welt.modell.prompts)) == (2, 6)
    assert welt.schritt(TAG + timedelta(days=1, minutes=5)).stufen == 1
    assert {k: e.zustand for k, e in welt.stand("_stufen").items()} == {
        k: "fertig" for k in ("bereich:a/kern", "bereich:a/rand", "space:a", "system")}


def test_unlesbare_datei_haelt_die_anderen_nicht_auf(welt, monkeypatch):
    """Weder Modellaufruf noch Fehlversuch; der naechste Schritt versucht sie wieder."""
    welt.aufbau(je_lauf_fenster=2)
    echt = lauf.karte.karte

    def ohne_datei(konfig: Konfig, e: Any, hb: Any, **kw: Any) -> Any:
        ergebnis = echt(konfig, e, hb, **kw)
        (hb.wurzel / "sub/kern/dienst.py").unlink()
        return ergebnis

    monkeypatch.setattr(lauf.karte, "karte", ohne_datei)
    erg = welt.schritt()
    assert (erg.beschrieben, erg.offen, erg.abbruch, len(welt.modell.prompts)) == (2, 1, None, 2)
    e = welt.stand()["sub/kern/dienst.py"]
    assert (e.zustand, e.fehlversuche) == ("offen", 0)
    assert any("sub/kern/dienst.py" in z and "FileNotFoundError" in z for z in welt.meldungen)
    assert json.loads(lauf._merker_pfad(welt.konfig).read_text(encoding="utf-8"))["arbeit_uebrig"] is True


def _zwei_geaenderte(welt: Welt) -> None:
    """Alles beschrieben; danach zwei geaenderte Dateien und eine neue, die viel gerufen wird."""
    welt.schritt(ABEND - timedelta(minutes=20))
    _commit(welt.gegenstelle, "kern/klient.py", KLIENT.replace("return helfer()", "return neu()").replace(
        "from kern.dienst import helfer", "from kern.aaa import neu"))
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    _commit(welt.gegenstelle, "kern/aaa.py", "def neu():\n    return 3\n")


@pytest.mark.parametrize("grund", ["je_lauf", "zeit"])
def test_geaenderte_datei_bleibt_geaendert_bis_sie_beschrieben_ist(welt, grund):
    """Auch im naechsten Schritt: ausserhalb des Fensters und trotz erreichter Reserve."""
    _zwei_geaenderte(welt)
    morgen = TAG + timedelta(days=1)
    welt.budget.heute = 550
    zeiten = iter([0.0, 10.0]) if grund == "zeit" else iter([])
    if grund == "je_lauf":
        welt.aufbau(je_lauf=1)
    erg = welt.schritt(morgen, uhr=lambda: next(zeiten, 999.0 if grund == "zeit" else 0.0))
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (1, 2, "zeit" if grund == "zeit" else None)
    erg = welt.schritt(morgen + timedelta(minutes=5))
    assert (erg.beschrieben, erg.offen) == (1, 1)
    assert welt.modell.dateien[3:] == ["sub/kern/klient.py", "sub/rand/x.py"]
    assert welt.zustaende()["kern/aaa.py"] == "offen"  # Erstlauf: wartet weiter auf das Fenster


def test_geaenderte_datei_kommt_auch_spaeter_vor_dem_erstlauf(welt):
    _zwei_geaenderte(welt)
    welt.aufbau(je_lauf_fenster=1)
    for _ in range(3):
        assert welt.schritt().beschrieben == 1
    assert welt.modell.dateien[3:] == ["sub/kern/klient.py", "sub/rand/x.py", "sub/kern/aaa.py"]


def _immer_fenster(welt: Welt) -> None:
    welt.aufbau(von="00:00", bis="23:59")


def _stoert(*teile: str) -> Callable[[str], Exception | None]:
    """Regel fuer das Modell: Zeitueberschreitung bei jedem Prompt mit einem der Teile."""
    return lambda prompt: subprocess.TimeoutExpired("claude", 1) if any(t in prompt for t in teile) else None


def test_ausfall_des_werkzeugs_verdoppelt_die_pause(welt):
    """Kein Fehlversuch, genau ein Aufruf je Versuch, dazwischen 10, 20, 40, 60, 60 Minuten Pause."""
    _immer_fenster(welt)
    _commit(welt.gegenstelle, "rand/y.py", "def y():\n    return 4\n")
    welt.modell.code = 1
    zeit = ABEND
    for n, pause in enumerate((10, 20, 40, 60, 60), start=1):
        erg = welt.schritt(zeit)
        assert (erg.beschrieben, erg.offen, erg.abbruch, len(welt.modell.prompts)) == (0, 4, "aufruf:exit:1", n)
        zeit += timedelta(minutes=pause)
        erg = welt.schritt(zeit - timedelta(minutes=1))
        assert (erg.offen, erg.abbruch, len(welt.modell.prompts)) == (4, "pause", n)
    assert {(e.zustand, e.fehlversuche) for e in welt.stand().values()} == {("offen", 0)}
    welt.modell.code = 0
    assert welt.schritt(zeit).beschrieben > 0


def test_erfolg_beendet_die_pause(welt):
    _immer_fenster(welt)
    welt.modell.code = 1
    for minuten in (0, 10):
        assert welt.schritt(ABEND + timedelta(minutes=minuten)).abbruch == "aufruf:exit:1"
    welt.modell.code = 0
    assert welt.schritt(ABEND + timedelta(minutes=30)).beschrieben == 3
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    welt.modell.code = 1
    spaeter = ABEND + timedelta(minutes=70)
    assert welt.schritt(spaeter).abbruch == "aufruf:exit:1"
    welt.modell.code = 0
    assert welt.schritt(spaeter + timedelta(minutes=9)).abbruch == "pause"
    assert welt.schritt(spaeter + timedelta(minutes=10)).beschrieben == 1  # wieder zehn Minuten, nicht vierzig


def test_eine_gestoerte_datei_haelt_die_anderen_nicht_auf(welt):
    _immer_fenster(welt)
    dienst = "sub/kern/dienst.py"
    welt.modell.regel = _stoert(f"<<<PFAD\n{dienst}\n")
    erg = welt.schritt(ABEND)
    assert (erg.beschrieben, erg.abbruch) == (0, "aufruf:timeout") and welt.modell.dateien == [dienst]
    erg = welt.schritt(ABEND + timedelta(minutes=10))  # die gesunden zuerst, auch die fertige Stufe
    assert (erg.beschrieben, erg.stufen, erg.abbruch) == (2, 1, "aufruf:timeout")
    assert welt.modell.dateien == [dienst, "sub/kern/klient.py", "sub/rand/x.py", dienst]
    assert welt.modell.stufen == ["Bereich rand im Space a"]
    erg = welt.schritt(ABEND + timedelta(minutes=20))  # uebersprungen: haelt auch die Stufen nicht mehr auf
    assert (erg.stufen, erg.offen, erg.abbruch) == (3, 1, None)
    assert any(dienst in z and "24" in z for z in welt.meldungen)
    anzahl = len(welt.modell.prompts)
    erg = welt.schritt(ABEND + timedelta(hours=24, minutes=9))
    assert (erg.offen, erg.abbruch, len(welt.modell.prompts)) == (1, None, anzahl)
    assert welt.stand()[dienst].fehlversuche == 0
    erg = welt.schritt(ABEND + timedelta(hours=24, minutes=10))  # ein neuer Versuch, dann wieder 24 Stunden Ruhe
    assert (erg.abbruch, welt.modell.dateien.count(dienst)) == ("aufruf:timeout", 3)
    assert welt.schritt(ABEND + timedelta(hours=48)).abbruch is None and welt.modell.dateien.count(dienst) == 3
    welt.modell.regel = lambda _prompt: None
    erg = welt.schritt(ABEND + timedelta(hours=48, minutes=10))
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (1, 0, None)


def test_gestoerte_geaenderte_datei_steht_hinter_dem_erstlauf(welt):
    _immer_fenster(welt)
    welt.schritt(ABEND)
    _commit(welt.gegenstelle, "kern/dienst.py", DIENST + "\n\nA = 1\n")
    _commit(welt.gegenstelle, "rand/neu.py", "def neu():\n    return 3\n")
    welt.modell.regel = _stoert("<<<PFAD\nsub/kern/dienst.py\n")
    for minuten in (40, 50):
        assert welt.schritt(ABEND + timedelta(minutes=minuten)).abbruch == "aufruf:timeout"
    assert welt.modell.dateien[3:] == ["sub/kern/dienst.py", "sub/rand/neu.py", "sub/kern/dienst.py"]
    _commit(welt.gegenstelle, "kern/dienst.py", DIENST + "\n\nA = 2\n")  # neuer Fingerabdruck: sofort wieder dran
    welt.modell.regel = lambda _prompt: None
    assert welt.schritt(ABEND + timedelta(minutes=90)).beschrieben == 1


def test_gescheiterter_commit_kauft_ungueltige_antworten_nicht_staendig_neu(welt, monkeypatch):
    _immer_fenster(welt)
    welt.modell.antwort = "kein json"

    def wirft(*_: Any, **__: Any) -> Any:
        raise umschreiben.GitFehler("Commit gescheitert")

    with monkeypatch.context() as m:
        m.setattr(umschreiben, "committen", wirft)
        for minuten, anzahl, abbruch in ((0, 3, "commit"), (5, 3, "pause"), (10, 6, "commit"), (20, 6, "pause"),
                                         (29, 6, "pause"), (30, 9, "commit"), (69, 9, "pause")):
            erg = welt.schritt(ABEND + timedelta(minutes=minuten))
            assert (erg.abbruch, len(welt.modell.prompts)) == (abbruch, anzahl), minuten
    welt.modell.antwort = None
    erg = welt.schritt(ABEND + timedelta(minutes=69, seconds=1))
    assert erg.abbruch == "pause" and erg.commit is not None  # der Commit klappt wieder und beendet die Pause
    assert welt.schritt(ABEND + timedelta(minutes=69, seconds=2)).beschrieben == 3


@pytest.mark.parametrize("inhalt", [
    b"", b"{", b"[]", b"\xff\xfe", b'{"dinge": 5, "pause": "x"}',
    b'{"dinge": {"sub/kern/dienst.py": {"anzahl": "viele"}, "b": 3}, "pause": {"folge": -1, "seit": "gestern"}}',
])
def test_kaputte_stoerungsdatei_ist_wie_eine_leere(welt, inhalt):
    pfad = stoerungen.stoerungen_pfad(welt.konfig)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.write_bytes(inhalt)
    erg = welt.schritt()
    assert (erg.beschrieben, erg.stufen, erg.abbruch) == (3, 4, None)


def test_stoerung_mitten_im_lauf_behaelt_das_fertige(welt):
    echt = welt.modell.__call__

    def ab_dem_zweiten(argv: list[str], **kw: Any) -> Any:
        if welt.modell.prompts:
            welt.modell.prompts.append(kw["input"])
            raise FileNotFoundError("claude")
        return echt(argv, **kw)

    erg = schritt(welt.konfig, jetzt=ABEND, laufzeit=ab_dem_zweiten, budget=welt.budget)
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (1, 2, "aufruf:nicht_gefunden")
    assert erg.commit == _sha(welt.aussen) and len(welt.modell.prompts) == 2


def test_stoerung_bei_einer_stufe_ist_kein_fehlversuch(welt):
    echt = welt.modell.__call__

    def stufen_gestoert(argv: list[str], **kw: Any) -> Any:
        welt.modell.code = int("<<<STUFE" in kw["input"])
        return echt(argv, **kw)

    for n, minuten in enumerate((0, 10, 30), start=1):
        erg = schritt(welt.konfig, jetzt=ABEND + timedelta(minutes=minuten), laufzeit=stufen_gestoert,
                      budget=welt.budget)
        assert (erg.stufen, erg.abbruch, len(welt.modell.prompts)) == (0, "aufruf:exit:1", 3 + n)
    assert all(e.fehlversuche == 0 for e in welt.stand("_stufen").values())
    assert welt.modell.stufen == ["Bereich kern im Space a", "Bereich rand im Space a", "Bereich kern im Space a"]


@pytest.mark.skipif(os.name != "nt", reason="der Ersatz fuer claude ist eine .cmd-Datei")
def test_haengender_enkel_haelt_den_schritt_nicht_auf(welt, tmp_path, monkeypatch):
    """Mit der Vorgabe `subprocess.run` (so ruft auch der Tick) endet bei Zeitueberschreitung der ganze Prozessbaum: ein
    Enkel, der die Ausgabe-Pipes erbt, hielte `subprocess.run` sonst fest."""
    befehl = tmp_path / "claude.cmd"
    befehl.write_text(f'@"{sys.executable}" -c "import time; time.sleep(25)"\n', encoding="utf-8")
    welt.konfig = dataclasses.replace(welt.konfig, claude_bin=befehl)
    monkeypatch.setattr(judge, "TIMEOUT_S", 2)
    dauern: list[float] = []
    monkeypatch.setattr(welt.budget, "buchen", lambda _agent, ergebnis, dauer_s, **_: dauern.append(dauer_s))
    assert schritt(welt.konfig, jetzt=ABEND, laufzeit=subprocess.run, budget=welt.budget).abbruch == "aufruf:timeout"
    assert len(dauern) == 1 and dauern[0] < 15


def test_vorgabe_gibt_prompt_und_antwort_weiter(welt, monkeypatch):
    """Der Laeufer mit Baumende bekommt denselben Aufruf wie `subprocess.run`."""
    monkeypatch.setattr(lauf, "run_mit_baumende", welt.modell)
    erg = schritt(welt.konfig, jetzt=ABEND, budget=welt.budget)
    assert (erg.beschrieben, erg.stufen, erg.abbruch) == (3, 4, None) and len(welt.modell.prompts) == 7


def test_ruhende_stufe_haelt_die_ebene_darueber_nicht_auf(welt):
    """Nach der zweiten Stoerung ruht `rand`; Space und System entstehen ohne diesen Bereich."""
    _immer_fenster(welt)
    welt.modell.regel = _stoert("Bereich rand")
    for minuten in (0, 10):
        assert welt.schritt(ABEND + timedelta(minutes=minuten)).abbruch == "aufruf:timeout"
    assert "Space a" not in welt.modell.stufen
    erg = welt.schritt(ABEND + timedelta(minutes=30))
    assert (erg.stufen, erg.abbruch) == (2, None) and welt.modell.stufen[-2:] == ["Space a", "System"]
    assert "bereich:a/rand" not in welt.stand("_stufen")


# ---------- Antwort-Speicher nicht schreibbar oder lesbar ----------

def _antworten(welt: Welt) -> Path:
    return st.lokaler_ordner(welt.konfig) / speicher.ANTWORTEN_DATEI


def _merken_scheitert(m: pytest.MonkeyPatch) -> None:
    """Oeffnen geht, Anhaengen nicht (volle Platte)."""
    def voll(*_: Any) -> None:
        raise OSError("Platte voll")

    for modul in (beschreiber, baum, speicher):
        m.setattr(modul, "antwort_merken", voll)


def _nur_dateien(welt: Welt) -> int:
    """Alle Dateien beschrieben, alle Stufen faellig. Rueckgabe: Zahl der Aufrufe."""
    welt.aufbau(je_lauf_fenster=3)
    assert welt.schritt(ABEND - timedelta(minutes=20)).beschrieben == 3
    welt.aufbau(je_lauf_fenster=20)
    return len(welt.modell.prompts)


def test_stufen_bei_vollem_speicher_ein_kauf_je_pause(welt, monkeypatch):
    anzahl = _nur_dateien(welt)
    with monkeypatch.context() as m:
        _merken_scheitert(m)
        erg = welt.schritt(ABEND)
        assert (erg.stufen, erg.abbruch, len(welt.modell.prompts)) == (1, "speicher", anzahl + 1)
        assert erg.commit is not None and any("nicht gemerkt" in z for z in welt.meldungen)
        assert "Dieser Teil leistet etwas." in _seite(welt, "Aufbau/a/kern.md")  # bezahlt, also benutzt
        kopf = _sha(welt.aussen)
        # Versuche nach 10 und weiteren 20 Minuten, dazwischen kein Aufruf und kein Commit
        for minuten, versuche in ((5, 1), (9, 1), (10, 2), (15, 2), (29, 2), (30, 3), (69, 3)):
            erg = welt.schritt(ABEND + timedelta(minutes=minuten))
            assert len(welt.modell.prompts) == anzahl + versuche, minuten
            if erg.stufen == 0:
                assert (erg.abbruch, erg.commit, _sha(welt.aussen)) == ("pause", None, kopf), minuten
            kopf = _sha(welt.aussen)
    erg = welt.schritt(ABEND + timedelta(minutes=70))
    assert (erg.abbruch, erg.stufen) == (None, 4)


def test_dateien_bei_vollem_speicher_ein_kauf_je_pause(welt, monkeypatch):
    _merken_scheitert(monkeypatch)
    erg = welt.schritt(ABEND)
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (1, 2, "speicher") and erg.commit is not None
    kopf = _sha(welt.aussen)
    for minuten in (1, 5, 9):
        erg = welt.schritt(ABEND + timedelta(minutes=minuten))
        assert (erg.abbruch, erg.commit) == ("pause", None)
    assert _sha(welt.aussen) == kopf and welt.modell.dateien == ["sub/kern/dienst.py"]
    assert welt.schritt(ABEND + timedelta(minutes=10)).beschrieben == 1
    assert welt.modell.dateien == ["sub/kern/dienst.py", "sub/kern/klient.py"]  # der Stand behaelt das Gekaufte


@pytest.mark.parametrize("voll", [True, False])
def test_gleicher_inhalt_wird_je_schritt_einmal_gekauft(welt, monkeypatch, voll):
    """Der Speicher-Schluessel haengt nur am Inhalt: der Satz gilt fuer alle drei, auch wenn das Merken scheitert."""
    for name in DATEIEN:
        _commit(welt.gegenstelle, name, "def gleich():\n    return 1\n")
    if voll:
        _merken_scheitert(monkeypatch)
    erg = welt.schritt()
    assert len(welt.modell.dateien) == 1
    assert (erg.beschrieben, erg.aus_speicher, erg.offen) == (1, 2, 0)
    assert [(x.zustand, x.kurz) for x in welt.stand().values()] == [("fertig", "Tut etwas.")] * 3
    assert erg.abbruch == ("speicher" if voll else None)


def test_abgelehnte_antwort_wird_im_schritt_nicht_fuer_gleichen_inhalt_neu_gekauft(welt):
    for name in DATEIEN:
        _commit(welt.gegenstelle, name, "def gleich():\n    return 1\n")
    welt.modell.antwort = "kein JSON"
    erg = welt.schritt()
    assert len(welt.modell.dateien) == 1 and sum(erg.abgelehnt.values()) == 1 and erg.offen == 3


def test_verschwundene_antwort_umgeht_die_sperre_nicht(welt, monkeypatch):
    """Der Schluessel ist bekannt, die Zeile aber weg: der Kauf geht wie jeder andere durch `darf_rufen`."""
    gefragt: list[bool] = []
    monkeypatch.setattr(lauf._Schritt, "darf_rufen", lambda self, *, erstlauf: gefragt.append(erstlauf) or False)
    welt.schritt()
    bekannt = frozenset(speicher.schluessel("datei", x.fingerabdruck) for x in welt.stand().values())
    monkeypatch.setattr(speicher, "antwort_schluessel", lambda _konfig: bekannt)
    gefragt.clear()
    welt.schritt()
    assert len(bekannt) == 3 and len(gefragt) >= 3 and welt.modell.prompts == []


def test_schreibgeschuetzter_speicher_kein_aufruf(welt):
    """Vor dem ersten Aufruf bemerkt: nichts gekauft, kein Commit, keine Pause; danach geht es sofort weiter."""
    anzahl, kopf = _nur_dateien(welt), _sha(welt.aussen)
    _antworten(welt).chmod(stat.S_IREAD)
    try:
        for minuten in (0, 5, 10):
            welt.meldungen.clear()
            erg = welt.schritt(ABEND + timedelta(minutes=minuten))
            assert (erg.stufen, erg.abbruch, erg.commit) == (0, "speicher", None)
            assert sum("Antwort-Speicher" in z for z in welt.meldungen) == 1
    finally:
        _antworten(welt).chmod(stat.S_IREAD | stat.S_IWRITE)
    assert len(welt.modell.prompts) == anzahl and _sha(welt.aussen) == kopf
    erg = welt.schritt(ABEND + timedelta(minutes=15))
    assert (erg.stufen, erg.abbruch) == (4, None)


def test_ohne_schreibbare_bremse_kein_aufruf(welt, monkeypatch):
    """Volle Platte: laesst sich auch die Pause nicht speichern, kaufte sonst jeder Schritt dieselbe Antwort neu."""
    _merken_scheitert(monkeypatch)
    stoerungen.stoerungen_pfad(welt.konfig).mkdir(parents=True)
    for minuten in (0, 5, 10):
        welt.meldungen.clear()
        erg = welt.schritt(ABEND + timedelta(minutes=minuten))
        assert (erg.offen, erg.abbruch) == (3, "speicher")
        assert sum("Störungs-Datei" in z for z in welt.meldungen) == 1
    assert welt.modell.prompts == []


def test_unlesbarer_speicher_kein_aufruf_und_seiten_bleiben(welt):
    """Ein Ordner an der Stelle der Datei laesst sich nicht lesen."""
    welt.schritt(ABEND - timedelta(minutes=20))
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    anzahl, kopf, vorher = len(welt.modell.prompts), _sha(welt.aussen), _seiten_hash(welt.konfig)
    beiseite = _antworten(welt).rename(_antworten(welt).with_name("beiseite"))
    _antworten(welt).mkdir()
    for minuten in (20, 25, 30):
        welt.meldungen.clear()
        erg = welt.schritt(ABEND + timedelta(minutes=minuten))
        assert (erg.beschrieben, erg.stufen, erg.offen, erg.abbruch, erg.commit) == (0, 0, 1, "speicher", None)
        assert sum("Antwort-Speicher" in z for z in welt.meldungen) == 1
    assert len(welt.modell.prompts) == anzahl and _sha(welt.aussen) == kopf
    assert _seiten_hash(welt.konfig) == vorher  # die Absaetze der Stufen gehen nicht verloren
    _antworten(welt).rmdir()
    beiseite.rename(_antworten(welt))
    erg = welt.schritt(ABEND + timedelta(minutes=35))
    assert (erg.beschrieben, erg.abbruch, len(welt.modell.prompts)) == (1, None, anzahl + 1)


def test_speicher_faellt_mitten_im_schritt_aus(welt):
    _nur_dateien(welt)
    vorher = _seiten_hash(welt.konfig)

    def weg() -> None:
        _antworten(welt).unlink()
        _antworten(welt).mkdir()

    anzahl = len(welt.modell.prompts)
    echt = welt.modell.regel
    welt.modell.regel = lambda p: (weg() if len(welt.modell.prompts) == anzahl + 1 else None) or echt(p)
    erg = welt.schritt(ABEND)
    assert (erg.stufen, erg.abbruch, len(welt.modell.prompts)) == (1, "speicher", anzahl + 1)
    assert erg.commit == _sha(welt.aussen) and _seiten_hash(welt.konfig) == vorher


# ---------- Seiten-Ablage scheitert ----------

@pytest.mark.parametrize("fehler", [PermissionError("gesperrt"), RuntimeError("kaputt")])
def test_gescheiterte_ablage_haelt_den_commit_nicht_auf(welt, monkeypatch, fehler):
    """Ungueltige Antworten: der gezaehlte Fehlversuch ist committet und die Pause haelt den naechsten Kauf auf."""
    welt.modell.antwort = "kein json"

    def wirft(*_: Any) -> Any:
        raise fehler

    with monkeypatch.context() as m:
        m.setattr(seiten, "ablegen", wirft)
        erg = welt.schritt(ABEND)
        assert (erg.abbruch, erg.commit) == ("seiten", _sha(welt.aussen)) and len(welt.modell.prompts) == 3
        assert {e.fehlversuche for e in welt.stand().values()} == {1} and welt.status() == ""
        assert any("Seiten" in z and type(fehler).__name__ in z for z in welt.meldungen)
        for minuten in (5, 9):
            erg = welt.schritt(ABEND + timedelta(minutes=minuten))
            assert (erg.abbruch, erg.commit, len(welt.modell.prompts)) == ("pause", None, 3)
        erg = welt.schritt(ABEND + timedelta(minutes=10))
        assert (erg.abbruch, len(welt.modell.prompts)) == ("seiten", 6)
        assert {e.fehlversuche for e in welt.stand().values()} == {2}
        assert welt.schritt(ABEND + timedelta(minutes=25)).abbruch == "pause"  # jetzt 20 Minuten
    assert seiten.laden(welt.konfig)[0] == []
    erg = welt.schritt(ABEND + timedelta(minutes=26))
    assert (erg.commit, len(welt.modell.prompts)) == (None, 6) and seiten.laden(welt.konfig)[0]
    assert welt.schritt(ABEND + timedelta(minutes=27)).zurueckgestellt_dateien == 3  # die Ablage klappt: Pause vorbei


def test_ablage_wird_ohne_aufruf_nachgeholt(welt, monkeypatch, leser):
    def wirft(*_: Any) -> Any:
        raise OSError("voll")

    with monkeypatch.context() as m:
        m.setattr(seiten, "ablegen", wirft)
        assert welt.schritt().abbruch == "seiten"
        kopf, anzahl = _sha(welt.aussen), len(welt.modell.prompts)
        assert set(welt.zustaende().values()) == {"fertig"} and anzahl == 7
        for _ in range(2):  # kein frueher Ausstieg, solange die Ablage fehlt
            erg = welt.schritt()
            assert (erg.abbruch, erg.commit) == ("seiten", None)
    assert welt.schritt().abbruch is None and len(leser) == 4
    assert "Dieser Teil leistet etwas." in _seite(welt, "Aufbau/a/kern.md")
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None) and len(leser) == 4
    assert len(welt.modell.prompts) == anzahl and _sha(welt.aussen) == kopf


# ---------- Was der Betreiber sieht ----------

def test_abschlusszeile_nennt_abgelehnte_antworten(welt):
    """Drei bezahlte, ungueltige Antworten je Schritt duerfen nicht wie Fertigwerden aussehen."""
    welt.modell.regel = lambda p: "kein json" if "/kern/" in p.split("<<<DATEI")[0] else '{"kurz": "a[[b]]"}'
    for versuch in (1, 2, 3):
        erg = welt.schritt()
        assert erg.aufrufe == 3 and erg.abgelehnt == {"ungueltig:kein_json": 2, "ungueltig:markup": 1}
        assert erg.zurueckgestellt_dateien == (3 if versuch == 3 else 0)
    assert welt.meldungen[-1] == (
        "Aufbau: 0 Datei(en) beschrieben, 0 aus dem Speicher, 0 Stufe(n), 0 offen; 3 Aufruf(e), 3 Antwort(en) abgelehnt "
        "(ungueltig:kein_json: 2, ungueltig:markup: 1); zurückgestellt: 3 Datei(en), 0 Stufe(n)")
    erg = welt.schritt()  # frueher Ausstieg: die Gesamtzahl bleibt sichtbar
    assert (erg.aufrufe, erg.abgelehnt, erg.zurueckgestellt_dateien) == (0, {}, 3)


def test_abschlusszeile_nennt_den_abbruch(welt):
    welt.modell.code = 1
    welt.schritt()
    assert welt.meldungen[-1].endswith("3 offen; 1 Aufruf(e), 0 Antwort(en) abgelehnt; zurückgestellt: 0 Datei(en), "
                                       "0 Stufe(n); Abbruch: aufruf:exit:1")


def test_zurueckgestellte_stufe_ist_sichtbar(welt, capsys):
    welt.modell.regel = lambda p: "kein json" if "Bereich rand" in p else None
    for _ in range(3):
        erg = welt.schritt()
    assert (erg.zurueckgestellt_dateien, erg.zurueckgestellt_stufen) == (0, 1)
    assert "- Zurückgestellte Stufe: bereich:a/rand" in seiten.laden(welt.konfig)[2]
    assert _befehl(welt, "--status") == 0
    daten = json.loads(capsys.readouterr().out)
    assert daten["zurueckgestellt"] == {"dateien": 0, "stufen": 1, "kennungen": ["bereich:a/rand"]}
    # neue Kurzfassung darunter: die Stufe ist wieder faellig, nicht mehr zurueckgestellt
    welt.modell.regel = lambda p: "kein json" if "Bereich rand" in p else '{"kurz": "Neu."}' if "<<<PFAD" in p else None
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    assert welt.schritt().zurueckgestellt_stufen == 0
    assert not any("Zurückgestellte Stufe" in z for z in seiten.laden(welt.konfig)[2])


def test_status_nennt_gruende_ruhe_und_pause(welt, capsys):
    _immer_fenster(welt)
    welt.modell.regel = lambda p: "kein json" if "<<<PFAD\nsub/rand/x.py" in p else None
    for minuten in range(3):
        welt.schritt(ABEND + timedelta(minutes=minuten))
    _commit(welt.gegenstelle, "kern/dienst.py", DIENST + "\n\nA = 1\n")
    welt.modell.regel = _stoert("<<<PFAD\nsub/kern/dienst.py\n")
    for minuten in (40, 50):
        assert welt.schritt(ABEND + timedelta(minutes=minuten)).abbruch == "aufruf:timeout"
    ordner = st.lokaler_ordner(welt.konfig)
    vorher = sorted((p, p.stat().st_mtime_ns) for p in ordner.iterdir())
    for minuten, pause in ((55, (ABEND + timedelta(minutes=70)).isoformat()), (70, None)):
        assert _befehl(welt, "--status", jetzt=ABEND + timedelta(minutes=minuten)) == 0
        daten = json.loads(capsys.readouterr().out)
        assert daten["pause_bis"] == pause and daten["ruhend"] == 1
        assert daten["spaces"] == [{**ZAHLEN, "fertig": 1, "offen": 1, "zurueckgestellt": 1, "abdeckung": "33 %",
                                    "ruhend": 1, "gruende": {"ungueltig:kein_json": 1}}]
        assert daten["zurueckgestellt"] == {"dateien": 1, "stufen": 0, "kennungen": []}
    assert sorted((p, p.stat().st_mtime_ns) for p in ordner.iterdir()) == vorher


def test_status_nennt_hoechstens_20_stufen(welt, capsys):
    monat = {f"b{i:02}": f"def f{i}():\n    return {i}\n" for i in range(21)}
    for name, text in monat.items():
        (welt.gegenstelle / name).mkdir()
        (welt.gegenstelle / name / "x.py").write_text(text, encoding="utf-8")
    _git(welt.gegenstelle, "add", "-A")
    _git(welt.gegenstelle, "commit", "-q", "-m", "viele")
    welt.aufbau(je_lauf_fenster=500)
    welt.modell.regel = lambda p: "kein json" if "<<<STUFE" in p else None
    for _ in range(3):
        welt.schritt()
    assert _befehl(welt, "--status") == 0
    daten = json.loads(capsys.readouterr().out)["zurueckgestellt"]
    assert (daten["dateien"], daten["stufen"], len(daten["kennungen"])) == (0, 23, 20)


# ---------- Stufen warten und behalten ihren Text ----------

def _seite(welt: Welt, rel: str) -> str:
    return next(n.text for n in seiten.laden(welt.konfig)[0] if n.rel == rel)


def test_stufe_wartet_auf_ihre_letzte_datei(welt):
    """Erstlauf ueber mehrere Schritte: jede Stufe wird genau einmal geschrieben."""
    _commit(welt.gegenstelle, "kern/zz.py", "def zz():\n    return 4\n")
    welt.aufbau(je_lauf_fenster=2)
    assert welt.schritt(ABEND).beschrieben == 2  # dienst und klient
    erg = welt.schritt(TAG + timedelta(days=1))  # Fenster zu: Aufrufe fuer Stufen waeren erlaubt
    assert (erg.stufen, erg.abbruch) == (0, None) and welt.modell.stufen == []
    assert "Beschreibung folgt." in _seite(welt, "Aufbau/a/kern.md")
    welt.aufbau(je_lauf_fenster=20)
    erg = welt.schritt(ABEND + timedelta(days=1))
    assert (erg.beschrieben, erg.stufen, erg.offen) == (2, 4, 0)
    assert welt.modell.stufen == ["Bereich kern im Space a", "Bereich rand im Space a", "Space a", "System"]


def test_wartende_stufe_erlaubt_den_fruehen_ausstieg(welt, leser):
    welt.aufbau(je_lauf_fenster=2)
    welt.schritt(ABEND)
    for minuten in (0, 5, 10):
        assert welt.schritt(TAG + timedelta(days=1, minutes=minuten)).offen == 1
    assert len(leser) == 2


def test_geaenderte_datei_schreibt_ihre_stufe_im_selben_schritt(welt):
    welt.schritt(ABEND)
    welt.modell.regel = lambda p: '{"kurz": "Neu."}' if "<<<PFAD" in p else None
    _commit(welt.gegenstelle, "kern/dienst.py", DIENST + "\n\nA = 1\n")
    erg = welt.schritt(TAG + timedelta(days=1))
    assert (erg.beschrieben, erg.stufen) == (1, 1) and welt.modell.stufen[4:] == ["Bereich kern im Space a"]
    # liegt daneben noch eine neue Datei, wartet die Stufe auf das Fenster und behaelt bis dahin ihren Text
    _commit(welt.gegenstelle, "kern/dienst.py", DIENST + "\n\nA = 2\n")
    _commit(welt.gegenstelle, "kern/zz.py", "def zz():\n    return 4\n")
    welt.modell.regel = lambda p: '{"kurz": "Noch neuer."}' if "<<<PFAD" in p else None
    erg = welt.schritt(TAG + timedelta(days=1, minutes=40))
    assert (erg.beschrieben, erg.stufen, erg.offen) == (1, 0, 1)
    assert "Dieser Teil leistet etwas." in _seite(welt, "Aufbau/a/kern.md")
    erg = welt.schritt(ABEND + timedelta(days=1))
    assert (erg.beschrieben, erg.stufen) == (1, 1) and welt.modell.stufen[5:] == ["Bereich kern im Space a"]


def test_gescheiterte_stufe_behaelt_ihren_letzten_absatz(welt):
    welt.schritt()

    def rand_kaputt(kurz: str) -> Callable[[str], str | None]:
        return lambda p: json.dumps({"kurz": kurz}) if "<<<PFAD" in p else "kein json" if "Bereich rand" in p else None

    welt.modell.regel = rand_kaputt("Neu.")
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 3\n")
    for versuch in (1, 2, 3):
        welt.schritt()
        assert welt.stand("_stufen")["bereich:a/rand"].fehlversuche == versuch
        assert "<<<TEXT_BISHER\nDieser Teil leistet etwas." in welt.modell.prompts[-1]
        assert "Dieser Teil leistet etwas." in _seite(welt, "Aufbau/a/rand.md")
    e = welt.stand("_stufen")["bereich:a/rand"]
    assert (e.zustand, e.kurz) == ("zurueckgestellt", "Teil des Systems.")
    welt.modell.regel = rand_kaputt("Noch neuer.")
    _commit(welt.gegenstelle, "rand/x.py", "def x():\n    return 4\n")
    welt.schritt()
    e = welt.stand("_stufen")["bereich:a/rand"]
    assert (e.zustand, e.fehlversuche) == ("offen", 1)
    assert "Dieser Teil leistet etwas." in _seite(welt, "Aufbau/a/rand.md")
    welt.modell.regel = lambda p: '{"kurz": "K.", "text": "Neuer Absatz."}' if "Bereich rand" in p else None
    welt.schritt()
    assert welt.stand("_stufen")["bereich:a/rand"].zustand == "fertig"
    assert "Neuer Absatz." in _seite(welt, "Aufbau/a/rand.md")


def test_zeitgrenze_beendet_die_aufrufe(welt):
    zeiten = iter([0.0, 10.0, 240.0])
    erg = welt.schritt(uhr=lambda: next(zeiten, 999.0))
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (1, 2, "zeit") and len(welt.modell.prompts) == 1
    assert erg.commit is not None and seiten.laden(welt.konfig)[0]


def test_zeitgrenze_ohne_arbeit_ist_kein_abbruch(welt):
    zeiten = iter([0.0])
    assert welt.schritt(TAG, uhr=lambda: next(zeiten, 999.0)).abbruch is None


def test_drei_fehlversuche_stellen_zurueck(welt):
    welt.modell.antwort = "kein json"
    for versuch in (1, 2):
        assert welt.schritt().offen == 3
        assert {(e.zustand, e.fehlversuche, e.grund) for e in welt.stand().values()} == {
            ("offen", versuch, "ungueltig:kein_json")}
    assert welt.schritt().offen == 0
    assert set(welt.zustaende().values()) == {"zurueckgestellt"} and len(welt.modell.prompts) == 9
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None) and len(welt.modell.prompts) == 9
    assert "| a | 3 | 0 | 0 | 0 | 3 | 0 % |" in seiten.laden(welt.konfig)[2]


def _zu_lang(mehr: int = 50) -> str:
    return "x" * (beschreiber.KURZ_MAX + mehr)


def test_groessere_grenze_gibt_zurueckgestellte_dateien_frei(welt, monkeypatch, capsys):
    """Wer an der Längengrenze gescheitert ist, wird unter einer größeren wieder gefragt; alles andere bleibt liegen."""
    lang, grenze = json.dumps({"kurz": _zu_lang()}), beschreiber.KURZ_MAX
    welt.modell.regel = lambda p: None if "<<<PFAD" not in p else "kein json" if "<<<PFAD\nsub/rand/" in p else lang
    for _ in range(3):
        welt.schritt()
    assert {e.zustand for e in welt.stand().values()} == {"zurueckgestellt"}
    assert {e.grund for e in welt.stand().values()} == {f"ungueltig:laenge:{grenze}", "ungueltig:kein_json"}
    anzahl = len(welt.modell.prompts)
    assert welt.schritt().aufrufe == 0 and len(welt.modell.prompts) == anzahl

    monkeypatch.setattr(beschreiber, "KURZ_MAX", grenze + 100)
    assert _befehl(welt, "--status") == 0  # so sähe der Stand nach dem nächsten Abgleich aus
    assert json.loads(capsys.readouterr().out)["zurueckgestellt"]["dateien"] == 1
    erg = welt.schritt()
    assert (erg.beschrieben, erg.zurueckgestellt_dateien, erg.abgelehnt) == (2, 1, {})
    assert welt.zustaende() == {"kern/dienst.py": "fertig", "kern/klient.py": "fertig", "rand/x.py": "zurueckgestellt"}
    assert welt.stand()["sub/kern/dienst.py"].kurz == _zu_lang(-50)
    assert sum("<<<PFAD\nsub/rand/" in p for p in welt.modell.prompts) == 3  # nicht noch einmal gefragt


def test_freigegebene_datei_zaehlt_von_vorn(welt, monkeypatch):
    """Reicht auch die größere Grenze nicht, ist das der erste Fehlversuch unter ihr, nicht der vierte."""
    grenze = beschreiber.KURZ_MAX
    welt.modell.regel = lambda p: json.dumps({"kurz": _zu_lang()}) if "<<<PFAD" in p else None
    for _ in range(3):
        welt.schritt()
    assert {e.zustand for e in welt.stand().values()} == {"zurueckgestellt"}
    monkeypatch.setattr(beschreiber, "KURZ_MAX", grenze + 10)
    erg = welt.schritt()
    assert erg.abgelehnt == {f"ungueltig:laenge:{grenze + 10}": 3} and erg.zurueckgestellt_dateien == 0
    assert {(e.zustand, e.fehlversuche, e.grund) for e in welt.stand().values()} == {
        ("offen", 1, f"ungueltig:laenge:{grenze + 10}")}


def test_groessere_grenze_gibt_zurueckgestellte_stufe_frei(welt, monkeypatch):
    grenze = beschreiber.KURZ_MAX
    lang = json.dumps({"kurz": _zu_lang(), "text": "Dieser Teil leistet etwas."})
    welt.modell.regel = lambda p: lang if "Bereich rand" in p else None
    for _ in range(3):
        erg = welt.schritt()
    assert erg.zurueckgestellt_stufen == 1
    assert welt.stand("_stufen")["bereich:a/rand"].grund == f"ungueltig:laenge:{grenze}"
    monkeypatch.setattr(beschreiber, "KURZ_MAX", grenze + 100)
    assert welt.schritt().zurueckgestellt_stufen == 0
    e = welt.stand("_stufen")["bereich:a/rand"]
    assert (e.zustand, e.fehlversuche, e.kurz) == ("fertig", 0, _zu_lang(-50))


def test_gescheiterte_stufe_wird_zurueckgestellt(welt):
    """Dreimal gescheitert: erst ein neuer Fingerabdruck fragt wieder."""
    echt = welt.modell.__call__

    def stufen_kaputt(argv: list[str], **kw: Any) -> Any:
        welt.modell.antwort = "kein json" if "Bereich rand" in kw["input"] else None
        return echt(argv, **kw)

    for _ in range(4):
        welt.zeit += timedelta(seconds=1)
        schritt(welt.konfig, jetzt=welt.zeit, laufzeit=stufen_kaputt, budget=welt.budget)
    e = welt.stand("_stufen")["bereich:a/rand"]
    assert (e.zustand, e.fehlversuche, e.grund) == ("zurueckgestellt", 3, "ungueltig:kein_json")
    assert sum("Bereich rand" in p for p in welt.modell.prompts) == 3


# ---------- Hauptbaum, Karte, Einheiten ----------

def test_force_push_vergleicht_alle_fingerabdruecke(welt):
    welt.schritt()
    _git(welt.gegenstelle, "checkout", "-q", "--orphan", "neu")
    (welt.gegenstelle / "rand/x.py").write_text("def x():\n    return 7\n", encoding="utf-8")
    _git(welt.gegenstelle, "add", "-A")
    _git(welt.gegenstelle, "commit", "-q", "-m", "umgeschrieben")
    _git(welt.gegenstelle, "branch", "-M", "neu", "main")
    neu = _sha(welt.gegenstelle)
    # ein eigener Holauftrag ohne `--force` nimmt die umgeschriebene Geschichte in `refs/remotes/` trotzdem an
    erg = welt.schritt()
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (1, 0, None)
    assert welt.modell.dateien[3:] == ["sub/rand/x.py"] and welt.stand()["sub/rand/x.py"].commit == neu


def test_viele_fehlende_dateien_entfernen_nichts(welt):
    welt.schritt()
    vorher = welt.zustaende()
    _git(welt.gegenstelle, "rm", "-q", "-r", "kern")
    _git(welt.gegenstelle, "commit", "-q", "-m", "weg")
    erg = welt.schritt()
    assert erg.abbruch is None and welt.zustaende() == vorher
    punkte = tk.pruefliste_laden(welt.konfig)["offen"]
    assert [(p["art"], p["text"]) for p in punkte] == [
        ("aufbau_viele_dateien_fehlen", "Space a: 2 von 3 bisherigen Dateien fehlen am Bezugszweig; nichts entfernt")]
    bereich = next(n for n in seiten.laden(welt.konfig)[0] if n.rel == "Aufbau/a/kern.md")
    assert "Tut etwas." in bereich.text


def test_leere_wurzel_ohne_stand_ohne_pruefpunkt(welt):
    welt.konfig = dataclasses.replace(
        welt.konfig, spaces={"a": dataclasses.replace(welt.konfig.spaces["a"], wurzel="sub/gibtsnicht")})
    erg = welt.schritt()
    assert (erg.offen, erg.abbruch, erg.commit) == (0, None, None)
    assert tk.pruefliste_laden(welt.konfig)["offen"] == []


def test_unbekannter_space_wird_gemeldet(welt):
    welt.aufbau(spaces=["a", "fehlt"])
    assert welt.schritt().beschrieben == 3
    assert any("fehlt" in z and "nicht konfiguriert" in z for z in welt.meldungen)
    welt.aufbau(spaces=["fehlt"])
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, "kein_space", None)
    assert welt.meldungen[-1].endswith("Abbruch: kein_space")


def test_hauptbaum_fehler_ist_ein_grund(welt):
    welt.schritt(TAG)
    welt.aufbau(zweige={"sub": "gibtsnicht"})
    erg = welt.schritt()
    assert (erg.abbruch, erg.offen) == ("hauptbaum:zweig_fehlt:sub:gibtsnicht", 3)
    assert welt.modell.prompts == []


# ---------- Frueher Ausstieg ----------

def test_wartender_erstlauf_liest_ausserhalb_des_fensters_nicht_erneut(welt, leser):
    assert welt.schritt(TAG).offen == 3 and len(leser) == 1
    assert welt.schritt(TAG + timedelta(minutes=5)) == AufbauErgebnis(0, 0, 0, 3, None, None)
    assert len(leser) == 1
    welt.aufbau(max_zeichen=100)  # andere Einstellung: neu einlesen
    assert welt.schritt(TAG + timedelta(minutes=10)).offen == 3 and len(leser) == 2
    _commit(welt.gegenstelle, "rand/neu.py", "def neu():\n    return 3\n")  # neuer Stand
    assert welt.schritt(TAG + timedelta(minutes=45)).offen == 4 and len(leser) == 3
    assert welt.schritt(ABEND).beschrieben == 4 and len(leser) == 4  # Fenster offen


def test_beschaedigte_ablage_wird_ohne_aufruf_repariert(welt):
    welt.schritt()
    vorher, anzahl = _seiten_hash(welt.konfig), len(welt.modell.prompts)
    next(st.lokaler_ordner(welt.konfig).rglob("VibeMind.md")).unlink()
    assert seiten.laden(welt.konfig)[1]
    assert welt.schritt().abbruch is None
    assert seiten.laden(welt.konfig)[1] == [] and _seiten_hash(welt.konfig) == vorher
    assert len(welt.modell.prompts) == anzahl


def test_geaenderter_stand_beendet_den_fruehen_ausstieg(welt, leser):
    welt.schritt()
    _git(welt.aussen, "rm", "-q", STAND_A)
    _git(welt.aussen, "commit", "-q", "-m", "weg")
    assert welt.schritt().aus_speicher == 3 and len(leser) == 2


# ---------- Commit ----------

@pytest.mark.parametrize("lage", ["detached", "falscher_zweig"])
def test_abbruch_kopf_vor_dem_ersten_aufruf(welt, lage):
    if lage == "detached":
        _git(welt.aussen, "checkout", "-q", "--detach")
    else:
        welt.konfig = dataclasses.replace(welt.konfig, zweig="anderer")
    kopf = _sha(welt.aussen)
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, "kopf", None)
    assert welt.modell.prompts == [] and welt.budget.heute == 0
    assert _sha(welt.aussen) == kopf and not (welt.aussen / "docs").exists() and welt.status() == ""


def _beim_ersten_aufruf(welt: Welt, tat: Any) -> Any:
    def laufzeit(argv: list[str], **kw: Any) -> Any:
        if not welt.modell.prompts:
            tat()
        return welt.modell(argv, **kw)

    return laufzeit


def test_kopf_wechselt_waehrend_des_schritts(welt):
    """Die Pruefung direkt vor dem Schreiben bleibt; die bezahlten Antworten kommen aus dem Speicher zurueck."""
    kopf = _sha(welt.aussen)
    erg = schritt(welt.konfig, jetzt=ABEND, budget=welt.budget, laufzeit=_beim_ersten_aufruf(
        welt, lambda: _git(welt.aussen, "checkout", "-q", "--detach")))
    assert (erg.beschrieben, erg.abbruch, erg.commit) == (3, "kopf", None)
    assert _sha(welt.aussen) == kopf and not (welt.aussen / "docs").exists() and welt.status() == ""
    anzahl = len(welt.modell.prompts)
    _git(welt.aussen, "checkout", "-q", "main")
    erg = welt.schritt(TAG + timedelta(days=1))  # auch ausserhalb des Fensters
    assert (erg.beschrieben, erg.aus_speicher, erg.stufen, erg.abbruch) == (0, 3, 4, None)
    assert erg.commit is not None and len(welt.modell.prompts) == anzahl


def test_stand_aendert_sich_waehrend_des_schritts(welt):
    welt.schritt(TAG)
    datei, kopf = welt.aussen / STAND_A, _sha(welt.aussen)
    erg = schritt(welt.konfig, jetzt=ABEND, budget=welt.budget, laufzeit=_beim_ersten_aufruf(
        welt, lambda: datei.write_bytes(b"{}\n")))
    assert (erg.beschrieben, erg.abbruch, erg.commit) == (3, "stand_fremd", None)
    assert datei.read_bytes() == b"{}\n" and _sha(welt.aussen) == kopf


@pytest.mark.parametrize("committet", [True, False])
def test_abbruch_stand_fremd_schreibt_nichts(welt, committet):
    if committet:
        welt.schritt(TAG)
    datei = welt.aussen / STAND_A
    datei.parent.mkdir(parents=True, exist_ok=True)
    datei.write_bytes(b'{"kennung": "sub/rand/x.py", "zustand": "offen"}\n')
    vorher, kopf, status = datei.read_bytes(), _sha(welt.aussen), welt.status()
    erg = welt.schritt()
    assert (erg.abbruch, erg.commit) == ("stand_fremd", None) and welt.modell.prompts == []
    assert datei.read_bytes() == vorher and _sha(welt.aussen) == kopf and welt.status() == status


@pytest.mark.parametrize("zuvor", [True, False])
def test_gescheiterter_commit_laesst_nichts_liegen(welt, monkeypatch, zuvor):
    if zuvor:
        welt.schritt(TAG)
    kopf = _sha(welt.aussen)
    alt = (welt.aussen / STAND_A).read_bytes() if zuvor else None

    def wirft(*_: Any, **__: Any) -> Any:
        assert (welt.aussen / STAND_A).read_bytes() != alt
        _git(welt.aussen, "add", STAND_A)  # auch ein liegen gebliebenes Staging verschwindet
        raise umschreiben.GitFehler("Commit gescheitert")

    with monkeypatch.context() as m:
        m.setattr(umschreiben, "committen", wirft)
        erg = welt.schritt()
    assert (erg.abbruch, erg.commit, erg.beschrieben) == ("commit", None, 3)
    assert welt.status() == "" and _sha(welt.aussen) == kopf
    assert ((welt.aussen / STAND_A).read_bytes() if zuvor else None) == alt
    anzahl = len(welt.modell.prompts)
    assert welt.schritt().commit is not None and len(welt.modell.prompts) == anzahl


def test_fremde_aenderung_nach_dem_schreiben_wird_nicht_committet(welt, monkeypatch):
    kopf, echt = _sha(welt.aussen), umschreiben.schreiben
    fremd = b'{"fremd": true}\n'

    def dazwischen(repo: Path, datei: str, text: str, **kw: Any) -> None:
        echt(repo, datei, text, **kw)
        if datei == STAND_A:
            (repo / datei).write_bytes(fremd)

    monkeypatch.setattr(umschreiben, "schreiben", dazwischen)
    assert welt.schritt().abbruch == "commit" and _sha(welt.aussen) == kopf
    assert (welt.aussen / STAND_A).read_bytes() == fremd  # gehoert jemand anderem: bleibt, aber nicht gestaged
    assert welt.status() == f"?? {STAND_A}\n"


def test_unbestaetigter_commit_wird_nicht_zurueckgedreht(welt, monkeypatch):
    """`git commit` meldet einen Fehler, HEAD hat den Stand aber: der committete Inhalt ist dann der neue."""
    echt = umschreiben.committen

    def unbestaetigt(*a: Any, **kw: Any) -> Any:
        raise umschreiben.CommitUnbestaetigt("Zeitgrenze", echt(*a, **kw), True)

    monkeypatch.setattr(umschreiben, "committen", unbestaetigt)
    erg = welt.schritt()
    assert (erg.abbruch, erg.commit) == ("commit", _sha(welt.aussen))
    assert welt.status() == "" and set(welt.zustaende().values()) == {"fertig"}


def _absturz(welt: Welt, monkeypatch: pytest.MonkeyPatch, *, gestaged: bool = False) -> int:
    """Ein Schritt, der zwischen Schreiben und Commit stirbt: Marke und geschriebene Dateien bleiben liegen. Rueckgabe:
    Zahl der Modellaufrufe bis dahin."""
    liegen: dict[Path, bytes] = {}
    schreibt = lauf._schreibt_pfad(welt.konfig)

    def stirbt(repo: Path, dateien: list[str], *_: Any, **__: Any) -> Any:
        assert not lauf._merker_pfad(welt.konfig).exists()  # kein alter Merker, der das Heilen ueberspringt
        assert set(json.loads(schreibt.read_text(encoding="utf-8"))) == set(dateien)
        liegen.update({p: p.read_bytes() for p in (schreibt, *(repo / d for d in dateien))})
        raise umschreiben.GitFehler("Strom weg")

    with monkeypatch.context() as m:
        m.setattr(umschreiben, "committen", stirbt)
        assert welt.schritt(ABEND).abbruch == "commit"
    assert not schreibt.exists() and welt.status() == ""  # zurueckgesetzt: keine Marke
    for pfad, daten in liegen.items():
        pfad.parent.mkdir(parents=True, exist_ok=True)
        pfad.write_bytes(daten)
    if gestaged:
        _git(welt.aussen, "add", "docs/selbstdoku")
    lauf._merker_pfad(welt.konfig).unlink()
    assert STAND_A in welt.status()
    return len(welt.modell.prompts)


@pytest.mark.parametrize("gestaged", [True, False])
@pytest.mark.parametrize("zuvor", [True, False])
def test_absturz_vor_dem_commit_heilt_sich(welt, monkeypatch, zuvor, gestaged):
    if zuvor:
        welt.schritt(TAG)
    anzahl = _absturz(welt, monkeypatch, gestaged=gestaged)
    erg = welt.schritt(TAG + timedelta(days=1))
    assert (erg.beschrieben, erg.aus_speicher, erg.stufen, erg.offen, erg.abbruch) == (0, 3, 4, 0, None)
    assert erg.commit == _sha(welt.aussen) and len(welt.modell.prompts) == anzahl
    assert welt.status() == "" and not lauf._schreibt_pfad(welt.konfig).exists()


def test_absturz_danach_von_hand_geaendert_ist_fremd(welt, monkeypatch):
    welt.schritt(TAG)
    anzahl, kopf = _absturz(welt, monkeypatch), _sha(welt.aussen)
    datei = welt.aussen / STAND_A
    datei.write_bytes(datei.read_bytes() + b"{}\n")
    vorher = datei.read_bytes()
    for _ in range(2):
        erg = welt.schritt()
        assert (erg.abbruch, erg.commit) == ("stand_fremd", None)
    assert datei.read_bytes() == vorher and _sha(welt.aussen) == kopf and len(welt.modell.prompts) == anzahl


def test_absturz_bei_falschem_kopf_wartet(welt, monkeypatch):
    """Auf einem fremden Kopf fasst der Schritt nichts an; geheilt wird, sobald er stimmt."""
    _absturz(welt, monkeypatch)
    _git(welt.aussen, "checkout", "-q", "--detach")
    vorher = welt.status()
    assert welt.schritt().abbruch == "kopf"
    assert welt.status() == vorher and lauf._schreibt_pfad(welt.konfig).exists()
    _git(welt.aussen, "checkout", "-q", "main")
    assert welt.schritt().abbruch is None and welt.status() == ""


def test_marke_fasst_nichts_ausserhalb_des_stands_an(welt):
    fremd = welt.aussen / "README.md"
    fremd.write_bytes(b"von Hand\n")
    schreibt = lauf._schreibt_pfad(welt.konfig)
    schreibt.parent.mkdir(parents=True, exist_ok=True)
    summe = hashlib.sha256(b"von Hand\n").hexdigest()
    schreibt.write_text(json.dumps({"README.md": summe, "docs/selbstdoku/../../README.md": summe}), encoding="utf-8")
    assert welt.schritt().abbruch is None
    assert fremd.read_bytes() == b"von Hand\n" and not schreibt.exists()


def test_gesperrter_index_loescht_keine_committete_datei(welt, monkeypatch):
    """Scheitert das Zuruecksetzen, bleiben Datei und Marke fuer den naechsten Schritt."""
    welt.schritt(TAG)
    anzahl = _absturz(welt, monkeypatch)
    sperre = welt.aussen / ".git" / "index.lock"
    sperre.touch()
    assert welt.schritt().abbruch == "stand_fremd"
    assert (welt.aussen / STAND_A).is_file() and lauf._schreibt_pfad(welt.konfig).exists()
    sperre.unlink()
    assert welt.schritt().abbruch is None and welt.status() == "" and len(welt.modell.prompts) == anzahl


def test_commit_nimmt_nur_den_stand_mit(welt):
    (welt.aussen / "README.md").write_text("fremd\n", encoding="utf-8")
    _git(welt.aussen, "add", "README.md")
    (welt.aussen / "lose.txt").write_text("fremd\n", encoding="utf-8")
    vorher = welt.status()
    assert welt.schritt().commit is not None
    assert welt.status() == vorher
    namen = _git(welt.aussen, "show", "--name-only", "--format=", "HEAD").split()
    assert all(n.startswith("docs/selbstdoku/") for n in namen)


def test_stand_mit_crlf_im_checkout_ist_keine_aenderung(welt):
    welt.schritt()
    _git(welt.aussen, "config", "core.autocrlf", "true")
    datei = welt.aussen / STAND_A
    datei.unlink()
    _git(welt.aussen, "checkout", "-q", "HEAD", "--", STAND_A)
    assert b"\r\n" in datei.read_bytes() and welt.status() == ""
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, None, None) and welt.status() == ""


# ---------- Fehler ----------

def test_schritt_wirft_nie(welt, monkeypatch):
    schluessel = "ghp_" + "a" * 36

    def wirft(*_: Any, **__: Any) -> Any:
        raise RuntimeError(f"kaputt {schluessel}\nzweite Zeile")

    monkeypatch.setattr(hauptbaum, "bereitstellen", wirft)
    assert welt.schritt() == AufbauErgebnis(0, 0, 0, 0, "fehler:RuntimeError", None)
    assert len(welt.meldungen) == 1 and "RuntimeError: kaputt" in welt.meldungen[0]
    assert schluessel not in welt.meldungen[0] and "\n" not in welt.meldungen[0]

    def melden_wirft(_zeile: str) -> None:
        raise OSError("Ausgabe zu")

    assert schritt(welt.konfig, jetzt=ABEND, laufzeit=welt.modell, budget=welt.budget,
                   melden=melden_wirft).abbruch == "fehler:RuntimeError"


# ---------- Tick ----------

def _tick(welt: Welt, **kw: Any) -> tk.TickErgebnis:
    return tk.tick(welt.konfig, jetzt=ABEND, laufzeit=welt.modell, budget=welt.budget, drift=lambda _r: set(),
                   melden=welt.meldungen.append, **kw)


@contextmanager
def _ersatz(monkeypatch: pytest.MonkeyPatch, wirkung: Any) -> Iterator[list[dict[str, Any]]]:
    aufrufe: list[dict[str, Any]] = []

    def ersatz(konfig: Konfig, **kw: Any) -> Any:
        aufrufe.append({**kw, "gesperrt": (st.lokaler_ordner(konfig) / st.SPERRE_DATEI).exists()})
        return wirkung()

    with monkeypatch.context() as m:
        m.setattr(lauf, "schritt", ersatz)
        yield aufrufe


def test_tick_ergebnis_unveraendert_wenn_aufbau_scheitert(welt, monkeypatch):
    def wirft() -> Any:
        raise RuntimeError("kaputt")

    welt.aufbau(aktiv=False)
    ohne = _tick(welt)
    welt.konfig.marker.touch()
    welt.aufbau(aktiv=True)
    with _ersatz(monkeypatch, wirft) as aufrufe:
        mit = _tick(welt)
    assert len(aufrufe) == 1 and aufrufe[0]["gesperrt"] is True
    assert dataclasses.replace(mit, lauf="") == dataclasses.replace(ohne, lauf="")
    assert any("Aufbau" in z and "RuntimeError" in z for z in welt.meldungen)


def test_tick_ruft_den_schritt_auch_wenn_er_selbst_ueberspringt(welt, monkeypatch):
    st.stand_schreiben(welt.konfig, st.Stand(
        lauf_nr=1, letzter_tick=(ABEND - timedelta(minutes=1)).isoformat(),
        koepfe_gesehen=tk.anstoss_koepfe(welt.aussen)))
    with _ersatz(monkeypatch, lambda: None) as aufrufe:
        assert _tick(welt).uebersprungen == "kein_anstoss"
        assert [(a["laufzeit"], a["budget"]) for a in aufrufe] == [(welt.modell, welt.budget)]
        _tick(welt, ohne_llm=True)
        _tick(welt, trocken=True)
        with st.sperre(st.lokaler_ordner(welt.konfig)) as frei:
            assert frei and _tick(welt).uebersprungen == "laeuft_schon"
        welt.aufbau(aktiv=False)
        _tick(welt)
        assert len(aufrufe) == 1


def test_tick_mit_echtem_schritt(welt):
    erg = _tick(welt)
    assert erg.uebersprungen == "kein_seed" and erg.llm_aufrufe == 0 and erg.commit is None
    assert set(welt.zustaende().values()) == {"fertig"} and welt.status() == ""
    assert {e.lauf for e in welt.stand().values()} == {erg.lauf}


# ---------- Befehle ----------

def _befehl(welt: Welt, *mehr: str, jetzt: datetime = ABEND) -> int:
    return cli.main(["aufbau", "--konfig", str(welt.aussen / "config" / "doku_loop.yaml"), *mehr],
                    werkzeuge={"jetzt": lambda: jetzt, "laufzeit": welt.modell, "budget": welt.budget})


ZAHLEN = {"space": "a", "gesamt": 3, "fertig": 0, "offen": 3, "ausgenommen": 0, "zurueckgestellt": 0,
          "abdeckung": "0 %", "ruhend": 0, "gruende": {}}
NICHTS = {"zurueckgestellt": {"dateien": 0, "stufen": 0, "kennungen": []}, "ruhend": 0, "pause_bis": None}


def test_status_ohne_baum_nennt_nur_den_stand(welt, capsys):
    assert _befehl(welt, "--status") == 0
    assert json.loads(capsys.readouterr().out) == {
        "spaces": [{**ZAHLEN, "gesamt": 0, "offen": 0, "abdeckung": "–"}],
        "budget": {"agent": AGENT, "grenze": 600, "heute": 0}, "stand": {}, "aktiv": True, **NICHTS}
    assert not st.lokaler_ordner(welt.konfig).exists()


def test_status_liest_nur(welt, capsys, monkeypatch):
    hb = hauptbaum.bereitstellen(welt.konfig, jetzt=TAG)
    vorher = sorted((p, p.stat().st_mtime_ns) for p in st.lokaler_ordner(welt.konfig).iterdir())
    monkeypatch.setattr(hauptbaum, "bereitstellen", lambda *_a, **_kw: pytest.fail("Status holt nicht"))
    with st.sperre(st.lokaler_ordner(welt.konfig)):  # ein laufender Tick stoert nicht
        assert _befehl(welt, "--status", "--spaces", "a") == 0
    assert json.loads(capsys.readouterr().out) == {
        "spaces": [ZAHLEN], "budget": {"agent": AGENT, "grenze": 600, "heute": 0},
        "stand": {"sub": f"Hauptzweig {hb.commits['sub'][:7]}"}, "aktiv": True, **NICHTS}
    assert sorted((p, p.stat().st_mtime_ns) for p in st.lokaler_ordner(welt.konfig).iterdir()) == vorher
    assert welt.modell.prompts == [] and welt.status() == "" and not (welt.aussen / "docs").exists()


def test_status_nennt_einen_anderen_zweig_nicht_als_stand(welt, capsys):
    hb = hauptbaum.bereitstellen(welt.konfig, jetzt=TAG)
    welt.budget.agenten = []
    assert _befehl(welt, "--status", "--zweig", "sub=feat/x") == 0
    daten = json.loads(capsys.readouterr().out)
    assert daten["budget"] is None
    assert daten["stand"] == {"sub": f"Zweig feat/x {hb.commits['sub'][:7]}, Messbaum steht woanders"}


def test_einmal_macht_einen_schritt(welt, capsys):
    assert _befehl(welt, "--einmal") == 0
    daten = json.loads(capsys.readouterr().out)
    assert daten == {"beschrieben": 3, "aus_speicher": 0, "stufen": 4, "offen": 0, "abbruch": None,
                     "commit": _sha(welt.aussen), "aufrufe": 7, "abgelehnt": {}, "zurueckgestellt_dateien": 0,
                     "zurueckgestellt_stufen": 0}
    assert _befehl(welt, "--status") == 0
    assert json.loads(capsys.readouterr().out)["spaces"] == [{**ZAHLEN, "fertig": 3, "offen": 0, "abdeckung": "100 %"}]


def test_einmal_mit_abbruch_ist_exit_0(welt, capsys):
    welt.budget.agenten = []
    assert _befehl(welt, "--einmal") == 0
    assert json.loads(capsys.readouterr().out)["abbruch"] == "budget:unbekannter_agent"


def test_einmal_bei_belegter_sperre(welt, capsys):
    with st.sperre(st.lokaler_ordner(welt.konfig)) as frei:
        assert frei and _befehl(welt, "--einmal") == 2
    aus = capsys.readouterr()
    assert aus.out == "" and "tick.lock" in aus.err and welt.modell.prompts == []


def test_einmal_verweigert_wenn_inaktiv(welt, capsys):
    pfad = welt.aussen / "config" / "doku_loop.yaml"
    pfad.write_text(pfad.read_text(encoding="utf-8").replace("aktiv: true\n  spaces", "aktiv: false\n  spaces"),
                    encoding="utf-8")
    assert _befehl(welt, "--einmal") == 2
    assert "aufbau.aktiv" in capsys.readouterr().err and welt.modell.prompts == []


@pytest.mark.parametrize("paar", [("--status", "--einmal"), ("--status", "--graph-messen"),
                                  ("--einmal", "--graph-messen")])
def test_modi_schliessen_sich_aus(welt, paar, capsys):
    with pytest.raises(SystemExit):
        _befehl(welt, *paar)
    assert "not allowed with" in capsys.readouterr().err


# ---------- Eigene Spaces des Aufbau-Schritts ----------

def test_eigener_space_wird_beschrieben_ohne_im_loop_zu_stehen(welt):
    welt.aufbau(spaces=["neu"], wurzeln={"neu": "sub"}, ausschluss_pfade=["sub/rand"])
    erg = welt.schritt(ABEND)
    assert (erg.beschrieben, erg.offen, erg.abbruch) == (2, 0, None)
    assert set(welt.stand("neu")) == {"sub/kern/dienst.py", "sub/kern/klient.py"}
    assert "neu" not in welt.konfig.spaces
    notizen, _, zustand = seiten.laden(welt.konfig)
    assert "Aufbau/neu/kern.md" in {n.rel for n in notizen}
    assert "- Ausgelassen, nicht beschrieben: sub/rand" in zustand
    anzahl = len(welt.modell.prompts)
    assert welt.schritt(ABEND).abbruch is None and len(welt.modell.prompts) == anzahl


def test_spaces_kommen_nacheinander_in_der_reihenfolge_der_liste(welt):
    welt.aufbau(spaces=["zuerst", "danach"], wurzeln={"zuerst": "sub/rand", "danach": "sub/kern"}, je_lauf_fenster=2)
    welt.schritt(ABEND)
    assert welt.modell.dateien[0] == "sub/rand/x.py"  # obwohl `kern/dienst.py` mehr eingehende Aufrufe hat


def test_status_kennt_eigene_spaces(welt):
    welt.aufbau(spaces=["neu"], wurzeln={"neu": "sub"})
    welt.schritt(ABEND)
    e = einstellung(welt.konfig)
    assert lauf.status(welt.konfig, e, jetzt=ABEND, budget=welt.budget)["spaces"][0]["fertig"] == 3


@pytest.mark.parametrize(("frei", "abbruch", "aufrufe"), [(karte.MIN_FREI_MB - 1, "speicher_knapp", 0),
                                                          (karte.MIN_FREI_MB, None, 7), (None, None, 7)])
def test_knapper_arbeitsspeicher_verschiebt_nur_den_bau_der_karte(welt, monkeypatch, frei, abbruch, aufrufe):
    monkeypatch.setattr(karte, "freier_speicher_mb", lambda: frei)
    assert welt.schritt(ABEND).abbruch == abbruch and len(welt.modell.prompts) == aufrufe
    if abbruch:
        assert any("Arbeitsspeicher" in z for z in welt.meldungen)
        monkeypatch.setattr(karte, "freier_speicher_mb", lambda: karte.MIN_FREI_MB)
        assert welt.schritt(ABEND).beschrieben == 3  # der naechste Schritt holt alles nach


def test_mit_gemerkter_karte_zaehlt_der_freie_speicher_nicht(welt, monkeypatch):
    welt.schritt(TAG)
    monkeypatch.setattr(karte, "freier_speicher_mb", lambda: 1)
    assert welt.schritt(ABEND).beschrieben == 3


def test_freier_speicher_ist_messbar():
    frei = FREIER_SPEICHER()
    assert frei > 0 if sys.platform == "win32" else frei is None
