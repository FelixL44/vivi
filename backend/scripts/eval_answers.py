"""Misst die Antworten eines Chat-Modells auf den Testdaten: Belege, richtige Quelle, Deutsch, „nichts gefunden“, Tempo.

Aufruf (aus backend/):  uv run python scripts/eval_answers.py [--modell qwen2.5:7b] [--limit 10]
Jura (Testdaten vorher mit testdata/make_jura.py erzeugen, Index einmal mit eval_search.py --fresh neu aufbauen):
    uv run python scripts/eval_answers.py --modell felix-jura:7b --fragen ../testdata/questions_jura.json
Braucht Ollama mit bge-m3 und dem Chat-Modell. Nutzt den Index von eval_search.py (testdata/.eval/, wird beim ersten
Lauf angelegt) und ändert nur dessen Einstellungen, nie ~/StudiRAG. Jede Frage bekommt einen neuen Chat (keine Rückfragen).

Gedacht für den Vergleich Basismodell ↔ Fachmodell (Fine-Tune): erst mit qwen2.5:7b messen, dann mit felix-jura:7b.
Ein Fine-Tune darf die Regeln von Vivi nicht verlernen (Belege [n], Deutsch, „nichts gefunden“ statt raten).
Ergebnis je Frage: testdata/.eval/answers-<modell>-<fragenliste>.json
"""

import argparse
import json
import re
import statistics
import time
from pathlib import Path

from eval_search import TESTDATA, WORK, index_testdata
from fastapi.testclient import TestClient

from studirag.chat import NOTHING_FOUND
from studirag.main import create_app
from studirag.providers import FOREIGN_SCRIPT

GERMAN = {"der", "die", "das", "und", "ist", "nicht", "mit", "ein", "eine", "zu", "von", "den", "sich", "auf", "wird", "werden"}
ENGLISH = {"the", "and", "is", "of", "to", "that", "with", "are", "this", "be", "it", "was"}


def score(answer: str, sources: list[dict], file: str | None, pages: list[int] | None, paragraphs: list[str] | None = None) -> dict:
    """Bewertet eine Antwort. file=None heißt: steht nicht in den Unterlagen, richtig ist dann „nichts gefunden“.
    paragraphs (Jura): die Quelle muss einer dieser Paragraphen sein; ihr Label nennt die Überschrift „§ 573b …“."""
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", answer)})
    words = re.findall(r"[a-zäöüß]+", answer.lower())
    paragraph = lambda s: not paragraphs or any(f"„{p} " in s.get("label", "") for p in paragraphs)  # noqa: E731
    expected = lambda s: s["file"] == file and (not pages or s["page"] in pages) and paragraph(s)  # noqa: E731
    return {
        "nichts_gefunden": answer.startswith(NOTHING_FOUND),
        "belege": cited,
        "stelle_gefunden": file is not None and any(expected(s) for s in sources),  # Suche lieferte die richtige Stelle
        "richtig_belegt": file is not None and any(expected(s) for s in sources if s["n"] in cited),
        "deutsch": sum(w in GERMAN for w in words) >= sum(w in ENGLISH for w in words),
        "chinesisch": bool(FOREIGN_SCRIPT.search(answer)),
        "woerter": len(answer.split()),
        "interpretationen": answer.count("(Interpretation:"),  # eigene Deutung, als solche markiert (Antwortstil, FEL-158)
    }


def ask(client: TestClient, question: str, folder_id: int | None = None) -> dict:
    chat = client.post("/api/chats", json={"folder_id": folder_id}).json()
    sources, text, first, restart, error = [], "", None, False, None
    began = time.monotonic()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": question}) as r:
        for line in r.iter_lines():
            event = json.loads(line)
            if event["type"] == "sources":
                sources = event["sources"]
            elif event["type"] == "token":
                first = first or time.monotonic()
                text += event["text"]
            elif event["type"] == "restart":  # chinesische Schrift: Vivi fängt einmal neu an
                restart, text = True, ""
            elif event["type"] == "error":
                error = event["detail"]
    end = time.monotonic()
    return {
        "antwort": text.strip(), "quellen": [{k: s[k] for k in ("n", "file", "page", "label")} for s in sources],
        "ms_erstes_wort": round((first - began) * 1000) if first else None, "ms_gesamt": round((end - began) * 1000),
        "neustart": restart, "fehler": error,
    }  # fmt: skip


def summary(rows: list[dict]) -> str:
    known = [r for r in rows if r["file"] is not None]
    unknown = [r for r in rows if r["file"] is None]
    answered = [r for r in known if not r["nichts_gefunden"]]
    found = [r for r in known if r["stelle_gefunden"]]
    pct = lambda a, b: f"{a}/{b} = {a / b:.0%}" if b else "–"  # noqa: E731
    median = lambda key: statistics.median(r[key] for r in rows if r[key] is not None) / 1000  # noqa: E731
    return "\n".join([
        f"Fragen mit Antwort in den Unterlagen ({len(known)}):",
        f"  beantwortet (nicht „nichts gefunden“): {pct(len(answered), len(known))}",
        f"  mit Beleg [n]:                          {pct(sum(bool(r['belege']) for r in answered), len(answered))}",
        f"  richtige Stelle belegt:                 {pct(sum(r['richtig_belegt'] for r in found), len(found))}"
        f"  (von {len(found)}, bei denen die Suche sie lieferte)",
        f"Fragen ohne Antwort in den Unterlagen ({len(unknown)}):",
        f"  richtig „nichts gefunden“:              {pct(sum(r['nichts_gefunden'] for r in unknown), len(unknown))}",
        "Stil (beantwortete Fragen):",
        f"  Wörter Median / Max:                    {statistics.median(r['woerter'] for r in answered) if answered else 0:.0f} / "
        f"{max((r['woerter'] for r in answered), default=0)}",
        f"  mit „(Interpretation: …)“:              {pct(sum(r['interpretationen'] > 0 for r in answered), len(answered))}",
        "Alle:",
        f"  Deutsch:                                {pct(sum(r['deutsch'] for r in rows), len(rows))}",
        f"  chinesische Zeichen / Neustarts:        {sum(r['chinesisch'] for r in rows)} / {sum(r['neustart'] for r in rows)}",
        f"  Fehler:                                 {sum(bool(r['fehler']) for r in rows)}",
        f"  Median erstes Wort / gesamt:            {median('ms_erstes_wort'):.1f} s / {median('ms_gesamt'):.1f} s",
    ])  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modell", default="qwen2.5:7b", help="Chat-Modell in Ollama, z. B. felix-jura:7b")
    parser.add_argument("--fragen", type=Path, default=TESTDATA / "questions.json", help="Fragen mit Antwort (file/pages)")
    parser.add_argument("--ohne", type=Path, default=TESTDATA / "questions_none.json", help="Fragen ohne Antwort")
    parser.add_argument("--limit", type=int, help="nur die ersten n Fragen jeder Liste (schneller Probelauf)")
    parser.add_argument("--modul", help="Chats in diesem Modul (wie bei ihr), statt über alle Module")
    parser.add_argument("--fach", help="Fachpaket für das Modul, z. B. jura (ohne: Modul ohne Fach)")
    parser.add_argument("--kurz", action="store_true", help="mit dem Schalter „Kurz“ messen (Ergebnis mit --tag getrennt ablegen)")
    parser.add_argument("--tag", help="Zusatz im Dateinamen, z. B. prompt-alt (sonst überschreibt der nächste Lauf)")
    parser.add_argument("-v", "--verbose", action="store_true", help="jede Antwort zeigen")
    args = parser.parse_args()

    questions = json.loads(args.fragen.read_text())[: args.limit]
    questions += [{"question": q, "file": None, "pages": None} for q in json.loads(args.ohne.read_text())[: args.limit]]

    app = create_app(WORK, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1", headers={"X-Studirag": "1", "X-Felix-Token": app.state.session_token}) as client:
        if not client.get("/api/tree").json()["files"]:
            index_testdata(client)
        client.put("/api/settings", json={"chat_model": args.modell, "fast_mode": False, "short_answers": args.kurz}).raise_for_status()
        module = None
        if args.modul:
            module = next(f["id"] for f in client.get("/api/tree").json()["folders"] if f["parent_id"] is None and f["name"] == args.modul)
            client.patch(f"/api/folders/{module}", json={"fach": args.fach, "chat_model": args.modell}).raise_for_status()
            client.app.state.indexer.drain()  # falls das Fachpaket neue Gesetzestexte ins Modul gelegt hat
        if problem := client.get("/api/status").json()["problem"]:
            raise SystemExit(problem)
        print(f"Modell {args.modell}: lade vor …")
        ask(client, "Was ist Konformität?")  # erste Antwort lädt das Modell; zählt nicht mit

        rows = []
        for i, q in enumerate(questions, 1):
            result = ask(client, q["question"], module)
            rows.append({**q, **result, **score(result["antwort"], result["quellen"], q["file"], q["pages"], q.get("paragraphs"))})
            r = rows[-1]
            ok = r["nichts_gefunden"] if q["file"] is None else r["richtig_belegt"]
            print(f"{i:>3}/{len(questions)} {'✓' if ok else '✗'} {r['ms_gesamt'] / 1000:5.1f} s  {q['question']}")
            if args.verbose:
                print(f"        {r['antwort'][:400]}")

    variant = "-".join(x for x in (args.modell, args.fragen.stem, args.modul, args.fach, args.tag) if x)
    out = WORK / f"answers-{re.sub(r'[^A-Za-z0-9._-]', '_', variant)}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    print(f"\n{summary(rows)}\n\nEinzelergebnisse: {out}")


if __name__ == "__main__":
    main()
