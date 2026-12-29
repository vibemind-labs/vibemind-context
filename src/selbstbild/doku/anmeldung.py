"""Ist die Abo-Anmeldung der Claude-CLI weg? Erkennen, merken, sagen.

Ohne Anmeldung scheitert jeder Modellaufruf mit Exit-Code 1. Der Loop laeuft weiter, beschreibt aber nichts mehr, und
beheben kann es nur ein Mensch (`claude auth login`). Deshalb steht es hier als eigener Zustand:

- `judge.abo_aufruf` erkennt die Meldung der CLI (`fehlt`), gibt `exit:<n>:anmeldung` zurueck und merkt den Beginn in
  `claude-anmeldung.json` im lokalen Ordner; ein gelungener Aufruf loescht die Datei
- der Tick sagt es in jedem Lauf im Log und oben auf der Seite `Zustand`
- nach einer neuen Anmeldung kommt der naechste Modellaufruf oft erst Stunden spaeter. `nachsehen` bemerkt sie vorher,
  ohne Modell: Die CLI hat ihre Anmeldedatei nach dem letzten Fehler neu geschrieben, und `claude auth status` sagt
  angemeldet. Der Status allein genuegt nicht, er nennt auch eine nicht mehr erneuerbare Anmeldung angemeldet.

Von der Anmeldedatei wird nur die Aenderungszeit gelesen, nie der Inhalt; die Meldung der CLI kommt nicht ins Log.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from .konfig import Konfig
from .stand import _atomar, lokaler_ordner

__all__ = ["ANHANG", "fehlt", "hinweise", "lesen", "merken", "nachsehen", "pfad", "satz", "vergessen"]

ANHANG = ":anmeldung"  # haengt am Grund `exit:<n>`; wer auf `exit:` prueft, merkt keinen Unterschied
ANMELDEDATEI = Path.home() / ".claude" / ".credentials.json"
STATUS_TIMEOUT_S = 30
HINWEIS_ANFANG = "> **Achtung:** Die Claude-Anmeldung"
_MELDUNG = re.compile(r"not logged in|failed to authenticate|oauth (?:session|token)[^.]{0,40}(?:expired|revoked)"
                      r"|please run /login|claude auth login", re.IGNORECASE)


def fehlt(stdout: str | None, stderr: str | None) -> bool:
    """Sagt die Ausgabe eines gescheiterten Aufrufs, dass die Anmeldung fehlt? Bei JSON zaehlt nur `result` einer
    Antwort mit `is_error`, sonst der Text selbst."""
    text = stdout or ""
    try:
        aussen = json.loads(text)
    except (ValueError, RecursionError):
        pass
    else:
        ist_fehler = isinstance(aussen, dict) and aussen.get("is_error") is True
        text = str(aussen.get("result") or "") if ist_fehler else ""
    return _MELDUNG.search(f"{text}\n{stderr or ''}") is not None


def pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / "claude-anmeldung.json"


def lesen(konfig: Konfig) -> tuple[datetime, datetime] | None:
    """(erster, letzter) Aufruf, der an der Anmeldung scheiterte; None, wenn sie nicht als weg gilt."""
    try:
        roh = json.loads(pfad(konfig).read_text(encoding="utf-8"))
        seit, zuletzt = (datetime.fromisoformat(roh[x]).astimezone() for x in ("seit", "zuletzt"))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return None
    return seit, zuletzt


def merken(konfig: Konfig, jetzt: datetime | None) -> None:
    zeit = (jetzt or datetime.now()).astimezone()
    alt = lesen(konfig)
    try:
        _atomar(pfad(konfig), json.dumps({"seit": (alt[0] if alt else zeit).isoformat(), "zuletzt": zeit.isoformat()}))
    except OSError:
        pass  # nur der Hinweis fehlt dann, der Grund steht trotzdem im Log


def vergessen(konfig: Konfig) -> None:
    try:
        pfad(konfig).unlink(missing_ok=True)
    except OSError:
        pass


def nachsehen(konfig: Konfig, *, laufzeit: Callable[..., Any] = subprocess.run) -> None:
    """Vergisst eine gemerkte fehlende Anmeldung, wenn seither neu angemeldet wurde. Ruft kein Modell, wirft nie."""
    stand = lesen(konfig)
    try:
        if stand is None or ANMELDEDATEI.stat().st_mtime <= stand[1].timestamp():
            return
        from .judge import judge_umgebung  # erst hier: der Judge laedt dieses Modul

        fertig = laufzeit([str(konfig.claude_bin), "auth", "status", "--json"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=STATUS_TIMEOUT_S, env=judge_umgebung())
        antwort = json.loads(fertig.stdout or "")
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        return
    if fertig.returncode == 0 and isinstance(antwort, dict) and antwort.get("loggedIn") is True:
        vergessen(konfig)


def satz(konfig: Konfig) -> str | None:
    """Ein Satz fuer Log und Seite; None, wenn alles in Ordnung ist."""
    stand = lesen(konfig)
    if stand is None:
        return None
    return (f"Die Claude-Anmeldung auf dem PC ist abgelaufen (seit {stand[0]:%d.%m.%Y %H:%M}). Bis zur neuen Anmeldung "
            "mit `claude auth login` entstehen keine neuen Beschreibungen.")


def hinweise(konfig: Konfig) -> list[str]:
    """Zeilen fuer den Kopf der Seite `Zustand`."""
    text = satz(konfig)
    return [] if text is None else [f"> **Achtung:** {text}"]
