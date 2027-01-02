"""Selbstdoku Stufe 1, Task 9: Aufbau-Seiten, ihre Ablage und die Uebergabe an den Notizen-Schreiber."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest
from doku_vm import laden as konfig_laden

from selbstbild.doku import rowboat, rowboat_erzaehlt, rowboat_seiten
from selbstbild.doku import tick as tk
from selbstbild.doku.aufbau import lauf as aufbau_lauf
from selbstbild.doku.aufbau import seiten
from selbstbild.doku.aufbau.speicher import Eintrag
from selbstbild.doku.graph import Graph, Kante, Knoten, kante_id
from selbstbild.doku.konfig import Konfig
from selbstbild.doku.rowboat import Notiz
from test_doku_rowboat import _graph as _notizen_graph
from test_doku_tick import _anstoss, _pruefliste, _seed, _tick, fx  # noqa: F401  (Fixture `fx`)

W = "spaces/sales-claw"
HINWEIS = "Hauptzweig abc1234"
BEGIN, END = "<!-- graph:begin aufbau -->", "<!-- graph:end -->"
TEXTE = {
    "bereich:sales-claw/claw": {"kurz": "Kern des Agenten.", "text": "Der Bereich steuert den Agenten."},
    "space:sales-claw": {"kurz": "Vertriebs-Agent.", "text": "Der Space betreibt den Vertrieb."},
    "system": {"kurz": "Alles zusammen.", "text": "Das System verbindet die Spaces."},
}


@pytest.fixture
def konfig(tmp_path: Path) -> Konfig:
    return dataclasses.replace(konfig_laden(), marker=tmp_path / "lokal" / "anstoss", rowboat_wissen=tmp_path / "wissen")


def _fertig(kurz: str = "Tut etwas.") -> Eintrag:
    return Eintrag("fertig", "A", kurz)


def _bauen(dateien=None, bereich=None, texte=None, graph=None, **kw) -> dict[str, str]:
    """rel -> Text; ohne Angaben ein Space mit einem Bereich und einer Datei."""
    if dateien is None:
        dateien, bereich = {"sales-claw": {f"{W}/claw/a.py": _fertig()}}, {f"{W}/claw/a.py": "claw"}
    kw.setdefault("wurzeln", {"sales-claw": W})
    notizen = seiten.bauen(dateien, bereich, TEXTE if texte is None else texte, graph or Graph(),
                           stand_hinweis=HINWEIS, **kw)
    ergebnis = {n.rel: n.text for n in notizen}
    assert len(ergebnis) == len(notizen)
    return ergebnis


def _ein_bereich(eintraege: dict[str, Eintrag], **kw) -> dict[str, str]:
    """Dateien (relativ zum Bereich `claw`) bauen."""
    dateien = {f"{W}/claw/{name}": e for name, e in eintraege.items()}
    return _bauen({"sales-claw": dateien}, {rel: "claw" for rel in dateien}, **kw)


def _tabelle(text: str) -> list[list[str]]:
    """Zellen der Datenzeilen der Dateitabelle."""
    zeilen = text.split("\n")
    start = zeilen.index("| Datei | Was sie tut | Routen | MCP-Werkzeuge |")
    ergebnis = []
    for z in zeilen[start + 2:]:
        if not z.startswith("|"):
            break
        ergebnis.append([zelle.strip() for zelle in z.strip("|").split("|")])
    return ergebnis


# ---------- Seiten ----------

def test_seitenpfade():
    assert set(_bauen()) == {"Aufbau/VibeMind.md", "Aufbau/sales-claw.md", "Aufbau/sales-claw/claw.md"}


def test_text_ist_stabil_und_ohne_zeit():
    a, b = f"{W}/claw/a.py", f"{W}/hub/b.py"
    bereich = {a: "claw", b: "hub"}
    eins = _bauen({"sales-claw": {a: Eintrag("fertig", "A", "Eins.", lauf="2026-12-27T22:00:00#3", commit="feed123"),
                                  b: _fertig()}}, bereich)
    zwei = _bauen({"sales-claw": {b: _fertig(), a: _fertig("Eins.")}}, dict(reversed(bereich.items())))
    assert eins == zwei
    for text in eins.values():
        assert not re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}", text)
        assert "feed123" not in text


def test_kopf_und_stand_auf_jeder_seite():
    for text in _bauen().values():
        kopf, inhalt = re.fullmatch(r"(---\n.*?\n---\n)(.*)", text, re.S).groups()
        digest = hashlib.sha256(inhalt.encode("utf-8")).hexdigest()
        assert kopf == f'---\nerzeugt_von: selbstbild\ngrundlage: "{digest}"\n---\n'
        assert text.split("\n").count(f"Stand: {HINWEIS}") == 1


def test_stand_je_space_auch_auf_unterordner_seiten():
    viele = {f"{W}/claw/teil{i % 2}/d{i}.py": _fertig() for i in range(seiten.TEILUNG_AB)}
    b = "spaces/b/kern/x.py"
    s = _bauen({"sales-claw": viele, "b": {b: _fertig()}}, {**dict.fromkeys(viele, "claw"), b: "kern"},
               wurzeln={"sales-claw": W, "b": "spaces/b"}, stand_je_space={"sales-claw": "Zweig feat/<x>"})
    eigene = [t for rel, t in s.items() if rel.startswith("Aufbau/sales-claw")]
    assert len(eigene) == 4 and all(HINWEIS not in t and "\nStand: Zweig feat/" in t and "<x>" not in t for t in eigene)
    # ohne eigene Angabe und auf der Systemseite gilt der allgemeine Hinweis
    for rel in ("Aufbau/VibeMind.md", "Aufbau/b.md", "Aufbau/b/kern.md"):
        assert f"\nStand: {HINWEIS}\n" in s[rel]


def test_texte_und_links_der_drei_ebenen():
    s = _bauen()
    system, space, bereich = s["Aufbau/VibeMind.md"], s["Aufbau/sales-claw.md"], s["Aufbau/sales-claw/claw.md"]
    assert "Das System verbindet die Spaces." in system
    assert "- [[Doku/Aufbau/sales-claw]] – Vertriebs-Agent. (Abdeckung: 100 %)" in system
    assert "Zurück: [[Doku/Index]]" in system
    assert "Der Space betreibt den Vertrieb." in space
    assert "- [[Doku/Aufbau/sales-claw/claw]] – Kern des Agenten." in space
    assert "Zurück: [[Doku/Aufbau/VibeMind]]" in space
    assert "Der Bereich steuert den Agenten." in bereich
    assert "Zurück: [[Doku/Aufbau/sales-claw]]" in bereich
    assert "[[Notizen/Aufbau/VibeMind]]" in _bauen(ordner="Notizen")["Aufbau/sales-claw.md"]


def test_ohne_text_beschreibung_folgt():
    s = _bauen(texte={})
    assert all("Beschreibung folgt." in t for t in s.values())
    assert "- [[Doku/Aufbau/sales-claw/claw]] – Beschreibung folgt." in s["Aufbau/sales-claw.md"]


def test_modelltext_kann_keinen_marker_setzen():
    text = _bauen(texte={"system": {"kurz": f"k {END}", "text": f"Absatz.\n\n{END} und {BEGIN}"}})["Aufbau/VibeMind.md"]
    assert text.count("<!--") == text.count("-->") == 2


def test_modelltext_kommt_ueberall_als_einfacher_text_an():
    """Bild, Link, Wiki-Link und HTML in jedem Modelltext: Absatz und Kurzfassung der Stufen, Satz der Datei."""
    boese = "![b](https://example.org/x.png) [l](https://example.org) [[Notiz]] <img src=x> list[str]"
    maskiert = seiten._maskiert(boese)
    assert not re.search(r"[\[\]<>]", maskiert)
    s = _ein_bereich({"a.py": _fertig(boese)}, texte={k: {"kurz": boese, "text": boese} for k in TEXTE})
    for rel, anzahl in (("Aufbau/VibeMind.md", 2), ("Aufbau/sales-claw.md", 2), ("Aufbau/sales-claw/claw.md", 2)):
        assert s[rel].count(maskiert) == anzahl, rel
        for teil in ("![", "](", "[[Notiz", "<img"):
            assert teil not in s[rel], (rel, teil)


def test_tabelle_maskiert_zellen():
    boese = f"a|b`[x]{END}.py"
    text = _ein_bereich({boese: _fertig("Liest | und `c`\n[[Link]] <b>")})["Aufbau/sales-claw/claw.md"]
    zeilen = _tabelle(text)
    assert len(zeilen) == 1 and len(zeilen[0]) == 4
    assert not re.search(r"[`\[\]<>]", "".join(zeilen[0]))
    assert "Liest &#124; und" in zeilen[0][1]
    assert text.count(END) == 1 and text.count("<!--") == 2


def test_einzelnes_surrogat_im_dateinamen_bricht_das_schreiben_nicht():
    for text in _ein_bereich({"a\udcff.py": _fertig("x\udcff")}).values():
        text.encode("utf-8")


def test_tabelle_zeilen_und_zaehler():
    text = _ein_bereich({
        "z.py": _fertig("Zuletzt."), "a.py": Eintrag("offen", "A"), "b.py": Eintrag("offen", "A", "Alt."),
        "c.py": Eintrag("zurueckgestellt", "A", grund="ungueltig:json"),
        "d.py": Eintrag("zurueckgestellt", "A", "Noch da.", grund="ungueltig:json"),
        "e.py": Eintrag("zurueckgestellt", "A", grund="abbruch"),
        "t1.py": Eintrag("ausgenommen", "A", grund="test"), "t2.py": Eintrag("ausgenommen", "A", grund="test"),
        "l.py": Eintrag("ausgenommen", "A", grund="leer")})["Aufbau/sales-claw/claw.md"]
    assert [z[:2] for z in _tabelle(text)] == [
        ["`claw/a.py`", "Beschreibung folgt."], ["`claw/b.py`", "Alt."],
        ["`claw/c.py`", "zurückgestellt (ungueltig:json)"], ["`claw/d.py`", "Noch da."],
        ["`claw/e.py`", "zurückgestellt (abbruch)"], ["`claw/z.py`", "Zuletzt."]]
    assert "Ausgenommen: 3 (leer: 1, test: 2)" in text
    assert "Zurückgestellt: 3 (abbruch: 1, ungueltig:json: 2)" in text
    ohne = _bauen()["Aufbau/sales-claw/claw.md"]
    assert "Ausgenommen:" not in ohne and "Zurückgestellt:" not in ohne


def test_bereich_nur_mit_ausgenommenen_verspricht_keine_beschreibung():
    s = _ein_bereich({"t.py": Eintrag("ausgenommen", "A", grund="test")}, texte={})
    text = s["Aufbau/sales-claw/claw.md"]
    assert "Beschreibung folgt." not in "".join(s[r] for r in s if r != "Aufbau/VibeMind.md")
    assert "Ausgenommen: 1 (test: 1)" in text and "| Datei |" not in text


def test_dateiname_ohne_bekannte_wurzel_ist_der_volle_pfad():
    text = _bauen(wurzeln={})["Aufbau/sales-claw/claw.md"]
    assert _tabelle(text)[0][0] == f"`{W}/claw/a.py`"


def test_datei_ohne_heutigen_bereich_bleibt_ueber_die_wurzel_zugeordnet():
    """Haelt die Entfernen-Sperre Eintraege, die der Baum heute nicht kennt, verschwinden ihre Seiten nicht."""
    dateien = {"sales-claw": {f"{W}/claw/a.py": _fertig()}}
    assert "Aufbau/sales-claw/claw.md" in _bauen(dateien, {})
    assert set(_bauen(dateien, {}, wurzeln={})) == {"Aufbau/VibeMind.md", "Aufbau/sales-claw.md"}


@pytest.mark.parametrize("wurzeln", [{"sales-claw": W}, {}])
def test_ab_60_dateien_je_unterordner_eine_seite(wurzeln):
    eintraege = {f"{'kern' if i < 31 else 'rand'}/f{i:02}.py": _fertig() for i in range(61)}
    s = _ein_bereich(eintraege, wurzeln=wurzeln)
    unter = {r for r in s if r.startswith("Aufbau/sales-claw/")}
    assert unter == {"Aufbau/sales-claw/claw.md", "Aufbau/sales-claw/claw/kern.md", "Aufbau/sales-claw/claw/rand.md"}
    haupt = s["Aufbau/sales-claw/claw.md"]
    assert "| Datei |" not in haupt and "Der Bereich steuert den Agenten." in haupt and "```mermaid" not in haupt
    assert "- [[Doku/Aufbau/sales-claw/claw/kern]] – kern: 31 Dateien" in haupt
    assert "- [[Doku/Aufbau/sales-claw/claw/rand]] – rand: 30 Dateien" in haupt
    kern = s["Aufbau/sales-claw/claw/kern.md"]
    assert len(_tabelle(kern)) == 31 and "f31.py" not in kern and "```mermaid" not in kern
    assert "Zurück: [[Doku/Aufbau/sales-claw/claw]]" in kern


def test_teilung_zaehlt_tabellenzeilen_und_kennt_direkte_dateien():
    eintraege = {f"kern/f{i:02}.py": _fertig() for i in range(59)}
    ausgenommen = {"kern/t.py": Eintrag("ausgenommen", "A", grund="test")}
    assert len(_tabelle(_ein_bereich({**eintraege, **ausgenommen})["Aufbau/sales-claw/claw.md"])) == 59
    s = _ein_bereich({**eintraege, "direkt.py": _fertig()})
    assert "– (direkt): 1 Dateien" in s["Aufbau/sales-claw/claw.md"]
    assert _tabelle(s["Aufbau/sales-claw/claw/direkt.md"])[0][0] == "`claw/direkt.py`"
    assert "- [[Doku/Aufbau/sales-claw/claw/direkt]] – (direkt): 1 Dateien" in s["Aufbau/sales-claw/claw.md"]


def test_seitennamen_ohne_unterstrich_am_rand():
    """Der Editor von Rowboat liest `_name_` und `__name__` in einem Link als kursiv/fett: der Link ist dort kaputt
    und wird beim Speichern zu `*name*` umgeschrieben. Ein Seitenname traegt deshalb `_` nur zwischen zwei
    Buchstaben oder Ziffern."""
    namen = seiten._seitennamen([seiten.DIREKT, "__tests__", "a_b", "x (alt)", "_", "con", "kern"])
    assert namen[seiten.DIREKT] == "direkt" and namen["__tests__"] == "tests" and namen["a_b"] == "a_b"
    assert namen["kern"] == "kern"
    for name in namen.values():
        assert name and re.fullmatch(r"[A-Za-z0-9.-]+(?:_[A-Za-z0-9.-]+)*", name), name
        assert not re.search(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])", name), name
    assert len({n.casefold() for n in namen.values()}) == len(namen)
    # faellt der bereinigte Name mit einem echten Ordner zusammen, bekommen beide den Hash-Zusatz
    doppelt = seiten._seitennamen([seiten.DIREKT, "direkt"])
    assert doppelt[seiten.DIREKT] != doppelt["direkt"] and all(n.startswith("direkt-") for n in doppelt.values())


def test_dateinamen_bereinigt_und_eindeutig():
    ordner = ["(Wurzel)", "Wurzel", "a b", "a_b", "x@y", "CON"]
    bereich = {f"{W}/{i}.py": name for i, name in enumerate(ordner)}
    dateien = {"sales-claw": {rel: _fertig() for rel in bereich}}
    s = _bauen(dateien, bereich)
    assert s == _bauen(dateien, dict(reversed(bereich.items())))
    namen = {r.removeprefix("Aufbau/sales-claw/").removesuffix(".md") for r in s if r.startswith("Aufbau/sales-claw/")}
    assert len({n.casefold() for n in namen}) == len(ordner)
    assert all(re.fullmatch(r"[A-Za-z0-9._-]+", n) for n in namen)
    assert "x_y" in namen and "CON" not in namen
    assert len([n for n in namen if re.fullmatch(r"Wurzel-[0-9a-f]{6}", n)]) == 2
    assert len([n for n in namen if re.fullmatch(r"a_b-[0-9a-f]{6}", n)]) == 2
    assert "Aufbau/sales-claw/Wurzel.md" in _bauen({"sales-claw": {f"{W}/a.py": _fertig()}}, {f"{W}/a.py": "(Wurzel)"})


def test_space_namens_vibemind_verdraengt_die_systemseite_nicht():
    s = _bauen({"VibeMind": {"v/a/x.py": _fertig()}}, {"v/a/x.py": "a"}, wurzeln={"VibeMind": "v"})
    assert "Das System verbindet die Spaces." in s["Aufbau/VibeMind.md"]
    assert len([r for r in s if re.fullmatch(r"Aufbau/VibeMind-[0-9a-f]{6}\.md", r)]) == 1


def _karte(kanten: list[tuple[str, str, Knoten]]) -> Graph:
    """Je (Art, Knotentyp der Quelle in claw/a.py, Ziel)."""
    g, datei = Graph(), f"{W}/claw/a.py"
    for art, typ, ziel in kanten:
        quelle = Knoten(f"{typ}:{datei}", typ, "a", "sales-claw", datei)
        g.knoten_hinzu(quelle)
        g.knoten_hinzu(ziel)
        g.kante_hinzu(Kante(kante_id(art, quelle.id, ziel.id), art, quelle.id, ziel.id, "extraktor"))
    return g


def _aufrufe(*paare: tuple[str, str]) -> Graph:
    """Je (von, nach) ein Aufruf zwischen je einem Symbol der beiden Dateien."""
    g = Graph()
    for paar in paare:
        ids = [f"symbol:sales-claw:{datei}" for datei in paar]
        for kid, datei in zip(ids, paar):
            g.knoten_hinzu(Knoten(kid, "symbol", "f", "sales-claw", datei))
        g.kante_hinzu(Kante(kante_id("ruft_auf", *ids), "ruft_auf", *ids, "extraktor"))
    return g


def test_diagramm_ohne_pfeil_entfaellt_mit_einem_satz():
    satz = "Kein Diagramm: Hier sind keine Aufrufe belegt. Erfasst werden nur Aufrufe in Python."
    s = _ein_bereich({"a.py": _fertig(), "b.py": _fertig()})
    for rel in ("Aufbau/sales-claw.md", "Aufbau/sales-claw/claw.md"):
        assert "```mermaid" not in s[rel] and s[rel].count(satz) == 1
    assert "```mermaid" not in s["Aufbau/VibeMind.md"] and satz not in s["Aufbau/VibeMind.md"]
    s = _ein_bereich({"a.py": _fertig(), "b.py": _fertig()}, graph=_aufrufe((f"{W}/claw/a.py", f"{W}/claw/b.py")))
    assert "```mermaid" in s["Aufbau/sales-claw/claw.md"] and satz not in s["Aufbau/sales-claw/claw.md"]
    # nur ausgenommene Dateien: es gibt nichts zu verbinden
    leer = _ein_bereich({"a.py": Eintrag("ausgenommen", "A", grund="test")})["Aufbau/sales-claw/claw.md"]
    assert "```mermaid" not in leer and satz not in leer


def test_unlesbare_dateien_stehen_dabei():
    g = Graph()
    for name in ("b.py", "a.py", "weg.py"):
        rel = f"{W}/claw/{name}"
        g.knoten_hinzu(Knoten(f"modul:{rel}", "modul", rel, "sales-claw", rel, {"unlesbar": "ja"}))
    s = _ein_bereich({x: _fertig() for x in ("a.py", "b.py", "c.py")}, graph=g)["Aufbau/sales-claw/claw.md"]
    assert "\nNicht lesbar für die Karte, Aufrufe und Routen fehlen: `claw/a.py`, `claw/b.py`\n" in s


def test_nicht_erfasste_dateien_stehen_dabei():
    fremd = {"sales-claw": {"claw": {".md": 12, ".png": 1, "": 2}, "wort|art": {".md": 5}}}
    s = _bauen(nicht_erfasst=fremd)
    # gleich unter dem Text, damit ihn niemand fuer den ganzen Ordner haelt
    assert f"{BEGIN}\n\nNicht erfasst, weil kein Code: 15 (.md: 12, ohne Endung: 2, .png: 1)\n\n" in s[
        "Aufbau/sales-claw/claw.md"]
    # ein Ordner ganz ohne Code hat keine Seite
    assert "\nOrdner ohne Code, deshalb ohne Seite: wort&#124;art (5 Dateien)\n" in s["Aufbau/sales-claw.md"]
    assert not any("rfasst, weil" in t or "Ordner ohne Code" in t for t in _bauen().values())


def test_bereichstabelle_nennt_routen_und_werkzeuge():
    """Der Bau haengt die Kanten an das Symbol, wenn es eines gibt, sonst an das Modul: beide zaehlen zur Datei."""
    g = _karte([("definiert_route", "modul", Knoten("route:GET /x@s", "route", "GET /x")),
                ("definiert_route", "symbol", Knoten("route:GET /a@s", "route", "GET /a")),
                ("registriert", "symbol", Knoten("mcp_werkzeug:senden", "mcp_werkzeug", "senden"))])
    text = _ein_bereich({"a.py": _fertig(), "ohne.py": _fertig()}, graph=g)["Aufbau/sales-claw/claw.md"]
    assert _tabelle(text) == [["`claw/a.py`", "Tut etwas.", "GET /a, GET /x", "senden"],
                              ["`claw/ohne.py`", "Tut etwas.", "", ""]]


def test_hoechstens_acht_routen_je_zelle():
    g = _karte([("definiert_route", "modul", Knoten(f"route:GET /{i}", "route", f"GET /{i}")) for i in range(10)])
    zelle = _tabelle(_ein_bereich({"a.py": _fertig()}, graph=g)["Aufbau/sales-claw/claw.md"])[0][2]
    assert zelle == ", ".join([*(f"GET /{i}" for i in range(8)), "+ 2"])


def test_gerechnetes_steht_in_graph_bloecken():
    dateien = {f"{W}/{b}/k/f{i}.py": _fertig() for b, n in (("claw", 60), ("rand", 1)) for i in range(n)}
    graph = _aufrufe((f"{W}/claw/k/f0.py", f"{W}/claw/k/f1.py"), (f"{W}/rand/k/f0.py", f"{W}/claw/k/f1.py"))
    s = _bauen({"sales-claw": dateien}, {rel: rel.split("/")[2] for rel in dateien}, graph=graph)
    assert len(s) == 5
    mit_bild = {"Aufbau/sales-claw.md", "Aufbau/sales-claw/claw.md", "Aufbau/sales-claw/claw/k.md"}
    for rel, text in s.items():
        assert text.count("graph:begin") == text.count(BEGIN) == 1
        assert text.count("graph:end") == text.count(END) == 1
        vorher, rest = text.split(BEGIN)
        innen, nachher = rest.split(END)
        assert ("```mermaid" in innen) == (rel in mit_bild) and nachher == "\n"
        assert not re.search(r"^(\||- |```)", vorher, re.M)
        assert "```mermaid" not in vorher
        if rel == "Aufbau/VibeMind.md":
            assert "Das System verbindet die Spaces." in vorher


def test_systemseite_sagt_dass_verbindungen_fehlen():
    satz = "Verbindungen zwischen den Spaces sind in der Karte noch nicht zugeordnet."
    dateien = {"x": {"x/a/f.py": _fertig()}, "y": {"y/a/f.py": _fertig()}}
    bereich = {"x/a/f.py": "a", "y/a/f.py": "a"}
    text = _bauen(dateien, bereich, wurzeln={})["Aufbau/VibeMind.md"]
    assert "```" not in text and text.index(BEGIN) < text.index(satz) < text.index(END)
    g = Graph()
    for sp in "xy":
        g.knoten_hinzu(Knoten(f"dienst:{sp}", "dienst", sp, sp))
    g.kante_hinzu(Kante("h", "hop", "dienst:x", "dienst:y", "seed"))
    assert satz not in _bauen(dateien, bereich, graph=g, wurzeln={})["Aufbau/VibeMind.md"]
    assert satz not in _bauen()["Aufbau/VibeMind.md"]


# ---------- Zustandsseite ----------

def test_abdeckung():
    dateien = {f"f{i}": Eintrag(z) for i, z in enumerate(
        ["ausgenommen"] * 2 + ["fertig"] * 6 + ["offen", "zurueckgestellt"])}
    zeilen = seiten.zustand_zeilen({"sales-claw": dateien, "leer": {}, "drittel": {
        "a": Eintrag("fertig"), "b": Eintrag("fertig"), "c": Eintrag("offen")}}, {})
    assert zeilen[0] == "| Space | gesamt | fertig | offen | ausgenommen | zurückgestellt | Abdeckung |"
    assert zeilen[2:] == ["| drittel | 3 | 2 | 1 | 0 | 0 | 66 % |", "| leer | 0 | 0 | 0 | 0 | 0 | – |",
                          "| sales-claw | 10 | 6 | 1 | 2 | 1 | 75 % |"]


def test_abweichung_zeile():
    zeilen = seiten.zustand_zeilen({}, {"y": None, "x": 4, "vibemind-os": 0, "": 0})
    satz = "PC-Stand weicht vom Hauptzweig ab:"
    assert [z for z in zeilen if satz in z] == [
        f"- (äußeres Repo) – {satz} nein", f"- vibemind-os – {satz} nein", f"- x – {satz} ja, 4 Commits",
        f"- y – {satz} unbekannt"]


def test_zustand_nennt_zurueckgestellte_stufen():
    zeilen = seiten.zustand_zeilen({"a": {}}, {"": 0}, ["bereich:a/(Wurzel)", "bereich:a/[x]"])
    assert zeilen[3] == "" and zeilen[-2:] == [
        "- Zurückgestellte Stufe: bereich:a/(Wurzel)", "- Zurückgestellte Stufe: bereich:a/&#91;x&#93;"]
    assert seiten.zustand_zeilen({"a": {}}, {}, ["system"])[3:] == ["", "- Zurückgestellte Stufe: system"]


def test_zustandsseite_ohne_aufbau_unveraendert():
    ohne = rowboat_seiten.seite_zustand(_notizen_graph(), None, [])
    assert rowboat_seiten.seite_zustand(_notizen_graph(), None, [], aufbau=()) == ohne
    # sha256 derselben Seite vor dem Einbau des Abschnitts „Aufbau-Abdeckung“
    assert hashlib.sha256(ohne.encode("utf-8")).hexdigest() == (
        "0eb0f22baf155e59871843b1e1d28d7d8960dba78c1d395ca2ebf33747a3a12f")


def test_zustandsseite_mit_aufbau_haengt_den_abschnitt_an(tmp_path):
    ohne = rowboat_seiten.seite_zustand(_notizen_graph(), None, [])
    mit = rowboat_seiten.seite_zustand(_notizen_graph(), None, [], aufbau=["| a |", "- b"])
    assert mit.split("---\n", 2)[2] == ohne.split("---\n", 2)[2] + "\n## Aufbau-Abdeckung\n\n| a |\n- b\n"
    assert mit.split("\n")[2] != ohne.split("\n")[2]  # grundlage
    gebaut = rowboat_seiten.seiten(_notizen_graph(), tmp_path, {"offen": []}, aufbau=["| a |", "- b"])
    zustand = next(s for s in gebaut if s.rel == rowboat_seiten.ZUSTAND_REL)
    assert "## Aufbau-Abdeckung\n\n| a |\n- b\n" in zustand.text


# ---------- Schreibschutz ----------

def _schreiben(konfig: Konfig, wissen: Path, notizen, ausgefallen=()):
    punkte: list = []
    rowboat.notizen_schreiben(_notizen_graph(), [], [], wissen, "Doku", "L#1", zusatz=notizen,
                              manifest_pfad=rowboat.manifest_pfad(konfig), zusatz_ausgefallen=ausgefallen,
                              pruefpunkte=punkte)
    return punkte


def _notizen(kurz: str = "Tut etwas.") -> list[Notiz]:
    return [Notiz(r, t) for r, t in _ein_bereich({"a.py": _fertig(kurz)}).items()]


def _im_ordner(wissen: Path) -> dict[str, bytes]:
    return {p.relative_to(wissen / "Doku").as_posix(): p.read_bytes()
            for p in (wissen / "Doku" / "Aufbau").rglob("*.md")}


def test_von_hand_geaenderte_aufbau_seite_bleibt(konfig, tmp_path):
    wissen = tmp_path / "wissen"
    assert _schreiben(konfig, wissen, _notizen()) == []
    datei = wissen / "Doku/Aufbau/sales-claw/claw.md"
    von_hand = datei.read_bytes() + "Von mir.\n".encode()
    datei.write_bytes(von_hand)
    punkte = _schreiben(konfig, wissen, _notizen("Neu."))
    assert datei.read_bytes() == von_hand
    assert [(p.art, p.datei) for p in punkte] == [("notiz_von_hand", "Doku/Aufbau/sales-claw/claw.md")]


# ---------- Ablage ----------

def _zeiger(konfig: Konfig) -> Path:
    return seiten.zeiger_pfad(konfig)


def _ordner(konfig: Konfig) -> list[Path]:
    return [p for p in konfig.marker.parent.glob("aufbau-seiten-*") if p.is_dir()]


def test_ablegen_und_laden(konfig):
    assert seiten.laden(konfig) == ([], [], [])
    assert seiten.ablegen(konfig, _notizen(), ["| z |"]) is True
    geladen, ausgefallen, zustand = seiten.laden(konfig)
    assert sorted(geladen, key=lambda n: n.rel) == sorted(_notizen(), key=lambda n: n.rel)
    assert (ausgefallen, zustand) == ([], ["| z |"])
    assert re.fullmatch(_zeiger(konfig).stem + "-[0-9a-f]{12}", _ordner(konfig)[0].name)


def test_ablage_haelt_nur_den_letzten_ordner(konfig):
    fremd = konfig.marker.parent / "aufbau-seiten-000000000000-111111111111"
    fremd.mkdir(parents=True)
    seiten.ablegen(konfig, _notizen(), [])
    erster = set(_ordner(konfig))
    seiten.ablegen(konfig, _notizen("Neu."), [])
    assert len(_ordner(konfig)) == 2 and set(_ordner(konfig)) & erster == {fremd}


def _systemseite(konfig: Konfig) -> Path:
    return konfig.rowboat_wissen / konfig.rowboat_notizen / seiten.SYSTEM_REL


def _systemseite_da(konfig: Konfig) -> None:
    _systemseite(konfig).parent.mkdir(parents=True)
    _systemseite(konfig).touch()


def test_offen_fuer_rowboat_wenn_die_systemseite_fehlt(konfig):
    """Ausschalten raeumt die Seiten aus dem Notizordner; nach dem Einschalten kommen sie wieder."""
    seiten.ablegen(konfig, _notizen(), ["z"])
    seiten.geschrieben_merken(konfig)
    assert seiten.offen_fuer_rowboat(konfig) is True
    _systemseite_da(konfig)
    assert seiten.offen_fuer_rowboat(konfig) is False
    _systemseite(konfig).unlink()
    seiten.ablegen(konfig, [], ["z"])  # keine Seite abgelegt: nichts, was fehlen koennte
    seiten.geschrieben_merken(konfig)
    assert seiten.offen_fuer_rowboat(konfig) is False


def test_offen_fuer_rowboat_nur_nach_aenderung(konfig):
    _systemseite_da(konfig)
    assert seiten.offen_fuer_rowboat(konfig) is False
    seiten.geschrieben_merken(konfig)  # ohne Ablage: nichts zu merken
    assert seiten.ablegen(konfig, _notizen(), ["z"]) is True
    assert seiten.offen_fuer_rowboat(konfig) is True
    seiten.geschrieben_merken(konfig)
    assert seiten.offen_fuer_rowboat(konfig) is False
    assert seiten.ablegen(konfig, list(reversed(_notizen())), ["z"]) is False
    assert seiten.offen_fuer_rowboat(konfig) is False
    assert seiten.ablegen(konfig, _notizen(), ["neu"]) is True  # auch die Zustandszeilen zaehlen
    assert seiten.offen_fuer_rowboat(konfig) is True


def _zeiger_kaputt(konfig: Konfig) -> None:
    _zeiger(konfig).write_bytes(b"{")


def _zeiger_weg(konfig: Konfig) -> None:
    _zeiger(konfig).unlink()


def _zeiger_verfaelscht(konfig: Konfig) -> None:
    """Gueltiges JSON, aber eine Seite fehlt in der Liste."""
    roh = json.loads(_zeiger(konfig).read_text(encoding="utf-8"))
    roh["seiten"].pop()
    _zeiger(konfig).write_text(json.dumps(roh), encoding="utf-8")


def _seite_weg(konfig: Konfig) -> None:
    next(_ordner(konfig)[0].rglob("claw.md")).unlink()


def _seite_abgeschnitten(konfig: Konfig) -> None:
    datei = next(_ordner(konfig)[0].rglob("claw.md"))
    datei.write_bytes(datei.read_bytes()[:50])


def _alles_weg(konfig: Konfig) -> None:
    for p in konfig.marker.parent.glob("aufbau-seiten-*"):
        shutil.rmtree(p) if p.is_dir() else p.unlink()


SCHAEDEN = [_zeiger_kaputt, _zeiger_weg, _zeiger_verfaelscht, _seite_weg, _seite_abgeschnitten]


@pytest.mark.parametrize("schaden", SCHAEDEN)
def test_ablage_kaputt_meldet_alle_als_ausgefallen(konfig, schaden):
    seiten.ablegen(konfig, _notizen(), [])
    schaden(konfig)
    geladen, ausgefallen, _ = seiten.laden(konfig)
    assert geladen == [] and ausgefallen == sorted(n.rel for n in _notizen())


@pytest.mark.parametrize("schaden", [*SCHAEDEN, _alles_weg])
def test_kaputte_ablage_loescht_keine_geschriebene_seite(konfig, tmp_path, schaden):
    wissen = tmp_path / "wissen"
    seiten.ablegen(konfig, _notizen(), [])
    geladen, ausgefallen, _ = seiten.laden(konfig)
    _schreiben(konfig, wissen, geladen, ausgefallen)
    vorher = _im_ordner(wissen)
    assert len(vorher) == 3
    schaden(konfig)
    geladen, ausgefallen, _ = seiten.laden(konfig)
    assert _schreiben(konfig, wissen, geladen, ausgefallen) == []
    assert _im_ordner(wissen) == vorher
    _schreiben(konfig, wissen, [])  # Gegenprobe: ohne `ausgefallen` raeumt der Schreiber sie weg
    assert _im_ordner(wissen) == {}


@pytest.mark.parametrize("schaden", SCHAEDEN)
def test_ablegen_heilt_eine_kaputte_ablage(konfig, schaden):
    _systemseite_da(konfig)
    seiten.ablegen(konfig, _notizen(), ["z"])
    seiten.geschrieben_merken(konfig)
    schaden(konfig)
    assert seiten.ablegen(konfig, _notizen(), ["z"]) is False
    assert len(seiten.laden(konfig)[0]) == 3
    assert seiten.offen_fuer_rowboat(konfig) is False


# ---------- Tick ----------

def _aktiv(fx):
    fx.konfig = dataclasses.replace(fx.konfig, aufbau={"aktiv": True, "spaces": ["a"]})
    return fx


def _doku(fx) -> Path:
    return fx.konfig.rowboat_wissen / fx.konfig.rowboat_notizen


@pytest.fixture
def aufruf(monkeypatch):
    """Merkt sich `zusatz` und `zusatz_ausgefallen` jedes Aufrufs des echten Schreibers."""
    gesehen: list[tuple[list[str], list[str]]] = []
    echt = rowboat.notizen_schreiben

    def merken(*a, **kw):
        gesehen.append(([z.rel for z in kw["zusatz"]], list(kw["zusatz_ausgefallen"])))
        return echt(*a, **kw)

    monkeypatch.setattr(rowboat, "notizen_schreiben", merken)
    return gesehen


@pytest.fixture
def bereit(fx, monkeypatch):  # noqa: F811
    """Geseedet, erster Lauf vorbei; der naechste Lauf hat keine Aenderung. Ohne den Aufbau-Schritt: hier legen die Tests
    die Seiten selbst ab (der Schritt im Tick: `test_doku_aufbau_lauf.py`)."""
    monkeypatch.setattr(aufbau_lauf, "schritt", lambda *_a, **_kw: None)
    _seed(fx)
    _anstoss(fx)
    _tick(fx)
    _anstoss(fx)
    return fx


def test_notizen_aufruf_uebergibt_aufbau_seiten(bereit, aufruf):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), ["| Zeile |"])
    erg = _tick(fx)
    assert erg.uebersprungen == "keine_aenderung"
    rels = sorted(n.rel for n in _notizen())
    assert sorted(aufruf[0][0]) == sorted([*rels, rowboat_seiten.MITBAUEN_REL, rowboat_seiten.ZUSTAND_REL])
    assert aufruf[0][1] == []
    assert sorted(_im_ordner(fx.konfig.rowboat_wissen)) == rels
    assert "## Aufbau-Abdeckung\n\n| Zeile |\n" in (_doku(fx) / "Zustand.md").read_text(encoding="utf-8")
    assert seiten.offen_fuer_rowboat(fx.konfig) is False
    anzahl = len(aufruf)
    _anstoss(fx)
    assert _tick(fx).uebersprungen == "keine_aenderung" and len(aufruf) == anzahl  # nichts Neues: kein Notizen-Lauf


def test_inaktiv_keine_aenderung_am_tick(bereit, aufruf, monkeypatch):
    fx = bereit
    seiten.ablegen(fx.konfig, _notizen(), ["| Zeile |"])
    for name in ("laden", "offen_fuer_rowboat", "geschrieben_merken", "bekannte_pfade"):
        monkeypatch.setattr(seiten, name, lambda *_a: pytest.fail("Aufbau ist aus"))
    assert _tick(fx).uebersprungen == "keine_aenderung" and aufruf == []
    (_doku(fx) / "Index.md").unlink()
    vorher = (_doku(fx) / "Zustand.md").read_bytes()
    _anstoss(fx)
    _tick(fx)
    assert aufruf == [([rowboat_seiten.MITBAUEN_REL, rowboat_seiten.ZUSTAND_REL], [])]
    assert (_doku(fx) / "Zustand.md").read_bytes() == vorher
    assert not (_doku(fx) / "Aufbau").exists()


INDEX_LINK = "- [[Doku/Aufbau/VibeMind]] – Aufbau"


def _index(fx) -> list[str]:
    return (_doku(fx) / "Index.md").read_text(encoding="utf-8").split("\n")


def test_index_verlinkt_die_systemseite(bereit):
    fx = _aktiv(bereit)
    assert INDEX_LINK not in _index(fx)
    seiten.ablegen(fx.konfig, _notizen(), [])
    _tick(fx)
    assert _index(fx).count(INDEX_LINK) == 1
    (_doku(fx) / "Index.md").unlink()
    _seite_weg(fx.konfig)  # keine Seite ladbar, die geschriebene steht noch: der Link bleibt
    _anstoss(fx)
    _tick(fx)
    assert _index(fx).count(INDEX_LINK) == 1


def test_index_verlinkt_keine_nie_geschriebene_systemseite(bereit):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    _seite_weg(fx.konfig)
    _tick(fx)
    assert not (_doku(fx) / "Aufbau").exists() and INDEX_LINK not in _index(fx)


def test_index_ohne_link_wenn_inaktiv(bereit):
    fx = bereit
    vorher = _index(fx)
    seiten.ablegen(fx.konfig, _notizen(), [])
    (_doku(fx) / "Index.md").unlink()
    _tick(fx)
    ohne_lauf = [[z for z in index if not z.startswith("lauf:")] for index in (vorher, _index(fx))]
    assert ohne_lauf[0] == ohne_lauf[1] and INDEX_LINK not in vorher


def _aufbau_punkte(fx) -> list[str]:
    return [str(p["text"]) for p in _pruefliste(fx)["offen"] if p["datei"] == "Doku/Aufbau/"]


def test_kaputte_ablage_im_tick_laesst_seiten_stehen(bereit, aufruf):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    _tick(fx)
    vorher = _im_ordner(fx.konfig.rowboat_wissen)
    seiten.ablegen(fx.konfig, _notizen("Neu."), [])
    _seite_weg(fx.konfig)
    _anstoss(fx)
    _tick(fx)
    assert _im_ordner(fx.konfig.rowboat_wissen) == vorher and len(vorher) == 3
    assert aufruf[-1][1] == sorted(vorher)
    assert seiten.offen_fuer_rowboat(fx.konfig) is True  # der neue Inhalt ist nie angekommen
    assert len(_aufbau_punkte(fx)) == 1


def test_fehler_beim_laden_haelt_den_notizen_lauf_nicht_auf(bereit, aufruf, monkeypatch):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    _tick(fx)
    vorher = _im_ordner(fx.konfig.rowboat_wissen)

    def wirft(_konfig):
        raise RuntimeError("geheimer Inhalt")

    monkeypatch.setattr(seiten, "laden", wirft)
    (_doku(fx) / "Index.md").unlink()
    _anstoss(fx)
    _tick(fx)
    assert (_doku(fx) / "Index.md").is_file()
    assert _im_ordner(fx.konfig.rowboat_wissen) == vorher and len(vorher) == 3
    assert ["RuntimeError" in t and "geheim" not in t for t in _aufbau_punkte(fx)] == [True]


def test_fehler_bei_offen_und_merken_haelt_den_tick_nicht_auf(bereit, aufruf, monkeypatch):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])

    def wirft(_konfig):
        raise OSError("x")

    monkeypatch.setattr(seiten, "geschrieben_merken", wirft)
    meldungen: list[str] = []
    assert _tick(fx, melden=meldungen.append).uebersprungen == "keine_aenderung"
    assert len(_im_ordner(fx.konfig.rowboat_wissen)) == 3
    assert any(z.startswith("Aufbau-Seiten:") and "OSError" in z for z in meldungen)
    monkeypatch.setattr(seiten, "offen_fuer_rowboat", wirft)
    _anstoss(fx)
    assert _tick(fx, melden=meldungen.append).uebersprungen == "keine_aenderung"


def test_nichts_geschrieben_bleibt_offen(bereit, aufruf):
    """Mit kaputtem Notizen-Manifest schreibt `notizen_schreiben` nichts und wirft nicht: nicht als uebergeben merken."""
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    rowboat.manifest_pfad(fx.konfig).write_bytes(b"{")
    _tick(fx)
    assert aufruf and seiten.offen_fuer_rowboat(fx.konfig) is True


def test_trockenlauf_merkt_nichts(bereit, aufruf):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    lauf = tk._Lauf(fx.konfig, jetzt=tk.datetime.now().astimezone(), erzwingen=False, laufzeit=lambda *_a: None,
                    ohne_llm=True, budget=None, drift=lambda _r: set(), manifest_bauer=lambda *_a: None,
                    nach_tick=None, melden=lambda _z: None)
    geschrieben, _ = lauf._notizen_aufruf(Graph.laden(fx.repo / tk.GRAPH_JSON), trocken=True)
    assert len([p for p in geschrieben if "Aufbau" in p.parts]) == 3
    assert not (_doku(fx) / "Aufbau").exists() and seiten.offen_fuer_rowboat(fx.konfig) is True


def test_seiten_kommen_nach_aus_und_einschalten_wieder(bereit):
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    _tick(fx)
    vorher = _im_ordner(fx.konfig.rowboat_wissen)
    an, fx.konfig = fx.konfig, dataclasses.replace(fx.konfig, aufbau={"aktiv": False})
    (_doku(fx) / "Index.md").unlink()  # ein Notizen-Lauf ohne Aufbau raeumt die Seiten weg
    _anstoss(fx)
    _tick(fx)
    assert _im_ordner(fx.konfig.rowboat_wissen) == {}
    fx.konfig = an
    _anstoss(fx)
    assert _tick(fx).uebersprungen == "keine_aenderung"
    assert _im_ordner(fx.konfig.rowboat_wissen) == vorher and len(vorher) == 3


def test_aufbau_seiten_stehen_hinter_den_erzaehlten(bereit, aufruf):
    """Der Schreiber geht die Liste der Reihe nach durch: ein Fehler an einer Aufbau-Seite trifft keine erzaehlte."""
    fx = _aktiv(bereit)
    seiten.ablegen(fx.konfig, _notizen(), [])
    lauf = tk._Lauf(fx.konfig, jetzt=tk.datetime.now().astimezone(), erzwingen=False, laufzeit=lambda *_a: None,
                    ohne_llm=True, budget=None, drift=lambda _r: set(), manifest_bauer=lambda *_a: None,
                    nach_tick=None, melden=lambda _z: None)
    erzaehlt = rowboat_erzaehlt.SeitenErgebnis(zusatz=[Notiz("Spaces/a.md", "erzaehlt")])
    lauf._notizen_aufruf(Graph.laden(fx.repo / tk.GRAPH_JSON), trocken=True, erzaehlt=erzaehlt)
    assert aufruf[-1][0] == [rowboat_seiten.MITBAUEN_REL, rowboat_seiten.ZUSTAND_REL, "Spaces/a.md",
                             *sorted(n.rel for n in _notizen())]
