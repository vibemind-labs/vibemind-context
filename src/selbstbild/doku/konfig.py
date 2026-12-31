"""Konfiguration des Doku-Loops laden und validieren: `config/doku_loop.yaml` (`laden`) oder der Abschnitt
`doku:` der Regeldatei `selbstbild.yaml` (`aus_regeln`, Stufe 4)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def _standard_pfad() -> Path:
    """Ohne --konfig: `config/doku_loop.yaml` unter `SELBSTBILD_VIBEMIND`, sonst unter dem Arbeitsordner."""
    wurzel = os.environ.get("SELBSTBILD_VIBEMIND")
    return (Path(wurzel) if wurzel else Path.cwd()) / "config" / "doku_loop.yaml"


STANDARD_AUSSCHLUSS_NAMEN = (
    ".git", ".venv", "venv", "env", "node_modules", "site-packages", "__pycache__", "dist", "build",
    ".fungus_cache", ".mypy_cache", ".pytest_cache", ".tox", ".worktrees",
)
MCP_MUSTER = frozenset({"decorator", "werkzeuge"})


class KonfigFehler(ValueError):
    """Die Konfiguration ist unvollstaendig oder widerspruechlich."""


@dataclass(frozen=True)
class SpaceKonfig:
    name: str
    wurzel: str  # repo-relativ, POSIX
    mcp_muster: str


@dataclass(frozen=True)
class Konfig:
    repo: Path
    spaces: dict[str, SpaceKonfig]
    ausschluss_namen: frozenset[str]
    ausschluss_pfade: frozenset[str]
    ketten_md: str
    weitere_doku: tuple[str, ...]
    compose_live: tuple[str, ...]
    sql_wurzeln: tuple[str, ...]
    dienste_yaml: str
    waechter_zustandsdatei: str
    waechter_zuordnung: dict[str, tuple[str, ...]]
    tick_minuten: int
    marker: Path
    agent: str
    judge_modell: str
    claude_bin: Path
    rowboat_wissen: Path
    rowboat_notizen: str
    rowboat_urteile: str
    # Final-Fix-Welle (Ruling 57), alle optional:
    zweig: str | None = None  # gesetzt -> geschrieben wird nur auf diesem Branch (sonst `falscher_zweig`)
    rowboat_notizen_aktiv: bool = True  # aus -> keine Rowboat-Notizen (Urteile werden trotzdem gelesen)
    tick_deadline_min: int = 10  # nach so vielen Minuten Laufzeit keine neuen Judge-Fragen mehr
    waechter_max_alter_min: int = 60  # aeltere Waechter-Zustandsdatei -> alle Messungen `keine_probe`
    # Selbstbild Stufe 4 (D4): Aussenabhaengigkeiten sind Konfiguration, beide repo-relativ
    budget_modul: str = "scripts/claude_budget.py"  # per Dateipfad geladen; fehlt es, gibt es kein LLM
    torwaechter: tuple[str, ...] = (".venv/Scripts/python.exe", "scripts/docs_drift_waechter.py")  # () = keiner
    # Selbstbild Stufe 4 (Plan P1): hier nur validiert, das Verhalten kommt in Task 4 bis 9
    doku_ziele: tuple[str, ...] = ()
    doku_nur_lesen: tuple[str, ...] = ()
    ereignisse: tuple[dict[str, str], ...] = ()  # Task 5: Event-Quellen (`_ereignis_quellen`)
    space_dokumente: dict[str, Any] = field(default_factory=dict)  # Task 5: Space -> Doku-Datei (explizit)
    rowboat_seiten_aktiv: bool = False
    rowboat_seiten_je_lauf: int = 3
    erstbefuellung: dict[str, Any] = field(default_factory=lambda: {"aktiv": False})
    aufbau: dict[str, Any] = field(default_factory=dict)  # Selbstdoku Stufe 1: Vorgaben in `aufbau.einstellung`


def _pfad(wert: str) -> Path:
    return Path(os.path.expandvars(wert))


def _brauche(roh: dict[str, Any], schluessel: str) -> Any:
    if schluessel not in roh:
        raise KonfigFehler(f"Schluessel fehlt: {schluessel}")
    return roh[schluessel]


def _ganzzahl(roh: dict[str, Any], schluessel: str, vorgabe: int) -> int:
    wert = roh.get(schluessel, vorgabe)
    if isinstance(wert, bool) or not isinstance(wert, int) or wert <= 0:
        raise KonfigFehler(f"{schluessel} muss eine positive ganze Zahl sein")
    return wert


def _liste(roh: dict[str, Any], schluessel: str) -> tuple[str, ...]:
    wert = roh.get(schluessel)
    if wert is None:
        return ()
    if not isinstance(wert, list) or not all(isinstance(x, str) for x in wert):
        raise KonfigFehler(f"{schluessel} muss eine Liste von Zeichenketten sein")
    return tuple(wert)


def _zuordnung(roh: dict[str, Any], schluessel: str, vorgabe: dict[str, Any]) -> dict[str, Any]:
    wert = roh.get(schluessel)
    if wert is None:
        return dict(vorgabe)
    if not isinstance(wert, dict):
        raise KonfigFehler(f"{schluessel} muss eine Zuordnung sein")
    return dict(wert)


def _wahrheit(roh: dict[str, Any], schluessel: str, vorgabe: bool) -> bool:
    wert = roh.get(schluessel, vorgabe)
    if not isinstance(wert, bool):
        raise KonfigFehler(f"{schluessel} muss true oder false sein")
    return wert


def _torwaechter(wert: Any) -> tuple[str, ...]:
    """`[]` = kein Torwaechter, sonst mindestens zwei Zeichenketten (Interpreter, Skript); alles andere ist ein Fehler."""
    if not isinstance(wert, list) or not all(isinstance(x, str) for x in wert) or len(wert) == 1:
        raise KonfigFehler("torwaechter muss [] oder eine Liste aus mindestens zwei Zeichenketten sein")
    return tuple(wert)


_YAML_QUELLE = frozenset({"yaml", "pfad", "werkzeug"})
_PYTHON_QUELLE = frozenset({"python_dict", "wurzel"})


def _ereignis_quellen(wert: Any) -> tuple[dict[str, str], ...]:
    """Task 5: Liste von Quellen, je eine Zuordnung `{yaml, pfad, werkzeug}` (`pfad` mit genau einem `*` fuer die
    Space-ID) oder `{python_dict, wurzel}`; alle Werte nicht-leere Zeichenketten."""
    if wert is None:
        return ()
    if not isinstance(wert, list):
        raise KonfigFehler("ereignisse muss eine Liste von Quellen sein")
    aus: list[dict[str, str]] = []
    for q in wert:
        if not isinstance(q, dict) or set(q) not in (_YAML_QUELLE, _PYTHON_QUELLE) \
                or not all(isinstance(v, str) and v.strip() for v in q.values()):
            raise KonfigFehler("ereignisse: jede Quelle ist {yaml, pfad, werkzeug} oder {python_dict, wurzel}")
        if "pfad" in q and q["pfad"].split(".").count("*") != 1:
            raise KonfigFehler("ereignisse: pfad braucht genau ein * fuer die Space-ID")
        aus.append({str(k): str(v) for k, v in q.items()})
    return tuple(aus)


def _aussen(roh: dict[str, Any]) -> dict[str, Any]:
    """Optionale Schluessel der Stufe 4; fehlen sie, gelten die Vorgaben von `Konfig`."""
    aus: dict[str, Any] = {}
    if "budget_modul" in roh:
        if not isinstance(roh["budget_modul"], str) or not roh["budget_modul"].strip():
            raise KonfigFehler("budget_modul muss ein Pfad sein")
        aus["budget_modul"] = roh["budget_modul"]
    if "torwaechter" in roh:
        aus["torwaechter"] = _torwaechter(roh["torwaechter"])
    for k in ("doku_ziele", "doku_nur_lesen"):
        aus[k] = _liste(roh, k)
    aus["ereignisse"] = _ereignis_quellen(roh.get("ereignisse"))
    aus["space_dokumente"] = _zuordnung(roh, "space_dokumente", {})
    if not all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in aus["space_dokumente"].items()):
        raise KonfigFehler("space_dokumente muss Space-Namen auf Doku-Pfade abbilden")
    aus["rowboat_seiten_aktiv"] = _wahrheit(roh, "rowboat_seiten_aktiv", False)
    aus["rowboat_seiten_je_lauf"] = _ganzzahl(roh, "rowboat_seiten_je_lauf", 3)
    erst = _zuordnung(roh, "erstbefuellung", {"aktiv": False})
    if not isinstance(erst.get("aktiv", False), bool):
        raise KonfigFehler("erstbefuellung.aktiv muss true oder false sein")
    erst.setdefault("aktiv", False)
    _erstbefuellung_pruefen(erst)
    aus["erstbefuellung"] = erst
    aus["aufbau"] = _zuordnung(roh, "aufbau", {})
    _aufbau_pruefen(aus["aufbau"])
    return aus


ERST_SCHLUESSEL = frozenset({"aktiv", "von", "bis", "agent"})
_UHRZEIT = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _erstbefuellung_pruefen(erst: dict[str, Any]) -> None:
    """Task 7 (D10): `{aktiv, von, bis, agent}`; `von`/`bis` als `HH:MM` (Ortszeit, nicht gleich), `agent` ein nicht
    leerer Budget-Agent. Fehlende Schluessel: Vorgaben in `erstbefuellung.einstellung`."""
    unbekannt = sorted(map(str, set(erst) - ERST_SCHLUESSEL))
    if unbekannt:
        raise KonfigFehler(f"erstbefuellung: unbekannte Schluessel {', '.join(unbekannt)}")
    for k in ("von", "bis"):
        if k in erst and not (isinstance(erst[k], str) and _UHRZEIT.match(erst[k])):
            raise KonfigFehler(f"erstbefuellung.{k} muss eine Uhrzeit HH:MM sein")
    if erst.get("von", "00:00") == erst.get("bis", "06:00"):
        raise KonfigFehler("erstbefuellung: von und bis duerfen nicht gleich sein")
    if "agent" in erst and not (isinstance(erst["agent"], str) and erst["agent"].strip()):
        raise KonfigFehler("erstbefuellung.agent muss ein Agentenname sein")


AUFBAU_SCHLUESSEL = frozenset({
    "aktiv", "spaces", "agent", "modell", "von", "bis", "je_lauf", "je_lauf_fenster", "reserve", "endungen",
    "ausschluss", "max_zeichen", "karte", "zweige", "wurzeln", "ausschluss_pfade",
})
AUFBAU_KARTEN = ("hauptzweig", "loop")
_AUFBAU_SPACE = re.compile(r"(?!_stufen$)[A-Za-z0-9_][A-Za-z0-9_-]*")  # wird Dateiname; `_stufen` ist vergeben
_ZWEIGNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
ZWEIG_MAX_ZEICHEN = 200


def _zweigname_gueltig(name: Any) -> bool:
    """Ein Zweigname, nie eine Option oder ein Refspec. `HEAD` waere der Zeiger `origin/HEAD`, also still der
    Hauptzweig (unter Windows in jeder Schreibweise)."""
    return (isinstance(name, str) and len(name) <= ZWEIG_MAX_ZEICHEN and _ZWEIGNAME.fullmatch(name) is not None
            and ".." not in name and "//" not in name and not name.endswith(("/", ".lock")) and name.upper() != "HEAD")


def _repo_pfad_gueltig(pfad: Any) -> bool:
    """`""` (aeusseres Repo) oder ein relativer Pfad mit `/`."""
    if not isinstance(pfad, str):
        return False
    return pfad == "" or (not set(pfad) & set("\\:")
                          and all(teil.strip() and teil not in (".", "..") for teil in pfad.split("/")))


def zweige_pruefen(zweige: Any, schluessel: str) -> None:
    """Zuordnung Repo-Pfad -> Zweigname; ein Verstoss ist ein `KonfigFehler`, der `schluessel` nennt."""
    if not isinstance(zweige, dict):
        raise KonfigFehler(f"{schluessel} muss Repo-Pfade auf Zweignamen abbilden")
    for pfad, name in zweige.items():
        if not _repo_pfad_gueltig(pfad):
            raise KonfigFehler(f"{schluessel}: ungueltiger Repo-Pfad {pfad!r} (relativ, mit /, oder leer)")
        if not _zweigname_gueltig(name):
            raise KonfigFehler(f"{schluessel}: ungueltiger Zweigname fuer {pfad!r}")


def _aufbau_pfade_pruefen(aufbau: dict[str, Any]) -> None:
    """`wurzeln` (Space-Name -> Pfad) und `ausschluss_pfade` (Liste von Pfaden), alle relativ mit `/`."""
    wurzeln = aufbau.get("wurzeln", {})
    if not isinstance(wurzeln, dict):
        raise KonfigFehler("aufbau.wurzeln muss Space-Namen auf Pfade abbilden")
    for name, pfad in wurzeln.items():
        if not (isinstance(name, str) and _AUFBAU_SPACE.fullmatch(name)):
            raise KonfigFehler(f"aufbau.wurzeln: ungueltiger Space-Name {name!r}")
        if not (pfad and _repo_pfad_gueltig(pfad)):
            raise KonfigFehler(f"aufbau.wurzeln: ungueltiger Pfad fuer {name!r} (relativ, mit /)")
    pfade = aufbau.get("ausschluss_pfade", [])
    if not isinstance(pfade, list) or not all(p and _repo_pfad_gueltig(p) for p in pfade):
        raise KonfigFehler("aufbau.ausschluss_pfade muss eine Liste relativer Pfade mit / sein")


def _aufbau_pruefen(aufbau: dict[str, Any]) -> None:
    """Selbstdoku Stufe 1: Schluessel und Werte des Abschnitts `aufbau`; `von`/`bis` wie bei der Erstbefuellung,
    `karte` aus `AUFBAU_KARTEN`, `zweige` wie in `zweige_pruefen`. Fehlende Schluessel:
    Vorgaben in `aufbau.einstellung`."""
    unbekannt = sorted(map(str, set(aufbau) - AUFBAU_SCHLUESSEL))
    if unbekannt:
        raise KonfigFehler(f"aufbau: unbekannte Schluessel {', '.join(unbekannt)}")
    benannt = {f"aufbau.{k}": v for k, v in aufbau.items()}  # Meldungen nennen den vollen Schluessel
    _wahrheit(benannt, "aufbau.aktiv", False)
    for k in ("je_lauf", "je_lauf_fenster", "reserve", "max_zeichen"):
        _ganzzahl(benannt, f"aufbau.{k}", 1)
    for k in ("spaces", "endungen", "ausschluss"):
        wert = aufbau.get(k, [])
        if not isinstance(wert, list) or not all(isinstance(x, str) and x.strip() for x in wert):
            raise KonfigFehler(f"aufbau.{k} muss eine Liste nicht leerer Zeichenketten sein")
    if not all(x.startswith(".") for x in aufbau.get("endungen", [])):
        raise KonfigFehler("aufbau.endungen: jede Endung beginnt mit einem Punkt")
    for k in ("agent", "modell"):
        if k in aufbau and not (isinstance(aufbau[k], str) and aufbau[k].strip()):
            raise KonfigFehler(f"aufbau.{k} muss ein Name sein")
    for k in ("von", "bis"):
        if k in aufbau and not (isinstance(aufbau[k], str) and _UHRZEIT.match(aufbau[k])):
            raise KonfigFehler(f"aufbau.{k} muss eine Uhrzeit HH:MM sein")
    if aufbau.get("von", "22:00") == aufbau.get("bis", "00:00"):
        raise KonfigFehler("aufbau: von und bis duerfen nicht gleich sein")
    if aufbau.get("karte", "hauptzweig") not in AUFBAU_KARTEN:
        raise KonfigFehler(f"aufbau.karte muss {' oder '.join(AUFBAU_KARTEN)} sein")
    zweige_pruefen(aufbau.get("zweige", {}), "aufbau.zweige")
    _aufbau_pfade_pruefen(aufbau)


# Schluessel des Abschnitts `doku:` (alle der alten config/doku_loop.yaml plus die der Stufe 4)
DOKU_SCHLUESSEL = frozenset({
    "spaces", "ausschluss_namen", "ausschluss_pfade", "ketten_md", "weitere_doku", "compose_live", "sql_wurzeln",
    "dienste_yaml", "waechter_zustandsdatei", "waechter_zuordnung", "tick_minuten", "zweig", "marker", "agent",
    "judge_modell", "claude_bin", "rowboat_notizen_aktiv", "rowboat_wissen", "rowboat_notizen", "rowboat_urteile",
    "tick_deadline_min", "waechter_max_alter_min",
    "budget_modul", "torwaechter", "doku_ziele", "doku_nur_lesen", "ereignisse", "space_dokumente",
    "rowboat_seiten_aktiv", "rowboat_seiten_je_lauf", "erstbefuellung", "aufbau",
})


def laden(pfad: Path | None = None) -> Konfig:
    """Alte Konfigurationsdatei `config/doku_loop.yaml`; `repo` ist zwei Ebenen ueber der Datei."""
    datei = Path(pfad) if pfad is not None else _standard_pfad()
    roh = yaml.safe_load(datei.read_text(encoding="utf-8"))
    if not isinstance(roh, dict):
        raise KonfigFehler(f"Keine Zuordnung in {datei}")
    return _aus_roh(roh, datei.resolve().parent.parent, relativ=False)


def _aus_roh(roh: dict[str, Any], repo: Path, *, relativ: bool) -> Konfig:
    """`relativ`: Pfade (marker, claude_bin, rowboat_wissen) ohne Laufwerk gelten ab `repo` (Regeldatei-Weg)."""

    def pfad(wert: str) -> Path:
        p = _pfad(wert)
        return repo / p if relativ and not p.is_absolute() else p

    spaces: dict[str, SpaceKonfig] = {}
    for name, eintrag in dict(_brauche(roh, "spaces")).items():
        if not isinstance(eintrag, dict):
            raise KonfigFehler(f"Space {name}: keine Zuordnung")
        for k in ("mcp_muster", "wurzel"):
            if k not in eintrag:
                raise KonfigFehler(f"Space {name}: Schluessel {k} fehlt")
        muster = str(eintrag["mcp_muster"])
        if muster not in MCP_MUSTER:
            raise KonfigFehler(f"Space {name}: unbekanntes mcp_muster {muster!r}")
        spaces[str(name)] = SpaceKonfig(str(name), str(eintrag["wurzel"]).strip("/"), muster)

    tick = int(_brauche(roh, "tick_minuten"))
    if tick <= 0:
        raise KonfigFehler("tick_minuten muss positiv sein")
    zweig = roh.get("zweig")
    zweig = str(zweig).strip() if zweig is not None else ""
    notizen_aktiv = roh.get("rowboat_notizen_aktiv", True)
    if not isinstance(notizen_aktiv, bool):
        raise KonfigFehler("rowboat_notizen_aktiv muss true oder false sein")
    deadline = _ganzzahl(roh, "tick_deadline_min", 10)
    max_alter = _ganzzahl(roh, "waechter_max_alter_min", 60)

    aussen = _aussen(roh)
    doppelt = sorted(set(spaces) & set(aussen["aufbau"].get("wurzeln", {})))
    if doppelt:
        raise KonfigFehler(f"aufbau.wurzeln: schon unter doku.spaces: {', '.join(doppelt)}")

    return Konfig(
        repo=repo,
        spaces=spaces,
        ausschluss_namen=frozenset(map(str, _brauche(roh, "ausschluss_namen"))),
        ausschluss_pfade=frozenset(str(p).strip("/") for p in _brauche(roh, "ausschluss_pfade")),
        ketten_md=str(_brauche(roh, "ketten_md")),
        weitere_doku=tuple(map(str, roh.get("weitere_doku") or ())),
        compose_live=tuple(map(str, _brauche(roh, "compose_live"))),
        sql_wurzeln=tuple(map(str, _brauche(roh, "sql_wurzeln"))),
        dienste_yaml=str(_brauche(roh, "dienste_yaml")),
        waechter_zustandsdatei=str(_brauche(roh, "waechter_zustandsdatei")),
        waechter_zuordnung={
            str(k): tuple(map(str, v)) for k, v in dict(_brauche(roh, "waechter_zuordnung")).items()
        },
        tick_minuten=tick,
        marker=pfad(str(_brauche(roh, "marker"))),
        agent=str(_brauche(roh, "agent")),
        judge_modell=str(_brauche(roh, "judge_modell")),
        claude_bin=pfad(str(_brauche(roh, "claude_bin"))),
        rowboat_wissen=pfad(str(_brauche(roh, "rowboat_wissen"))),
        rowboat_notizen=str(_brauche(roh, "rowboat_notizen")),
        rowboat_urteile=str(_brauche(roh, "rowboat_urteile")),
        zweig=zweig or None,
        rowboat_notizen_aktiv=notizen_aktiv,
        tick_deadline_min=deadline,
        waechter_max_alter_min=max_alter,
        **aussen,
    )


def _standard_konfig(wurzel: Path, regeln: Any) -> Konfig:
    """Universelle Vorgabe ohne Abschnitt `doku:`: Ziele sind die `doku_pfade`, kein KETTEN, keine Ereignisse,
    kein Rowboat, kein LLM (`agent` leer) und kein Torwaechter."""
    from ..hooks import _pfad_kennung, _stand_basis

    lokal = _stand_basis() / f"doku-{_pfad_kennung(wurzel)}"
    return Konfig(
        repo=wurzel, spaces={}, ausschluss_namen=frozenset(STANDARD_AUSSCHLUSS_NAMEN), ausschluss_pfade=frozenset(),
        ketten_md="", weitere_doku=(), compose_live=(), sql_wurzeln=(".",), dienste_yaml=regeln.dienste or "",
        waechter_zustandsdatei="",
        waechter_zuordnung={k: tuple(v) for k, v in regeln.waechter_zuordnung.items()},
        tick_minuten=30, marker=lokal / "anstoss", agent="", judge_modell="sonnet", claude_bin=Path("claude"),
        rowboat_wissen=lokal / "wissen", rowboat_notizen="Doku", rowboat_urteile="Doku-Urteile/Urteile.md",
        zweig=None, rowboat_notizen_aktiv=False, torwaechter=(), doku_ziele=tuple(regeln.doku_pfade),
    )


QUELLE_DOKU = "selbstbild.yaml (Abschnitt doku)"
QUELLE_OHNE_DOKU = "universelle Vorgabe (selbstbild.yaml ohne doku:)"
QUELLE_OHNE_DATEI = "universelle Vorgabe (keine selbstbild.yaml)"


def ist_vorgabe(quelle: str) -> bool:
    return quelle.startswith("universelle Vorgabe")


def aus_regeln_mit_quelle(wurzel: Path) -> tuple[Konfig, str]:
    """Wie `aus_regeln`, dazu die Quelle: `QUELLE_DOKU`, `QUELLE_OHNE_DOKU` oder `QUELLE_OHNE_DATEI`."""
    from ..regeln import REGELDATEI, regeln_laden

    wurzel = Path(wurzel)
    if not wurzel.is_dir():
        raise KonfigFehler("Wurzel ist kein Verzeichnis (Tippfehler im Pfad oder in SELBSTBILD_VIBEMIND?)")
    wurzel = wurzel.resolve()
    datei = wurzel / REGELDATEI
    text = datei.read_text(encoding="utf-8") if datei.is_file() else None
    try:
        regeln = regeln_laden(text)
    except ValueError as fehler:  # pydantic.ValidationError ist ein ValueError
        fehlerliste = getattr(fehler, "errors", None)
        ort = ".".join(map(str, fehlerliste()[0].get("loc", ()))) if callable(fehlerliste) and fehlerliste() else ""
        raise KonfigFehler(f"Regeldatei ungueltig: {type(fehler).__name__}" + (f" bei {ort}" if ort else "")) from None
    if regeln.doku is None:
        return _standard_konfig(wurzel, regeln), (QUELLE_OHNE_DOKU if text is not None else QUELLE_OHNE_DATEI)
    unbekannt = sorted(map(str, set(regeln.doku) - DOKU_SCHLUESSEL))
    if unbekannt:
        raise KonfigFehler(f"Unbekannte Schluessel unter doku: {', '.join(unbekannt)}")
    return _aus_roh(regeln.doku, wurzel, relativ=True), QUELLE_DOKU


def aus_regeln(wurzel: Path) -> Konfig:
    """Konfiguration aus `<wurzel>/selbstbild.yaml`, Abschnitt `doku:` (Arbeitsbaum). `Konfig.repo` ist `wurzel`.

    `wurzel` muss ein Verzeichnis sein (sonst `KonfigFehler`). Ohne Abschnitt oder ohne Datei gilt die universelle
    Vorgabe (der Kern laeuft auch ohne Regeldatei). Unbekannte Schluessel unter `doku:` sind ein `KonfigFehler`.

    Die Vorgaben unterscheiden sich: ohne Abschnitt sind `doku_ziele` die `doku_pfade` der Regeln und
    `torwaechter` ist `()`; mit Abschnitt, aber ohne den Schluessel, ist `doku_ziele` `()` und `torwaechter` der
    alte Standard. Leere Pfade (`ketten_md`, `waechter_zustandsdatei` = `""`) bedeuten: aus."""
    return aus_regeln_mit_quelle(wurzel)[0]
