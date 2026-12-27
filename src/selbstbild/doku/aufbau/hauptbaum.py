"""Hauptbaum: zweiter Messbaum am Hauptzweig der Gegenstelle (Selbstdoku Stufe 1).

Der Messbaum der Schleife (`messbaum.py`) steht auf dem `HEAD` jedes echten Checkouts, also oft auf einem Arbeitszweig.
Der Aufbau-Schritt beschreibt dagegen den freigegebenen Code: je Checkout den Hauptzweig von `origin`
(`refs/remotes/origin/HEAD`). Ein Checkout ohne diesen Zeiger (kein `origin`, nie gesetzt, Ziel fehlt) bleibt bei
seinem `HEAD`; `Hauptbaum.quelle` sagt je Checkout, was gilt.

Die Einstellung `doku.aufbau.zweige` nennt je Repo einen anderen Bezugszweig (`refs/remotes/origin/<name>`), z. B. wenn
der Hauptzweig eines Unter-Repos fast leer ist. Dafuer gibt es keinen Rueckfall: fehlt der Zweig oder das Repo, ist das
`MessbaumFehler`.

Neben dem Messbaum liegen im lokalen Ordner des Loops:

- `hauptbaum-<hash>/`            die Worktrees, angelegt von `messbaum.baum_an` mit denselben Sicherheitsregeln
- `hauptbaum-<hash>.json`        ihr Zustand
- `hauptbaum-<hash>.geholt.json` letzter Holversuch (repo-relativer Pfad -> Zeit; eingestellter Zweig: `<pfad>:<zweig>`)

Geholt werden nur das aeussere Repo, die Repos der gewaehlten Spaces (`repos_der_wurzeln`) und die in `zweige`
genannten; jedes andere Repo steht im Baum am Hauptzweig, wie sein Checkout ihn zuletzt kannte. Ein Aufruf holt
hoechstens `HOLEN_GESAMT_S` lang; was uebrig bleibt, behaelt seinen letzten bekannten Stand und kommt beim naechsten Mal
zuerst.

Der echte Checkout wird nur gelesen und geholt (`git fetch origin <refspec> --no-tags`, je Zweig hoechstens alle 30
Minuten): kein Auschecken, kein Bewegen eines Zweigs, kein Schreiben in den Arbeitsbaum. Welche Submodule es gibt,
bestimmt wie beim Messbaum der `HEAD` der echten Checkouts.
"""

from __future__ import annotations

import json
import math
import subprocess
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..konfig import Konfig
from ..messbaum import (OHNE_LFS, MessbaumFehler, _git, _git_text, _initialisiert, _umgebung, _wurzel_pruefen,
                        baum_an, hooks_bereitstellen, submodule_finden)
from ..prozesse import run_mit_baumende
from ..stand import _atomar, lokaler_ordner, repo_schluessel
from .einstellung import einstellung

__all__ = ["Hauptbaum", "abweichung", "bereitstellen", "geaenderte", "hauptzweig", "repo_der_wurzel",
           "repos_der_wurzeln"]

FERN = "refs/remotes/"
HOLEN_ABSTAND = timedelta(minutes=30)
HOLEN_TIMEOUT_S = 120  # je Repo
HOLEN_GESAMT_S = 150  # je Aufruf von `bereitstellen`: die Sperre des Loops gilt nach 30 Minuten als verwaist
# Beim Holen weder verschachtelte Submodule mitholen noch den Objektspeicher aufraeumen
NUR_HOLEN = ("-c", "fetch.recurseSubmodules=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false")
OHNE_NACHFRAGE = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


@dataclass(frozen=True)
class Hauptbaum:
    konfig: Konfig  # repo -> Wurzel des Hauptbaums, sonst wie `Messbaum.konfig`
    wurzel: Path
    commits: dict[str, str]  # repo-relativer Pfad ("" = aussen) -> ausgecheckter Commit
    quelle: dict[str, str]  # repo-relativer Pfad -> "hauptzweig" | "zweig" (eingestellt) | "head"
    geholt: bool  # dieser Aufruf hat geholt, kein Holen ist gescheitert und keines der Zeit wegen ausgefallen
    zweige: tuple[tuple[str, str], ...] = ()  # nur Repos mit eingestelltem Zweig: (repo-relativer Pfad, Zweigname)


def _wurzel(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"hauptbaum-{repo_schluessel(konfig.repo)}"


def hauptzweig(checkout: Path, *, timeout: int = 30) -> str | None:
    """Hauptzweig der Gegenstelle, z. B. `origin/master`; None ohne `origin/HEAD`. Eine Zeitueberschreitung ist
    `MessbaumFehler`, nicht None: sonst spraenge der Baum fuer einen Lauf auf den Arbeitszweig."""
    ziel = _git_text(checkout, "symbolic-ref", "-q", f"{FERN}origin/HEAD", timeout=timeout)
    return ziel[len(FERN):] if ziel and ziel.startswith(f"{FERN}origin/") else None


def _commit(checkout: Path, name: str, timeout: int) -> str | None:
    return _git_text(checkout, "rev-parse", "--verify", "-q", f"{name}^{{commit}}", timeout=timeout) or None


# ---------- Repos der Spaces ----------

def repo_der_wurzel(repos: Iterable[str], wurzel: str) -> str:
    """Innerstes Repo (repo-relativ, "" = aussen), in dem die Space-Wurzel liegt."""
    return max((r for r in repos if r and f"{wurzel}/".startswith(f"{r}/")), key=len, default="")


def repos_der_wurzeln(repos: Collection[str], wurzeln: Iterable[str]) -> set[str]:
    """Je Space-Wurzel das Repo, in dem sie liegt, und alle Repos darunter."""
    aus: set[str] = set()
    for wurzel in wurzeln:
        praefix = "" if wurzel in ("", ".") else f"{wurzel}/"
        aus |= {repo_der_wurzel(repos, wurzel), *(r for r in repos if r and r.startswith(praefix))}
    return aus


# ---------- Holen ----------

def _stempel_lesen(pfad: Path) -> dict[str, str]:
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in daten.items() if isinstance(v, str)} if isinstance(daten, dict) else {}


def _alter_s(zuletzt: str | None, jetzt: datetime) -> float:
    """Sekunden seit dem Zeitstempel; unendlich ohne ihn, wenn er unlesbar ist oder in der Zukunft liegt."""
    try:
        alter = jetzt.timestamp() - datetime.fromisoformat(zuletzt or "").timestamp()
    except (ValueError, OSError, OverflowError):
        return math.inf
    return alter if alter >= 0 else math.inf


def _faellig(zuletzt: str | None, jetzt: datetime) -> bool:
    return _alter_s(zuletzt, jetzt) >= HOLEN_ABSTAND.total_seconds()


def _hol_argumente(name: str, *, eingestellt: bool) -> tuple[str, ...]:
    """Argumente nach `fetch origin`. Der Zweig steht immer als voller Refspec da: so ist sein Name nie eine Option
    (auch der Name des Hauptzweigs kommt von der Gegenstelle), und sein Stand landet auch dann unter `origin/`, wenn
    der Checkout nur einzelne Zweige verfolgt. Der Hauptzweig wird wie in einem gewoehnlichen Klon geholt (`+`); ein
    eingestellter Zweig mit `--force`, weil Arbeitszweige umgeschrieben werden; sonst bliebe still der alte Stand
    (beides betrifft nur `refs/remotes/`)."""
    if not eingestellt:
        return f"+refs/heads/{name}:{FERN}origin/{name}", "--no-tags"
    return f"refs/heads/{name}:{FERN}origin/{name}", "--no-tags", "--force"


def _holen(checkout: Path, was: tuple[str, ...], hooks: Path, laufzeit: Callable[..., Any], timeout: float) -> bool:
    """Nur den einen Zweig holen (`was` aus `_hol_argumente`), ohne Hooks, LFS und Nachfragen; jeder Fehler -> False."""
    argv = ["git", *OHNE_LFS, *NUR_HOLEN, "-c", f"core.hooksPath={hooks}", "-C", str(checkout),
            "fetch", "origin", *was]
    try:
        lauf = laufzeit(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                        env={**_umgebung(), **OHNE_NACHFRAGE})
    except (OSError, subprocess.SubprocessError):
        return False
    return lauf.returncode == 0


def _alle_holen(auftraege: Mapping[str, tuple[Path, tuple[str, ...]]], stempel: Path, hooks: Path,
                jetzt: datetime, laufzeit: Callable[..., Any], uhr: Callable[[], float]) -> bool:
    """Faellige Auftraege (Schluessel im Zeitstempel -> Checkout, Hol-Argumente) ausfuehren, der am laengsten nicht
    geholte zuerst, zusammen hoechstens `HOLEN_GESAMT_S`. Der Zeitstempel steht gleich nach jedem Holen auf der Platte,
    damit ein abgebrochener Lauf nicht von vorn beginnt. Auch ein gescheiterter Versuch zaehlt fuer den Abstand (sonst
    kostete eine nicht erreichbare Gegenstelle jeden Tick die volle Wartezeit), ausser die Gesamtgrenze hat ihn
    verkuerzt."""
    ende = uhr() + HOLEN_GESAMT_S
    zeiten = _stempel_lesen(stempel)
    faellig = sorted((k for k in auftraege if _faellig(zeiten.get(k), jetzt)),
                     key=lambda k: -_alter_s(zeiten.get(k), jetzt))
    # junge Zeiten anderer Zweige bleiben (Messbefehl mit eigenen Zweigen); abgelaufene sagen nichts mehr
    zeiten = {k: z for k, z in zeiten.items() if not _faellig(z, jetzt)}
    alle = bool(faellig)
    for k in faellig:
        rest = ende - uhr()
        if rest <= 0:
            return False
        geklappt = _holen(*auftraege[k], hooks, laufzeit, min(HOLEN_TIMEOUT_S, rest))
        if not geklappt and rest < HOLEN_TIMEOUT_S and uhr() >= ende:
            return False
        alle = alle and geklappt
        zeiten[k] = jetzt.isoformat()
        _atomar(stempel, json.dumps(zeiten, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return alle


# ---------- Baum ----------

def bereitstellen(konfig: Konfig, *, jetzt: datetime, laufzeit: Callable[..., Any] = run_mit_baumende,
                  zweige: Mapping[str, str] | None = None, spaces: Iterable[str] | None = None,
                  uhr: Callable[[], float] = time.monotonic) -> Hauptbaum:
    """Hauptbaum bereitstellen: jedes Repo auf seinem Hauptzweig (ohne `origin/HEAD`: `HEAD`). Geholt werden nur das
    aeussere Repo, die Repos der Spaces und die eingestellten; fuer die uebrigen, und wenn das Holen scheitert oder die
    Zeit nicht reicht, gilt der letzte bekannte Stand. `laufzeit` fuehrt nur das Holen aus; die
    Vorgabe beendet bei Zeitueberschreitung den ganzen Prozessbaum; `uhr` misst die Gesamtgrenze. `zweige` (geprueft wie `doku.aufbau.zweige`) und `spaces` ersetzen die
    Einstellung ganz; ein nicht konfigurierter Space zaehlt nicht. Wirft `MessbaumFehler`, auch wenn ein eingestellter
    Zweig oder sein Repo fehlt; der Baum bleibt dann, wie er war."""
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
    e = einstellung(konfig)
    eingestellt = dict(e.zweige if zweige is None else zweige)
    fremd = sorted(set(eingestellt) - set(checkouts))
    if fremd:
        raise MessbaumFehler(f"zweige:kein_repo:{', '.join(rel or '.' for rel in fremd)}")
    umfang = {"", *repos_der_wurzeln(checkouts, (
        konfig.spaces[s].wurzel for s in (e.spaces if spaces is None else spaces) if s in konfig.spaces))}
    # sonst nur Hauptzweige, deren Zeiger auf einen vorhandenen Stand fuehrt
    bezug = {rel: f"origin/{name}" for rel, name in eingestellt.items()} | {
        rel: z for rel, c in checkouts.items()
        if rel not in eingestellt
        and (z := hauptzweig(c)) is not None and _commit(c, FERN + z, 30) is not None}
    auftraege = {f"{rel}:{eingestellt[rel]}" if rel in eingestellt else rel:
                 (checkouts[rel], _hol_argumente(z.removeprefix("origin/"), eingestellt=rel in eingestellt))
                 for rel, z in bezug.items() if rel in umfang or rel in eingestellt}
    geholt = _alle_holen(auftraege, wurzel.with_name(f"{wurzel.name}.geholt.json"), hooks, jetzt, laufzeit,
                         uhr)
    ziele: dict[str, tuple[Path, str]] = {}
    quelle: dict[str, str] = {}
    for rel, (checkout, head) in koepfe.items():
        stand = _commit(checkout, FERN + bezug[rel], 30) if rel in bezug else None
        if stand is None and rel in eingestellt:
            raise MessbaumFehler(f"zweig_fehlt:{rel or '.'}:{eingestellt[rel]}")
        ziele[rel] = (checkout, stand or head)
        quelle[rel] = "head" if stand is None else "zweig" if rel in eingestellt else "hauptzweig"
    _, aussen = ziele.pop("")
    baum = baum_an(konfig, wurzel, wurzel.with_name(f"{wurzel.name}.json"), aussen, ziele, leer)
    return Hauptbaum(baum.konfig, baum.wurzel, baum.commits, quelle, geholt, tuple(sorted(eingestellt.items())))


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
    """Zahl der Commits, die nur `HEAD` oder nur der Bezugszweig hat (`zweig` wie von `hauptzweig`, bei einem
    eingestellten Zweig `origin/<name>`); None, wenn der Zweig unbekannt ist oder git scheitert."""
    try:
        zahl = _git_text(checkout, "rev-list", "--count", f"HEAD...{FERN}{zweig}", "--", timeout=timeout)
    except MessbaumFehler:
        return None
    return int(zahl) if zahl else None
