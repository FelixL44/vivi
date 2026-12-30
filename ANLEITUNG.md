# Anleitung für Vivi

Vivi ordnet deine Vorlesungsfolien, Skripte und Paper nach Modulen und beantwortet Fragen dazu. Jede Antwort zeigt,
auf welche Stelle in deinen Unterlagen sie sich stützt. Ein Klick darauf öffnet die Datei genau an dieser Seite.

**Deine Unterlagen bleiben auf deinem Laptop**, solange du nichts anderes einschaltest: Dateien, Suche und das
Standardmodell laufen nur hier. Was die freiwilligen Funktionen senden (Claude, Gemini, ChatGPT, Internetsuche, Groq, YouTube,
Moodle, Statistik, Updates), steht in der Tabelle unter [Datenschutz](README.md#datenschutz). Klär vorher, was deine Uni erlaubt.

---

## 1. Einmal einrichten (ca. 30–60 Minuten, braucht Internet)

**Mac mit der Datei „Vivi-….dmg“ (empfohlen)**

1. Doppelklick auf die heruntergeladene **Vivi-….dmg**. Zieh **Vivi.** auf **Programme**.
2. Öffne **Vivi.** in deinem Ordner „Programme“ (oder über Spotlight: ⌘ + Leertaste, „Vivi“).
3. Beim ersten Start richtet Vivi sich ein und zeigt dir den Fortschritt in einer Seite im Browser (5–15 Minuten,
   lädt etwa 3 GB). Danach öffnet sie sich von selbst und richtet den Rest mit dir ein, wie unten in Schritt 4.

Installiert wird nur in `~/Library/Application Support/Vivi`, deine Unterlagen liegen wie immer in `~/StudiRAG`.

**Mit dem ZIP-Ordner (Windows, ältere Testversionen)**

1. Leg den Ordner **Vivi** an einen festen Ort, z. B. in deinen Ordner „Dokumente“. Später nicht mehr verschieben.
2. Öffne den Ordner und klicke mit der **rechten Maustaste** auf **Einrichten.command** → **Öffnen** → **Öffnen**.
   - Kommt stattdessen die Meldung „kann nicht geöffnet werden“: Öffne **Systemeinstellungen → Datenschutz & Sicherheit**,
     scrolle nach unten und klicke bei „Einrichten.command“ auf **Dennoch öffnen**.
3. Es öffnet sich ein Fenster mit Text. Das ist normal: Vivi installiert dort ihre Programmteile (einige Minuten).
4. Danach öffnet sich Vivi von selbst, begrüßt dich und richtet den Rest mit dir ein: Sie zeigt dir, wo du **Ollama**
   herunterlädst (das Programm, in dem das Sprachmodell läuft), merkt von selbst, wenn es läuft, und lädt dann ihre
   Modelle (ca. 6 GB) mit Fortschrittsbalken. Zum Schluss zeigt sie dir in fünf
   kurzen Schritten, wo du was findest. Alles Weitere erklärt sie, wenn du es zum ersten Mal öffnest.

## 2. Vivi starten

- Doppelklick auf **Vivi.** (DMG-Version: im Ordner „Programme“, ZIP-Version: im Ordner Vivi). Es öffnet sich ein eigenes Fenster.
- **Tipp:** Zieh **Vivi.** aus dem Ordner in dein **Dock**. Dann startest du es wie jedes andere Programm.
- Ollama sollte laufen (Lama in der Menüleiste). Vivi versucht, es selbst zu starten.
- Beenden: einfach das Fenster schließen.

Lieber im Browser? Dann **start.command** doppelklicken. Das Terminal-Fenster dabei offen lassen.

## 3. So benutzt du Vivi

**Unterlagen ablegen (Bereich „Dateien“)**
- Links auf **Neues Modul**, z. B. „Entwicklungspsychologie“. Darin findest du schon die Ordner Vorlesungsfolien, Paper und Notizen.
- Dateien oder ganze Ordner aus dem Finder **ins Fenster ziehen**. Auf einen Ordner gezogen, landen sie direkt dort.
- Hast du schon einen fertigen Ordner pro Fach? Zieh ihn auf die **Modulliste links**, dann wird er ein neues Modul.
- Einzelne Dateien, bei denen du nicht weißt wohin: einfach auf die Modulliste oder auf **Eingang** ziehen. Sobald Vivi sie gelesen hat,
  schlägt er Modul und Ordner vor; ein Klick sortiert sie ein.
- Neue Dateien werden im Hintergrund gelesen. Unten links steht „Lese Dateien ein …“, bei den Dateien „wartet“ oder
  „wird gelesen“. Bei vielen oder langen Dateien kann das beim ersten Mal eine Weile dauern. Du kannst trotzdem weiterarbeiten.
- „nicht durchsuchbar“ heißt: Die Datei ist gespeichert, aber ihr Inhalt fließt nicht in die Antworten ein (z. B. SPSS-Dateien).

**Lernzusammenfassung aus einer Datei (Bereich „Dateien“)**
- Bei einer eingelesenen Datei die Aktionen mit der Maus oder Tastatur-Fokus einblenden und **Lernzusammenfassung erstellen** wählen.
  Vivi verarbeitet alle eingelesenen Textabschnitte der Datei. Bei langen Unterlagen kann das auf älteren Laptops lange dauern.
- Unter **Lernzusammenfassungen** siehst du den Fortschritt. **Entwurf prüfen** öffnet das Ergebnis mit Datei- und Seitenbelegen
  (bei Textdateien mit Abschnittsnamen). Vorschau ausschalten, um den Text zu bearbeiten.
- **Prüfe Aussagen und Quellen am Original.** Auch wenn alle Textabschnitte verarbeitet wurden, kann das Modell Inhalte auslassen,
  falsch zusammenfassen oder eine unpassende Quelle wählen. Die Zusammenfassung ersetzt die Unterlage nicht.
- Eindeutig als „References“, „Bibliography“ oder „Literaturverzeichnis“ gegliederte Teile werden als Literaturverzeichnis
  mit Quellenhinweis gekennzeichnet, statt aus Literaturtiteln Lerninhalte abzuleiten. Bei nicht erkannten Überschriften
  gilt diese Erkennung nicht; prüfe den Entwurf deshalb auch darauf.
- Namen wählen und **Als Notiz speichern**: Die geprüfte Fassung öffnet sich im Notiz-Editor. Erst mit **Fertig** wird sie
  für die Suche eingelesen. Der Entwurf und die Verknüpfung zur gespeicherten Notiz bleiben nach einem Neustart erhalten.

**Notebooks: ein Arbeitsplatz pro Thema**

- Links ein Modul wählen, dann **Notebooks → Neues Notebook**. Name und optional eine Beschreibung eingeben,
  zum Beispiel das Thema einer Hausarbeit. Ein Modul kann mehrere Notebooks enthalten.
- Unter **Quellen** Dateien hochladen oder hineinziehen, **Vorhandene** Dateien verknüpfen oder eine **Text**quelle einfügen.
  Neue Dateien liegen auch im Bereich „Dateien“ des Moduls. Eine vorhandene Quelle kann zu mehreren Notebooks gehören,
  ohne erneut kopiert zu werden.
- Die Häkchen bestimmen den Suchbereich des Notebook-Chats. Er verwendet nur eingeschlossene Quellen und eingelesene Notizen
  dieses Notebooks. Ändert sich die Auswahl, gilt das auch für den nächsten Beitrag in einem bestehenden Chat.
  Gelöschte oder in ein anderes Modul verschobene Quellen werden nicht durch andere Dateien ersetzt.
- **Neue Notiz** öffnet den bekannten Editor. **Als Notiz speichern** unter einer Notebook-Chat-Antwort legt die Notiz
  direkt in diesem Notebook an. Erst mit **Fertig** wird sie durchsuchbar.
- **Archivieren** blendet ein Notebook aus der aktiven Liste aus; unter **Archivierte Notebooks** lässt es sich wiederherstellen.
  **⋯ → Notebook löschen** löscht nach Bestätigung das Notebook und seine Chats. Alle Dateien und Notizen bleiben im Modul erhalten.

**YouTube als Quelle im Notebook**

- **YouTube** wählen, Video-Link und auf Wunsch einen Namen eingeben, dann **Importieren**.
  Erst dieser Klick verbindet Vivi mit YouTube, um vorhandene Untertitel abzurufen. Lokale Unterlagen, Notizen und Fragen
  werden dabei nicht gesendet. Ein geöffnetes Notebook lädt keinen YouTube-Player und keine Vorschaubilder.
- Vivi bevorzugt deutsche, danach englische Untertitel; sonst nutzt sie eine verfügbare Sprache. Der Text wird unverändert
  in seiner Sprache als lokale Markdown-Datei gespeichert, mit Zeitmarken je Minute. Der Chat antwortet weiterhin auf Deutsch.
- Ein bereits importiertes Video desselben Moduls wird verknüpft. Danach lassen sich seine gespeicherten Untertitel auch
  offline durchsuchen. **Auf YouTube öffnen** öffnet das Original erst auf deinen Klick.
- Es wird das **Transkript**, nicht die Videodatei oder deren Bilder importiert. Fehlende, private, gesperrte oder von YouTube
  blockierte Untertitel können nicht importiert werden; eine automatische Audio-Transkription gibt es in dieser Version nicht.
  Automatische Untertitel können falsch sein: wichtige Aussagen und Zeitstellen am Original prüfen.

**Fragen stellen (Bereich „Chat“)**
- Links ein Modul wählen oder **Alle Module**. Bei einem neuen Chat kannst du oben auch einen einzelnen Ordner wählen.
- Für eine bestimmte Auswahl: **Nur ausgewählte Dateien verwenden** anhaken und eine oder mehrere eingelesene Dateien wählen.
  Vivi sucht dann nur darin; die Auswahl bleibt mit dem Chat gespeichert und ist unter **Ausgewählte Dateien ansehen** sichtbar.
  Direkt bei einer Datei geht es auch über **⋯** → **Mit dieser Datei chatten**.
  Für eine andere Auswahl einen neuen Chat starten. Gelöschte oder aus dem gewählten Bereich verschobene Dateien werden nicht
  durch andere Quellen ersetzt; ist keine ausgewählte Datei mehr durchsuchbar, sagt Vivi das ausdrücklich.
- Frage eintippen, Enter drücken. Sofort erscheinen die Stellen, die Vivi gefunden hat: Du kannst schon darin lesen
  (Klick öffnet die Datei), während Vivi die Antwort schreibt. Die Antwort erscheint dann Wort für Wort.
- Du musst nicht warten: Andere Chats und Bereiche bleiben benutzbar, in der Chatliste steht „schreibt …“. Kommst du zurück,
  ist die Antwort da. Vivi muss dafür offen bleiben.
- **Stoppen**: Der runde Knopf zum Senden wird während der Antwort zum Stopp-Knopf. Vor dem ersten Wort kommt deine Frage
  zurück ins Eingabefeld, danach bleibt der Anfang mit „Abgebrochen“ stehen, und **Noch einmal fragen** fragt neu.
- Die kleinen Zahlen **[1]** und die Liste darunter sind die Quellen. Mit der Maus darüber siehst du einen Ausschnitt,
  ein Klick öffnet die Datei an der Stelle, und die Stelle ist gelb markiert (bei eingescannten PDFs nur die Seite).
- **Prüf wichtige Aussagen kurz an der Quelle nach.** Das Modell kann sich irren, die Quellen machen das schnell sichtbar.
- Steht etwas nicht in deinen Unterlagen, antwortet Vivi: „Dazu habe ich in deinen Unterlagen nichts gefunden.“
- Bricht das Modell wegen seines Ausgabelimits ab oder endet die Übertragung vom Modell zu früh, zeigt Vivi eine Warnung.
  Eine schon begonnene Antwort bleibt mit Abbruchhinweis und Quellen im Chat erhalten. Versuche eine kürzere Frage.
  Leere Antworten werden als Fehler gemeldet; unvollständige Modellausgaben für Karten, Glossar und Abfragen werden verworfen.
- **Als Notiz speichern** unter einer fertigen Antwort: Modul und Namen wählen. Frage, Antwort und Quellen landen als
  Markdown-Datei im Ordner „Notizen“, mit dem Hinweis „KI-generiert“. Die Notiz öffnet sich zum Prüfen und Bearbeiten;
  erst mit **Fertig** liest Vivi sie für die Suche und Lernfunktionen ein. Der ursprüngliche Chat bleibt erhalten.
- Auf älteren Laptops kann die erste Antwort eine Minute und länger dauern. **Schnell** (Schalter unter dem Eingabefeld):
  Vivi liest nur die 3 besten Stellen statt 5 und antwortet knapper. Das ist spürbar schneller, findet aber etwas
  seltener die richtige Stelle. Bei wichtigen Fragen ohne „Schnell“ nachfragen.
- **Kurz** (Schalter unter dem Eingabefeld): knappe Antworten, aber weiter aus den 5 besten Stellen. Gilt auch für
  Claude, Gemini und ChatGPT.
- **So soll Vivi antworten** (Einstellungen → Allgemein): eigener Wunsch für alle Chats, zum Beispiel „Gib mir am Ende
  eine Eselsbrücke“. Quellen bleiben immer. Das lokale Modell hält sich nicht an jeden Wunsch (Stichpunkte klappen selten).

**Suchen (Feld oben links)**
- Ein Wort oder eine Frage eintippen, Enter. Vivi zeigt die passenden Stellen aus allen Modulen, das Wort ist markiert.
- Ein Klick auf den Dateinamen öffnet die Datei an der Stelle. Gefunden wird auch, was nur sinngemäß passt
  (z. B. „object permanence“ zu „Objektpermanenz“).

**Lernen (Bereich „Lernen“)**

Links ein Modul wählen. Oben wählst du zwischen **Karteikarten**, **Frag mich ab** und **Glossar**.

*Karteikarten:* Jedes Modul hat seinen eigenen Karteikasten. Karten entstehen auf drei Wegen:
- **Aus Datei erstellen**: Vivi schlägt Karten aus einer Vorlesung oder einem Paper vor. Das läuft im Hintergrund und kann
  ein paar Minuten dauern. Die Vorschläge findest du dann unter **Vorschläge**: übernehmen, bearbeiten oder verwerfen.
  (Auch im Bereich „Dateien“ an jeder Datei: **⋯** → **Karteikarten erstellen**.)
- **Aus dem Chat oder der Abfrage**: **Als Karteikarte speichern**.
- **Selbst schreiben**: **Neue Karte**.

Unter **Üben** die Karte anklicken oder **Leertaste** drücken, dann dreht sie sich um. Danach **Kann ich gut** (Taste **2**),
**Kann ich weniger gut** (Taste **1**) oder **Karte löschen** (ohne Taste, mit **Rückgängig** holst du sie zurück). Was du weniger gut kannst,
kommt in jeder Runde zuerst dran. Bei „Frag mich ab“ mit Multiple Choice wählst du mit **A–D**.

Richtige Antworten klingen kurz, eine geschaffte Runde gibt eine kleine Fanfare mit Konfetti. Den Ton wählst oder
schaltest du unter **Einstellungen → Töne** aus.

*Frag mich ab:* Vivi stellt dir eine Frage zu einer zufälligen Stelle aus deinen Unterlagen. Bei **Multiple Choice** wählst du
eine von vier Antworten und siehst sofort, ob sie stimmt. Bei **Freie Antwort** antwortest du in eigenen Worten, Vivi sagt
**Richtig**, **Teilweise richtig** oder **Leider nicht richtig** (dauert auf älteren Laptops etwas). In beiden Fällen zeigt Vivi,
was in deinen Unterlagen steht, mit Quelle. Die nächste Frage bereitet Vivi schon vor, während du antwortest.
Ist eine Frage schief oder unverständlich, klick auf **Überspringen**: Sie zählt dann nicht mit.

**Mitschreiben in der Vorlesung (Bereich „Dateien“)**
- Im Modul auf **Mitschreiben**: Namen eingeben, auf Wunsch die Folien daneben wählen.
- Schreib einfach los. **Fett**: ⌘B oder Knopf **B**. **Überschrift** und **• Punkt** über die Knöpfe; Enter setzt eine
  Aufzählung fort, Enter auf einem leeren Punkt beendet sie. **Folie** fügt einen Verweis auf die gerade sichtbare Folie ein; in der Ansicht springt ein Klick darauf zur Folie.
  Unter dem Titel merkt sich Vivi, welche Folien dazugehören, und zeigt sie beim nächsten Öffnen wieder daneben.
- Klickst du hinaus, siehst du die Mitschrift schön dargestellt; ein Klick hinein, und du schreibst weiter.
- Vivi speichert von selbst. Mit **Fertig** liest sie die Mitschrift ein: danach kennt der Chat sie, und unter „Lernen“
  kannst du Karteikarten daraus erstellen. Die Mitschrift liegt als Datei im Ordner „Notizen“; **Bearbeiten** öffnet sie wieder.

*Glossar:* Fachbegriffe mit kurzer Erklärung und Quelle, alphabetisch. **Aus Datei sammeln** lässt Vivi die Begriffe einer
Datei heraussuchen, **Neuer Begriff** legt selbst einen an. Über das Suchfeld findest du einen Begriff schnell wieder.

Prüf, was Vivi vorschlägt, kurz nach: Das Modell kann sich irren, deshalb steht überall die Quelle dabei.

**Unterbrochene Aufträge:** Fortschritt und bereits gespeicherte Ergebnisse von Karteikarten, Glossar und Lernzusammenfassungen
bleiben nach dem Beenden erhalten. Beim nächsten Start zeigt Vivi den Auftrag als **unterbrochen**. **Erneut versuchen** setzt
nach dem letzten vollständig gespeicherten Teil fort; der gerade laufende Teil wird neu erzeugt. Das passiert erst nach deinem Klick.
Ist die Quelldatei inzwischen anders eingelesen oder in ein anderes Modul verschoben worden, starte dort einen neuen Auftrag.
Aufträge aus älteren App-Versionen konnten ihren Status noch nicht speichern; bereits erzeugte Karten und Begriffe bleiben erhalten.

**Hell oder dunkel:** Unter **Einstellungen → Allgemein**. Normalerweise ist Vivi hell; sie kann sich auch nach deinem Laptop richten.

**Name ändern oder Rundgang wiederholen:** Unter **Einstellungen → Allgemein**. Der Rundgang prüft auch noch einmal, ob Ollama
und alle Modelle da sind, und lädt fehlende nach.

Unterstützt werden PDF (auch eingescannt), PowerPoint, Word, Excel, Text, Markdown, HTML und Bilder (Fotos von Tafelbildern).
Alte Formate (.doc, .ppt, .xls) gehen nur, wenn [LibreOffice](https://de.libreoffice.org) installiert ist. Sonst die Datei in
Word oder PowerPoint öffnen und neu als .docx bzw. .pptx speichern.

## Datenschutz: anonyme Nutzungsstatistik

Beim Einrichten fragt Vivi, ob sie anonym mitzählen darf. **Standard ist aus**, ohne dein Ja wird nichts gezählt und nichts gesendet.
Mit deinem Ja schickt Vivi einmal am Tag eine Statistik an PostHog (Server in der EU):

- welche Bereiche du wie oft nutzt, wie lange Vivi offen ist
- Wartezeiten (z. B. bis zum ersten Wort einer Antwort) und Fehler, nur als Zahl oder fester Code
- 👍/👎 zu Antworten (nur die Kategorie, nicht die Antwort) und, wenn du magst, deine Antworten auf Vivi' Rückfragen
- Laptop: System, Arbeitsspeicher, welche Modelle

**Nie in der Statistik:** deine Unterlagen und Mitschriften, Datei- und Ordnernamen, deine Fragen und Vivi' Antworten, dein Name.
Das ist im Programm erzwungen: Vivi speichert nur Zahlen und Werte aus festen Listen und wirft alles andere weg. Einzige
Ausnahme ist der Text, den du selbst in Vivi' Rückfrage schreibst; darauf weist das Fenster hin.

Unter **Einstellungen → Datenschutz** schaltest du die Statistik an oder aus (aus löscht, was noch nicht gesendet ist) und
siehst unter „Was wird gesendet?“ jedes gezählte Ereignis.

**Updates (nur die Mac-App aus der DMG):** Vivi fragt beim ersten Start, ob sie nach Updates schauen darf. Mit deinem Ja fragt
sie höchstens einmal am Tag bei felixlick.me nach der neuesten Versionsnummer, ohne Kennung und ohne etwas von dir. Gibt es eine
neue Version, zeigt Vivi einen Hinweis; aktualisiert wird erst, wenn du „Jetzt aktualisieren“ klickst. Startet die neue Version
nicht, kehrt Vivi von selbst zur bisherigen zurück. Ändern unter **Einstellungen → Updates**.

## 4. Deine Daten sichern

Alles liegt im Ordner **StudiRAG** (der ursprüngliche Projektname) in deinem Benutzerordner (im Finder: Gehe zu → Benutzerordner). Darin:
- **Module**: deine Dateien, ganz normal in Ordnern. Die kannst du auch ohne die App öffnen.
- **.studirag** (versteckt): Suchindex und Chatverläufe.

**Sichern = den ganzen Ordner StudiRAG kopieren**, z. B. mit Time Machine oder auf einen USB-Stick.
Dateien, die du in der App löschst, landen im Papierkorb und lassen sich dort wiederherstellen.

## 5. Wenn etwas nicht klappt

**Schreib es auf:** Unten links steht **Fehler oder Idee melden**. Dein Text geht an den Entwickler, zusammen mit deinem Namen,
dem Bereich, in dem du gerade bist, und der Version; bei Fehlern auch mit den Eckdaten deines Laptops. Aus deinen Unterlagen geht
nichts mit, schreib deshalb auch nichts daraus hinein. Ohne Internet merkt sich Vivi die Meldung und schickt sie beim nächsten
Öffnen.

| Was du siehst | Was hilft |
|---|---|
| Gelber Hinweis „Ollama ist nicht erreichbar“ | Ollama aus dem Programme-Ordner starten. Der Knopf **Prüfen** im Hinweis zeigt, was sonst noch fehlt. |
| „Das Modell … fehlt“ | Kurz warten: Vivi lädt es von selbst, sobald Ollama läuft (Fortschritt unten links). Klappt das nicht, ein anderes Modell wählen oder das Programm **Terminal** öffnen, den angezeigten Befehl (z. B. `ollama pull qwen2.5:7b`) eintippen, Enter. |
| Eine Datei zeigt „Fehler“ | Die Meldung darunter erklärt den Grund. Bei Bedarf mit der Maus über die Datei → **Erneut versuchen**. |
| Vivi findet nichts, obwohl es in deinen Unterlagen steht | Schau unter „Dateien“, ob dort „wartet“ steht. Dann ist die Datei noch nicht gelesen: Vivi offen lassen, bis unten links „Alle Dateien durchsuchbar ✓“ steht. |
| Antworten sind sehr langsam | Unter **Einstellungen** ein kleineres Chat-Modell wählen oder im Chat **Schnell** einschalten. |
| Dateien im Finder geändert, App zeigt alten Stand | Im Bereich „Dateien“ oben rechts **⋯** → **Neu einlesen**. |
| Gelber Hinweis „Die gespeicherte Modell-Adresse wurde blockiert“ | Eine alte Einstellung zeigt auf einen fremden Server. Vivi verwendet diese Adresse nicht. Unter Einstellungen die Ollama-Adresse auf `http://127.0.0.1:11434` korrigieren; für LM Studio eine lokale Server-Adresse wie `http://127.0.0.1:1234/v1` verwenden. |

Wenn gar nichts geht: In `~/Library/Logs/Vivi.log` steht, was beim Start passiert ist. Unter **Einstellungen → Allgemein → Protokoll** kannst du das kopieren und weitergeben. Es enthält Datei- und Ordnernamen, Vivi verschickt es nie selbst.

**Wie schnell ist mein Laptop?** Doppelklick auf **Tempotest.command** (dauert 5–30 Minuten, lädt einmalig ein kleines
Vergleichsmodell, ca. 2 GB). Am Ende steht eine Zeile, die mit `TEMPOTEST` beginnt. Die enthält nur Messwerte, keine Unterlagen, und
hilft bei der Wahl des passenden Modells.

---

<details>
<summary>Windows</summary>

1. Doppelklick auf **Einrichten.bat** (installiert uv und die Programmbibliotheken). Warnt Windows („Der Computer wurde
   durch Windows geschützt“): **Weitere Informationen → Trotzdem ausführen**.
2. Vivi öffnet sich danach im Browser und richtet Ollama und die Modelle mit dir ein.
3. Später starten mit Doppelklick auf **start.bat**. Das schwarze Fenster offen lassen.

Unter Windows bisher nicht getestet. Falls die Einrichtung hängt: im Ordner `backend` eine Eingabeaufforderung öffnen,
`set PYTHONPATH=%CD%`, `uv sync --frozen --no-dev`, dann `uv run studirag --setup`.

</details>

Für Entwickler: Aufbau, Entscheidungen und Befehle stehen in [CLAUDE.md](CLAUDE.md).
