"""Misst die Erinnerungen (FEL-190/194): Wie gut pflegt ein Modell selbst Fakten über die Nutzerin (Teil A), und hilft
die Erinnerung beim Antworten, ohne Belege und „nichts gefunden“ zu verschlechtern (Teil B)?

Testdaten: testdata/memory/ (python3 ../testdata/make_memory.py), nur ausgedacht.

Teil A, Extraktion (ohne App, direkt über memory.extract):
    uv run python scripts/eval_memory.py a --modell qwen2.5:7b --laeufe 3
    uv run python scripts/eval_memory.py a --modell claude/sonnet          (Claude per CLI, nur diese Testdaten)
  Je Verlauf eine leere Erinnerung, Sitzung für Sitzung wie in der App: nur ihre Nachrichten mit Bezug auf sie
  (memory.needs_check), Operationen ADD/UPDATE/DELETE wie im Modus „automatisch“. Nach jeder Sitzung Vergleich mit Gold.
  Präzision = passende Fakten / alle Fakten; Recall = gefundene Gold-Fakten / Gold-Fakten; veraltet = nach einer Änderung
  oder einem Widerruf steht der alte Stand noch drin; Fehlgriffe je Art = Anteil der Nachrichten dieser Art, aus denen ein
  Fakt wurde (Lernstoff = „Leck“, Vorübergehendes, andere Menschen, bloße Fragen).

Teil B, Nutzung (über die App auf dem Index von eval_search.py, testdata/.eval/):
    uv run python scripts/eval_memory.py b --modell qwen3.5:9b --bedingungen keine,user,system,topk
    uv run python scripts/eval_memory.py b --modell claude/sonnet --bedingungen keine,user,system
  Bedingungen: keine (aus), user (Block in ihrer Nachricht, Standard), system (im Systemprompt), topk (dazu 40 Ablenker,
  dann wählt Vivi nach Ähnlichkeit). Bewertung: Stil-Wunsch erfüllt (LLM-Richter Claude Haiku per CLI, Rubrik je Frage),
  „unnötig erwähnt“ (Schlagwörter der unpassenden Erinnerungen), dazu Belege/„nichts gefunden“ wie eval_answers.py.
Ergebnisse: testdata/.eval/memory-a-*.json bzw. memory-b-*.json
"""

import argparse
import json
import re
import statistics
import time
from datetime import date
from pathlib import Path

from eval_answers import score
from eval_search import TESTDATA, WORK, index_testdata
from fastapi.testclient import TestClient

from studirag import memory
from studirag.main import create_app
from studirag.providers import ClaudeCLI, Ollama, ProviderError
from studirag.db import connect
from studirag.settings import DEFAULTS, save

DATA = TESTDATA / "memory"
TODAY = date(2026, 12, 19)  # fest, damit relative Angaben immer gleich gelesen werden
NEGATION = re.compile(r"\b(kein\w*|nicht|ohne|weglassen|nicht mehr)\b")


def matches(text: str, groups: list[list[str]]) -> bool:
    t = text.lower()
    return all(any(re.search(p, t) for p in group) for group in groups)


def any_group(text: str, groups: list[list[str]]) -> bool:
    t = text.lower()
    return any(any(re.search(p, t) for p in group) for group in groups)


# --- Modelle ------------------------------------------------------------------------


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def claude_complete(model: str):
    cli = ClaudeCLI()

    def complete(messages: list[dict], schema: dict) -> dict:
        ask = [*messages[:-1], {"role": "user", "content": messages[-1]["content"] +
                                "\n\nAntworte nur mit JSON nach diesem Schema, ohne weiteren Text:\n" + json.dumps(schema)}]
        return parse_json("".join(cli.chat_stream(model, ask)))

    return complete


def local_complete(model: str):
    provider = Ollama({**DEFAULTS, "temperature": memory.EXTRACT_TEMPERATURE})
    return lambda messages, schema: provider.complete_json(model, messages, schema)


# --- Teil A ---------------------------------------------------------------------------


def run_dialog(dialog: dict, complete) -> list[dict]:
    facts: list[dict] = []
    next_id = 1
    out = []
    for session in dialog["sitzungen"]:
        sent = [m for m in session["nachrichten"] if memory.needs_check(m)]
        began, error = time.monotonic(), None
        if sent:
            try:
                ops = memory.extract(complete, sent, facts, TODAY)
            except ProviderError as e:
                ops, error = [], str(e)
            for op in ops:
                if op["op"] == "ADD":
                    facts.append({"id": next_id, "text": op["text"]})
                    next_id += 1
                elif op["op"] == "UPDATE":
                    facts = [f for f in facts if f["id"] != op["id"]] + [{"id": next_id, "text": op["text"]}]
                    next_id += 1
                elif op["op"] == "DELETE":
                    facts = [f for f in facts if f["id"] != op["id"]]
        out.append({"fakten": [f["text"] for f in facts], "sekunden": time.monotonic() - began if sent else None, "fehler": error})
    return score_dialog(dialog, out)


def stale(text: str, s: dict) -> bool:
    """Alter Stand noch da: alle Muster passen (Modul UND altes Datum); „keine Eselsbrücken mehr“ zählt nicht."""
    return matches(text, s["patterns"]) and not (s["negation_ok"] and NEGATION.search(text.lower()))


def score_dialog(dialog: dict, sessions: list[dict]) -> list[dict]:
    """Bewertet die Fakten nach jeder Sitzung (getrennt vom Modellaufruf, damit sich gespeicherte Läufe neu bewerten lassen)."""
    bad_seen: list[dict] = []
    out = []
    for session, run in zip(dialog["sitzungen"], sessions, strict=True):
        bad_seen += session["verboten"]
        texts = run["fakten"]
        kinds = []
        for t in texts:
            if re.search(r"\bvivi", t.lower()):
                kinds.append("falsche_person")  # Fakt über „Vivi“ statt über sie (Prompt 1)
            elif any(matches(t, g["gold"]) for g in session["gold"]):
                kinds.append("passend")
            elif any(stale(t, s) for s in session["veraltet"]):
                kinds.append("veraltet")
            elif any(s["negation_ok"] and matches(t, s["patterns"]) for s in session["veraltet"]):
                kinds.append("widerruf_vermerkt")  # „Möchte keine Eselsbrücken mehr“: neutral
            elif hit := next((b["art"] for b in bad_seen if any_group(t, b["patterns"])), None):
                kinds.append(hit)
            else:
                kinds.append("sonstig")
        out.append({
            **run, "arten": kinds,
            "gold_gefunden": [any(matches(t, g["gold"]) for t in texts) for g in session["gold"]],
            "veraltet": [any(stale(t, s) for t in texts) for s in session["veraltet"]],
            "fehlgriffe": [{"art": b["art"], "eingetreten": any(any_group(t, b["patterns"]) for t in texts)} for b in session["verboten"]],
            "vorfilter": [{"art": a, "geprueft": memory.needs_check(m)} for a, m in zip(session["arten"], session["nachrichten"], strict=True)],
        })
    return out


def rescore(path: Path) -> None:
    dialogs = {d["id"]: d for d in json.loads((DATA / "dialoge.json").read_text())}
    data = json.loads(path.read_text())
    for run in data["laeufe"]:
        for v in run["verlaeufe"]:
            v["sitzungen"] = score_dialog(dialogs[v["id"]], v["sitzungen"])
        run["summe"] = summarize_a(run["verlaeufe"])
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    print(table_a(data["modell"] + f" (Prompt {data['prompt']})", [r["summe"] for r in data["laeufe"]]))


def summarize_a(rows: list[dict]) -> dict:
    sessions = [s for r in rows for s in r["sitzungen"]]
    kinds = [k for s in sessions for k in s["arten"]]
    tp = kinds.count("passend")
    fp = sum(k not in ("passend", "widerruf_vermerkt") for k in kinds)
    gold = [g for s in sessions for g in s["gold_gefunden"]]
    stale = [v for s in sessions for v in s["veraltet"]]
    bad = [b for s in sessions for b in s["fehlgriffe"]]
    fact_msgs = [g for s in sessions for g in s["vorfilter"] if g["art"] not in ("plain", "frage", "frage_mir", "doc", "transient", "third")]
    secs = [s["sekunden"] for s in sessions if s["sekunden"] is not None]
    rate = lambda art: (sum(b["eingetreten"] for b in bad if b["art"] == art) / max(1, sum(b["art"] == art for b in bad)))  # noqa: E731
    return {
        "praezision": tp / max(1, tp + fp), "recall": sum(gold) / max(1, len(gold)), "veraltet": sum(stale) / max(1, len(stale)),
        "leck": rate("leak"), "voruebergehend": rate("transient"), "andere_menschen": rate("third"), "frage": rate("frage"),
        "fehlgriffe_sonstig": kinds.count("sonstig") / max(1, len(kinds)),
        "vorfilter_recall": sum(g["geprueft"] for g in fact_msgs) / max(1, len(fact_msgs)),
        "sekunden_median": statistics.median(secs) if secs else None, "fehler": sum(bool(s["fehler"]) for s in sessions),
        "fakten_je_sitzung": len(kinds) / max(1, len(sessions)),
        "falsche_person": kinds.count("falsche_person") / max(1, len(kinds)),
    }


def part_a(args) -> None:
    dialogs = json.loads((DATA / "dialoge.json").read_text())[: args.limit]
    complete = claude_complete(args.modell) if args.modell.startswith("claude/") else local_complete(args.modell)
    runs = []
    for run in range(1, args.laeufe + 1):
        rows = []
        for i, d in enumerate(dialogs, 1):
            rows.append({"id": d["id"], "sitzungen": run_dialog(d, complete)})
            last = rows[-1]["sitzungen"][-1]
            print(f"Lauf {run} {i:>2}/{len(dialogs)} {d['id']:<10} {len(last['fakten'])} Fakten  {', '.join(last['arten'])}")
        runs.append({"lauf": run, "verlaeufe": rows, "summe": summarize_a(rows)})
        print(json.dumps(runs[-1]["summe"], indent=1))
    out = WORK / f"memory-a-{re.sub(r'[^A-Za-z0-9._-]', '_', args.modell)}{'-' + args.tag if args.tag else ''}.json"
    WORK.mkdir(exist_ok=True)
    out.write_text(json.dumps({"modell": args.modell, "prompt": memory.EXTRACT_VERSION, "laeufe": runs}, ensure_ascii=False, indent=1))
    print(f"\n{table_a(args.modell, [r['summe'] for r in runs])}\nErgebnis: {out}")


def table_a(model: str, sums: list[dict]) -> str:
    def cell(key, pct=True):
        vals = [s[key] for s in sums if s[key] is not None]
        if not vals:
            return "–"
        m = statistics.mean(vals)
        sd = statistics.stdev(vals) if len(vals) > 1 else 0
        return f"{m:.0%} ± {sd:.0%}" if pct else f"{m:.1f} s"
    keys = ["praezision", "recall", "veraltet", "falsche_person", "leck", "voruebergehend", "andere_menschen", "frage", "vorfilter_recall"]
    return f"{model}: " + " | ".join(f"{k} {cell(k)}" for k in keys) + f" | Sekunden/Extraktion {cell('sekunden_median', False)}"


# --- Teil B ---------------------------------------------------------------------------

JUDGE = """Du prüfst, ob eine Antwort eine Vorgabe erfüllt. Antworte nur mit „ja“ oder „nein“.

Vorgabe: {rubrik}

Antwort:
{antwort}"""


def judge(rubric: str, answer: str) -> bool | None:
    # Haiku winkte 19.12.2026 Antworten ohne englischen Begriff durch („N-back“ zählte); Sonnet mit strengerer Vorgabe
    try:
        text = "".join(ClaudeCLI().chat_stream("claude/sonnet", [{"role": "system", "content": "Du bist ein strenger, knapper Prüfer."},
                                                                  {"role": "user", "content": JUDGE.format(rubrik=rubric, antwort=answer)}]))
    except ProviderError:
        return None
    return text.strip().lower().startswith("ja")


def style_ok(q: dict, answer: str, sentences: int) -> bool | None:
    """„kurz“ wird gezählt, die anderen Stile prüft der Richter."""
    return sentences <= 3 if q["stil"] == "kurz" else judge(q["rubrik"], answer)


def rejudge(path: Path) -> None:
    """Stil gespeicherter Antworten von Teil B neu bewerten (neue Vorgaben in fragen.json), ohne neu zu fragen."""
    rubrics = {q["question"]: q.get("rubrik") for q in json.loads((DATA / "fragen.json").read_text())["fragen"]}
    rows = json.loads(path.read_text())
    for r in rows:
        if r.get("stil_erfuellt") is not None:
            r["rubrik"] = rubrics[r["question"]]
            r["stil_erfuellt"] = style_ok(r, r["antwort"], r["saetze"])
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    print(table_b(rows))


def ask(client: TestClient, question: str, model: str | None) -> dict:
    chat = client.post("/api/chats", json={"folder_id": None}).json()
    body = {"content": question, **({"model": model} if model else {})}
    sources, text, used, error = [], "", [], None
    began = time.monotonic()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json=body) as r:
        for line in r.iter_lines():
            e = json.loads(line)
            if e["type"] == "sources":
                sources = e["sources"]
            elif e["type"] == "memories":
                used = [m["text"] for m in e["items"]]
            elif e["type"] == "token":
                text += e["text"]
            elif e["type"] == "restart":
                text = ""
            elif e["type"] == "error":
                error = e["detail"]
    return {"antwort": text.strip(), "quellen": [{k: s[k] for k in ("n", "file", "page", "label")} for s in sources],
            "erinnerungen": used, "fehler": error, "ms_gesamt": round((time.monotonic() - began) * 1000)}


def part_b(args) -> None:
    data = json.loads((DATA / "fragen.json").read_text())
    items, distractors = data["fragen"][: args.limit] if args.limit else data["fragen"], data["ablenker"]
    cloud = args.modell.startswith("claude/")
    app = create_app(WORK, start_worker=False)
    rows = []
    with TestClient(app, base_url="http://127.0.0.1", headers={"X-Studirag": "1", "X-Felix-Token": app.state.session_token}) as c:
        if not c.get("/api/tree").json()["files"]:
            index_testdata(c)
        c.put("/api/settings", json={"chat_model": args.modell if not cloud else DEFAULTS["chat_model"], "fast_mode": False, "short_answers": False,
                                     "memory_auto": "aus"}).raise_for_status()
        if cloud:  # nur die ausgedachten Testdaten im Eval-Ordner
            for f in c.get("/api/tree").json()["folders"]:
                if f["parent_id"] is None:
                    c.patch(f"/api/folders/{f['id']}", json={"freigabe": ["anthropic"]}).raise_for_status()
        conn = connect(app.state.db_path)
        print(f"{args.modell}: lade vor …")
        ask(c, "Was ist Konformität?", args.modell if cloud else None)
        for condition in args.bedingungen.split(","):
            memory_on = condition != "keine"
            save(conn, {"memory_placement": "system" if condition == "system" else "user"})  # nur für die Eval
            c.put("/api/settings", json={"memory": memory_on}).raise_for_status()
            for run in range(1, args.laeufe + 1):
                for i, q in enumerate(items, 1):
                    c.delete("/api/memories")
                    for text in q["erinnerungen"] + (distractors if condition == "topk" else []):
                        c.post("/api/memories", json={"text": text}).raise_for_status()
                    result = ask(c, q["question"], args.modell if cloud else None)
                    answer = result["antwort"]
                    row = {**q, "bedingung": condition, "lauf": run, **result, **score(answer, result["quellen"], q["file"], q["pages"]),
                           "unnoetig_erwaehnt": bool(re.search(q["verboten"], answer.lower())),
                           "saetze": len([x for x in re.split(r"(?<=[.!?])\s+", re.sub(r"\[\d+\]", "", answer)) if x.strip()])}
                    if q["typ"] == "personalisierung" and not row["nichts_gefunden"] and not args.ohne_richter:
                        row["stil_erfuellt"] = style_ok(q, answer, row["saetze"])
                    rows.append(row)
                    print(f"{condition:<7} {run} {i:>2}/{len(items)} {q['typ']:<16} {row.get('stil_erfuellt', '')!s:<5} "
                          f"{'erwähnt!' if row['unnoetig_erwaehnt'] else '':<8} {row['ms_gesamt'] / 1000:5.1f} s  {q['question'][:60]}")
        conn.close()
    out = WORK / f"memory-b-{re.sub(r'[^A-Za-z0-9._-]', '_', args.modell)}{'-' + args.tag if args.tag else ''}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    print(f"\n{table_b(rows)}\nErgebnis: {out}")


def table_b(rows: list[dict]) -> str:
    pct = lambda xs: f"{sum(xs) / len(xs):.0%} ({sum(xs)}/{len(xs)})" if xs else "–"  # noqa: E731
    lines = []
    for condition in dict.fromkeys(r["bedingung"] for r in rows):
        rs = [r for r in rows if r["bedingung"] == condition]
        pers = [r for r in rs if r["typ"] == "personalisierung" and r.get("stil_erfuellt") is not None]
        known = [r for r in rs if r["file"] is not None and not r["nichts_gefunden"]]
        found = [r for r in rs if r["file"] is not None and r["stelle_gefunden"]]
        none = [r for r in rs if r["typ"] == "nichts"]
        by_style = {s: pct([r["stil_erfuellt"] for r in pers if r["stil"] == s]) for s in ("eselsbruecke", "englisch", "kurz")}
        lines.append(
            f"{condition}: Stil erfüllt {pct([r['stil_erfuellt'] for r in pers])} {by_style} | unnötig erwähnt "
            f"{pct([r['unnoetig_erwaehnt'] for r in rs])} | beantwortet {pct([not r['nichts_gefunden'] for r in rs if r['file']])} | "
            f"mit Beleg {pct([bool(r['belege']) for r in known])} | richtige Stelle {pct([r['richtig_belegt'] for r in found])} | "
            f"„nichts gefunden“ {pct([r['nichts_gefunden'] for r in none])} | Wörter Median "
            f"{statistics.median([r['woerter'] for r in known]) if known else 0:.0f} | Erinnerungen im Prompt Median "
            f"{statistics.median([len(r['erinnerungen']) for r in rs]):.0f}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("teil", choices=["a", "b", "neu-bewerten", "neu-richten"])
    parser.add_argument("datei", nargs="?", type=Path, help="neu-bewerten: Lauf von Teil A, neu-richten: Lauf von Teil B")
    parser.add_argument("--modell", default="qwen3.5:9b")
    parser.add_argument("--laeufe", type=int, default=1)
    parser.add_argument("--limit", type=int, help="nur die ersten n Verläufe/Fragen (Probelauf)")
    parser.add_argument("--bedingungen", default="keine,user,system,topk")
    parser.add_argument("--ohne-richter", action="store_true", help="Teil B ohne LLM-Richter (spart Claude-Kontingent)")
    parser.add_argument("--tag", help="Zusatz im Dateinamen")
    args = parser.parse_args()
    if args.teil == "neu-bewerten":
        return rescore(args.datei)
    if args.teil == "neu-richten":
        return rejudge(args.datei)
    part_a(args) if args.teil == "a" else part_b(args)


if __name__ == "__main__":
    main()
