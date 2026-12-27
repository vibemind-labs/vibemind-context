# Selbstbild Stufe 7 – Selbstdoku, Stufe 1 (Aufbau-Schritt)

Der Aufbau-Schritt beschreibt Dateien, Ordner und Spaces von unten nach oben, am Hauptzweig der Gegenstelle. Seine Diagramme und Listen kommen aus einer Karte (Graph), die am selben Stand gebaut wird wie die Texte. Dieses Dokument hält fest, was der Bau dieser Karte kostet und welche Karte deshalb gilt.

- **Plan:** `Vibemind_V1/docs/superpowers/plans/2026-12-27-selbstdoku-stufe1-pilot.md`
- **Spec:** `Vibemind_V1/docs/superpowers/specs/2026-12-27-selbstdoku-differential-design.md`

## Messung: Karte am Hauptzweig

Befehl: `python -m selbstbild doku aufbau <wurzel> --graph-messen --spaces sales-claw`

Der Befehl baut immer frisch und läuft unter der Sperre des Loops. Ist sie belegt, endet er mit Exit 2. `dauer_s` zählt nur den Bau samt Ablegen, nicht das Holen und Auschecken. `speicher_mb` ist die Spitze des ganzen Prozesses. Sind `fehlerpunkte` nicht 0, ist die Karte unvollständig: Einzelne Datensätze oder ganze Extraktoren sind gescheitert (Arten auf stderr). Fehlt ein ganzer Extraktor, taugt die Messung nicht für die Entscheidung.

| Stand | Dauer (s) | Speicher (MB) | Knoten | Kanten | Fehlerpunkte |
|---|---|---|---|---|---|
| | | | | | |

**Regel:** Über 120 s oder über 1024 MB gilt `karte: loop` (die vorhandene Karte des Loops, die Seiten nennen deren Stand), sonst `karte: hauptzweig`.

**Entscheidung:** offen, bis die Messwerte eingetragen sind.
