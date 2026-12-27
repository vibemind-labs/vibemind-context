"""Selbstdoku Stufe 1, Task 8: Mermaid-Diagramme aus der Karte."""
from __future__ import annotations

import re
from collections.abc import Iterable

import pytest

from selbstbild.doku.anker import Beleg
from selbstbild.doku.aufbau.diagramm import MAX_KNOTEN, bereich, hat_kanten, kennung, space, system
from selbstbild.doku.graph import Graph, Kante, Knoten, kante_id

W = "spaces/x"
KENNUNG = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
KNOTEN_ZEILE = re.compile(r'    ([A-Za-z][A-Za-z0-9_]*)\["([^"]*)"\]')
KANTEN_ZEILE = re.compile(r"    ([A-Za-z][A-Za-z0-9_]*) -->(?:\|(\d+)\|)? ([A-Za-z][A-Za-z0-9_]*)")
LEER = '```mermaid\nflowchart LR\n    leer["keine Einträge"]\n```'


def _graph(knoten: Iterable[Knoten], kanten: Iterable[Kante] = ()) -> Graph:
    g = Graph()
    for k in knoten:
        g.knoten_hinzu(k)
    for e in kanten:
        g.kante_hinzu(e)
    return g


def _symbol(datei: str, name: str, sp: str = "x") -> Knoten:
    return Knoten(f"symbol:{sp}:{datei}.{name}", "symbol", name, space=sp, datei=datei)


def _kante(art: str, von: str, nach: str, belege: tuple[Beleg, ...] = ()) -> Kante:
    return Kante(kante_id(art, von, nach), art, von, nach, "extraktor", belege)


def _hop(von: str, nach: str, nr: int) -> Kante:
    return Kante(kante_id("hop", von, nach, kette="A", nr=nr), "hop", von, nach, "seed")


def _aufrufe(*paare: tuple[str, str, int]) -> Graph:
    """Je (von_datei, nach_datei, n): n Aufrufe aus verschiedenen Symbolen der einen in ein Symbol der anderen."""
    knoten: list[Knoten] = []
    kanten: list[Kante] = []
    for von, nach, n in paare:
        ziel = _symbol(nach, "ziel")
        knoten.append(ziel)
        for i in range(n):
            quelle = _symbol(von, f"f{i}")
            knoten.append(quelle)
            kanten.append(_kante("ruft_auf", quelle.id, ziel.id))
    return _graph(knoten, kanten)


def _lesen(block: str) -> tuple[dict[str, str], dict[tuple[str, str], str | None]]:
    """(Kennung -> Beschriftung, Kante -> Zahl); prueft nebenbei Form und Reihenfolge des Blocks."""
    zeilen = block.split("\n")
    assert zeilen[:2] == ["```mermaid", "flowchart LR"]
    assert zeilen[-1] == "```"
    innen = zeilen[2:-1]
    knoten = [m for z in innen if (m := KNOTEN_ZEILE.fullmatch(z))]
    kanten = [m for z in innen if (m := KANTEN_ZEILE.fullmatch(z))]
    assert [m[0] for m in knoten + kanten] == innen  # erst alle Knoten, dann alle Kanten, sonst nichts
    ids = [m[1] for m in knoten]
    paare = [(m[1], m[3]) for m in kanten]
    assert ids == sorted(set(ids))
    assert paare == sorted(set(paare))
    assert {i for p in paare for i in p} <= set(ids)
    return {m[1]: m[2] for m in knoten}, {(m[1], m[3]): m[2] for m in kanten}


def _mit_namen(block: str) -> dict[tuple[str, str], str | None]:
    knoten, kanten = _lesen(block)
    return {(knoten[a], knoten[b]): zahl for (a, b), zahl in kanten.items()}


# ---------- Bereich ----------

def test_gleiche_karte_gleicher_text():
    g = _aufrufe((f"{W}/a.py", f"{W}/b.py", 2), (f"{W}/b.py", f"{W}/c.py", 1), (f"{W}/c.py", f"{W}/a.py", 1))
    um = _graph(reversed(g.knoten.values()), reversed(g.kanten.values()))
    dateien = [f"{W}/{n}.py" for n in "abc"]
    je_datei = {d: d[-4] for d in dateien}
    um_je_datei = dict(reversed(je_datei.items()))
    assert bereich(g, dateien) == bereich(um, dateien[::-1])
    assert space(g, "x", je_datei) == space(um, "x", um_je_datei)


def test_aufrufe_werden_je_dateipaar_gezaehlt():
    a, b = f"{W}/a.py", f"{W}/b.py"
    g = _aufrufe((a, b, 3), (b, a, 1), (a, a, 2), (a, f"{W}/fremd.py", 1))
    block = bereich(g, [a, b, a])
    assert f"    {kennung(a)} -->|3| {kennung(b)}" in block.split("\n")
    assert _mit_namen(block) == {("a.py", "b.py"): "3", ("b.py", "a.py"): "1"}


def test_kante_ohne_endknoten_wird_uebergangen():
    a = _symbol(f"{W}/a.py", "f")
    g = _graph([a], [_kante("ruft_auf", a.id, "symbol:x:weg")])
    assert _mit_namen(bereich(g, [f"{W}/a.py"])) == {}


def test_kappen_bei_25_knoten():
    dateien = [f"{W}/d{i:02}.py" for i in range(40)]
    # d39 -> d38 wiegt am meisten; d37 haengt an d00, das bei Gleichstand nach Namen bleibt
    g = _aufrufe((dateien[39], dateien[38], 5), (dateien[37], dateien[0], 2))
    block = bereich(g, dateien)
    knoten, _ = _lesen(block)
    assert len(knoten) == MAX_KNOTEN == 25
    assert knoten["weitere"] == "+ 16 weitere"
    erwartet = {"d39.py", "d38.py", "d37.py"} | {f"d{i:02}.py" for i in range(21)}
    assert set(knoten.values()) == erwartet | {"+ 16 weitere"}
    assert _mit_namen(block) == {("d39.py", "d38.py"): "5", ("d37.py", "d00.py"): "2"}


def test_genau_25_knoten_werden_nicht_gekappt():
    knoten, _ = _lesen(bereich(Graph(), [f"{W}/d{i}.py" for i in range(25)]))
    assert len(knoten) == 25
    assert "weitere" not in knoten


def test_kante_zu_entferntem_knoten_entfaellt():
    nabe = f"{W}/nabe.py"
    blaetter = [f"{W}/b{i:02}.py" for i in range(30)]
    block = bereich(_aufrufe(*((nabe, b, 1) for b in blaetter)), [nabe, *blaetter])
    assert _mit_namen(block) == {("nabe.py", f"b{i:02}.py"): "1" for i in range(23)}
    assert _lesen(block)[0]["weitere"] == "+ 7 weitere"


def test_schwierige_dateinamen_bleiben_gueltig():
    name = 'a|b [x] `y` "z"\r\n\u2028ä.py'
    knoten, _ = _lesen(bereich(Graph(), [f"{W}/{name}", f"{W}/end"]))
    assert KENNUNG.fullmatch(kennung(name))
    assert set(knoten.values()) == {"a#124;b #91;x#93; #96;y#96; #quot;z#quot;   ä.py", "end"}


@pytest.mark.parametrize("name", ["", "end", "1.py", "ä", "a b", "x" * 500, "weitere", "leer"])
def test_kennung_form(name):
    assert KENNUNG.fullmatch(kennung(name))
    assert kennung(name) == kennung(name)
    assert kennung(name) not in ("weitere", "leer", "end")


def test_kennung_trennt_aehnliche_namen():
    namen = ["a-b.py", "a_b.py", "a.b.py", "a/b.py", "A-b.py", "x" * 100, "x" * 101]
    assert len({kennung(n) for n in namen}) == len(namen)


def test_datei_ohne_knoten_steht_ohne_kante():
    a, b, x = f"{W}/a.py", f"{W}/b.py", f"{W}/x.tsx"
    block = bereich(_aufrufe((a, b, 1)), [a, b, x])
    knoten, kanten = _lesen(block)
    assert knoten[kennung(x)] == "x.tsx"
    assert all(kennung(x) not in paar for paar in kanten)


def test_gleiche_dateinamen_bekommen_soviel_pfad_wie_noetig():
    dateien = [f"{W}/m/a/index.ts", f"{W}/m/b/index.ts", f"{W}/m/c/d/util.ts", f"{W}/m/e/d/util.ts", f"{W}/m/solo.ts"]
    knoten, _ = _lesen(bereich(Graph(), dateien))
    assert set(knoten.values()) == {"a/index.ts", "b/index.ts", "c/d/util.ts", "e/d/util.ts", "solo.ts"}


def test_leere_eingabe():
    assert bereich(Graph(), []) == space(Graph(), "x", {}) == system(Graph(), []) == LEER


# ---------- Space ----------

BEREICH_VON = {f"{W}/claw/a.py": "claw", f"{W}/claw/b.py": "claw", f"{W}/web/c.ts": "web"}


def test_space_summiert_aufrufe_je_bereich():
    g = _aufrufe((f"{W}/claw/a.py", f"{W}/web/c.ts", 2), (f"{W}/claw/b.py", f"{W}/web/c.ts", 1),
                 (f"{W}/claw/a.py", f"{W}/claw/b.py", 4), (f"{W}/ohne/z.py", f"{W}/web/c.ts", 1))
    block = space(g, "x", BEREICH_VON)
    assert set(_lesen(block)[0].values()) == {"claw", "web"}
    assert _mit_namen(block) == {("claw", "web"): "3"}


def test_space_nennt_tabellen_ereignisse_dienste():
    a, b = _symbol(f"{W}/claw/a.py", "f"), _symbol(f"{W}/claw/b.py", "g")
    modul = Knoten(f"modul:{W}/web/c.ts", "modul", f"{W}/web/c.ts", space="x", datei=f"{W}/web/c.ts")
    fremd = _symbol("spaces/y/z.py", "h", sp="y")
    ziele = [Knoten("tabelle:sales.kunden", "tabelle", "sales.kunden"), Knoten("dienst:hermes", "dienst", "hermes"),
             Knoten("tabelle:y.nur", "tabelle", "y.nur"), Knoten("sql_funktion:sales.fn", "sql_funktion", "sales.fn"),
             Knoten("ereignis:x:mail.neu", "ereignis", "mail.neu", space="x", datei="config/registry.yml"),
             Knoten("ereignis:x:nur.registry", "ereignis", "nur.registry", space="x", datei="config/registry.yml")]
    registry = Beleg("yaml_key", "config/registry.yml", "spaces.x", "0", "", None)
    tabelle = Beleg("symbol", f"{W}/web/c.ts", "c.EVENT_TO_TOOL", "0", "", None)
    g = _graph([a, b, modul, fremd, *ziele], [
        _kante("liest_schreibt", a.id, "tabelle:sales.kunden"), _kante("liest_schreibt", b.id, "tabelle:sales.kunden"),
        _kante("liest_schreibt", a.id, "sql_funktion:sales.fn"), _kante("liest_schreibt", fremd.id, "tabelle:y.nur"),
        _kante("nutzt_dienst", modul.id, "dienst:hermes"),
        _kante("ereignis_von", "ereignis:x:mail.neu", "space:x", (registry, tabelle)),
        _kante("ereignis_von", "ereignis:x:nur.registry", "space:x", (registry,))])
    block = space(g, "x", BEREICH_VON)
    assert set(_lesen(block)[0].values()) == {
        "claw", "web", "Tabelle sales.kunden", "Dienst hermes", "Ereignis mail.neu"}
    assert _mit_namen(block) == {("claw", "Tabelle sales.kunden"): None, ("web", "Dienst hermes"): None,
                                 ("web", "Ereignis mail.neu"): None}


def test_space_kappt_tabellen_vor_bereichen():
    bereich_von = {f"{W}/b{i:02}/a.py": f"b{i:02}" for i in range(20)}
    quellen = [_symbol(d, "f") for d in bereich_von]
    tabellen = [Knoten(f"tabelle:t{i}", "tabelle", f"t{i}") for i in range(10)]
    # jede Tabelle wiegt 20, jeder Bereich nur 10: trotzdem bleiben alle Bereiche
    g = _graph([*quellen, *tabellen], [_kante("liest_schreibt", q.id, t.id) for q in quellen for t in tabellen])
    knoten, _ = _lesen(space(g, "x", bereich_von))
    assert set(knoten.values()) == {*bereich_von.values(), *(f"Tabelle t{i}" for i in range(4)), "+ 6 weitere"}


# ---------- System ----------

def test_system_kennt_nur_hop_kanten():
    knoten = [Knoten("dienst:hermes", "dienst", "hermes", space="x"),
              Knoten("komponente:Planer", "komponente", "Planer", space="y"),
              Knoten("komponente:Archiv", "komponente", "Archiv", space="z")]
    x, y, z = (k.id for k in knoten)
    ohne = Knoten("dienst:d", "dienst", "d")
    g = _graph([*knoten, ohne], [
        _hop(x, y, 1), _hop(x, y, 2), _hop(y, x, 3), _hop(x, x, 4), _hop(x, "dienst:d", 5), _hop(x, "weg", 6),
        _hop(x, z, 7), _kante("ruft_auf", y, x), _kante("ruft_auf", x, z)])
    block = system(g, ["y", "x", "allein"])  # z steht nicht in der Liste
    assert set(_lesen(block)[0].values()) == {"x", "y", "allein"}
    assert _mit_namen(block) == {("x", "y"): "2", ("y", "x"): "1"}
    assert hat_kanten(block) is True


def test_system_kettenknoten_ohne_space_geben_keine_kante():
    # wie `ketten_seed._knoten`: `<typ>:<name>`, nur `attribute`, kein `space`
    dienst = Knoten("dienst:hermes", "dienst", "hermes", attribute={"port": "8080"})
    komponente = Knoten("komponente:Planer in y", "komponente", "Planer in y", attribute={})
    spaces = [Knoten(f"space:{s}", "space", s, space=s, datei=f"spaces/{s}") for s in ("x", "y")]
    g = _graph([dienst, komponente, *spaces], [_hop(dienst.id, komponente.id, 1)])
    block = system(g, ["x", "y"])
    assert set(_lesen(block)[0].values()) == {"x", "y"}
    assert _mit_namen(block) == {}
    assert hat_kanten(block) is False


# ---------- hat_kanten ----------

def test_hat_kanten_leerer_block():
    assert hat_kanten(LEER) is False


def test_hat_kanten_gekappter_block():
    dateien = [f"{W}/d{i:02}.py" for i in range(40)]
    block = bereich(_aufrufe((dateien[39], dateien[38], 5)), dateien)
    assert "weitere" in _lesen(block)[0]
    assert hat_kanten(block) is True


def test_hat_kanten_ohne_beschriftung():
    a = _symbol(f"{W}/claw/a.py", "f")
    g = _graph([a, Knoten("tabelle:t", "tabelle", "t")], [_kante("liest_schreibt", a.id, "tabelle:t")])
    assert hat_kanten(space(g, "x", BEREICH_VON)) is True


def test_hat_kanten_liest_keinen_pfeil_aus_einer_beschriftung():
    assert hat_kanten(system(Graph(), ["a -->|3| b", "    a --> b"])) is False
