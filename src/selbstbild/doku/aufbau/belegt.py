"""Nur Belegtes in der Karte des Aufbau-Schritts (Selbstdoku Stufe 1).

Der Bau des Loops (`bauen.graph_bauen`) loest Aufrufe allein ueber den Namen auf: gibt es `update` im Space nur einmal,
zeigt jedes `x.update()` dorthin. Er haelt jede Zeichenkette `<schema>.<name>` fuer eine Tabelle und kennt Routen nur als
Dekoratoren. Judge und KETTEN.md rechnen damit; ihr Graph bleibt, wie er ist. Dieses Modul bearbeitet nur die Karte, aus
der Diagramme, Tabellen und Prompts des Aufbau-Schritts entstehen:

- `aufrufe_belegen` behaelt einen Aufruf in eine andere Datei nur, wenn die Importe der rufenden Datei zum Ziel fuehren.
- `tabellen_belegen` behaelt nur Tabellen, die eine SQL-Datei anlegt.
- `routen_ergaenzen` nimmt Routenlisten (`Route("/x", f)`) dazu.

Im Zweifel faellt eine Kante weg: ein fehlender Pfeil fuehrt niemanden in die falsche Datei.
"""

from __future__ import annotations

import ast
import sys
from collections import defaultdict
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field

from .. import korpus
from ..extraktoren import routen
from ..graph import Graph, Kante, Knoten, kante_id
from ..konfig import Konfig

__all__ = ["aufrufe_belegen", "routen_ergaenzen", "tabellen_belegen"]

MAX_TIEFE = 5  # so oft darf ein Name von Modul zu Modul weitergereicht werden
_FUNKTIONEN = (ast.FunctionDef, ast.AsyncFunctionDef)
_Modul = tuple[str, ...]


@dataclass
class _Quelle:
    """Eine Python-Datei des Space."""

    datei: routen._Datei  # nur Modul und Paket, fuer `routen._Aufloeser`
    kennung: str  # Anfang der `document_id` ihrer Symbole
    importe: defaultdict[str, set[tuple[_Modul, str | None]]] = field(default_factory=lambda: defaultdict(set))
    module: set[_Modul] = field(default_factory=set)  # alles, was ein `import` nennt
    stern: set[_Modul] = field(default_factory=set)
    symbole: set[str] = field(default_factory=set)  # oberste Ebene
    rufe: defaultdict[str, set[tuple[str, ...]]] = field(default_factory=lambda: defaultdict(set))


def _kette(knoten: ast.expr) -> tuple[str, ...]:
    """`a.b.f` als `("a", "b", "f")`. Haengt der Name an etwas anderem (`g().f`, `x[0].f`), steht vorn ein leerer Teil."""
    teile: list[str] = []
    while isinstance(knoten, ast.Attribute):
        teile.insert(0, knoten.attr)
        knoten = knoten.value
    return (knoten.id if isinstance(knoten, ast.Name) else "", *teile)


def _rufe(knoten: ast.AST) -> Iterator[tuple[str, ...]]:
    """Wie `_manifest_gate2._call_names`: bei einer Klasse ohne die Ruempfe ihrer Methoden."""
    for kind in ast.iter_child_nodes(knoten):
        if isinstance(knoten, ast.ClassDef) and isinstance(kind, _FUNKTIONEN):
            continue
        for k in ast.walk(kind):
            if isinstance(k, ast.Call) and isinstance(k.func, (ast.Name, ast.Attribute)):
                yield _kette(k.func)


def _definitionen(knoten: ast.AST, vorsatz: str, q: _Quelle) -> None:
    for kind in ast.iter_child_nodes(knoten):
        if isinstance(kind, (*_FUNKTIONEN, ast.ClassDef)):
            kennung = f"{vorsatz}.{kind.name}"
            q.rufe[kennung].update(_rufe(kind))
            if isinstance(kind, ast.ClassDef):
                _definitionen(kind, kennung, q)


def _importe(baum: ast.AST, q: _Quelle) -> None:
    """Alle Importe der Datei, auch die in Funktionen."""
    for k in ast.walk(baum):
        if isinstance(k, ast.Import):
            for n in k.names:
                mod = tuple(n.name.split("."))
                q.module.add(mod)
                q.importe[n.asname or mod[0]].add((mod if n.asname else mod[:1], None))
        elif isinstance(k, ast.ImportFrom):
            paket = q.datei.paket
            basis = paket[:max(len(paket) - (k.level - 1), 0)] if k.level else ()
            mod = (*basis, *(k.module.split(".") if k.module else ()))
            q.module.add(mod)
            for n in k.names:
                if n.name == "*":
                    q.stern.add(mod)
                else:
                    q.importe[n.asname or n.name].add((mod, n.name))


class _Space:
    """Die Python-Dateien eines Space und ihre Importe."""

    def __init__(self, konfig: Konfig, name: str) -> None:
        wurzel = konfig.repo / konfig.spaces[name].wurzel
        self.quellen: dict[_Modul, _Quelle] = {}
        self.von_symbol: dict[str, _Quelle] = {}
        self.unlesbar: list[str] = []  # repo-relativ, ohne Testdateien
        for pfad in korpus.dateien(wurzel, konfig, (".py",)):
            baum = korpus.ast_lesen(pfad)
            if baum is None:
                if not korpus.ist_testdatei(pfad.relative_to(wurzel)):
                    self.unlesbar.append(pfad.relative_to(konfig.repo).as_posix())
                continue
            modul, paket = routen._modul_von(pfad, wurzel)
            q = _Quelle(routen._Datei(pfad, modul, paket, [], {}, [], {}, 0),
                        ".".join(pfad.relative_to(wurzel).with_suffix("").parts))
            _definitionen(baum, q.kennung, q)
            _importe(baum, q)
            q.symbole = {k.removeprefix(f"{q.kennung}.") for k in q.rufe if k.count(".") == q.kennung.count(".") + 1}
            self.quellen[modul] = q
            self.von_symbol.update(dict.fromkeys(q.rufe, q))
        self.aufloeser = routen._Aufloeser([q.datei for q in self.quellen.values()])
        self._module: dict[tuple[_Modul, _Modul], _Quelle | None] = {}

    def modul(self, mod: _Modul, von: _Quelle) -> _Quelle | None:
        """Die Datei hinter einem Modulnamen; None fuer alles ausserhalb des Space. Ein Name der Standardbibliothek
        zaehlt nur, wenn die Datei im selben Ordner oder an der Wurzel des Space liegt."""
        merkmal = (mod, von.datei.paket)
        if mod and merkmal not in self._module:
            if mod[0] in sys.stdlib_module_names:
                self._module[merkmal] = self.quellen.get(mod) or self.quellen.get((*von.datei.paket, *mod))
            else:
                treffer = self.aufloeser.modul(mod, von.datei)
                self._module[merkmal] = self.quellen[treffer.modul] if treffer is not None else None
        return self._module.get(merkmal)

    def _ueber_import(self, q: _Quelle, name: str) -> Iterator[tuple[_Quelle, tuple[str, ...]]]:
        """(Datei, Namen davor), wohin ein importierter Name fuehrt; `("X",)` steht fuer den Namen `X` in der Datei."""
        for mod, was in q.importe.get(name, ()):
            ziel = self.modul(mod if was is None else (*mod, was), q)
            if ziel is not None:
                yield ziel, ()
            if was is not None and (ziel := self.modul(mod, q)) is not None:
                yield ziel, (was,)

    def ziele(self, q: _Quelle, kette: tuple[str, ...], tiefe: int = 0) -> set[str]:
        """Symbole, zu denen `kette` in der Datei `q` ueber deren Importe fuehrt."""
        if not kette or tiefe > MAX_TIEFE:
            return set()
        aus: set[str] = {f"{q.kennung}.{'.'.join(kette)}"} if kette[0] in q.symbole else set()
        for ziel, davor in self._ueber_import(q, kette[0]):
            aus |= self.ziele(ziel, (*davor, *kette[1:]), tiefe + 1)
        for mod in q.stern:
            if (ziel := self.modul(mod, q)) is not None:
                aus |= self.ziele(ziel, kette, tiefe + 1)
        for n in range(2, len(kette)):  # `import a.b`, dann `a.b.f()`
            if kette[:n] in q.module and (ziel := self.modul(kette[:n], q)) is not None:
                aus |= self.ziele(ziel, kette[n:], tiefe + 1)
        return aus

    def _herkunft(self, q: _Quelle, name: str) -> set[str]:
        """Dateien (Kennung), aus denen ein importierter Name stammt, auch weitergereicht."""
        aus: set[str] = set()
        for ziel, davor in self._ueber_import(q, name):
            aus.add(ziel.kennung)
            if davor:
                aus |= {self.von_symbol[s].kennung for s in self.ziele(ziel, davor, 1) if s in self.von_symbol}
        return aus

    def belegt(self, von: str, nach: str) -> bool:
        q, ziel = self.von_symbol.get(von), self.von_symbol.get(nach)
        if q is None or ziel is None:
            return False
        innen = nach.removeprefix(f"{ziel.kennung}.").split(".")
        for kette in q.rufe[von]:
            if kette[-1] != innen[-1]:
                continue
            if nach in self.ziele(q, kette):
                return True
            fremd = kette[0] in q.importe
            if len(innen) == 1 and not fremd and kette[-2:-1] == ziel.datei.modul[-1:]:
                return True  # gegen Ringimporte uebergeben: `def f(ui): ui.pruefen()`, `ui.server.medien.pfad()`
            if len(kette) > 1 and (len(innen) > 1 or not kette[0]):
                # Methode oder Ergebnis eines Aufrufs: woran der Name haengt, ist unbekannt; sein Modul muss die Datei
                # aber kennen
                namen = (kette[0],) if fremd else tuple(q.importe)
                if any(ziel.kennung in self._herkunft(q, n) for n in namen):
                    return True
        return False


def aufrufe_belegen(graph: Graph, konfig: Konfig, spaces: Sequence[str]) -> None:
    """Aus `graph` jeden Aufruf zwischen zwei Dateien dieser Spaces entfernen, den der Quelltext nicht belegt. Dateien,
    die dieses Python nicht lesen kann (ihnen fehlt in der Karte alles), bekommen am Modul `unlesbar: ja`."""
    for name in spaces:
        kanten = [(e, graph.knoten[e.von], graph.knoten[e.nach]) for e in graph.kanten.values()
                  if e.art == "ruft_auf" and e.von in graph.knoten and e.nach in graph.knoten]
        space = _Space(konfig, name)
        for e, von, nach in kanten:
            if von.space == name and von.datei != nach.datei and not space.belegt(von.name, nach.name):
                del graph.kanten[e.id]
        for rel in space.unlesbar:
            modul = Knoten(f"modul:{rel}", "modul", rel, space=name, datei=rel)
            graph.knoten.setdefault(modul.id, modul).attribute["unlesbar"] = "ja"


def tabellen_belegen(graph: Graph, definiert: Collection[str]) -> None:
    """Tabellen entfernen, die keine SQL-Datei anlegt: `sales.invalid` ist eine Adresse, `zugang.einlass` ein Logger."""
    weg = {k.id for k in graph.knoten.values() if k.typ == "tabelle" and k.name not in definiert}
    weg |= {e.nach for e in graph.kanten.values()
            if e.nach.startswith("tabelle:") and e.nach.removeprefix("tabelle:") not in definiert}
    for kid in [e.id for e in graph.kanten.values() if e.von in weg or e.nach in weg]:
        del graph.kanten[kid]
    for nid in weg:
        graph.knoten.pop(nid, None)


def routen_ergaenzen(graph: Graph, konfig: Konfig, spaces: Sequence[str]) -> None:
    """Die Routenlisten der Spaces als `definiert_route` vom Modul der Datei, in der die Liste steht."""
    for name in spaces:
        space = konfig.spaces[name]
        for r in routen.listen_routen(space, konfig):
            if korpus.ist_testdatei(r.datei.removeprefix(f"{space.wurzel}/")):
                continue
            modul, route = f"modul:{r.datei}", f"route:{r.methode} {r.pfad}@{name}"
            if modul not in graph.knoten:
                graph.knoten_hinzu(Knoten(modul, "modul", r.datei, space=name, datei=r.datei))
            if route not in graph.knoten:
                graph.knoten_hinzu(Knoten(route, "route", f"{r.methode} {r.pfad}", space=name, datei=r.datei, attribute={
                    "methode": r.methode, "pfad": r.pfad, "zeile": str(r.zeile),
                    "generisch": "ja" if r.generisch else "nein"}))
            graph.kante_hinzu(Kante(kante_id("definiert_route", modul, route), "definiert_route", modul, route,
                                    "extraktor", attribute={"space": name}))
