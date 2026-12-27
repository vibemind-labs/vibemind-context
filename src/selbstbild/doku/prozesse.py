"""Kindprozesse mit einer Zeitgrenze, die auch gilt, wenn Enkel die Ausgabe-Pipes erben.

`subprocess.run(timeout=...)` beendet unter Windows nur den direkten Prozess und wartet danach unbegrenzt auf die Pipes;
haelt sie ein Enkel offen (z. B. `git-remote-https` unter `git fetch`), greift die Grenze nicht. `laufen` beendet den
ganzen Prozessbaum und wartet danach begrenzt.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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


def _baum_beenden(proc: subprocess.Popen[bytes]) -> None:
    """Prozess samt Kindern beenden; geerbte Pipes von Enkeln sollen nicht ewig offen bleiben."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def laufen(befehl: Sequence[str], *, eingabe: bytes | None = None, timeout: float,
           cwd: Path | None = None, env: Mapping[str, str] | None = None) -> Ergebnis:
    """Ohne Shell starten; bei Timeout den ganzen Prozessbaum beenden und TimeoutExpired werfen."""
    proc = subprocess.Popen(
        list(befehl), stdin=subprocess.PIPE if eingabe is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=str(cwd) if cwd is not None else None, env=dict(env) if env is not None else None,
    )
    try:
        aus, err = proc.communicate(eingabe, timeout=timeout)
    except subprocess.TimeoutExpired:
        _baum_beenden(proc)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            for strom in (proc.stdout, proc.stderr):
                if strom is not None:
                    strom.close()
        raise subprocess.TimeoutExpired(list(befehl), timeout) from None
    return Ergebnis(proc.returncode, aus, err)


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
