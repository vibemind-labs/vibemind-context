# Selbstbild Stufe 7 – Selbstdoku, Stufe 1 (Aufbau-Schritt)

Der Aufbau-Schritt beschreibt jede Code-Datei eines Space mit einem Satz und fasst die Sätze je Bereich, Space und System zusammen. Diagramme und Listen rechnet er aus einer Karte (Graph), die am selben Stand gebaut wird wie die Texte. Die fertigen Seiten übergibt er dem Notizen-Schreiber des Doku-Loops.

- **Plan:** `Vibemind_V1/docs/superpowers/plans/2026-12-27-selbstdoku-stufe1-pilot.md`
- **Spec:** `Vibemind_V1/docs/superpowers/specs/2026-12-27-selbstdoku-differential-design.md`
- **Code:** `src/selbstbild/doku/aufbau/`

## Ablauf

Der Schritt läuft am Ende jedes Ticks, unter derselben Sperre (`tick.lock`), auch wenn der Tick selbst nichts zu tun hatte. Bei `tick --ohne-llm`, bei `tick --trocken` und bei belegter Sperre läuft er nicht.

1. Prüfen, ob im äußeren Repo geschrieben werden darf: richtiger Zweig, keine laufende Git-Operation, keine fremde Änderung an den Stand-Dateien.
2. Den Hauptbaum bereitstellen: eine eigene Arbeitskopie am Bezugszweig jedes Repos. Geholt wird je Zweig höchstens alle 30 Minuten, und nur für das äußere Repo, die Repos der gewählten Spaces und die in `zweige` genannten. Alle übrigen stehen am Hauptzweig, wie ihr Checkout ihn zuletzt kannte. Ein Schritt holt zusammen höchstens 150 Sekunden; was übrig bleibt, behält den letzten bekannten Stand und kommt beim nächsten Mal zuerst.
3. Früh enden, wenn sich seit dem letzten Schritt nichts geändert hat und keine Arbeit übrig ist.
4. Die Dateien mit dem Stand vergleichen. Neue und geänderte Dateien werden `offen`, verschwundene entfernt.
5. Die Karte laden oder neu bauen.
6. Offene Dateien beschreiben, geänderte zuerst. Danach die fälligen Stufen schreiben: Bereich, Space, System.
7. Die geänderten Stand-Dateien im äußeren Repo committen (`docs(selbstdoku): … Dateien beschrieben, … offen`).
8. Die Seiten aus dem Stand bauen und lokal ablegen. Der nächste Notizen-Lauf eines Ticks schreibt sie in den Notizordner. Scheitert das Ablegen, bleibt der Commit gültig, und der nächste Schritt holt es ohne Modellaufruf nach.

**Kosten:** ein Modellaufruf je neuer oder geänderter Datei und einer je Stufe, bei der sich die Kurzfassungen ihrer Kinder geändert haben. Eine ungültige Antwort kostet einen weiteren Versuch. Ein Inhalt, der schon einmal beschrieben wurde, kommt aus dem Antwort-Speicher und kostet nichts.

**Wann das Modell gerufen wird:**

- Neue Dateien (Erstlauf) nur im Zeitfenster und nur, solange mehr als `reserve` Aufrufe des Tages übrig sind.
- Geänderte Dateien und fällige Stufen zu jeder Tageszeit.
- Eine Stufe wartet, bis darunter nichts mehr offen ist. Zurückgestelltes und Ruhendes hält sie nicht auf.
- Nach 240 Sekunden beginnt ein Schritt keine neue Datei oder Stufe mehr. Ein laufender Aufruf wird nach 180 Sekunden samt den Prozessen beendet, die er gestartet hat; das dauert höchstens 8 Sekunden länger. Ist der direkte Prozess dann schon beendet, lässt sich ein von ihm gestarteter Prozess nicht mehr finden: Er wird aufgegeben und kann weiterlaufen, der Schritt geht trotzdem weiter.
- Nur, wenn sich die Antwort merken lässt: Vor dem ersten Aufruf prüft der Schritt, ob Antwort-Speicher und Störungs-Datei schreibbar sind.

**Nicht beschrieben** werden Dateien mit einem dieser Gründe: `test`, `erzeugt`, `leer`, `daten`, `zu_gross` (ab 1 MB), `nicht_lesbar`, `geheimnis`. Sie stehen als `ausgenommen` im Stand.

## Befehle

Alle Befehle laufen in PowerShell im laufenden la_fungus-Arbeitsbaum mit dem Python seiner virtuellen Umgebung:

```powershell
cd C:\Users\User\ClaudeWork\wt-fungus-gate1
$env:PYTHONPATH="src"
.\.venv-selbstbild\Scripts\python -m selbstbild doku aufbau C:\Users\User\Desktop\Vibemind_V1 --status
```

Statt `--status` steht dort die gewünschte Option. Genau eine der drei Optionen ist Pflicht. Das Ergebnis steht als JSON auf stdout, Meldungen stehen auf stderr.

| Option | Was sie tut |
|---|---|
| `--status` | Zahlen je Space, Zurückgestelltes, Ruhendes, Pause, Budget heute, Stand des Hauptbaums. Liest nur, holt nichts, braucht keine Sperre. |
| `--einmal` | Ein Schritt mit den Einstellungen der Regeldatei. Ruft das Modell und committet. Braucht `aktiv: true` und die Sperre. |
| `--graph-messen` | Holt den Bezugszweig, baut die Karte frisch und misst Dauer und Speicher. Kein Modellaufruf, kein Commit. Braucht die Sperre, aber nicht `aktiv: true`. |

| Zusatz | Wirkung | Gilt für |
|---|---|---|
| `--spaces a,b` | ersetzt `doku.aufbau.spaces` | `--status`, `--graph-messen` |
| `--zweig REPO=ZWEIG` | ersetzt `doku.aufbau.zweige` ganz; wiederholbar; äußeres Repo: `=ZWEIG` | `--status`, `--graph-messen` |

Bei `--einmal` werden beide mit einem Hinweis übergangen.

| Exit | Bedeutung |
|---|---|
| 0 | fertig; bei `--einmal` auch nach einem Abbruch, der Grund steht im Feld `abbruch` |
| 1 | Fehler, z. B. Hauptbaum oder Karte bei `--graph-messen` gescheitert |
| 2 | falscher Aufruf oder Konfigfehler, Sperre belegt, `--einmal` bei `aktiv: false` |

`--status` zeigt je Space `gesamt`, `fertig`, `offen`, `ausgenommen`, `zurueckgestellt` und `abdeckung` (Anteil `fertig` an den nicht ausgenommenen Dateien). Dazu kommen `ruhend` (Dateien und Stufen, die nach wiederholter Störung 24 Stunden ruhen) und `gruende` (Grund und Anzahl der zurückgestellten Dateien).

- `zurueckgestellt` nennt die Summen für `dateien` und `stufen` und unter `kennungen` höchstens 20 zurückgestellte Stufen beim Namen.
- `ruhend` neben `spaces` ist die Summe über alles, auch über die Stufe `system`, die zu keinem Space gehört.
- `pause_bis` ist das Ende der laufenden Pause oder `null`.
- `budget` ist `null`, wenn der Agent nicht eingetragen oder das Budget nicht lesbar ist.
- `stand` nennt je Repo den dokumentierten Stand. `Messbaum steht woanders` heißt: Der Hauptbaum steht noch nicht auf dem hier bekannten Stand des Zweigs.
- Ohne Hauptbaum zählt `--status` nur, was schon im Stand steht. Vor dem ersten Schritt legt ihn `--graph-messen` an.
- Welche Dateien ruhen, steht im Log des Loops und in der Störungs-Datei; welche zurückgestellt sind, in den Stand-Dateien und auf der Seite des Bereichs.

`--einmal` gibt aus: `beschrieben`, `aus_speicher`, `stufen`, `offen`, `abbruch`, `commit`, `aufrufe` (Modellaufrufe, auch gescheiterte), `abgelehnt` (Grund und Anzahl der bezahlten, aber unbrauchbaren Antworten) sowie `zurueckgestellt_dateien` und `zurueckgestellt_stufen` (Gesamtzahlen des Stands). Dieselben Zahlen stehen in der Abschlusszeile jedes Schritts im Log. Ein Schritt, der früh endet, schreibt keine.

## Einstellungen

Abschnitt `doku.aufbau` in `selbstbild.yaml`. Ein unbekannter Schlüssel oder ein falscher Wert ist ein Konfigfehler und hält den ganzen Doku-Loop an.

| Schlüssel | Vorgabe | Bedeutung |
|---|---|---|
| `aktiv` | `false` | schaltet den Schritt ein |
| `spaces` | leer | Spaces, die beschrieben werden, einer nach dem anderen in dieser Reihenfolge; jeder muss unter `doku.spaces` oder `wurzeln` stehen |
| `agent` | `doku-beschreiber` | Name des Agenten im Budget |
| `modell` | `haiku` | Modell für Dateien und Stufen |
| `von`, `bis` | `"22:00"`, `"00:00"` | Zeitfenster des Erstlaufs in Ortszeit, `bis` zählt nicht mehr dazu; Anführungszeichen sind Pflicht |
| `je_lauf` | `10` | höchstens so viele Modellaufrufe je Schritt außerhalb des Fensters |
| `je_lauf_fenster` | `20` | dasselbe im Fenster |
| `reserve` | `100` | so viele Aufrufe des Tages lässt der Erstlauf übrig (mindestens 1) |
| `endungen` | `.py .ts .tsx .js .sql .ps1 .sh` | Endungen der Code-Dateien; eine eigene Liste ersetzt die Vorgabe |
| `ausschluss` | `*seed*`, `*fixture*`, `*dump*`, `*beispiel-daten*` | Muster für Ordner- und Dateinamen unter der Space-Wurzel, Treffer sind `daten`; eine eigene Liste ersetzt die Vorgabe |
| `max_zeichen` | `24000` | bis hierhin geht der ganze Inhalt ans Modell; darüber nur die ersten 80 Zeilen und je Symbol drei Zeilen |
| `karte` | `hauptzweig` | `hauptzweig`: eigene Karte am Bezugszweig; `loop`: die vorhandene Karte des Loops |
| `zweige` | leer | Bezugszweig je Repo, siehe nächster Abschnitt |
| `wurzeln` | leer | Name und Pfad weiterer Spaces, z. B. `beispiel: spaces/beispiel`. Nur dieser Schritt kennt sie. Ein Space unter `doku.spaces` geht dagegen auch in KETTEN.md und die Prüfungen des Loops ein und kostet dort eigene Aufrufe |
| `ausschluss_pfade` | leer | Ordner, die nur dieser Schritt auslässt, z. B. eingebetteter Fremdcode; sie stehen auf der Zustandsseite |

`doku.ausschluss_namen` und `doku.ausschluss_pfade` gelten zusätzlich. Ordner, die sie nennen, betritt der Schritt nicht.

## Bezugszweig je Repo

Ohne Einstellung gilt je Repo der Hauptzweig der Gegenstelle (`origin/HEAD`), ohne diesen Zeiger der `HEAD` des Checkouts. Liegt die Arbeit eines Unter-Repos auf einem anderen Zweig, nennt ihn die Regeldatei unter `doku.aufbau.zweige`, z. B. `vibemind-os/spaces/beispiel: feat/x`. Der Schlüssel ist der Pfad relativ zum äußeren Repo, `""` steht für das äußere Repo selbst.

- Geholt und dokumentiert wird dann genau dieser Zweig. Die Seiten nennen als Stand `Zweig feat/x`, die Zustandsseite dazu den Commit.
- Es gibt keinen stillen Rückfall. Ist der Zweig nach dem Holen unbekannt oder der Pfad kein Repo der Struktur, bricht das Bereitstellen mit einer Meldung ab.
- Scheitert nur das Holen, gilt der letzte bekannte Stand des Zweigs, wie beim Hauptzweig.
- Zum Ausprobieren ersetzt `--zweig REPO=ZWEIG` die Einstellung für einen Aufruf von `--graph-messen` oder `--status`.

## Ablage

### Im äußeren Repo (committet)

| Datei | Inhalt | Löschen |
|---|---|---|
| `docs/selbstdoku/<space>.jsonl` | eine Zeile je Datei: Zustand, Fingerabdruck, Kurzfassung, Grund | nein; das ist der Stand |
| `docs/selbstdoku/_stufen.jsonl` | dasselbe je Bereich, Space und System | nein |

Eine Änderung von Hand muss committet sein, sonst endet jeder Schritt mit `stand_fremd`.

### Im Notizordner

`<rowboat_notizen>/Aufbau/VibeMind.md` ist die Einstiegsseite, darunter liegt eine Seite je Space und Bereich. Ein Bereich ab 60 Dateien bekommt zusätzlich eine Seite je Unterordner. Die Abdeckung und die Namen der zurückgestellten Stufen stehen auf der Seite `Zustand`. Eine von Hand geänderte Seite bleibt stehen und wird zum Prüfpunkt `notiz_von_hand`.

### Im lokalen Ordner des Loops

Das ist der Ordner, in dem `doku.marker` liegt. `<repo>` und `<hash>` sind kurze Hashes. Gelöscht wird nur zwischen zwei Ticks.

| Name | Was es ist | Löschen |
|---|---|---|
| `aufbau-antworten.jsonl` | Antwort-Speicher: jede angenommene Antwort, auch die Absätze aller Stufen | nein; Stufen und zurückgenommene Änderungen kosten sonst neue Aufrufe |
| `aufbau-stand-<repo>.json` | Merker für das frühe Ende | ja; der nächste Schritt vergleicht alles neu |
| `aufbau-schreibt-<repo>.json` | Marke zwischen Schreiben und Commit, normalerweise nicht da | nein; mit ihr räumt der nächste Schritt nach einem Absturz auf |
| `aufbau-stoerungen-<repo>.json` | Störungen je Datei und Stufe, laufende Pause | ja; Pause und Ruhe enden sofort |
| `aufbau-karte-<hash>.json` | zuletzt gebaute Karte | ja; der nächste Schritt, der nicht früh endet, baut sie neu. Soll das sofort geschehen, auch `aufbau-stand-<repo>.json` löschen |
| `aufbau-seiten-<repo>-<inhalt>/` | abgelegte Seiten | ja; der nächste Schritt legt sie neu ab, die Seiten im Notizordner bleiben |
| `aufbau-seiten-<repo>.json` und `.kopie.json` | Zeiger auf die abgelegten Seiten und seine Kopie | ja; wie beim Ordner |
| `hauptbaum-<hash>/` | Arbeitskopien am Bezugszweig | ja; das nächste Auschecken dauert länger |
| `hauptbaum-<hash>.json` | Commits des Hauptbaums | ja; der nächste Schritt schreibt sie neu |
| `hauptbaum-<hash>.geholt.json` | Zeit des letzten Holens je Zweig | ja; der nächste Schritt holt sofort |
| `claude-anmeldung.json` | seit wann die Anmeldung der Claude-CLI fehlt, normalerweise nicht da | ja; der nächste gescheiterte Aufruf legt sie neu an |

Dem ganzen Loop gehören `tick.lock`, `messbaum-hooks-leer/` (muss leer bleiben), `pruefliste-<repo>.json` und `notizen-<repo>.json`. Diese Dateien nicht löschen.

Neben `notizen-<repo>.json` liegt `notizen-<repo>.rowboat.json`. Mit ihr erkennt der Loop eine Notiz wieder, die der Editor von Rowboat beim Speichern umgeschrieben hat (Links mit `.md`, Kommentarzeilen weg, Tabellen neu gesetzt). Sie darf gelöscht werden: dann gilt wieder nur der strenge Vergleich, bis der nächste volle Tick sie neu füllt. Notizen, die in dieser Zeit in Rowboats Schreibweise vorliegen, gelten dann als von Hand geändert.

## Abbruchgründe

Der Grund steht im Log des Loops (`Abbruch: …` oder eine eigene Zeile `Aufbau: …`) und bei `--einmal` im Feld `abbruch`. Es zählt der erste Grund. Nach `budget`, `budget:…`, `aufruf:…`, `pause`, `zeit` und einem nicht schreibbaren `speicher` wird trotzdem committet, was fertig ist. Bei `seiten` ist der Commit schon geschehen.

| Grund | Bedeutung | Was zu tun ist |
|---|---|---|
| `kein_space` | `spaces` ist leer oder nennt keinen konfigurierten Space | `doku.aufbau.spaces` berichtigen |
| `kopf` | im äußeren Repo darf nicht committet werden; das Log nennt `falscher_zweig`, `kopf_detached`, `rebase_laeuft`, `merge_laeuft` oder `git_fehler:…` | auf den Zweig aus `doku.zweig` wechseln oder die Git-Operation beenden |
| `stand_fremd` | eine Stand-Datei hat eine nicht committete Änderung | Änderung committen oder verwerfen |
| `hauptbaum:zweige:kein_repo:<pfad>` | ein Pfad in `zweige` ist kein Repo der Struktur | Pfad berichtigen, Unter-Repo auschecken |
| `hauptbaum:zweig_fehlt:<pfad>:<zweig>` | der eingestellte Zweig ist unbekannt | Zweig pushen oder Namen berichtigen; für ein sofortiges Holen `hauptbaum-<hash>.geholt.json` löschen |
| `hauptbaum:fremder_pfad:…`, `fremder_worktree:…`, `fremde_registrierung:…` | im Hauptbaum liegt etwas, das nicht vom Loop stammt, oder ein Pfad ist an einem Stand Ordner und am anderen Repo | genannten Pfad ansehen; siehe „Bekannte Grenzen“ |
| `hauptbaum:hooks_ordner_nicht_leer` | in `messbaum-hooks-leer/` liegt eine Datei | Datei prüfen und entfernen |
| `hauptbaum:pfad_im_repo`, `pfad_nicht_absolut` | `doku.marker` zeigt an einen falschen Ort | `doku.marker` berichtigen |
| `hauptbaum:<anderer Grund>` | git ist gescheitert (`timeout:git …`, `git:…`, `anlegen:…`, `auschecken:…`, `kein_head`) oder ein Dateifehler | Meldung im Log lesen; Platz auf der Platte, Pfadlänge und Repo prüfen; hilft das nicht, den Hauptbaum löschen |
| `budget` | der Budget-Wächter lehnt ab, meist ist die Tagesgrenze erreicht | nichts, am nächsten Tag geht es weiter; sonst Grenze oder Not-Aus prüfen |
| `budget:unbekannter_agent` | der Agent fehlt in `config/agent_budget.yaml` | Budget-Zeile eintragen |
| `budget:modul_fehlt`, `budget:nicht_lesbar` | der Budget-Wächter lässt sich nicht laden oder auslesen | `doku.budget_modul` und die Budget-Datei prüfen |
| `aufruf:timeout`, `aufruf:exit:<n>`, `aufruf:ungueltig` | das Modell-Werkzeug antwortet nicht, bricht ab oder liefert keine brauchbare Hülle | Anmeldung und Netz prüfen; danach versucht es der Schritt von selbst wieder |
| `aufruf:exit:<n>:anmeldung` | die Anmeldung der Claude-CLI ist weg. Das Log sagt es in jedem Lauf (`Anmeldung: …`), die Seite `Zustand` ganz oben | `claude auth login`; danach verschwindet der Hinweis von selbst, die laufende Pause wird noch abgewartet |
| `aufruf:nicht_gefunden`, `aufruf:oserror:<Typ>` | das Werkzeug fehlt oder startet nicht | `doku.claude_bin` prüfen |
| `aufruf:fehler:<Typ>` | unerwarteter Fehler rund um den Aufruf | Fehler im Code suchen |
| `speicher` | der Antwort-Speicher (`aufbau-antworten.jsonl`) oder die Störungs-Datei lässt sich nicht schreiben, oder der Speicher ist da, aber nicht lesbar; das Log nennt den Fehler. Es wird nichts mehr gekauft. Ist der Speicher nicht lesbar, bleiben auch die Seiten, wie sie sind | Platz, Rechte und Sperren im lokalen Ordner prüfen; die Datei nicht löschen. Danach geht es von selbst weiter, spätestens nach der Pause |
| `speicher_knapp` | die Karte muss neu gebaut werden, aber unter Windows sind weniger als 1800 MB Arbeitsspeicher frei | nichts, der nächste Schritt versucht es wieder; bleibt es dabei, Programme schließen |
| `pause` | nach einer Störung ruft der Schritt eine Zeit lang kein Modell | abwarten oder nach der Reparatur die Störungs-Datei löschen |
| `zeit` | die 240 Sekunden sind um | nichts, der nächste Schritt macht weiter |
| `seiten` | die Seiten ließen sich nicht bauen oder ablegen; der Stand ist committet | Zeile im Log lesen, Platz und Rechte im lokalen Ordner prüfen; der nächste Schritt holt die Seiten ohne Aufruf nach |
| `commit` | Schreiben oder Commit gescheitert; die Dateien stehen wieder auf dem committeten Inhalt | Zeile im Log lesen, Git-Haken und Sperren im äußeren Repo prüfen |
| `fehler:<Typ>` | unerwarteter Fehler | Zeile im Log lesen; bleibt es bei `fehler:OSError`, Platte und Rechte prüfen und so lange `aktiv: false` setzen, denn hier greift keine Pause |

Kein Abbruch und kein Fehler: Die Zahl der Aufrufe je Schritt ist erreicht, das Fenster ist zu oder nur noch die Reserve ist übrig. `offen` ist dann größer als 0 und `abbruch` leer.

## Störungen und Fehlversuche

- **Störung des Werkzeugs** (`aufruf:…`): zählt nicht gegen die Datei oder Stufe. Der Schritt ruft das Modell danach nicht mehr.
- **Ruhe je Datei oder Stufe:** Nach der ersten Störung kommt sie zuletzt an die Reihe. Ab der zweiten in Folge ruht sie 24 Stunden und wird dann einmal neu versucht.
- **Pause für alle:** Nach einem Schritt, in dem ein Aufruf, das Merken einer Antwort, der Commit oder das Ablegen der Seiten scheitert, folgen 10 Minuten ohne Modellaufruf, beim nächsten Mal 20, dann 40, dann je 60. Ein gelungener Aufruf beendet die Folge, nach einem gescheiterten Commit auch ein gelungener Commit, nach gescheiterten Seiten auch ein gelungenes Ablegen. Antworten aus dem Speicher werden weiter verwendet.
- **Antwort nicht gemerkt:** Sie gilt in diesem Schritt. Der Satz einer Datei steht danach im Stand. Der Absatz einer Stufe steht nur im Antwort-Speicher und muss neu gekauft werden, höchstens einmal je Pause.
- **Ungültige Antwort** (`ungueltig:…`, `unsauber:…`): zählt als Fehlversuch. Ungültig ist auch ein Text mit Link, Wiki-Link oder dem Zeichen `<` (`markup`, `text_markup`), also auch ein Typname wie `Dict<K, V>`. Nach drei Fehlversuchen ist die Datei oder Stufe `zurueckgestellt`, bis sich ihr Inhalt ändert. Bei einer Stufe sind das die Kurzfassungen ihrer Kinder.
- **Von Hand neu versuchen:** die Zeile der Datei oder Stufe aus der Stand-Datei löschen und committen. Eine Datei gilt danach als neu und wartet auf das Fenster.
- `--status` zeigt Zahl und Gründe der zurückgestellten Dateien und die Namen der zurückgestellten Stufen. Den Grund je Datei nennt die Seite des Bereichs, den je Stufe das Feld `grund` in `_stufen.jsonl`.

## Messung: Karte am Bezugszweig

Befehl (Arbeitsordner und `PYTHONPATH` wie unter „Befehle“):

```powershell
.\.venv-selbstbild\Scripts\python -m selbstbild doku aufbau C:\Users\User\Desktop\Vibemind_V1 --graph-messen --spaces sales-claw --zweig REPO=ZWEIG
```

Der Befehl baut immer frisch und läuft unter der Sperre des Loops. Ist sie belegt, endet er mit Exit 2. `dauer_s` zählt nur den Bau samt Ablegen, nicht das Holen und Auschecken. `speicher_mb` ist die Spitze des ganzen Prozesses. Sind `fehlerpunkte` nicht 0, ist die Karte unvollständig: Einzelne Datensätze oder ganze Extraktoren sind gescheitert (Arten auf stderr). Fehlt ein ganzer Extraktor, taugt die Messung nicht für die Entscheidung.

| Stand | Dauer (s) | Speicher (MB) | Knoten | Kanten | Fehlerpunkte |
|---|---|---|---|---|---|
| 27.12.2026, echtes Repo, ein Space, Bezugszweig mit `--zweig` | 40,7 | 153,7 | 5070 | 8627 | 0 |

**Regel:** Über 120 s oder über 1024 MB gilt `karte: loop` (die vorhandene Karte des Loops, die Seiten nennen deren Stand), sonst `karte: hauptzweig`.

**Entscheidung:** `karte: hauptzweig`. Das ist die Vorgabe, der Schlüssel muss nicht gesetzt werden.

**Geltung:** Die Messung deckt einen Space ab. Kommen weitere Spaces dazu, muss sie wiederholt werden.

**Befund:** Eine erste Messung lief an einem fast leeren Baum. Der Hauptzweig des Pilot-Space enthält fast nichts, seine Arbeit liegt auf einem anderen Zweig. Deshalb gibt es `zweige`. Beim Ausrollen entscheidet der Betreiber: den Zweig einstellen oder die Arbeit in den Hauptzweig mergen.

## Trockenprobe

`--status` am echten Repo mit eingestelltem Bezugszweig, 27.12.2026:

| Dateien mit Code-Endung | zu beschreiben | ausgenommen | Abdeckung | Budget |
|---|---|---|---|---|
| 755 | 385 | 370 (366 Tests, 3 Daten, 1 erzeugt) | 0 % | kein Eintrag, die Zeile des Agenten fehlt noch |

Die Dateien liegen in 9 Bereichen. Das Repo des Betreibers blieb unverändert.

## Abnahme

Sechs Punkte aus Abschnitt 9 der Spec und einer zusätzlich. Die Ergebnisse trägt der Betreiber nach dem Erstlauf ein.

| Punkt | Prüfung | Ergebnis | Datum |
|---|---|---|---|
| 1 Vollständig | Der Erstlauf endet von selbst. Die Abdeckung ist 100 % der nicht ausgenommenen Code-Dateien (385 bei der Trockenprobe). Eine Datei, die `zurueckgestellt` ist, zählt gegen die 100 %. | | |
| 2 Ruhe | Ein zweiter Lauf ohne Code-Änderung: 0 Modellaufrufe, keine geänderte Seite, kein Commit. | | |
| 3 Differential | Eine Datei ändern und in den Bezugszweig bringen: Genau diese Datei wird neu beschrieben, höhere Stufen nur, wenn sich die `kurz` ihrer Kinder geändert hat. Den Commit zurücknehmen: kein Modellaufruf, der alte Text steht wieder da. Ein Commit nur auf einem Arbeitszweig: kein Modellaufruf, keine geänderte Seite. | | |
| 4 Handarbeit | Eine Seite in Rowboat von Hand ändern: Sie wird nicht überschrieben, der Prüfpunkt `notiz_von_hand` erscheint. | | |
| 5 Stichprobe | Der Betreiber prüft 20 Dateien: Mindestens 18 Beschreibungen stimmen. | | |
| 6 Diagramme | Die drei Diagramme (Bereich, Space, System) werden in Rowboat angezeigt. | | |
| 7 Geheimnisse (zusätzlich, nicht aus Abschnitt 9) | Keine Adresse, kein Rechnername, kein Schlüssel und keine Mail-Adresse in einer Seite oder Stand-Datei. Geheimnis- und Daten-Dateien sind mit Grund ausgenommen. | | |

## Ausrollen

Jeder Schritt braucht ein eigenes Ja des Betreibers. Die Reihenfolge ist wichtig: Der alte Code des Loops bricht am unbekannten Schlüssel `aufbau` ab.

**1. Mergen (Ja nötig).** Zweig `cc/selbstdoku-stufe1` pushen, PR gegen `main` von `la_fungus_search`, mergen.

**2. Budget-Zeile (Ja nötig).** Im äußeren Repo in `config/agent_budget.yaml` unter `agenten:`:

```yaml
doku-beschreiber: {bereich: betrieb, klasse: auftrag, modell: haiku, tagesgrenze: 600, wrapper: python}
```

**Erstlauf:** Der Pilot-Space hat 385 Dateien zu beschreiben. Dazu kommen etwa 11 Texte für 9 Bereiche, den Space und das System, zusammen rund 400 Aufrufe.

- Das Fenster von 22:00 bis 00:00 trägt höchstens etwa 480 Aufrufe: 20 je Schritt, ein Schritt alle 5 Minuten, wenn kein Tick ausfällt.
- `tagesgrenze: 600` minus `reserve: 100` lässt 500 Aufrufe für den Erstlauf.
- Ob der Erstlauf in einen Abend passt, ist eine Schätzung. Sie geht auf, wenn ein Aufruf im Mittel höchstens etwa 14 Sekunden dauert und kein Tick ausfällt: Nötig sind rund 17 Aufrufe in jedem der 24 Schritte, und nach 240 Sekunden beginnt ein Schritt nichts Neues mehr. Die Dauer eines Aufrufs ist nicht gemessen.
- Der Tick selbst, bis zu 240 Sekunden Aufrufe und der Commit können zusammen länger als 5 Minuten dauern. Der nächste Tick findet dann die Sperre belegt und fällt aus.
- Nach dem ersten Abend prüft der Betreiber im Log die Aufrufe je Schritt (`… Aufruf(e)` in der Abschlusszeile), die ausgefallenen Ticks (`laeuft_schon`) und mit `--status` die Zahl der zurückgestellten Dateien und Stufen samt Gründen.
- Dauern die Aufrufe länger, bleibt der Rest `offen` und geht im nächsten Fenster weiter. Es geht nichts verloren.
- Die Grenze von 600 reicht für diesen Space, der Spielraum ist klein (rund 400 von 500).
- Ein größerer Space braucht mehrere Abende oder für den Erstlauf eine höhere Grenze. Das entscheidet der Betreiber.
- Während des Erstlaufs committet jeder Schritt einmal (`docs(selbstdoku): …`). Das äußere Repo bekommt also einige Dutzend kleine Commits.

**3. Laufenden Arbeitsbaum umstellen (Ja nötig).** `wt-fungus-gate1` zwischen zwei Ticks auf den gemergten Stand bringen: Die Sperre `tick.lock` ist frei, dann `git pull --ff-only`. Danach einen Tick abwarten. Ohne den Block `aufbau` ist der Schritt aus, der Loop verhält sich wie vorher.

**4. Einstellungen eintragen und einschalten (Ja nötig).** Erst jetzt in `selbstbild.yaml` unter `doku:`:

```yaml
aufbau: {aktiv: false, spaces: [sales-claw], agent: doku-beschreiber, modell: haiku, von: "22:00", bis: "00:00", reserve: 100}
```

Soll ein anderer Zweig als der Hauptzweig gelten, kommt vor die schließende Klammer:

```yaml
, zweige: {pfad/zum/repo: name/des/zweigs}
```

Fehlt dieser Zweig, fällt der Schritt nicht auf den Hauptzweig zurück. Er endet mit `hauptbaum:zweig_fehlt:…`.

In `.gitattributes` des äußeren Repos:

```gitattributes
docs/selbstdoku/*.jsonl text eol=lf
```

Einen Tick zur Kontrolle abwarten. Dann `aktiv: true` setzen und committen. `karte` bleibt nach der Messung bei der Vorgabe. Am ersten Abend läuft der Erstlauf für sales-claw.

**5. Abnahme (Ja nötig).** Die Tabelle oben ausfüllen, samt Stichprobe von 20 Dateien durch den Betreiber.

## Rückweg

### Nur den Schritt abschalten

`aktiv: false` in der Regeldatei genügt, solange der neue Code läuft.

- Der nächste Notizen-Lauf entfernt die unveränderten Aufbau-Seiten aus dem Notizordner. Von Hand geänderte bleiben stehen. Ein Tick ohne Änderung macht keinen Notizen-Lauf, die Seiten können also noch etwas stehen bleiben.
- Die Stand-Dateien bleiben im Repo, die lokalen Dateien auch.
- Wieder einschalten bringt die Seiten ohne Modellaufruf zurück: Der Stand ist committet, Antworten und Seiten liegen lokal. Nur was sich inzwischen am Bezugszweig geändert hat, kostet Aufrufe.

### Den Code zurücknehmen

Die Reihenfolge ist wichtig. Der alte Code kennt den Schlüssel `aufbau` nicht: Steht der Block noch in der Regeldatei, hält er den ganzen Loop mit einem Konfigfehler an, auch bei `aktiv: false`.

1. In `selbstbild.yaml` den ganzen Block `aufbau` unter `doku:` entfernen und committen.
2. Einen Tick abwarten. Ohne den Block ist der Schritt aus, und ein Notizen-Lauf mit dem neuen Code kann die Aufbau-Seiten noch entfernen.
3. Erst dann `wt-fungus-gate1` zwischen zwei Ticks (die Sperre `tick.lock` ist frei) auf den alten Stand bringen.

Wieder nach vorn geht es wie beim Ausrollen: erst der Code, dann der Block.

## Bekannte Grenzen

- **Struktur der Unter-Repos:** Welche Unter-Repos es gibt, bestimmt der `HEAD` der Checkouts, nicht der Bezugszweig. Ein Repo, das nur am Bezugszweig dazukommt, bleibt ohne Meldung ein leerer Ordner. Eines, das dort entfernt wurde, wird weiter ausgecheckt. Ist ein Pfad am Bezugszweig ein Ordner mit Dateien und im Checkout ein Repo, endet der Schritt mit `hauptbaum:fremder_pfad:…`.
- **Karte und Dateien außerhalb:** Änderungen nur an Dienstlisten, Compose-Dateien oder SQL außerhalb der Space-Repos bauen die Karte nicht neu. Wer sie sofort braucht, löscht `aufbau-karte-<hash>.json` und `aufbau-stand-<repo>.json`.
- **Repos außerhalb der gewählten Spaces:** Der Schritt holt sie nicht. Sie stehen an ihrem letzten lokal bekannten Hauptzweig; die Karte kann dort zurückliegen, bis etwas anderes sie holt.
- **Gelöschter Zweig:** Ein auf `origin` gelöschter Zweig wird weiter benutzt, solange der Checkout ihn unter `refs/remotes/origin/` kennt.
- **Fehlender Zweig:** Er kann bis zu 30 Minuten lang ohne neues Holen gemeldet werden, auch wenn er inzwischen gepusht ist.
- **Entfernen-Sperre:** Fehlen mehr als 20 % der bisherigen Dateien eines Space, wird nichts entfernt und der Prüfpunkt `aufbau_viele_dateien_fehlen` erscheint. Die Sperre löst sich nicht von selbst. War die Löschung echt, in `docs/selbstdoku/<space>.jsonl` jede Zeile löschen, deren Pfad (`kennung`) es am Bezugszweig nicht mehr gibt, und die Datei auf dem Zweig des Loops committen. Das gilt auch, wenn die Wurzel eines Space verlegt wurde.
- **Aufrufe:** Erfasst werden nur Aufrufe in Python. Der Loop löst sie allein über den Namen auf; die Karte des Aufbau-Schritts behält davon nur, was die Importe der rufenden Datei belegen (`aufbau/belegt.py`). Wird ein Objekt nur übergeben und sein Modul nirgends importiert, fehlt der Pfeil. Der Graph des Loops (KETTEN.md, Judge) bleibt unverändert und enthält die unbelegten Aufrufe weiter.
- **Tabellen:** Gezeigt werden nur Tabellen, die eine SQL-Datei mit Schema anlegt. Zugriffe auf Tabellen ohne Schema im Namen oder mit eingesetztem Schema (`:"schema".name`, `%I.name`) fehlen.
- **Routen:** Erkannt werden Dekoratoren und Routenlisten (`Route("/x", f)` aus `….routing`). Ein Pfad, der erst zur Laufzeit entsteht, und Dienste auf `http.server` (`do_GET`) fehlen.
- **Neuere Python-Schreibweise:** Eine Datei, die das Python des Loops nicht lesen kann (unter 3.11 etwa `sales-mcp/ui.py` mit f-Strings nach PEP 701), fehlt in der Karte ganz. Ihre Seite nennt sie unter „Nicht lesbar für die Karte“. Unter 3.12 ist sie lesbar. Die Python-Version gehört zum Schlüssel der Karte; nach einem Wechsel baut der nächste Schritt sie neu.
- **Mehrfach vergebene Namen:** Der Loop löst einen Aufruf nur auf, wenn der Name im Space eindeutig ist. Heißen zwei Funktionen in verschiedenen Dateien gleich, fehlen die Aufrufe beider, auch die innerhalb derselben Datei.
- **Diagramm ohne Pfeile:** Es entfällt, an seiner Stelle steht ein Satz. Dateien ohne Code-Endung (etwa Markdown) werden nicht beschrieben, die Seite nennt ihre Zahl unter „Nicht erfasst“.
- **Neue Fassung der Seiten:** Ergeben dieselben Eingaben nach einer Code-Änderung andere Seiten, `SEITEN_FASSUNG` in `seiten.py` erhöhen, für die Karte `KARTEN_FASSUNG`. Sonst endet der Schritt früh, und die alten Seiten bleiben.
- **System-Diagramm:** Es zeigt heute keine Verbindungen, weil die Knoten der Ketten keinen Space tragen.
- **Space-Diagramm:** Ereignisse erscheinen nur, wenn eine Datei des Space als Beleg genannt ist. SQL-Funktionen fehlen.
- **Rechnername-Regel:** Sie lehnt auch Namen wie `threading.local` ab. Eine Datei, deren Beschreibung so etwas nennt, kann mit `unsauber:rechnername` zurückgestellt werden.
- **Gleicher Inhalt:** Dateien mit gleichem Inhalt teilen sich einen gespeicherten Satz.
- **Absätze der Stufen:** Der Absatz jeder Stufe liegt nur im lokalen Antwort-Speicher, im Repo steht nur ihre Kurzfassung. Geht der lokale Ordner verloren, werden die Absätze neu geschrieben, ein Aufruf je Stufe. Das gilt nicht für eine Stufe, die `zurueckgestellt` ist: Sie bleibt ohne Absatz, bis sich die Kurzfassung eines ihrer Kinder ändert. Die Sätze der Dateien sind committet und kosten nichts. Auch der letzte gute Absatz einer Stufe, deren Neuschreiben gescheitert ist, liegt nur dort.
- **Von Rowboat gespeicherte Seiten:** Speichert der Editor von Rowboat eine Seite, bleibt sie eine Seite des Loops, solange nur die Schreibweise anders ist. Geändert gilt sie, sobald Wörter, Links, Zahlen, Einrückung oder ein Code-Block anders sind oder ein HTML-Kommentar dazukommt. Wie Rowboat Tabellen mit `<br>` und maskierte Zeichen schreibt, ist nur aus dem Quelltext gelesen; weicht es ab, gilt die Seite als von Hand geändert, und der Prüfpunkt `notiz_von_hand` erscheint. Speichert ein offener Editor seinen alten Stand über eine eben aktualisierte Seite, gilt sie ebenfalls als von Hand geändert. Eine erzählte Seite (`Was ist VibeMind`, `Spaces/`, `Abläufe/`) bleibt nach dem Speichern in Rowboat unverändert liegen, bis sich ihre Grundlage ändert; so lange werden auch ihr Anhang und ihre Belege nicht aufgefrischt.
- **Verlorene Fehlversuche:** Kann ein Schritt nicht committen, gehen seine gezählten Fehlversuche verloren. Nach einem gescheiterten Commit begrenzt die Pause die Wiederholungen.
