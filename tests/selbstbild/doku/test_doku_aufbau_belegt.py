"""Selbstdoku Stufe 1: Die Karte des Aufbau-Schritts zeigt nur belegte Aufrufe und Tabellen und kennt Routenlisten."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from doku_vm import laden

from selbstbild.doku import bauen, korpus
from selbstbild.doku.aufbau import belegt
from selbstbild.doku.graph import Graph, Kante, Knoten, kante_id
from selbstbild.doku.konfig import Konfig, SpaceKonfig

W = "spaces/x"


@pytest.fixture
def konfig(tmp_path: Path) -> Konfig:
    (tmp_path / W).mkdir(parents=True)
    return dataclasses.replace(laden(), repo=tmp_path, spaces={"x": SpaceKonfig("x", W, "decorator")})


def _karte(konfig: Konfig, dateien: dict[str, str]) -> Graph:
    """Der echte Graph der Dateien, wie ihn der Loop baut."""
    for rel, text in dateien.items():
        pfad = konfig.repo / W / rel
        pfad.parent.mkdir(parents=True, exist_ok=True)
        pfad.write_text(text, encoding="utf-8")
    manifeste = {"x": korpus.manifest_bauen(konfig.spaces["x"], konfig, "c" * 40)}
    return bauen.graph_bauen(konfig, ["x"], None, manifeste, sql_defs={}, commit_aussen="c" * 40, commit_sub="")[0]


def _aufrufe(graph: Graph) -> set[tuple[str, str]]:
    return {(e.von.removeprefix("symbol:x:"), e.nach.removeprefix("symbol:x:"))
            for e in graph.kanten.values() if e.art == "ruft_auf"}


def _belegt(konfig: Konfig, dateien: dict[str, str]) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """(Aufrufe vorher, Aufrufe nachher)."""
    graph = _karte(konfig, dateien)
    vorher = _aufrufe(graph)
    belegt.aufrufe_belegen(graph, konfig, ["x"])
    return vorher, _aufrufe(graph)


# ---------- Aufrufe ----------

def test_gleicher_name_ohne_import_ist_kein_aufruf(konfig):
    """`d.update()` eines dict traf bisher jede Methode `update`, die es im Space nur einmal gibt."""
    vorher, nachher = _belegt(konfig, {
        "werkzeug/paket.py": "class Summe:\n    def update(self): ...\n",
        "kern/a.py": "import json\n\n\ndef f(d):\n    d.update(json.loads('{}'))\n"})
    assert vorher == {("kern.a.f", "werkzeug.paket.Summe.update")} and nachher == set()


def test_fremdes_modul_mit_gleichem_funktionsnamen_ist_kein_aufruf(konfig):
    """`pubsub.listen()` ist nicht `empfehlungen.listen`, auch wenn die Datei `empfehlungen` importiert."""
    vorher, nachher = _belegt(konfig, {
        "k/empfehlungen.py": "def listen(): ...\n\n\ndef andere(): ...\n",
        "k/a.py": "import empfehlungen\n\n\ndef f(pubsub):\n    pubsub.listen()\n    empfehlungen.andere()\n"})
    assert len(vorher) == 2 and nachher == {("k.a.f", "k.empfehlungen.andere")}


@pytest.mark.parametrize("kopf, ruf", [
    ("from hilfe import tun", "tun()"),
    ("from hilfe import tun as t2, tun", "tun()"),
    ("import hilfe", "hilfe.tun()"),
    ("import hilfe as h", "h.tun()"),
    ("from . import hilfe", "hilfe.tun()"),
    ("from .hilfe import tun", "tun()"),
    ("from k.hilfe import tun", "tun()"),
    ("import k.hilfe", "k.hilfe.tun()"),
    ("from hilfe import *", "tun()"),
])
def test_importierter_aufruf_bleibt(konfig, kopf, ruf):
    vorher, nachher = _belegt(konfig, {
        "k/hilfe.py": "def tun(): ...\n", "k/a.py": f"{kopf}\n\n\ndef f():\n    {ruf}\n"})
    assert nachher == vorher == {("k.a.f", "k.hilfe.tun")}


def test_import_in_der_funktion_zaehlt(konfig):
    _, nachher = _belegt(konfig, {
        "k/hilfe.py": "def tun(): ...\n", "k/a.py": "def f():\n    import hilfe\n    hilfe.tun()\n"})
    assert nachher == {("k.a.f", "k.hilfe.tun")}


def test_weitergereichter_name_bleibt(konfig):
    """`pult.Fehler`, das `pult` selbst nur aus `http_teil` importiert."""
    _, nachher = _belegt(konfig, {
        "k/http_teil.py": "class Fehler(Exception): ...\n", "k/pult.py": "from http_teil import Fehler\n",
        "k/a.py": "import pult\n\n\ndef f():\n    raise pult.Fehler()\n"})
    assert nachher == {("k.a.f", "k.http_teil.Fehler")}


def test_modul_als_parameter_mit_seinem_namen_bleibt(konfig):
    """Gegen Ringimporte wird das Modul uebergeben: `def f(ui): ui.pruefen()`."""
    _, nachher = _belegt(konfig, {
        "k/ui.py": "def pruefen(): ...\n", "k/a.py": "def f(ui):\n    ui.pruefen()\n"})
    assert nachher == {("k.a.f", "k.ui.pruefen")}


def test_modul_ueber_ein_uebergebenes_modul_bleibt(konfig):
    """`ui.server.medien.pfad()`: die Kette nennt das Modul des Ziels."""
    vorher, nachher = _belegt(konfig, {
        "k/medien.py": "def pfad(): ...\n", "k/a.py": "def f(ui):\n    ui.server.medien.pfad()\n",
        "k/b.py": "import json\n\n\ndef f():\n    json.medien.pfad()\n"})
    assert len(vorher) == 2 and nachher == {("k.a.f", "k.medien.pfad")}


def test_ergebnis_eines_aufrufs_braucht_den_import(konfig):
    """`_teile().Speicher()`, wo `_teile` das Modul erst bei Bedarf importiert und zurueckgibt."""
    vorher, nachher = _belegt(konfig, {
        "k/teile.py": "class Speicher: ...\n",
        "k/a.py": "def _t():\n    from . import teile\n    return teile\n\n\ndef f():\n    _t().Speicher()\n",
        "k/b.py": "def f(x):\n    x().Speicher()\n"})
    assert vorher - nachher == {("k.b.f", "k.teile.Speicher")} and ("k.a.f", "k.teile.Speicher") in nachher


def test_unlesbare_datei_wird_vermerkt(konfig):
    """Etwa eine Schreibweise, die erst ein neueres Python kennt: der Datei fehlen dann alle Aufrufe und Routen."""
    graph = _karte(konfig, {"k/neu.py": "def f(:\n", "k/a.py": "def g(): ...\n", "tests/test_x.py": "def f(:\n"})
    belegt.aufrufe_belegen(graph, konfig, ["x"])
    assert {k.datei for k in graph.knoten.values() if k.attribute.get("unlesbar") == "ja"} == {f"{W}/k/neu.py"}


def test_gleichnamiges_modul_der_standardbibliothek_ist_kein_beleg(konfig):
    vorher, nachher = _belegt(konfig, {
        "anders/calendar.py": "def monat(): ...\n",
        "k/a.py": "import calendar\n\n\ndef f():\n    calendar.monat()\n"})
    assert vorher and nachher == set()


def test_methode_braucht_den_import_ihres_moduls(konfig):
    dateien = {
        "k/tor.py": "class Tor:\n    def antworten(self): ...\n\n\ndef bauen(): ...\n",
        "k/mit.py": "from tor import Tor\n\n\ndef f(t: Tor):\n    t.antworten()\n",
        "k/kette.py": "import tor\n\n\ndef f():\n    tor.bauen().antworten()\n",
        "k/ohne.py": "def f(t):\n    t.antworten()\n"}
    _, nachher = _belegt(konfig, dateien)
    assert nachher == {("k.mit.f", "k.tor.Tor.antworten"), ("k.kette.f", "k.tor.Tor.antworten"),
                       ("k.kette.f", "k.tor.bauen")}


def test_methode_an_fremdem_modul_ist_kein_aufruf(konfig):
    vorher, nachher = _belegt(konfig, {
        "k/tor.py": "class Tor:\n    def dumps(self): ...\n",
        "k/a.py": "import json\nfrom tor import Tor\n\n\ndef f():\n    json.dumps(Tor)\n"})
    assert vorher and nachher == set()


def test_aufrufe_in_einer_datei_und_anderer_spaces_bleiben(konfig):
    graph = _karte(konfig, {"k/a.py": "def g(): ...\n\n\ndef f():\n    g()\n"})
    for name in ("p", "q"):
        graph.knoten_hinzu(Knoten(f"symbol:y:{name}", "symbol", name, space="y", datei=f"spaces/y/{name}.py"))
    fremd = kante_id("ruft_auf", "symbol:y:p", "symbol:y:q")
    graph.kante_hinzu(Kante(fremd, "ruft_auf", "symbol:y:p", "symbol:y:q", "extraktor"))
    vorher = set(graph.kanten)
    belegt.aufrufe_belegen(graph, konfig, ["x"])
    assert set(graph.kanten) == vorher and fremd in vorher and ("k.a.f", "k.a.g") in _aufrufe(graph)


# ---------- Tabellen ----------

def test_nur_definierte_tabellen_bleiben(konfig):
    graph = _karte(konfig, {"k/a.py": 'LOG = "sales.invalid"\nSQL = "select * from sales.kunden"\n'})
    ziele = {e.nach for e in graph.kanten.values() if e.art == "liest_schreibt"}
    assert ziele == {"tabelle:sales.invalid", "tabelle:sales.kunden"}
    belegt.tabellen_belegen(graph, {"sales.kunden"})
    assert {e.nach for e in graph.kanten.values() if e.art == "liest_schreibt"} == {"tabelle:sales.kunden"}
    assert "tabelle:sales.invalid" not in graph.knoten and "tabelle:sales.kunden" in graph.knoten


# ---------- Routen ----------

def test_routenliste_haengt_an_ihrer_datei(konfig):
    text = ("from starlette.routing import Route\n\n\ndef heute(r): ...\n\n\n"
            "routes = [Route('/', heute), Route('/a/{iid}', heute, methods=['POST'])]\n")
    graph = _karte(konfig, {"k/ui.py": text})
    assert not [k for k in graph.knoten.values() if k.typ == "route"]
    belegt.routen_ergaenzen(graph, konfig, ["x"])
    kanten = [e for e in graph.kanten.values() if e.art == "definiert_route"]
    assert {(graph.knoten[e.von].datei, graph.knoten[e.nach].name) for e in kanten} == {
        (f"{W}/k/ui.py", "GET /"), (f"{W}/k/ui.py", "POST /a/{}")}


def test_routenliste_einer_testdatei_zaehlt_nicht(konfig):
    graph = _karte(konfig, {"tests/test_ui.py": "from starlette.routing import Route\nr = [Route('/', None)]\n"})
    belegt.routen_ergaenzen(graph, konfig, ["x"])
    assert not [k for k in graph.knoten.values() if k.typ == "route"]
