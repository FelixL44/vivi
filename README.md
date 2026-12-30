<p align="center">
  <img src="docs/vivi.gif" alt="Vivi als Pixel-Figur" height="150" align="middle">
  &nbsp;&nbsp;&nbsp;&nbsp;
  <img src="docs/logo.png" alt="Vivi." height="90" align="middle">
</p>

<p align="center">
  <b>Frag deine Uni-Unterlagen. Mit Quelle für jede Antwort, lokal auf deinem Laptop.</b>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/Lizenz-MIT-7845CC" alt="Lizenz: MIT"></a>
  <img src="https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFelixL44%2Fvivi%2Fmain%2Fbackend%2Fpyproject.toml&query=%24.project.version&label=Version&color=7845CC" alt="Aktuelle Version">
  <img src="https://img.shields.io/badge/macOS%2014%2B%20%C2%B7%20Windows-1e1e1e" alt="macOS ab 14 und Windows">
</p>

<p align="center">
  <a href="https://felixlick.me/projects/vivi"><b>Herunterladen</b></a> ·
  <a href="ANLEITUNG.md">Anleitung</a> ·
  <a href="#datenschutz">Datenschutz</a> ·
  <a href="#entwicklung">Entwicklung</a>
</p>

<p align="center">
  <img src="docs/chat.png" alt="Chat in Vivi: Antwort auf „Was ist die Fremde Situation?“ mit Quelle auf Folie 4 der Vorlesung" width="850">
</p>

Vivi ordnet Vorlesungsfolien, Skripte und Paper nach Modulen, beantwortet Fragen dazu und hilft beim Lernen.
Jede Antwort zeigt ihre Quellen. Ein Klick öffnet die Datei an der passenden Seite oder Folie. Steht etwas nicht in den
Unterlagen, soll Vivi das sagen, statt zu raten.

Entstanden ist sie für eine Psychologie-Studentin, deren Uni nicht erlaubt, Skripte in beliebige KI-Dienste hochzuladen.

## Was Vivi kann

- **Fragen mit Quellen:** über alle Module, einen Ordner oder einzelne Dateien.
- **Fast alles einlesen:** PDF (auch gescannt), PowerPoint, Word, Excel, Bilder, Vorlesungsaufnahmen und YouTube-Untertitel.
- **Lernen:** Karteikarten, Glossar und „Frag mich ab“ mit Multiple Choice oder freier Antwort.
- **Mitschreiben:** Notizen direkt neben den Folien, danach durchsuchbar.
- **Notebooks:** Quellen, Notizen und Chats zu einem Thema, zum Beispiel für eine Hausarbeit.
- **Moodle:** neue Kursdateien per Klick ins richtige Modul holen.
- **Modell wählen:** lokal über [Ollama](https://ollama.com) oder, wenn du es freigibst, Claude, Gemini und ChatGPT.

<p align="center">
  <img src="docs/quiz.png" alt="„Frag mich ab“: Multiple-Choice-Frage aus den eigenen Unterlagen" width="700">
</p>

## Loslegen

1. Vivi von **[felixlick.me](https://felixlick.me/projects/vivi)** laden (Mac: `.dmg`, Windows: `Setup.exe`).
2. Öffnen. Vivi richtet sich ein und führt dich durch die Installation von Ollama und den Modellen.
3. Einen Ordner mit Unterlagen ins Fenster ziehen und fragen.

Du brauchst etwa 16 GB Arbeitsspeicher und rund 15 GB freien Platz. Auf Macs mit Apple-Chip antwortet das lokale Modell
meist in Sekunden, auf älteren Intel-Macs kann es ein bis zwei Minuten dauern. Der Windows-Installer ist nicht signiert,
Windows warnt deshalb beim ersten Start.

Alles Weitere steht in der [Anleitung](ANLEITUNG.md).

## Datenschutz

Dateien, Suche und Standardmodell bleiben auf deinem Laptop. Ins Internet geht nur, was du einschaltest oder anklickst:

| Funktion | Was gesendet wird | Wann |
|---|---|---|
| Claude, Gemini, ChatGPT | deine Frage, passende Ausschnitte aus **freigegebenen** Ordnern und Vivis Erinnerungen über dich (abschaltbar) | wenn du das Modell im Chat wählst |
| Internetsuche (Exa) | deine Frage, keine Unterlagen | wenn der Schalter an ist |
| Aufnahme über Groq | diese eine Aufnahme | nach Bestätigung pro Datei |
| YouTube, Moodle | Video-ID bzw. dein Moodle-Zugang an deine Uni | nach deinem Klick |
| Nutzungsstatistik (PostHog, EU) | Zahlen und feste Werte, nie Inhalte; nur Texte, die du selbst als Feedback schreibst | nur mit Zustimmung |
| Fehler oder Idee melden | dein Text, dein Name in Vivi, Bereich und Version, bei Fehlern die Eckdaten deines Laptops | wenn du auf „Senden“ klickst |
| Updates | Abfrage der neuesten Version | automatisch nur mit Zustimmung |

## Entwicklung

Python 3.12 mit FastAPI, SQLite, LanceDB und Docling, dazu React, TypeScript und Tailwind. Du brauchst
[uv](https://docs.astral.sh/uv/), Node.js und Ollama.

```bash
git clone https://github.com/FelixL44/vivi.git
cd vivi/frontend && npm install && npm run build
cd ../backend
uv run studirag --setup      # einmalig: Lesemodelle laden
uv run studirag              # starten, öffnet den Browser
uv run pytest -q             # alle Tests
```

Intern heißt das Paket noch `studirag`. Aufbau, Messungen und Entscheidungen stehen in [CLAUDE.md](CLAUDE.md).

**Mitmachen:** Fehler und Ideen gern direkt in der App („Fehler oder Idee melden“) oder als [Issue](https://github.com/FelixL44/vivi/issues). Änderungen kommen über einen
Pull Request und werden vor dem Zusammenführen geprüft. Bitte nur mit den Testdaten aus `testdata/` arbeiten, nie mit
echten Uni-Unterlagen.

## Lizenz

[MIT](LICENSE). Für mitgelieferte Teile anderer (pdf.js, Paper in den Testdaten) gelten deren eigene Lizenzen, siehe
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
