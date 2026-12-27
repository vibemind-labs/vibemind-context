"""Kindprozesse mit einer Zeitgrenze, die auch gilt, wenn Enkel die Ausgabe-Pipes erben.

`subprocess.run(timeout=...)` beendet unter Windows nur den direkten Prozess und wartet danach unbegrenzt auf die Pipes;
haelt sie ein Enkel offen (z. B. `git-remote-https` unter `git fetch`), greift die Grenze nicht. `laufen` beendet den
ganzen Prozessbaum und wartet danach begrenzt (`TASKKILL_S`, dann `NACHLAUF_S`).

Ist der direkte Prozess schon beendet, findet `taskkill /T` den Baum nicht mehr, und ein Enkel mit den Pipes laeuft
weiter. Er wird aufgegeben (`Zeitgrenze.verwaist`). Deshalb bedienen eigene Daemon-Threads die Pipes: Ein blockiertes
Lesen oder Schreiben laesst sich unter Windows nicht abbrechen, und `close()` wartet auf den Thread, der gerade liest.
Einen Daemon-Thread kann man stehen lassen; er schliesst seine Pipe, sobald der Enkel endet.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

# Zusammen die hoechste Verspaetung nach der Zeitgrenze
TASKKILL_S = 5  # Beenden des Prozessbaums
NACHLAUF_S = 3  # danach: Warten auf das Ende der Pipes


@dataclass(frozen=True)
class Ergebnis:
    code: int
    aus: bytes
    err: bytes

    @property
    def text(self) -> str:
        return self.aus.decode("utf-8", errors="replace")

    @property
    def fehlertext(self) -> str:
        return self.err.decode("utf-8", errors="replace")


class Zeitgrenze(subprocess.TimeoutExpired):
    """`TimeoutExpired`; `verwaist`: ein Enkel haelt die Pipes noch offen und wurde aufgegeben."""

    def __init__(self, befehl: Sequence[str], timeout: float, *, verwaist: bool) -> None:
        super().__init__(list(befehl), timeout)
        self.verwaist = verwaist

    def __str__(self) -> str:
        return super().__str__() + ("; ein Kindprozess läuft womöglich weiter und wurde aufgegeben"
                                    if self.verwaist else "")


def _baum_beenden(proc: subprocess.Popen[bytes]) -> None:
    """Prozess samt Kindern beenden. Ist er selbst schon weg, sind seine Kinder nicht mehr zu finden."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=TASKKILL_S, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _lesen(strom: IO[bytes], puffer: list[bytes]) -> None:
    with strom:
        puffer.append(strom.read())


def _schreiben(strom: IO[bytes], eingabe: bytes) -> None:
    try:
        with strom:
            strom.write(eingabe)
    except OSError:  # der Prozess will die Eingabe nicht (mehr), wie bei `communicate` kein Fehler
        pass


def _faden(ziel: Callable[..., None], *args: Any) -> threading.Thread:
    faden = threading.Thread(target=ziel, args=args, daemon=True)
    faden.start()
    return faden


def _beendet(proc: subprocess.Popen[bytes], faeden: Sequence[threading.Thread], ende: float) -> bool:
    """Bis `ende` (`time.monotonic`) auf Pipes und Prozess warten."""
    for faden in faeden:
        faden.join(max(0.0, ende - time.monotonic()))
    try:
        proc.wait(max(0.0, ende - time.monotonic()))
    except subprocess.TimeoutExpired:
        return False
    return not any(faden.is_alive() for faden in faeden)


def laufen(befehl: Sequence[str], *, eingabe: bytes | None = None, timeout: float,
           cwd: Path | None = None, env: Mapping[str, str] | None = None) -> Ergebnis:
    """Ohne Shell starten; nach `timeout` den ganzen Prozessbaum beenden und `Zeitgrenze` (ein `TimeoutExpired`)
    werfen, spaetestens `TASKKILL_S + NACHLAUF_S` danach."""
    proc = subprocess.Popen(
        list(befehl), stdin=subprocess.PIPE if eingabe is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=str(cwd) if cwd is not None else None, env=dict(env) if env is not None else None,
    )
    ende = time.monotonic() + timeout
    aus: list[bytes] = []
    err: list[bytes] = []
    assert proc.stdout is not None and proc.stderr is not None
    faeden = [_faden(_lesen, proc.stdout, aus), _faden(_lesen, proc.stderr, err)]
    if eingabe is not None:
        assert proc.stdin is not None
        faeden.append(_faden(_schreiben, proc.stdin, eingabe))
    if not _beendet(proc, faeden, ende):
        _baum_beenden(proc)
        raise Zeitgrenze(befehl, timeout, verwaist=not _beendet(proc, faeden, time.monotonic() + NACHLAUF_S))
    return Ergebnis(proc.returncode, b"".join(aus), b"".join(err))


def run_mit_baumende(befehl: Sequence[str], *, timeout: float, env: Mapping[str, str] | None = None,
                     cwd: str | Path | None = None, input: str | bytes | None = None, text: bool = False,
                     encoding: str = "utf-8", errors: str = "strict", **_: Any) -> subprocess.CompletedProcess[Any]:
    """`laufen` in der Aufrufform von `subprocess.run`, als Vorgabe fuer `laufzeit`-Parameter. Ohne `input` ist stdin
    leer, die Ausgabe wird immer aufgefangen; `stdin` und `capture_output` des Aufrufers aendern daran nichts. Mit `text`
    kommt sie als Text mit `\\n` als Umbruch."""
    eingabe = input.encode(encoding, errors) if isinstance(input, str) else input
    e = laufen(befehl, eingabe=eingabe, timeout=timeout, cwd=Path(cwd) if cwd is not None else None, env=env)
    if not text:
        return subprocess.CompletedProcess(list(befehl), e.code, e.aus, e.err)
    aus, err = (x.decode(encoding, errors).replace("\r\n", "\n") for x in (e.aus, e.err))
    return subprocess.CompletedProcess(list(befehl), e.code, aus, err)
