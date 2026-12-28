"""Selbstdoku Stufe 1, Task 2: zweiter Messbaum am Hauptzweig der Gegenstelle. Echte kleine Git-Repos unter tmp_path;
die Gegenstelle ist ein zweites lokales Repo, der lokale Ordner liegt unter tmp_path/lokal."""
from __future__ import annotations

import dataclasses
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml
from doku_vm import VORLAGE

from selbstbild.doku import konfig as konfig_modul
from selbstbild.doku import messbaum
from selbstbild.doku.aufbau import hauptbaum
from selbstbild.doku.aufbau.hauptbaum import abweichung, bereitstellen, geaenderte, hauptzweig
from selbstbild.doku.konfig import Konfig

JETZT = datetime(2026, 12, 27, 22, 5, tzinfo=timezone.utc)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotepath=false", "-c", "protocol.file.allow=always", "-C", str(repo),
                           *args], capture_output=True, text=True, encoding="utf-8", check=True, timeout=60).stdout


def _sha(repo: Path, was: str = "HEAD") -> str:
    return _git(repo, "rev-parse", was).strip()


def _einrichten(repo: Path) -> None:
    for k, v in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("core.autocrlf", "false"),
                 ("commit.gpgsign", "false")):
        _git(repo, "config", k, v)


def _commit(repo: Path, name: str, text: str) -> str:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)
    return _sha(repo)


def _neu(pfad: Path, name: str, text: str) -> Path:
    pfad.mkdir(parents=True)
    _git(pfad, "init", "-q", "-b", "main")
    _einrichten(pfad)
    _commit(pfad, name, text)
    return pfad


@dataclass(frozen=True)
class Repos:
    konfig: Konfig
    aussen: Path
    sub: Path  # echter Checkout, steht auf `arbeit`
    gegenstelle: Path  # `origin` von `sub`
    sha_origin_main: str


@pytest.fixture
def repos(tmp_path, monkeypatch) -> Repos:
    """aussen (ohne Gegenstelle) -> sub (Zweig `arbeit` mit neu.py, `origin/main` ohne sie)."""
    lokal = tmp_path / "lokal"
    monkeypatch.setenv("LOCALAPPDATA", str(lokal))
    gegenstelle = _neu(tmp_path / "gegenstelle", "lib.py", "X = 1\n")
    aussen = _neu(tmp_path / "aussen", "README.md", "aussen\n")
    _git(aussen, "submodule", "add", "-q", str(gegenstelle), "sub")
    sub = aussen / "sub"
    _einrichten(sub)
    _git(sub, "remote", "set-head", "origin", "-a")
    _git(sub, "checkout", "-q", "-b", "arbeit")
    _commit(sub, "neu.py", "NEU = 1\n")
    roh = yaml.safe_load(VORLAGE.read_text(encoding="utf-8"))
    roh.update({"spaces": {"a": {"wurzel": "sub", "mcp_muster": "werkzeuge"}},
                "marker": str(lokal / "VibeMind" / "doku_loop" / "anstoss"), "waechter_zustandsdatei": "logs/w.json"})
    (aussen / "config").mkdir()
    (aussen / "config" / "doku_loop.yaml").write_text(yaml.safe_dump(roh, allow_unicode=True), encoding="utf-8")
    _git(aussen, "add", "-A")
    _git(aussen, "commit", "-q", "-m", "start")
    konfig = dataclasses.replace(konfig_modul.laden(aussen / "config" / "doku_loop.yaml"), repo=aussen,
                                 aufbau={"spaces": ["a"]})
    return Repos(konfig, aussen, sub, gegenstelle, _sha(gegenstelle))


class Zaehler:
    """Echte `laufzeit`, die ihre Aufrufe merkt."""

    def __init__(self) -> None:
        self.aufrufe: list[list[str]] = []

    def __call__(self, argv: list[str], **kw: Any) -> subprocess.CompletedProcess[bytes]:
        self.aufrufe.append(argv)
        return subprocess.run(argv, **kw)


def fetch_scheitert(argv: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(argv, 128, b"", b"fatal: unable to access\n")


def fetch_haengt(argv: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
    raise subprocess.TimeoutExpired(argv, 1)


def test_submodul_am_hauptzweig_nicht_am_arbeitszweig(repos):
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    assert hb.quelle["sub"] == "hauptzweig" and hb.geholt is True
    assert not (hb.wurzel / "sub" / "neu.py").exists()
    assert (hb.wurzel / "sub" / "lib.py").is_file()
    assert hb.commits["sub"] == repos.sha_origin_main
    assert hb.konfig.repo == hb.wurzel
    assert Path(hb.konfig.waechter_zustandsdatei) == repos.aussen / "logs/w.json"


def test_repo_ohne_gegenstelle_bleibt_bei_head(repos):
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    assert hb.quelle[""] == "head" and hb.commits[""] == _sha(repos.aussen)
    assert hauptzweig(repos.aussen) is None and hauptzweig(repos.sub) == "origin/main"


def test_submodul_ohne_origin_head_bleibt_bei_head(repos):
    _git(repos.sub, "remote", "set-head", "origin", "-d")
    laufzeit = Zaehler()
    hb = bereitstellen(repos.konfig, jetzt=JETZT, laufzeit=laufzeit)
    assert hb.quelle["sub"] == "head" and hb.commits["sub"] == _sha(repos.sub)
    assert (hb.wurzel / "sub" / "neu.py").is_file()
    assert laufzeit.aufrufe == [] and hb.geholt is False


def test_origin_head_auf_fehlenden_zweig_bleibt_bei_head(repos):
    _git(repos.sub, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/fort")
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    assert hb.quelle["sub"] == "head" and hb.commits["sub"] == _sha(repos.sub) and hb.geholt is False


def test_holen_bringt_neuen_stand_der_gegenstelle(repos):
    bereitstellen(repos.konfig, jetzt=JETZT)
    neu = _commit(repos.gegenstelle, "frisch.py", "F = 1\n")
    laufzeit = Zaehler()
    hb = bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=30), laufzeit=laufzeit)
    assert hb.commits["sub"] == neu and (hb.wurzel / "sub" / "frisch.py").is_file()
    assert [a[-4:] for a in laufzeit.aufrufe] == [
        ["fetch", "origin", "+refs/heads/main:refs/remotes/origin/main", "--no-tags"]]


@pytest.mark.parametrize("laufzeit", [fetch_scheitert, fetch_haengt])
def test_holen_scheitert_nimmt_letzten_bekannten_stand(repos, laufzeit):
    _commit(repos.gegenstelle, "frisch.py", "F = 1\n")
    hb = bereitstellen(repos.konfig, jetzt=JETZT, laufzeit=laufzeit)
    assert hb.geholt is False and hb.commits["sub"] == repos.sha_origin_main
    assert hb.quelle["sub"] == "hauptzweig"


@contextmanager
def _stumme_gegenstelle(hoechstens_s: float) -> Iterator[tuple[int, threading.Event]]:
    """Lokaler Port, der eine Verbindung annimmt und schweigt; spaetestens nach `hoechstens_s` legt er auf (damit ein
    haengendes Holen den Test scheitern laesst statt ihn anzuhalten). Liefert Port und "es kam eine Verbindung"."""
    verbunden, ende = threading.Event(), threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(hoechstens_s)

        def bedienen() -> None:
            try:
                verbindung, _ = server.accept()
            except OSError:
                return
            with verbindung:
                verbunden.set()
                ende.wait(hoechstens_s)

        faden = threading.Thread(target=bedienen, daemon=True)
        faden.start()
        try:
            yield server.getsockname()[1], verbunden
        finally:
            ende.set()
            server.close()
            faden.join(5)


def test_stumme_gegenstelle_haelt_den_lauf_nicht_auf(repos, monkeypatch):
    """Das Holen laeuft in einem Kindprozess von git (`git-remote-http`), der die Ausgabe-Pipes erbt: die Zeitgrenze
    gilt nur, wenn der ganze Prozessbaum endet."""
    grenze = 3
    monkeypatch.setattr(hauptbaum, "HOLEN_TIMEOUT_S", grenze)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with _stumme_gegenstelle(40) as (port, verbunden):
        _git(repos.sub, "remote", "set-url", "origin", f"http://127.0.0.1:{port}/sub.git")
        start = time.monotonic()
        hb = bereitstellen(repos.konfig, jetzt=JETZT)
        dauer = time.monotonic() - start
        assert verbunden.is_set()
    assert dauer < 5 * grenze
    assert hb.geholt is False and hb.quelle["sub"] == "hauptzweig" and hb.commits["sub"] == repos.sha_origin_main


def test_holen_hoechstens_alle_30_minuten(repos):
    laufzeit = Zaehler()
    bereitstellen(repos.konfig, jetzt=JETZT, laufzeit=laufzeit)
    assert len(laufzeit.aufrufe) == 1
    _commit(repos.gegenstelle, "frisch.py", "F = 1\n")
    hb = bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=10), laufzeit=laufzeit)
    assert len(laufzeit.aufrufe) == 1 and hb.geholt is False
    assert hb.commits["sub"] == repos.sha_origin_main and hb.quelle["sub"] == "hauptzweig"
    assert bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=30), laufzeit=laufzeit).geholt is True
    assert len(laufzeit.aufrufe) == 2


def test_gescheitertes_holen_zaehlt_als_versuch(repos):
    bereitstellen(repos.konfig, jetzt=JETZT, laufzeit=fetch_scheitert)
    laufzeit = Zaehler()
    bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=10), laufzeit=laufzeit)
    assert laufzeit.aufrufe == []


@pytest.mark.parametrize("inhalt", ["kaputt", "[]", '{"sub": 7}', '{"sub": "gestern"}'])
def test_unlesbarer_zeitstempel_holt_erneut(repos, inhalt):
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    stempel = hb.wurzel.parent / f"{hb.wurzel.name}.geholt.json"
    assert stempel.is_file()
    stempel.write_text(inhalt, encoding="utf-8")
    assert bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=1)).geholt is True


def test_geaenderte_nennt_dateien_zwischen_zwei_commits(repos):
    alt = _sha(repos.sub)
    (repos.sub / "lib.py").unlink()
    neu = _commit(repos.sub, "ordner/ä.py", "A = 1\n")
    assert geaenderte(repos.sub, alt, neu) == ["ordner/ä.py"]
    _git(repos.sub, "commit", "-q", "-am", "lib.py weg")
    assert geaenderte(repos.sub, alt, "HEAD") == ["lib.py", "ordner/ä.py"]
    assert geaenderte(repos.sub, neu, neu) == []


def test_geaenderte_unbekannter_alter_commit_ist_none(repos):
    assert geaenderte(repos.sub, "0" * 40, "HEAD") is None
    assert geaenderte(repos.sub, "", "HEAD") is None


def _zustand(repo: Path) -> tuple[str, ...]:
    return (_git(repo, "branch", "--show-current"), _sha(repo), _git(repo, "status", "--porcelain"),
            _git(repo, "for-each-ref", "refs/heads"), _git(repo, "stash", "list"))


def test_echter_checkout_bleibt_unberuehrt(repos):
    (repos.sub / "lib.py").write_text("X = 99\n", encoding="utf-8")
    (repos.sub / "lose.txt").write_text("untracked\n", encoding="utf-8")
    vorher = (_zustand(repos.aussen), _zustand(repos.sub))
    _commit(repos.gegenstelle, "frisch.py", "F = 1\n")
    bereitstellen(repos.konfig, jetzt=JETZT)
    bereitstellen(repos.konfig, jetzt=JETZT + timedelta(hours=1))
    assert (_zustand(repos.aussen), _zustand(repos.sub)) == vorher
    assert (repos.sub / "lib.py").read_text(encoding="utf-8") == "X = 99\n"


def test_holen_fuehrt_keine_hooks_des_checkouts_aus(repos, tmp_path):
    spur, hooks = tmp_path / "spur", tmp_path / "echte_hooks"
    hooks.mkdir()
    (hooks / "reference-transaction").write_text(f'#!/bin/sh\necho x >> "{spur.as_posix()}"\n', encoding="utf-8")
    _git(repos.sub, "config", "core.hooksPath", hooks.as_posix())
    neu = _commit(repos.gegenstelle, "frisch.py", "F = 1\n")
    assert bereitstellen(repos.konfig, jetzt=JETZT).commits["sub"] == neu
    assert not spur.exists()


def test_neben_dem_messbaum_der_schleife(repos):
    m = messbaum.bereitstellen(repos.konfig)
    status = messbaum.messbaum_status(repos.konfig)
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    assert hb.wurzel == m.wurzel.parent / m.wurzel.name.replace("messbaum-", "hauptbaum-")
    assert (m.wurzel / "sub" / "neu.py").is_file() and not (hb.wurzel / "sub" / "neu.py").exists()
    assert messbaum.messbaum_status(repos.konfig) == status  # eigene Zustandsdatei
    assert messbaum.bereitstellen(repos.konfig).commits == m.commits


def test_verschachteltes_submodul_nur_am_arbeitszweig_bleibt_bestehen(repos, tmp_path):
    """Der Hauptzweig von `sub` kennt `innen` noch nicht: der Worktree liegt dort als fremder Ordner im Elternbaum
    und darf dessen Aufraeumen (`clean -fdx`) ueberstehen."""
    innen = _neu(tmp_path / "q_innen", "i.py", "I = 1\n")
    _git(repos.sub, "submodule", "add", "-q", str(innen), "innen")
    _git(repos.sub, "commit", "-q", "-m", "innen")
    for minuten in (0, 40):
        hb = bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=minuten))
        assert hb.quelle["sub/innen"] == "hauptzweig" and (hb.wurzel / "sub/innen/i.py").is_file()


def test_abweichung_zaehlt_commits_beider_seiten(repos):
    _commit(repos.sub, "zwei.py", "Z = 2\n")
    _commit(repos.gegenstelle, "frisch.py", "F = 1\n")
    _git(repos.sub, "fetch", "-q", "origin")
    assert abweichung(repos.sub, "origin/main") == 3
    _git(repos.sub, "checkout", "-q", "--detach", "origin/main")
    assert abweichung(repos.sub, "origin/main") == 0


def test_abweichung_unbekannter_zweig_ist_none(repos):
    assert abweichung(repos.sub, "origin/fort") is None


def test_ohne_head_ist_messbaum_fehler(repos, tmp_path):
    leer = tmp_path / "leer"
    leer.mkdir()
    _git(leer, "init", "-q")
    with pytest.raises(messbaum.MessbaumFehler) as fehler:
        bereitstellen(dataclasses.replace(repos.konfig, repo=leer), jetzt=JETZT)
    assert fehler.value.grund == "kein_head"


# ---------- Bezugszweig je Repo (Task 2b) ----------

def zweig_anlegen(r: Repos, name: str = "feat/x") -> str:
    """Zweig mit zwei weiteren Dateien auf der Gegenstelle von `sub`; der echte Checkout kennt ihn noch nicht."""
    _git(r.gegenstelle, "checkout", "-q", "-b", name)
    _commit(r.gegenstelle, "zweig_a.py", "def a():\n    return 1\n\n\ndef b():\n    return a()\n")
    sha = _commit(r.gegenstelle, "zweig_b.py", "B = 1\n")
    _git(r.gegenstelle, "checkout", "-q", "main")
    return sha


def mit_zweigen(konfig: Konfig, **zweige: str) -> Konfig:
    return dataclasses.replace(konfig, aufbau={**konfig.aufbau, "zweige": zweige})


def test_eingestellter_zweig_wird_bezug(repos):
    sha = zweig_anlegen(repos)
    laufzeit = Zaehler()
    hb = bereitstellen(mit_zweigen(repos.konfig, sub="feat/x"), jetzt=JETZT, laufzeit=laufzeit)
    assert {p.name for p in (hb.wurzel / "sub").glob("*.py")} == {"lib.py", "zweig_a.py", "zweig_b.py"}
    assert hb.commits["sub"] == sha and hb.zweige == (("sub", "feat/x"),) and hb.geholt is True
    assert hb.quelle == {"": "head", "sub": "zweig"}
    assert len(laufzeit.aufrufe) == 1  # genau dieser Zweig, als voller Ref-Name
    assert "refs/heads/feat/x:refs/remotes/origin/feat/x" in laufzeit.aufrufe[0]
    assert "main" not in laufzeit.aufrufe[0]


def test_ohne_einstellung_wie_bisher(repos):
    zweig_anlegen(repos)
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    assert hb.commits["sub"] == repos.sha_origin_main and hb.zweige == () and hb.quelle["sub"] == "hauptzweig"


@pytest.mark.parametrize("laufzeit", [subprocess.run, fetch_scheitert])
def test_fehlender_zweig_wirft_messbaumfehler(repos, laufzeit):
    hb = bereitstellen(repos.konfig, jetzt=JETZT)
    with pytest.raises(messbaum.MessbaumFehler) as fehler:
        bereitstellen(mit_zweigen(repos.konfig, sub="feat/gibt-es-nicht"), jetzt=JETZT, laufzeit=laufzeit)
    assert "sub" in fehler.value.grund and "feat/gibt-es-nicht" in fehler.value.grund
    assert _sha(hb.wurzel / "sub") == repos.sha_origin_main  # der Baum bleibt, wo er war


def test_eingestellter_zweig_ohne_gegenstelle_faellt_nicht_auf_head(repos):
    with pytest.raises(messbaum.MessbaumFehler, match="main"):  # aussen hat einen lokalen Zweig `main`, kein `origin`
        bereitstellen(repos.konfig, jetzt=JETZT, zweige={"": "main"})


@pytest.mark.parametrize("pfad", ["sbu", "sub/innen", "Sub"])
def test_unbekannter_repo_pfad_wirft_messbaumfehler(repos, pfad):
    laufzeit = Zaehler()
    with pytest.raises(messbaum.MessbaumFehler) as fehler:
        bereitstellen(repos.konfig, jetzt=JETZT, zweige={"sub": "main", pfad: "main"}, laufzeit=laufzeit)
    assert pfad in fehler.value.grund and laufzeit.aufrufe == []


def test_parameter_zweige_ersetzt_einstellung(repos):
    sha = zweig_anlegen(repos)
    konfig = mit_zweigen(repos.konfig, sub="feat/gibt-es-nicht")
    hb = bereitstellen(konfig, jetzt=JETZT, zweige={"sub": "feat/x"})
    assert hb.commits["sub"] == sha and hb.zweige == (("sub", "feat/x"),)
    hb = bereitstellen(konfig, jetzt=JETZT, zweige={})  # leer ersetzt auch
    assert hb.commits["sub"] == repos.sha_origin_main and hb.zweige == ()


def test_neu_eingestellter_zweig_wird_sofort_geholt(repos):
    """Der Abstand von 30 Minuten zaehlt je Zweig: ein gerade geholter Hauptzweig sagt nichts ueber `feat/x`."""
    bereitstellen(repos.konfig, jetzt=JETZT)
    sha = zweig_anlegen(repos)
    laufzeit = Zaehler()
    for minuten in (1, 5):
        hb = bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=minuten), zweige={"sub": "feat/x"},
                           laufzeit=laufzeit)
        assert hb.commits["sub"] == sha
    bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=6), laufzeit=laufzeit)
    assert len(laufzeit.aufrufe) == 1


def test_eingestellter_zweig_folgt_auch_umgeschriebener_geschichte(repos):
    zweig_anlegen(repos)
    bereitstellen(repos.konfig, jetzt=JETZT, zweige={"sub": "feat/x"})
    _git(repos.gegenstelle, "checkout", "-q", "-B", "feat/x", "main")
    neu = _commit(repos.gegenstelle, "anders.py", "N = 1\n")
    hb = bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=30), zweige={"sub": "feat/x"})
    assert hb.commits["sub"] == neu and hb.geholt is True


def test_eingestellter_zweig_holen_scheitert_nimmt_letzten_bekannten_stand(repos):
    sha = zweig_anlegen(repos)
    bereitstellen(repos.konfig, jetzt=JETZT, zweige={"sub": "feat/x"})
    hb = bereitstellen(repos.konfig, jetzt=JETZT + timedelta(minutes=30), zweige={"sub": "feat/x"},
                       laufzeit=fetch_scheitert)
    assert hb.commits["sub"] == sha and hb.geholt is False and hb.zweige == (("sub", "feat/x"),)


def test_eingestellter_zweig_laesst_den_echten_checkout_unberuehrt(repos):
    zweig_anlegen(repos)
    vorher = (_zustand(repos.aussen), _zustand(repos.sub))
    bereitstellen(repos.konfig, jetzt=JETZT, zweige={"sub": "feat/x"})
    assert (_zustand(repos.aussen), _zustand(repos.sub)) == vorher


# ---------- Umfang und Grenze des Holens (Schluss-Fix 4) ----------

@pytest.fixture
def viele(repos: Repos, tmp_path: Path) -> Repos:
    """Dazu `sub/innen` (im Space `a`), `fremd` (in keinem Space, auf einem Arbeitszweig einen Commit weiter als sein
    Hauptzweig) und eine Gegenstelle fuer `aussen`."""
    innen = _neu(tmp_path / "q_innen", "i.py", "I = 1\n")
    _git(repos.sub, "submodule", "add", "-q", str(innen), "innen")
    _git(repos.sub, "commit", "-q", "-m", "innen")
    fremd = _neu(tmp_path / "q_fremd", "f.py", "F = 1\n")
    _git(repos.aussen, "submodule", "add", "-q", str(fremd), "fremd")
    _git(repos.aussen, "commit", "-q", "-m", "fremd")
    _einrichten(repos.aussen / "fremd")
    _git(repos.aussen / "fremd", "checkout", "-q", "-b", "arbeit")
    _commit(repos.aussen / "fremd", "lokal.py", "L = 1\n")
    _git(tmp_path, "clone", "-q", "--bare", str(repos.aussen), str(tmp_path / "aussen.git"))
    _git(repos.aussen, "remote", "add", "origin", str(tmp_path / "aussen.git"))
    _git(repos.aussen, "fetch", "-q", "origin")
    for repo in (repos.aussen, repos.sub / "innen", repos.aussen / "fremd"):
        _git(repo, "remote", "set-head", "origin", "-a")
    return repos


def _repo_von(r: Repos, argv: list[str]) -> str:
    """Repo-relativer Pfad des Holbefehls ("" = aussen)."""
    rel = Path(argv[argv.index("-C") + 1]).resolve().relative_to(r.aussen.resolve()).as_posix()
    return "" if rel == "." else rel


def _stempel(r: Repos) -> dict[str, str]:
    wurzel = hauptbaum._wurzel(r.konfig)
    return hauptbaum._stempel_lesen(wurzel.with_name(f"{wurzel.name}.geholt.json"))


def test_geholt_werden_nur_aussen_und_die_repos_der_spaces(viele):
    laufzeit = Zaehler()
    hb = bereitstellen(viele.konfig, jetzt=JETZT, laufzeit=laufzeit)
    assert sorted(_repo_von(viele, a) for a in laufzeit.aufrufe) == ["", "sub", "sub/innen"]
    assert hb.quelle == dict.fromkeys(("", "sub", "sub/innen", "fremd"), "hauptzweig")


def test_nicht_geholtes_repo_steht_am_letzten_bekannten_hauptzweig(viele):
    """Der Arbeitszweig des Betreibers kommt nicht in den Baum, und ein neuer Stand der Gegenstelle wird nicht geholt."""
    fremd = viele.aussen / "fremd"
    bekannt = _sha(fremd, "origin/main")
    _commit(viele.aussen.parent / "q_fremd", "spaeter.py", "S = 1\n")
    laufzeit = Zaehler()
    hb = bereitstellen(viele.konfig, jetzt=JETZT, laufzeit=laufzeit)
    assert "fremd" not in [_repo_von(viele, a) for a in laufzeit.aufrufe] and "fremd" not in _stempel(viele)
    assert hb.commits["fremd"] == bekannt == _sha(fremd, "origin/main") != _sha(fremd)
    assert hb.quelle["fremd"] == "hauptzweig" and not (hb.wurzel / "fremd" / "lokal.py").exists()


def test_nicht_geholtes_repo_ohne_bekannten_hauptzweig_bleibt_am_head(viele):
    fremd = viele.aussen / "fremd"
    _git(fremd, "remote", "set-head", "origin", "-d")
    hb = bereitstellen(viele.konfig, jetzt=JETZT, laufzeit=Zaehler())
    assert (hb.quelle["fremd"], hb.commits["fremd"]) == ("head", _sha(fremd))


def test_eingestellter_zweig_wird_auch_ausserhalb_der_spaces_geholt(viele):
    laufzeit = Zaehler()
    hb = bereitstellen(viele.konfig, jetzt=JETZT, laufzeit=laufzeit, zweige={"fremd": "main"})
    assert sorted(_repo_von(viele, a) for a in laufzeit.aufrufe) == ["", "fremd", "sub", "sub/innen"]
    assert hb.quelle["fremd"] == "zweig"


def test_space_unterhalb_eines_repos_holt_dieses_repo(viele):
    """Der Parameter `spaces` ersetzt die Einstellung; ein unbekannter Name holt nichts."""
    konfig = dataclasses.replace(
        viele.konfig, spaces={"b": dataclasses.replace(viele.konfig.spaces["a"], wurzel="fremd/tief/unten")})
    laufzeit = Zaehler()
    bereitstellen(konfig, jetzt=JETZT, laufzeit=laufzeit, spaces=("b", "gibtsnicht"))
    assert sorted(_repo_von(viele, a) for a in laufzeit.aufrufe) == ["", "fremd"]


def test_zeitstempel_steht_gleich_nach_jedem_holen(viele):
    """Das erste Repo haengt bis zur Zeitgrenze, das zweite gelingt, beim dritten stirbt der Lauf: die beiden
    ersten kommen beim naechsten Mal nicht wieder dran."""
    geholt: list[str] = []

    def stirbt_beim_dritten(argv: list[str], **kw: Any) -> Any:
        geholt.append(_repo_von(viele, argv))
        if len(geholt) == 1:
            raise subprocess.TimeoutExpired(argv, 1)
        if len(geholt) == 3:
            raise KeyboardInterrupt
        return subprocess.run(argv, **kw)

    with pytest.raises(KeyboardInterrupt):
        bereitstellen(viele.konfig, jetzt=JETZT, laufzeit=stirbt_beim_dritten)
    assert set(_stempel(viele)) == set(geholt[:2])
    laufzeit = Zaehler()
    bereitstellen(viele.konfig, jetzt=JETZT + timedelta(minutes=5), laufzeit=laufzeit)
    assert [_repo_von(viele, a) for a in laufzeit.aufrufe] == geholt[2:]


def test_gesamtgrenze_des_holens_und_die_uebrigen_zuerst(viele):
    """Zwei stumme Gegenstellen brauchen die Grenze auf. Die zweite hatte nicht ihre volle Zeit und zaehlt deshalb nicht
    als Versuch; sie und das dritte Repo kommen im naechsten Aufruf zuerst, auch wenn wieder alle faellig sind."""
    assert hauptbaum.HOLEN_GESAMT_S == 150
    zeit, versucht = [0.0], []

    def stumm(argv: list[str], *, timeout: float, **_: Any) -> Any:
        versucht.append(_repo_von(viele, argv))
        zeit[0] += timeout
        raise subprocess.TimeoutExpired(argv, timeout)

    hb = bereitstellen(viele.konfig, jetzt=JETZT, laufzeit=stumm, uhr=lambda: zeit[0])
    assert zeit[0] == 150 and len(versucht) == 2 and hb.geholt is False
    assert hb.quelle["sub"] == "hauptzweig" and hb.commits["sub"] == viele.sha_origin_main  # letzter bekannter Stand
    assert set(_stempel(viele)) == {versucht[0]}
    laufzeit = Zaehler()
    hb = bereitstellen(viele.konfig, jetzt=JETZT + timedelta(minutes=31), laufzeit=laufzeit)
    reihe = [_repo_von(viele, a) for a in laufzeit.aufrufe]
    assert reihe[0] == versucht[1] and reihe[2] == versucht[0] and set(reihe) == {"", "sub", "sub/innen"}
    assert hb.geholt is True


@pytest.mark.parametrize("eingestellt", [False, True])
def test_zweigname_wird_beim_holen_nie_zur_option(eingestellt):
    """Der Name des Hauptzweigs kommt von der Gegenstelle (`origin/HEAD`): Beginnt er mit `-`, darf git ihn nicht als
    Option lesen (`--upload-pack=...` fuehrte ein Programm aus). Als voller Refspec ist er immer ein Zweig."""
    was = hauptbaum._hol_argumente("--upload-pack=boese", eingestellt=eingestellt)
    assert was[0].lstrip("+") == "refs/heads/--upload-pack=boese:refs/remotes/origin/--upload-pack=boese"
    assert all(a in ("--no-tags", "--force") for a in was[1:])
