# Externe Referenzen und Lizenzen

Der Notebook-Arbeitsablauf orientiert sich an [Open Notebook](https://github.com/lfnovo/open-notebook),
Referenzversion 1.15.1: Notebooks bündeln verknüpfte Quellen, eigene Notizen und Chats.
Die Umsetzung verwendet die vorhandene Ablage, SQLite-Datenbank, Suche und Oberfläche von Vivi.

Open Notebook steht unter folgender Lizenz:

```text
MIT License
Copyright (c) 2024 Luis Novo
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

Der YouTube-Untertitelabruf verwendet [youtube-transcript-api](https://github.com/jdepoix/youtube-transcript-api),
ebenfalls unter MIT. Die Lizenz wird mit dem installierten Paket mitgeliefert.

## Mitgelieferte Teile unter eigener Lizenz

Die MIT-Lizenz dieses Projekts gilt für diese Teile nicht:

- `frontend/public/pdfjs/`: [pdf.js](https://github.com/mozilla/pdf.js) von Mozilla, Apache License 2.0; Schriften und
  weitere Bestandteile siehe die `LICENSE`-Dateien in diesem Ordner.
- Vier Paper aus PLOS ONE unter `testdata/`: CC BY 4.0, Nachweise in [testdata/QUELLEN.md](testdata/QUELLEN.md).

`backend/studirag/moodle.py` ist angepasst aus dem Moodle-MCP von [EmreAI](https://github.com/EmreAI/claude-mcp),
mit Einverständnis von EmreAI hier unter MIT veröffentlicht.
