"""Gedaechtnis fuer technische Stoerungen des Aufbau-Schritts (lokal, `aufbau-stoerungen-<repo>.json`).

Eine Stoerung (Zeitueberschreitung, Exit-Code, claude fehlt …) ist kein Fehlversuch der Datei oder Stufe. Damit sie
trotzdem nicht in jedem Schritt wieder einen Aufruf kostet, gibt es zwei Bremsen:

- je Ding (`rel` einer Datei oder Kennung einer Stufe, mit seinem Fingerabdruck): nach der ersten Stoerung kommt es
  zuletzt an die Reihe, ab der zweiten in Folge ruht es `RUHE_S` und wird dann einmal neu versucht
- fuer den ganzen Schritt: endet er an einer Stoerung oder scheitert das Merken einer Antwort, der Commit oder das
  Ablegen der Seiten, folgt eine Pause ohne Modellaufrufe von 10, 20, 40, dann je 60 Minuten; ein gelungener (und
  gemerkter) Aufruf beendet sie, nach einem gescheiterten Commit oder Ablegen auch ein gelungenes

Gemessen wird an `jetzt`. Eine fehlende oder unlesbare Datei ist eine leere; eine Zeit in der Zukunft (verstellte Uhr)
haelt nichts auf.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from ..konfig import Konfig
from ..stand import _atomar, lokaler_ordner, repo_schluessel

__all__ = ["Stoerungen", "stoerungen_pfad"]

RUHE_AB = 2  # so viele Stoerungen in Folge
RUHE_S = 24 * 60 * 60
PAUSE_MIN = (10, 20, 40, 60)  # je weiterem Schritt in Folge, dann bleibt der letzte Wert


def stoerungen_pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"aufbau-stoerungen-{repo_schluessel(konfig.repo)}.json"


def _zahl(wert: object) -> int:
    if not isinstance(wert, int) or isinstance(wert, bool) or wert < 1:
        raise ValueError("keine Anzahl")
    return wert


def _zeit(wert: object) -> str:
    datetime.fromisoformat(str(wert)).timestamp()
    return str(wert)


class Stoerungen:
    def __init__(self, konfig: Konfig, *, jetzt: datetime, melden: Callable[[str], None]) -> None:
        self._pfad, self._jetzt, self._melden = stoerungen_pfad(konfig), jetzt, melden
        self._dinge: dict[str, tuple[str, int, str]] = {}  # Name -> (Fingerabdruck, Stoerungen in Folge, letzte)
        # ("aufruf" | "speicher" | "commit" | "seiten", Schritte in Folge, Beginn)
        self._pause: tuple[str, int, str] | None = None
        self._lesen()
        self._begonnen = False  # in diesem Schritt
        self.pausiert = self.pause_bis is not None

    def _lesen(self) -> None:
        try:
            roh = json.loads(self._pfad.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(roh, dict):
            return
        dinge = roh.get("dinge")
        for name, x in dinge.items() if isinstance(dinge, dict) else ():
            try:
                self._dinge[name] = (str(x["fingerabdruck"]), _zahl(x["anzahl"]), _zeit(x["zuletzt"]))
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
        try:
            x = roh["pause"]
            self._pause = (str(x["art"]), _zahl(x["folge"]), _zeit(x["seit"]))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            pass

    def speichern(self) -> None:
        """Den heutigen Stand schreiben; wirft `OSError`. Vor einem Kauf aufgerufen zeigt das, ob eine Pause danach
        ueberhaupt gespeichert werden koennte."""
        daten = {
            "dinge": {name: {"fingerabdruck": f, "anzahl": n, "zuletzt": z} for name, (f, n, z) in self._dinge.items()},
            "pause": None if self._pause is None else dict(zip(("art", "folge", "seit"), self._pause)),
        }
        _atomar(self._pfad, json.dumps(daten, ensure_ascii=False, indent=1, sort_keys=True) + "\n")

    def _schreiben(self) -> None:
        try:
            self.speichern()
        except OSError as fehler:  # das Bezahlte soll trotzdem in den Commit
            self._melden(f"Aufbau: Störungen nicht gespeichert ({type(fehler).__name__})")

    def _laeuft(self, seit: str, dauer_s: float) -> bool:
        return 0 <= self._jetzt.timestamp() - datetime.fromisoformat(seit).timestamp() < dauer_s

    # ----- je Ding -----

    def _anzahl(self, name: str, fingerabdruck: str | None) -> int:
        x = self._dinge.get(name)
        return x[1] if x is not None and x[0] == (fingerabdruck or "") else 0

    def gestoert(self, name: str, fingerabdruck: str | None) -> bool:
        return self._anzahl(name, fingerabdruck) > 0

    def ruht(self, name: str, fingerabdruck: str | None) -> bool:
        return self._anzahl(name, fingerabdruck) >= RUHE_AB and self._laeuft(self._dinge[name][2], RUHE_S)

    def merken(self, name: str, fingerabdruck: str | None) -> None:
        """Eine Stoerung bei diesem Ding; damit beginnt auch die Pause."""
        self._dinge[name] = (fingerabdruck or "", self._anzahl(name, fingerabdruck) + 1, self._jetzt.isoformat())
        self.pause_beginnen("aufruf")

    def geantwortet(self, name: str, *, aufruf_gelungen: bool) -> None:
        """Das Ding hat eine Antwort (vom Modell oder aus dem Speicher): seine Folge ist unterbrochen."""
        weg = self._dinge.pop(name, None) is not None
        if aufruf_gelungen and self._pause is not None:
            self._pause, weg = None, True
        if weg:
            self._schreiben()

    # ----- Pause -----

    @property
    def pause_bis(self) -> datetime | None:
        """Ende der laufenden Pause; None, wenn keine laeuft."""
        if self._pause is None:
            return None
        dauer = PAUSE_MIN[min(self._pause[1], len(PAUSE_MIN)) - 1]
        if not self._laeuft(self._pause[2], dauer * 60):
            return None
        return datetime.fromisoformat(self._pause[2]) + timedelta(minutes=dauer)

    def pause_beginnen(self, art: str) -> None:
        """Hoechstens einmal je Schritt; eine laufende Pause wird nicht verlaengert."""
        if not self._begonnen and (self._pause is None or not self.pausiert):
            self._begonnen = True
            self._pause = (art, 1 if self._pause is None else self._pause[1] + 1, self._jetzt.isoformat())
        self._schreiben()

    def gelungen(self, art: str) -> None:
        """Commit oder Ablegen (`commit`, `seiten`) hat geklappt: beendet eine Pause, die daran lag."""
        if self._pause is not None and self._pause[0] == art:
            self._pause = None
            self._schreiben()
