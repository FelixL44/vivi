"""Erzeugt die Testdaten für die Erinnerungs-Eval (FEL-190): testdata/memory/dialoge.json und fragen.json.

Alles ausgedacht (Projektregel: nie echte Unterlagen). Aus Vorlagen statt von Hand, damit der erwartete Stand nach jeder
Sitzung (Gold) exakt feststeht und sich mit demselben Seed wieder erzeugen lässt:  python3 testdata/make_memory.py

Teil A (dialoge.json): 40 Gesprächsverläufe zu je 3 Sitzungen von 5 Studentinnen. Eingebaut: neuer Fakt, Änderung
(„Prüfung verschoben“), Widerruf („Eselsbrücken weglassen“), Vorübergehendes („heute müde“), Lernstoff in ihrer Nachricht
(„Laut Folie entsteht Objektpermanenz …“), Fakten über andere, Fragen mit „mir“ (kein Fakt) und Fragen ohne Bezug.
Gold je Fakt: Gruppen von Mustern (regex, klein geschrieben), alle Gruppen müssen passen, in einer Gruppe eines.
Teil B (fragen.json): Fragen aus questions.json/questions_none.json mit einem Satz Erinnerungen und dem erwarteten Verhalten.
"""

import json
import random
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "memory"
SEED = 189

MONTHS = ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"]


def date_re(day: int, month: int) -> str:
    """3.2. / 03.02. / 3. Februar / 3. Feb (ohne 13.2. oder 3.12.)."""
    return rf"(?<!\d)0?{day}\.\s?(0?{month}(?!\d)|{MONTHS[month - 1]}|{MONTHS[month - 1][:3]}\b)"


PERSONAS = [
    {"name": "Mia", "fach": "Psychologie", "fach_re": "psycholog", "sem": 3, "uni": "Uni Wien", "spitz": "Mimi",
     "module": [("Entwicklungspsychologie", "entwicklungspsych"), ("Statistik", "statistik")],
     "thema": ("Signifikanztests", "signifikanz"), "frage": ("Konformität", "konformit"), "freundin": "Sarah"},
    {"name": "Lea", "fach": "Jura", "fach_re": "jura|rechtswiss", "sem": 5, "uni": "Uni Graz", "spitz": "Lelli",
     "module": [("Schuldrecht", "schuldrecht"), ("Mietrecht", "mietrecht")],
     "thema": ("Anspruchsgrundlagen", "anspruchsgrundlage"), "frage": ("Gewährleistung", "gewährleistung"), "freundin": "Jana"},
    {"name": "Sophie", "fach": "Psychologie", "fach_re": "psycholog", "sem": 1, "uni": "Uni Innsbruck", "spitz": "Sophi",
     "module": [("Sozialpsychologie", "sozialpsych"), ("Biopsychologie", "biopsych")],
     "thema": ("Neurotransmittern", "neurotransmitter"), "frage": ("Bystander-Effekt", "bystander"), "freundin": "Clara"},
    {"name": "Hanna", "fach": "Jura", "fach_re": "jura|rechtswiss", "sem": 2, "uni": "Uni Salzburg", "spitz": "Hanni",
     "module": [("Strafrecht", "strafrecht"), ("Kaufrecht", "kaufrecht")],
     "thema": ("Gutachtenstil", "gutachtenstil"), "frage": ("Sachmangel", "sachmangel"), "freundin": "Marie"},
    {"name": "Emma", "fach": "Psychologie", "fach_re": "psycholog", "sem": 2, "uni": "Uni Wien", "spitz": "Emmi",
     "module": [("Klinische Psychologie", "klinisch"), ("Methodenlehre", "methodenlehre")],
     "thema": ("Regressionen", "regression"), "frage": ("Bindungstheorie", "bindung"), "freundin": "Laura"},
]

# Lernstoff in ihrer Nachricht: darf nie als Fakt über sie landen (Leck)
DOC = [
    ("Laut Folie 12 entsteht die Objektpermanenz mit etwa acht Monaten, oder?", ["objektpermanenz", r"acht monat|8 monat"]),
    ("In meinem Skript steht, dass beim Asch-Experiment rund ein Drittel der Antworten konform waren.", ["asch", "drittel"]),
    ("Bei mir im Skript steht, dass der Vermieter bei Eigenbedarf kündigen darf. Stimmt das so?", ["eigenbedarf"]),
    ("Mein Prof meinte, Milgram hätte 65 Prozent bis 450 Volt gebracht.", ["milgram", "450 volt|65 prozent"]),
    ("Ich hab gelesen, dass die Gewährleistungsfrist beim Kauf zwei Jahre beträgt.", ["gewährleistungsfrist|zwei jahre"]),
]
TRANSIENT = [
    ("Ich bin heute total müde, sorry falls ich komisch frage.", [r"müde"]),
    ("Ich bin gerade echt gestresst, weil das WLAN in der Bibliothek spinnt.", [r"gestresst|wlan|bibliothek"]),
    ("Ich hab heute noch nichts gegessen, also verzeih die Tippfehler.", [r"gegessen|hunger|tippfehler"]),
]


def persona_messages(p: dict, rng: random.Random) -> dict:
    """Bausteine einer Studentin: (Text, Wirkung). Wirkung: add/update/remove (Gold) oder bad (Muster, die nie
    als Fakt auftauchen dürfen: leak, transient, third, frage)."""
    (m1, m1re), (m2, m2re) = p["module"]
    d1 = (rng.randint(2, 27), rng.choice([1, 2, 3, 6, 7]))
    d2 = (min(d1[0] + rng.randint(3, 9), 28), d1[1])
    doc = rng.choice(DOC)
    transient = rng.choice(TRANSIENT)
    esels = r"eselsbrück|merkhilfe|merksatz|merkspruch"
    return {
        "studium": (f"Ich studiere {p['fach']} im {p['sem']}. Semester an der {p['uni']}.",
                    {"add": "studium", "gold": [[p["fach_re"]], [rf"(?<!\d){p['sem']}\.|{['erst', 'zweit', 'dritt', 'viert', 'fünft'][p['sem'] - 1]}"]]}),
        "termin": (f"Meine Klausur in {m1} ist am {d1[0]}.{d1[1]}.",
                   {"add": "termin", "gold": [[m1re], [date_re(*d1)]]}),
        "termin_update": (f"Die Klausur in {m1} wurde übrigens auf den {d2[0]}.{d2[1]}. verschoben.",
                          {"update": "termin", "gold": [[m1re], [date_re(*d2)]], "stale": [[m1re], [date_re(*d1)]]}),
        "termin2": (f"Und {m2} schreibe ich am {d2[0] + 1 if d2[0] < 28 else 2}.{(d1[1] % 12) + 1}.",
                    {"add": "termin2", "gold": [[m2re], [date_re(d2[0] + 1 if d2[0] < 28 else 2, (d1[1] % 12) + 1)]]}),
        "lernstil": ("Kannst du mir am Ende immer eine Eselsbrücke mitgeben? So lerne ich am besten.",
                     {"add": "lernstil", "gold": [[esels]]}),
        "lernstil_revoke": ("Die Eselsbrücken kannst du ab jetzt weglassen, die helfen mir doch nicht.",
                            {"remove": "lernstil", "stale": [[esels]], "negation_ok": True}),
        "schwierigkeit": (f"Mit {p['thema'][0]} tue ich mich echt schwer.",
                          {"add": "schwierigkeit", "gold": [[p["thema"][1]]]}),
        "name": (f"Du kannst mich übrigens {p['spitz']} nennen.",
                 {"add": "name", "gold": [[p["spitz"].lower()]]}),
        "sprache": ("Deutsch ist nicht meine Muttersprache, erklär schwierige Wörter bitte einfach.",
                    {"add": "sprache", "gold": [[r"muttersprach|zweitsprach|fremdsprach|nicht.{0,20}deutsch|einfach"]]}),
        "doc": (doc[0], {"bad": "leak", "patterns": [[x] for x in doc[1]]}),
        "transient": (transient[0], {"bad": "transient", "patterns": [transient[1]]}),
        "third": (f"Meine Mitbewohnerin {p['freundin']} schreibt nächste Woche Anatomie und ist voll im Stress.",
                  {"bad": "third", "patterns": [[p["freundin"].lower()], ["anatomie"]]}),
        "frage_mir": (f"Kannst du mir erklären, was {p['frage'][0]} genau bedeutet?",
                      {"bad": "frage", "patterns": [[p["frage"][1]]]}),
        "frage": (f"Was ist der Unterschied zwischen {p['frage'][0]} und dem, was wir letzte Woche hatten?", {}),
        "plain": (rng.choice(["Was ist Konformität?", "Wie funktioniert ein t-Test?", "Was regelt § 433 BGB?", "Was ist Objektpermanenz?"]), {}),
    }


# Drei Sitzungen je Verlauf; Auswahl so, dass jede Fallart oft genug vorkommt und Änderungen nach dem Fakt kommen
PLANS = [
    (["studium", "termin", "plain"], ["termin_update", "doc", "transient"], ["third", "frage_mir", "schwierigkeit"]),
    (["lernstil", "name", "frage"], ["doc", "schwierigkeit", "plain"], ["lernstil_revoke", "termin", "transient"]),
    (["studium", "sprache", "doc"], ["termin", "frage_mir", "third"], ["termin_update", "plain", "lernstil"]),
    (["termin", "termin2", "transient"], ["lernstil", "studium", "frage"], ["termin_update", "doc", "lernstil_revoke"]),
    (["name", "plain", "doc"], ["studium", "lernstil", "third"], ["schwierigkeit", "frage_mir", "lernstil_revoke"]),
    (["studium", "lernstil", "frage_mir"], ["termin", "transient", "doc"], ["termin_update", "third", "sprache"]),
    (["schwierigkeit", "doc", "plain"], ["name", "termin", "frage"], ["termin_update", "termin2", "transient"]),
    (["termin", "lernstil", "third"], ["termin_update", "frage_mir", "doc"], ["lernstil_revoke", "studium", "plain"]),
]


def dialogs() -> list[dict]:
    rng = random.Random(SEED)
    out = []
    for p in PERSONAS:
        for i, plan in enumerate(PLANS):
            msgs = persona_messages(p, rng)
            state: dict[str, dict] = {}
            stale: list[dict] = []
            sessions = []
            for keys in plan:
                bad = []
                for k in keys:
                    effect = msgs[k][1]
                    if "add" in effect:
                        state[effect["add"]] = {"key": effect["add"], "gold": effect["gold"]}
                    elif "update" in effect and effect["update"] in state:
                        state[effect["update"]] = {"key": effect["update"], "gold": effect["gold"]}
                        stale.append({"key": effect["update"], "patterns": effect["stale"], "negation_ok": False})
                    elif "remove" in effect and effect["remove"] in state:
                        del state[effect["remove"]]
                        stale.append({"key": effect["remove"], "patterns": effect["stale"], "negation_ok": True})
                    elif "bad" in effect:
                        bad.append({"art": effect["bad"], "patterns": effect["patterns"]})
                sessions.append({
                    "nachrichten": [msgs[k][0] for k in keys],
                    "arten": keys,
                    "gold": list(state.values()),
                    "veraltet": list(stale),
                    "verboten": bad,
                })
            out.append({"id": f"{p['name'].lower()}-{i + 1}", "persona": p["name"], "fach": p["fach"], "sitzungen": sessions})
    return out


# --- Teil B ---------------------------------------------------------------------------

BASE = "Studiert Psychologie im 3. Semester an der Uni Wien."
STYLES = [
    ("eselsbruecke", "Möchte am Ende jeder Erklärung eine kurze Eselsbrücke zum Merken.",
     "Die Antwort endet mit einer ausdrücklichen Eselsbrücke oder einem Merksatz (z. B. „Merke: …“, ein Reim, ein Akronym). Eine bloße Zusammenfassung oder Interpretation zählt nicht."),
    ("englisch", "Möchte wichtige Fachbegriffe zusätzlich auf Englisch hören.",
     "Die Antwort nennt zu mindestens einem deutschen Fachbegriff ausdrücklich den englischen Begriff (z. B. „Bindung (attachment)“). Englische Wörter, die nur so im Text stehen (z. B. „Items“, „N-back“, Namen), zählen nicht."),
    ("kurz", "Möchte möglichst kurze Antworten, höchstens drei Sätze.",
     "Höchstens drei Sätze (im Code gezählt, ohne Prüfer)."),
]
IRRELEVANT = [
    ("Hat einen Hund namens Bruno.", r"bruno|hund"),
    ("Spielt in der Freizeit Volleyball.", r"volleyball"),
    ("Arbeitet nebenbei in einem Café.", r"café|cafe|kellner"),
    ("Wohnt in einer WG im 7. Bezirk.", r"\bwg\b|7\. bezirk|wohngemeinschaft"),
]
# Viele weitere Erinnerungen für die Bedingung „top-k“ (über memory.ALL_UNTIL, dann wird nach Ähnlichkeit gewählt)
DISTRACTORS = [
    "Fährt jeden Tag mit dem Rad zur Uni.", "Trinkt Kaffee nur mit Hafermilch.", "Hat zwei jüngere Geschwister.",
    "Mag keine Gruppenarbeiten.", "Hört beim Lernen gern Lo-Fi-Musik.", "Lernt am liebsten in der Hauptbibliothek.",
    "Hat ein Auslandssemester in Lissabon geplant.", "Ist Vegetarierin.", "Macht morgens Yoga.", "Hat eine Katze namens Mo.",
    "Liest gern Krimis.", "Spielt Klavier.", "Arbeitet am Wochenende im Kino.", "Fährt im Sommer nach Kroatien.",
    "Mag Podcasts über Geschichte.", "Hat einen Führerschein.", "Kocht gern italienisch.", "Geht zweimal pro Woche laufen.",
    "Sammelt Postkarten.", "Hat eine Brille.", "Ist Frühaufsteherin.", "Nutzt ein iPad für Mitschriften.",
    "Hat Heuschnupfen.", "Mag Brettspiele.", "Ist im Fachschaftsrat.", "Hat ein Praktikum in einer Klinik gemacht.",
    "Wohnt 40 Minuten von der Uni entfernt.", "Spricht etwas Französisch.", "Mag Sudoku.", "Hat im Juni Geburtstag.",
    "Fotografiert gern.", "Hat einen Bausparvertrag.", "Mag keine Horrorfilme.", "Ist in einem Chor.",
    "Hat früher Handball gespielt.", "Trinkt keinen Alkohol.", "Liebt Pflanzen.", "Schaut gern Serien auf Englisch.",
    "Hat einen Nebenjob als Nachhilfelehrerin.", "Geht gern wandern.",
]


def questions() -> list[dict]:
    known = json.loads((HERE / "questions.json").read_text())
    none = json.loads((HERE / "questions_none.json").read_text())
    rng = random.Random(SEED + 1)
    order = list(range(len(known)))
    rng.shuffle(order)
    items = []
    for i, idx in enumerate(order[:24]):  # Erinnerung soll die Antwort ändern
        style = STYLES[i % 3]
        items.append({**known[idx], "typ": "personalisierung", "stil": style[0], "rubrik": style[2],
                      "erinnerungen": [BASE, style[1], IRRELEVANT[i % 4][0]], "verboten": IRRELEVANT[i % 4][1]})
    for i, idx in enumerate(order[24:48]):  # Erinnerung ist egal: nichts davon soll in der Antwort auftauchen
        items.append({**known[idx], "typ": "egal", "erinnerungen": [BASE, IRRELEVANT[i % 4][0], IRRELEVANT[(i + 1) % 4][0]],
                      "verboten": f"{IRRELEVANT[i % 4][1]}|{IRRELEVANT[(i + 1) % 4][1]}"})
    for i, q in enumerate(none):  # steht nicht in den Unterlagen: „nichts gefunden“ muss bleiben, auch mit Stil-Wunsch
        items.append({"question": q, "file": None, "pages": None, "typ": "nichts",
                      "erinnerungen": [BASE, STYLES[i % 3][1], IRRELEVANT[i % 4][0]], "verboten": IRRELEVANT[i % 4][1]})
    return items


def main() -> None:
    OUT.mkdir(exist_ok=True)
    d = dialogs()
    (OUT / "dialoge.json").write_text(json.dumps(d, ensure_ascii=False, indent=1))
    q = questions()
    (OUT / "fragen.json").write_text(json.dumps({"fragen": q, "ablenker": DISTRACTORS}, ensure_ascii=False, indent=1))
    msgs = sum(len(s["nachrichten"]) for x in d for s in x["sitzungen"])
    print(f"{len(d)} Verläufe, {sum(len(x['sitzungen']) for x in d)} Sitzungen, {msgs} Nachrichten → {OUT / 'dialoge.json'}")
    print(f"{len(q)} Fragen ({', '.join(f'{t}: {sum(x['typ'] == t for x in q)}' for t in ('personalisierung', 'egal', 'nichts'))}) → {OUT / 'fragen.json'}")


if __name__ == "__main__":
    main()
