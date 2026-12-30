"""Lernzusammenfassungen: alle Abschnitte lesen, Quellen im Code zuordnen, Entwurf vor dem Speichern prüfen."""

import re
from copy import deepcopy

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import jobs
from .api import store
from .db import connect
from .providers import ANBIETER, FOREIGN_SCRIPT, ProviderError
from .search import label
from .storage import Conflict, Store

router = APIRouter(prefix="/api")
BIBLIOGRAPHY_HEADINGS = {"references", "bibliography", "literaturverzeichnis"}
# Zeile einer Literaturangabe: „12. Name …“, Jahreszahl, doi/PMID oder Link; Absätze im Fließtext sind meist länger als 600 Zeichen (längste Angabe in den Testpapern: 411)
REFERENCE_LINE = re.compile(r"^\[?\d{1,3}[.\]]\s|\b(19|20)\d{2}[a-z]?\b|\bdoi\b|\bPMID\b|https?://", re.I)
SCHEMA = {
    "type": "object",
    "properties": {"punkte": {
        "type": "array", "minItems": 1, "maxItems": 6,
        "items": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 1200},
                "abschnitte": {"type": "array", "minItems": 1, "maxItems": 3, "items": {"type": "integer", "minimum": 1}},
            },
            "required": ["text", "abschnitte"],
        },
    }},
    "required": ["punkte"],
}
PROMPT = """Du erstellst eine Lernzusammenfassung für eine {studentin}.
Fasse die wichtigsten Inhalte aller mitgegebenen Abschnitte in höchstens 6 kurzen Stichpunkten zusammen.
Antworte immer auf Deutsch, auch bei englischen Quellen. Verwende nur den Quelleninhalt.
Nenne zentrale Begriffe, Befunde und Einschränkungen. Erfinde nichts und lasse keine wesentliche Aussage weg.
Unterscheide Befunde, Vermutungen und Hintergrund. Übernimm Zahlen, Gruppen, Namen und Ereignisse präzise;
stelle keine neuen Zusammenhänge her. Prüfe jeden Punkt genau am Quelleninhalt. Fülle nicht auf 6 Punkte auf.
Nenne bei Zahlen immer die zugehörige Bezugsgruppe.
Ein Literaturverzeichnis nur als solches benennen; leite aus Literaturtiteln keine Befunde oder Erklärungen ab.
Jeder Stichpunkt hat „text“ (höchstens 2 Sätze, keine Quellenangaben darin) und „abschnitte“
(die Nummern der mitgegebenen Abschnitte, die ihn wirklich belegen). Keine erfundenen Nummern oder Seiten.
Verwende nur die Nummern vor den übergebenen Abschnitten, keine Literaturzitate innerhalb ihres Textes.
"""


class GenerateIn(BaseModel):
    file_id: int


class SaveIn(BaseModel):
    title: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=2_000_000)
    confirm_share: bool = False


@router.post("/summaries/generate")
def generate(body: GenerateIn, request: Request, s: Store = Depends(store)):
    file = jobs.indexed_file(s, body.file_id)
    return jobs.start(request.app, "summary", file, s.module_of(file["folder_id"]), 1)


@router.get("/summaries/parts/{file_id}")
def parts(file_id: int, request: Request, s: Store = Depends(store)):
    """Anzahl der Teile (= Modellanfragen) vorab, damit sie die Dauer einschätzen kann."""
    jobs.indexed_file(s, file_id)
    return {"parts": len(jobs.batches(request.app.state.index.file_chunks(file_id)))}


def is_bibliography(chunk: dict) -> bool:
    """Überschrift „References“ o. Ä. und der Text besteht wirklich aus Literaturangaben.

    Docling hängt im zweispaltigen Satz manchmal Diskussionstext unter „References“ (Salti 2014, S. 7);
    der muss zusammengefasst werden statt still als Literaturverzeichnis zu verschwinden.
    """
    if not chunk["heading"] or chunk["heading"].split(" › ")[-1].strip().casefold() not in BIBLIOGRAPHY_HEADINGS:
        return False
    headings = len(chunk["heading"].split(" › "))
    lines = [line.lstrip("… ").strip() for line in chunk["text"].split("\n")[headings:] if line.strip()]
    total = sum(map(len, lines))
    cited = sum(len(line) for line in lines if len(line) <= 600 and REFERENCE_LINE.search(line))
    return total > 0 and cited >= 0.8 * total


def render_points(reply: dict, batch: list[dict], name: str) -> str:
    points = reply.get("punkte")
    if not isinstance(points, list) or not 1 <= len(points) <= 6:
        raise ProviderError("Das Modell hat keine brauchbare Zusammenfassung geliefert. Bitte erneut versuchen.")
    lines = []
    for point in points:
        if not isinstance(point, dict):
            raise ProviderError("Das Modell hat einen unlesbaren Stichpunkt geliefert. Bitte erneut versuchen.")
        text, numbers = point.get("text"), point.get("abschnitte")
        if (not isinstance(text, str) or not text.strip() or len(text) > 1200 or FOREIGN_SCRIPT.search(text)
                or not isinstance(numbers, list) or not 1 <= len(numbers) <= 3
                or any(type(n) is not int or not 1 <= n <= len(batch) for n in numbers)):
            raise ProviderError("Ein Stichpunkt hat keinen brauchbaren Text oder keine gültige Quelle. Bitte erneut versuchen.")
        sources = list(dict.fromkeys(label(name, batch[n - 1]["page"], batch[n - 1]["heading"]) for n in numbers))
        lines.append(f"- {text.strip().replace(chr(10), ' ')} (Quelle: {'; '.join(sources)})")
    return "\n".join(lines)


def generate_summary(app, job: dict) -> int:
    conn = connect(app.state.db_path)
    try:
        batches, settings = jobs.prepare(app, conn, job)
        provider, model = jobs.get_provider(settings), jobs.learning_model(settings)
        prompt = PROMPT.format(studentin=jobs.studentin(app, conn, job))
        for i in range(job["next_batch"], len(batches)):
            jobs.active(app, conn, job)
            batch = batches[i]
            prose, bibliography = [], []
            # shortcut: Andere/fehlende Bibliografie-Überschriften gehen ans Modell; bei weiteren Testfällen erweitern.
            for chunk in batch:
                (bibliography if is_bibliography(chunk) else prose).append(chunk)
            parts = []
            if prose:
                messages = [{"role": "system", "content": prompt}, {"role": "user", "content": jobs.sections(job["file"], prose)}]
                schema = deepcopy(SCHEMA)
                schema["properties"]["punkte"]["items"]["properties"]["abschnitte"]["items"]["maximum"] = len(prose)
                parts.append(render_points(provider.complete_json(model, messages, schema), prose, job["file"]))
            if bibliography:
                sources = dict.fromkeys(label(job["file"], c["page"], c["heading"]) for c in bibliography)
                parts.append(f"- Literaturverzeichnis: nicht als Lerninhalt zusammengefasst. (Quelle: {'; '.join(sources)})")
            content = "\n".join(parts)
            with conn:
                jobs.active(app, conn, job)
                conn.execute("INSERT INTO job_parts (job_id, batch, content) VALUES (?, ?, ?)", (job["id"], i, content))
                jobs.checkpoint(app, conn, job, i, 0, 0)
        parts = conn.execute("SELECT content FROM job_parts WHERE job_id = ? ORDER BY batch", (job["id"],)).fetchall()
        result = (
            f"# Lernzusammenfassung: {job['file']}\n\n"
            "**KI-generiert von Vivi. Bitte anhand der Quellen prüfen.**\n\n"
            + "\n\n".join(f"## Teil {n}\n\n{part[0]}" for n, part in enumerate(parts, 1)) + "\n"
        )
        with conn:
            jobs.active(app, conn, job)
            if not conn.execute(
                "UPDATE jobs SET result = ? WHERE id = ? AND attempt = ? AND status = 'running'",
                (result, job["id"], job["attempt"]),
            ).rowcount:
                raise jobs.JobInterrupted(jobs.INTERRUPTED)
        return 1
    finally:
        conn.close()


@router.post("/summaries/{job_id}/note")
def save_note(job_id: str, body: SaveIn, s: Store = Depends(store)):
    with s.conn:
        s.conn.execute("BEGIN IMMEDIATE")  # Doppelklick und wiederholte Requests erzeugen dieselbe Notiz.
        job = jobs._job(s.conn, job_id)
        if job["kind"] != "summary" or job["status"] != "done" or not job["result"]:
            raise Conflict("Die Zusammenfassung ist noch nicht fertig.")
        if job["note_id"] is not None:
            file_id = job["note_id"]
        else:
            dest_id = s.note_folder(job["module_id"])
            dest_share = s.effective_freigabe(dest_id)
            src_share = s.effective_freigabe(s.file(job["file_id"])[0]["folder_id"]) if job["file_id"] is not None else set()
            extra = sorted(dest_share - src_share)
            if extra and not body.confirm_share:
                short = [ANBIETER[a].split(" (")[0] for a in extra]
                names = " und ".join([", ".join(short[:-1]), short[-1]]) if len(short) > 1 else short[0]
                dest_name = s.folder(dest_id)["name"]
                raise Conflict(
                    f"Die Notiz wird in „{dest_name}“ gespeichert. Dieser Ordner ist für {names} freigegeben, "
                    f"die Quelldatei aber nicht. Nach „Fertig“ können Ausschnitte der Zusammenfassung im Chat an {names} gesendet werden."
                )

            def link(file_id: int) -> None:
                s.conn.execute("UPDATE jobs SET note_id = ?, result = ? WHERE id = ?", (file_id, body.text, job_id))

            file_id = s.create_note(job["module_id"], body.title, body.text, on_create=link)
        return {"id": file_id, "name": s.file(file_id)[0]["name"]}
