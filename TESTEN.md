# Vivi. testen – Checkliste

Danke fürs Testen! Bitte einfach von oben nach unten durchgehen und notieren, was **nicht** klappt oder seltsam ist
(am besten mit Bildschirmfoto). Nimm eigene Dateien oder frei verfügbare Paper, z. B. von [psyarxiv.com](https://psyarxiv.com).

Notiere dir zuerst: **Rechner** (z. B. MacBook Air M2, 16 GB / Windows-Laptop mit …) und die **Uhrzeit**, wann du anfängst.

## 1. Einrichtung
- [ ] ZIP entpacken, Ordner **Vivi** z. B. in „Dokumente“ legen.
- [ ] Einrichtung wie in ANLEITUNG.md, Abschnitt 1 (Mac: **Einrichten.command**, Windows: **Einrichten.bat**).
- [ ] Öffnet sich Vivi danach von selbst? Fragt sie nach deinem Namen?
- [ ] Führt er dich verständlich durch Ollama und das Laden der Modelle? Merkt er von selbst, wenn Ollama läuft?
- [ ] Rundgang: Zeigt er bei jedem Schritt auf die richtige Stelle? Ist irgendwo etwas verdeckt oder unklar?
- [ ] Helfen dir die Tipps, die danach beim ersten Öffnen einer Ansicht erscheinen?
- [ ] Wie lange hat die ganze Einrichtung gedauert?
- [ ] Mac: Startet **Vivi.** später per Doppelklick in einem eigenen Fenster? Erscheint das Symbol im Dock?
- [ ] Windows: Öffnet **start.bat** den Browser mit Vivi?

## 2. Dateien
- [ ] Modul anlegen, eine PDF hineinziehen, einen ganzen Ordner hineinziehen.
- [ ] Einen ganzen Ordner auf die **Modulliste** links ziehen: wird er ein neues Modul?
- [ ] Zwei, drei einzelne Dateien auf die Modulliste ziehen: landen sie im **Eingang**, und passt der Vorschlag, wohin sie gehören?
- [ ] Unten links „Lese Dateien ein …“, danach „Alle Dateien durchsuchbar ✓“. Wie lange für wie viele Seiten?
- [ ] Datei anklicken: öffnet sie sich? Umbenennen, verschieben, löschen (landet im Papierkorb?).

## 2a. Notebooks

- [ ] In einem Testmodul **Notebooks → Neues Notebook**: Name und Beschreibung anlegen. Ein zweites Notebook im selben Modul anlegen.
- [ ] Datei hochladen, Datei hineinziehen und Textquelle einfügen. Erscheinen die Dateien auch im Modul unter „Dateien“, und werden sie eingelesen?
- [ ] **Vorhandene**: dieselbe eingelesene Testdatei in beiden Notebooks verknüpfen. Bleibt es auf der Platte bei einer Datei?
- [ ] Im Notebook-Chat nach einem Inhalt fragen. Quellenbeleg öffnen. Eine Quelle abwählen: Reagiert das Häkchen sofort, und verwendet die nächste Antwort diese Quelle nicht mehr?
- [ ] Alle Quellen/Notizen abwählen oder ein leeres Notebook öffnen. Sagt der Chat, dass im Notebook nichts durchsuchbar ist, statt aus anderen Moduldateien zu antworten?
- [ ] **Neue Notiz** und **Als Notiz speichern** unter einer Antwort ausprobieren. Landen beide im richtigen Notebook? Zwei gleich benannte Notizen in zwei Notebooks dürfen sich beim Bearbeiten nicht gegenseitig ändern.
- [ ] Eine Notebook-Notiz bearbeiten und **Fertig** klicken: Wird sie danach vom Notebook-Chat gefunden?
- [ ] Eine verknüpfte Testdatei umbenennen, in einen anderen Ordner desselben Moduls und dann in ein anderes Modul verschieben. Bleibt die Verknüpfung erhalten, und wird sie außerhalb des Moduls klar als ausgeschlossen angezeigt?
- [ ] Notebook archivieren und wiederherstellen; App neu starten: Sind Quellen, Notizen und Chats noch da?
- [ ] Eine Quelle aus dem Notebook entfernen: Bleibt die Datei im Modul und im anderen Notebook erhalten? Notebook löschen (**⋯**): Bleiben alle Dateien/Notizen im Modul erhalten, während nur dessen Chats verschwinden?
- [ ] **YouTube**: öffentlichen Video-Link mit verfügbaren Untertiteln importieren. Ist vorher klar, dass YouTube kontaktiert wird? Erscheinen Original-Link, Sprache, Hinweis auf automatische Untertitel und Zeitmarken in der lokalen Datei?
- [ ] Dasselbe Video im zweiten Notebook importieren: Wird die vorhandene Quelle wiederverwendet? App ohne Netz neu starten: Bleibt das gespeicherte Transkript durchsuchbar?
- [ ] Ungültigen Link und ein Video ohne abrufbare Untertitel probieren: verständliche Meldung, Eingaben noch vorhanden, keine leere Quelle angelegt?
- [ ] 900 Pixel breites Fenster und Dunkelmodus: Sind Quellen, Notizen, Chat-Auswahl und Eingabefeld erreichbar und lesbar?

## 3. Chat
- [ ] Eine Frage zu deinen Dateien: Stimmt die Antwort? Öffnet ein Klick auf eine Quelle die richtige Seite?
- [ ] Eine Frage, die nicht in den Dateien steht: Sagt Vivi, dass es nichts gefunden hat?
- [ ] Wie lange bis zum ersten Wort? Mit und ohne **Schnell**.
- [ ] Optional nur mit Testdateien: Während einer längeren Antwort Ollama beenden. Bleiben der empfangene Text und die Quellen mit einer verständlichen Abbruchwarnung erhalten, auch nach erneutem Öffnen des Chats? Ollama danach wieder starten.
- [ ] Unter einer fertigen Antwort **Als Notiz speichern**: Modul und Namen wählen. Steht im Namensfeld „Chatnotiz …“ statt einer Modulnummer?
- [ ] Öffnet sich die Notiz zum Bearbeiten? Sind Frage, Antwort, Formeln, Quellen mit Seiten/Folien und der Hinweis **KI-generiert** erhalten?
- [ ] Notiz prüfen, einen Satz ändern und **Fertig** klicken: Liegt die Markdown-Datei im gewählten Modul unter „Notizen“, und ist die ursprüngliche Chat-Antwort unverändert?
- [ ] Noch einmal **Als Notiz speichern**, aber im Modul- oder Namensdialog **Abbrechen**: Bleibt der Chat erhalten und wird keine weitere Notiz angelegt?
- [ ] Dieselbe Antwort in einem anderen Modul speichern, auch aus **Alle Module** heraus. Einen bereits vergebenen Notiznamen mit anderem Inhalt verwenden: Bleibt die ältere Notiz unverändert?

## 4. Suchen und Lernen
- [ ] Suchfeld oben links: Findet es die richtigen Stellen?
- [ ] Im Chat mit der Maus über **[1]**: erscheint ein Ausschnitt? Klick darauf: öffnet die Datei an der Stelle, und ist sie gelb markiert?
- [ ] **Lernen → Karteikarten**: „Aus Datei erstellen“, Vorschläge prüfen und übernehmen, eine Runde lernen.
- [ ] Beim Lernen nur mit der Tastatur: **Leertaste** dreht die Karte (schön animiert?), **1**/**2** bewertet. Am Ende Fanfare und Konfetti?
- [ ] **Einstellungen → Töne**: jeden Ton einmal anhören. Welcher gefällt? Ist er zu laut oder zu leise? Auf „Aus“: bleibt es still?
- [ ] **Lernen → Frag mich ab**, **Multiple Choice**: fünf Fragen. Sind sie sinnvoll, und ist genau eine Antwort richtig? **Überspringen**: Kommt eine neue Frage, ohne dass die alte mitzählt?
- [ ] **Frag mich ab**, **Freie Antwort**: drei Fragen beantworten (eine richtig, eine halb, eine falsch). Bewertet Vivi fair?
- [ ] **Lernen → Glossar**: „Aus Datei sammeln“. Sind die Begriffe und Erklärungen brauchbar?
- [ ] Nur mit Testdaten: Einen längeren Karten- oder Glossar-Auftrag starten, nach einem fertigen Teil die App beenden und neu öffnen. Stehen Auftrag, Fortschritt und bisherige Ergebnisse noch da? Startet das Modell erst nach **Erneut versuchen**, ohne die fertigen Teile zu wiederholen?
- [ ] **Dateien → Lernzusammenfassung erstellen** bei einer längeren Testdatei: Zählt der Fortschritt bis zum letzten Teil? Behandelt der Entwurf auch Themen vom Ende der Datei? Stimmen Seiten/Folien/Abschnitte der Belege und die Aussagen am Original?
- [ ] Vor dem Start nennt der Dialog die Anzahl der Teile und eine Dauer. Wie lange braucht **ein Teil** wirklich auf dem Intel-MacBook? (Zahl zurückmelden, die Schätzung wird danach angepasst.)
- [ ] Zusammenfassung von `Salti_2014_Dissonance_Memory.pdf`: Kommt die Diskussion von S. 7 vor (z. B. Gedächtnis/Wahl), statt dort nur „Literaturverzeichnis“ zu stehen?
- [ ] Laufenden Auftrag (Karten, Glossar oder Zusammenfassung) **Abbrechen**: Steht „Abgebrochen“ da, und setzt **Erneut versuchen** nach dem letzten fertigen Teil fort? **Ausblenden**: Verschwindet der Hinweis, und bleiben die Karten/Begriffe?
- [ ] KI-Notiz speichern (Chat oder Zusammenfassung), Vivi beenden, **ohne** „Fertig“ zu klicken, neu starten: Findet die Suche den Inhalt der Notiz nach dem Einlesen?
- [ ] Einen Zusammenfassungs-Auftrag unterbrechen und die App neu starten. **Erneut versuchen**: Bleiben fertige Teile erhalten, und erscheint am Ende ein vollständiger Entwurf?
- [ ] **Entwurf prüfen**: Vorschau ausschalten, Text und Namen bearbeiten. **Schließen** oder Escape: Wird vor dem Verwerfen dieser Änderungen gefragt? Ohne Änderungen schließen und erneut öffnen: Ist der ursprüngliche Entwurf noch da?
- [ ] **Als Notiz speichern**, Text im Notiz-Editor prüfen und **Fertig** klicken. App neu starten und bei der Zusammenfassung **Notiz öffnen**: Öffnet sich dieselbe Notiz, ohne zweite Datei? Wird sie erst nach **Fertig** durchsuchbar?
- [ ] Nur mit Testdaten: Nach einem abgebrochenen Auftrag die Quelldatei ändern und neu einlesen. Verhindert der alte Auftrag das Mischen der alten und neuen Inhalte mit einem verständlichen Hinweis? Ein neuer Auftrag soll funktionieren.
- [ ] Eine Frage eintippen, nicht abschicken. Kurz zu **Dateien** und zurück zum **Chat**: Steht der Text noch da, im selben Chat? Sind in **Dateien** aufgeklappte Ordner danach noch offen?
- [ ] Eine Statistik-Frage im Chat (z. B. „Wie berechnet man die Varianz?“): Sehen Formeln wie Formeln aus?
- [ ] **Dateien → Mitschreiben** mit Folien daneben: ein paar Stichpunkte, **fett**, eine Überschrift, **Folie**. Hinausklicken: sieht es gut aus? Klick auf „Folie …“: springen die Folien dorthin? **Fertig**: ist die Datei unter „Notizen“, und findet der Chat danach den Inhalt?

## 5. Rest
- [ ] **Einstellungen → Modelle → Status**: Was steht da?
- [ ] Nur mit Testdaten: Eine fremde Modell-Adresse wie `http://192.0.2.1:11434` eingeben und speichern. Wird sie mit einem verständlichen Hinweis abgelehnt, und bleibt die bisherige Einstellung erhalten? Danach eine lokale Adresse verwenden.
- [ ] Beim Einrichten: Fragt Vivi verständlich, ob sie anonym mitzählen darf? **Einstellungen → Datenschutz → Was wird gesendet?**: Steht dort irgendetwas, das nach deinen Unterlagen oder deinem Namen aussieht? (Sollte nie.)
- [ ] Unter einer Chat-Antwort 👍 oder 👎 (mit Grund) drücken: Kommt „Danke!“?
- [ ] **Einstellungen → Darstellung → Dunkel**: Ist alles gut lesbar?
- [ ] App schließen und neu starten: Ist alles noch da?
- [ ] Optional: **Tempotest.command** (Mac) und die Zeile mit `TEMPOTEST` notieren.

## Was du zurückmeldest
- Was nicht geklappt hat, mit Bildschirmfoto.
- Die gemessenen Zeiten (Einrichtung, Einlesen, erste Antwort).
- Mac: bei Problemen die Datei `~/Library/Logs/Vivi.log` (Finder → Gehe zu → Gehe zum Ordner …).
