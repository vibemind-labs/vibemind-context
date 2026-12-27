"""Hauptbaum: zweiter Messbaum am Hauptzweig der Gegenstelle (Selbstdoku Stufe 1).

Der Messbaum der Schleife (`messbaum.py`) steht auf dem `HEAD` jedes echten Checkouts, also oft auf einem Arbeitszweig.
Der Aufbau-Schritt beschreibt dagegen den freigegebenen Code: je Checkout den Hauptzweig von `origin`
(`refs/remotes/origin/HEAD`). Ein Checkout ohne diesen Zeiger (kein `origin`, nie gesetzt, Ziel fehlt) bleibt bei
seinem `HEAD`; `Hauptbaum.quelle` sagt je Checkout, was gilt.

Neben dem Messbaum liegen im lokalen Ordner des Loops:

- `hauptbaum-<hash>/`            die Worktrees, angelegt von `messbaum.baum_an` mit denselben Sicherheitsregeln
- `hauptbaum-<hash>.json`        ihr Zustand
- `hauptbaum-<hash>.geholt.json` letzter Holversuch je Checkout (repo-relativer Pfad -> Zeit)

Der echte Checkout wird nur gelesen und geholt (`git fetch origin <zweig> --no-tags`, hoechstens alle 30 Minuten):
kein Auschecken, kein Bewegen eines Zweigs, kein Schreiben in den Arbeitsbaum. Welche Submodule es gibt, bestimmt wie
beim Messbaum der `HEAD` der echten Checkouts.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..konfig import Konfig
from ..messbaum import (OHNE_LFS, MessbaumFehler, _git, _git_text, _initialisiert, _umgebung, _wurzel_pruefen,
                        baum_an, hooks_bereitstellen, submodule_finden)
from ..prozesse import run_mit_baumende
from ..stand import _atomar, lokaler_ordner, repo_schluessel

__all__ = ["Hauptbaum", "abweichung", "bereitstellen", "geaenderte", "hauptzweig"]

FERN = "refs/remotes/"
HOLEN_ABSTAND = timedelta(minutes=30)
HOLEN_TIMEOUT_S = 120
# Beim Holen weder verschachtelte Submodule mitholen noch den Objektspeicher aufraeumen
NUR_HOLEN = ("-c", "fetch.recurseSubmodules=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false")
OHNE_NACHFRAGE = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


@dataclass(frozen=True)
class Hauptbaum:
    konfig: Konfig  # repo -> Wurzel des Hauptbaums, sonst wie `Messbaum.konfig`
    wurzel: Path
    commits: dict[str, str]  # repo-relativer Pfad ("" = aussen) -> ausgecheckter Commit
    quelle: dict[str, str]  # repo-relativer Pfad -> "hauptzweig" | "head"
    geholt: bool  # dieser Aufruf hat geholt, und kein Holen ist gescheitert


def _wurzel(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"hauptbaum-{repo_schluessel(konfig.repo)}"


def hauptzweig(checkout: Path, *, timeout: int = 30) -> str | None:
    """Hauptzweig der Gegenstelle, z. B. `origin/master`; None ohne `origin/HEAD`. Eine Zeitueberschreitung ist
    `MessbaumFehler`, nicht None: sonst spraenge der Baum fuer einen Lauf auf den Arbeitszweig."""
    ziel = _git_text(checkout, "symbolic-ref", "-q", f"{FERN}origin/HEAD", timeout=timeout)
    return ziel[len(FERN):] if ziel and ziel.startswith(f"{FERN}origin/") else None


def _commit(checkout: Path, name: str, timeout: int) -> str | None:
    return _git_text(checkout, "rev-parse", "--verify", "-q", f"{name}^{{commit}}", timeout=timeout) or None


# ---------- Holen ----------

def _stempel_lesen(pfad: Path) -> dict[str, str]:
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in daten.items() if isinstance(v, str)} if isinstance(daten, dict) else {}


def _faellig(zuletzt: str | None, jetzt: datetime) -> bool:
    """Kein, ein unlesbarer oder ein in der Zukunft liegender Zeitstempel -> holen."""
    try:
        alter = jetzt.timestamp() - datetime.fromisoformat(zuletzt or "").timestamp()
    except (ValueError, OSError, OverflowError):
        return True
    return not 0 <= alter < HOLEN_ABSTAND.total_seconds()


def _holen(checkout: Path, zweig: str, hooks: Path, laufzeit: Callable[..., Any]) -> bool:
    """Nur den Hauptzweig holen, ohne Hooks, LFS und Nachfragen; jeder Fehler -> False."""
    argv = ["git", *OHNE_LFS, *NUR_HOLEN, "-c", f"core.hooksPath={hooks}", "-C", str(checkout),
            "fetch", "origin", zweig.removeprefix("origin/"), "--no-tags"]
    try:
        lauf = laufzeit(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=HOLEN_TIMEOUT_S,
                        env={**_umgebung(), **OHNE_NACHFRAGE})
    except (OSError, subprocess.SubprocessError):
        return False
    return lauf.returncode == 0


def _alle_holen(checkouts: Mapping[str, Path], zweige: Mapping[str, str], stempel: Path, hooks: Path,
                jetzt: datetime, laufzeit: Callable[..., Any]) -> bool:
    """Faellige Checkouts holen. Auch ein gescheiterter Versuch zaehlt fuer den Abstand (sonst kostete eine nicht
    erreichbare Gegenstelle jeden Tick die volle Wartezeit)."""
    zeiten = _stempel_lesen(stempel)
    faellig = [rel for rel in zweige if _faellig(zeiten.get(rel), jetzt)]
    if not faellig:
        return False
    ergebnisse = [_holen(checkouts[rel], zweige[rel], hooks, laufzeit) for rel in faellig]
    neu = {rel: z for rel, z in zeiten.items() if rel in zweige} | {rel: jetzt.isoformat() for rel in faellig}
    _atomar(stempel, json.dumps(neu, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return all(ergebnisse)


# ---------- Baum ----------

def bereitstellen(konfig: Konfig, *, jetzt: datetime,
                  laufzeit: Callable[..., Any] = run_mit_baumende) -> Hauptbaum:
    """Hauptbaum auf den Hauptzweig jedes Checkouts bringen (ohne `origin/HEAD`: dessen `HEAD`). Scheitert das Holen,
    gilt der letzte bekannte Stand. `laufzeit` fuehrt nur das Holen aus; die Vorgabe
    beendet bei Zeitueberschreitung den ganzen Prozessbaum. Wirft `MessbaumFehler`."""
    repo = Path(konfig.repo)
    wurzel = _wurzel(konfig)
    _wurzel_pruefen(wurzel, repo)
    hooks = hooks_bereitstellen(konfig)
    kopf = _initialisiert(repo, hooks)
    if kopf is None:
        raise MessbaumFehler("kein_head")
    subs, leer = submodule_finden(repo, hooks)
    koepfe = {"": (repo, kopf), **subs}
    checkouts = {rel: checkout for rel, (checkout, _) in koepfe.items()}
    # nur Hauptzweige, deren Zeiger auf einen vorhandenen Stand fuehrt
    zweige = {rel: z for rel, c in checkouts.items()
              if (z := hauptzweig(c)) is not None and _commit(c, FERN + z, 30) is not None}
    geholt = _alle_holen(checkouts, zweige, wurzel.with_name(f"{wurzel.name}.geholt.json"), hooks, jetzt, laufzeit)
    ziele: dict[str, tuple[Path, str]] = {}
    quelle: dict[str, str] = {}
    for rel, (checkout, head) in koepfe.items():
        stand = _commit(checkout, FERN + zweige[rel], 30) if rel in zweige else None
        ziele[rel] = (checkout, stand or head)
        quelle[rel] = "hauptzweig" if stand else "head"
    _, aussen = ziele.pop("")
    baum = baum_an(konfig, wurzel, wurzel.with_name(f"{wurzel.name}.json"), aussen, ziele, leer)
    return Hauptbaum(baum.konfig, baum.wurzel, baum.commits, quelle, geholt)


# ---------- Vergleiche ----------

def geaenderte(checkout: Path, alt: str, neu: str, *, timeout: int = 30) -> list[str] | None:
    """Dateien, die sich zwischen zwei Commits unterscheiden (auch geloeschte, Umbenennung = beide Namen); None, wenn
    ein Commit unbekannt ist oder git scheitert."""
    try:
        von, bis = _commit(checkout, alt, timeout), _commit(checkout, neu, timeout)
        if von is None or bis is None:
            return None
        lauf = _git(checkout, "diff", "--name-only", "--no-renames", "-z", von, bis, timeout=timeout)
    except MessbaumFehler:
        return None
    if lauf.returncode != 0:
        return None
    return sorted(p for p in lauf.stdout.decode("utf-8", errors="replace").split("\0") if p)


def abweichung(checkout: Path, zweig: str, *, timeout: int = 30) -> int | None:
    """Zahl der Commits, die nur `HEAD` oder nur der Hauptzweig hat (`zweig` wie von `hauptzweig`); None, wenn der
    Zweig unbekannt ist oder git scheitert."""
    try:
        zahl = _git_text(checkout, "rev-list", "--count", f"HEAD...{FERN}{zweig}", "--", timeout=timeout)
    except MessbaumFehler:
        return None
    return int(zahl) if zahl else None
