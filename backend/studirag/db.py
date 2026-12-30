import sqlite3
from pathlib import Path

# Jede Migration läuft genau einmal; PRAGMA user_version merkt sich den Stand.
MIGRATIONS = [
    """
    CREATE TABLE folders (
        id INTEGER PRIMARY KEY,
        parent_id INTEGER REFERENCES folders(id) ON DELETE CASCADE,  -- NULL = Modul
        name TEXT NOT NULL COLLATE NOCASE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    -- IFNULL, weil UNIQUE mehrere NULL-Eltern erlauben würde (doppelte Modulnamen)
    CREATE UNIQUE INDEX folders_unique_name ON folders(IFNULL(parent_id, 0), name);
    CREATE TABLE files (
        id INTEGER PRIMARY KEY,
        folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
        name TEXT NOT NULL COLLATE NOCASE,
        size INTEGER NOT NULL,
        mtime REAL NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (folder_id, name)
    );
    """,
    """
    -- status: pending | processing | done | error | unsupported
    ALTER TABLE files ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';
    ALTER TABLE files ADD COLUMN error TEXT;  -- verständliche Meldung bei status = error
    ALTER TABLE files ADD COLUMN sha256 TEXT;  -- Inhalt, der zuletzt indexiert wurde
    CREATE INDEX files_status ON files(status);
    -- Jede gelöschte Datei (auch per Ordner-Kaskade) landet hier, bis ihre Chunks aus dem Index entfernt sind
    CREATE TABLE deleted_files (file_id INTEGER NOT NULL);
    CREATE TRIGGER files_deleted AFTER DELETE ON files BEGIN
        INSERT INTO deleted_files (file_id) VALUES (old.id);
    END;
    """,
    """
    ALTER TABLE folders ADD COLUMN chat_model TEXT;  -- nur bei Modulen: eigenes Chat-Modell
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);  -- value als JSON
    CREATE TABLE chats (
        id INTEGER PRIMARY KEY,
        module_id INTEGER REFERENCES folders(id) ON DELETE CASCADE,  -- NULL = modulübergreifend
        folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL,  -- engerer Suchbereich im Modul
        title TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY,
        chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        role TEXT NOT NULL,  -- user | assistant
        content TEXT NOT NULL,
        sources TEXT,  -- JSON, nur bei Antworten
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE cards (
        id INTEGER PRIMARY KEY,
        module_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,  -- Karteikasten = Modul
        front TEXT NOT NULL,
        back TEXT NOT NULL,
        file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,  -- Quelle, falls es eine gibt
        page INTEGER,
        status TEXT NOT NULL DEFAULT 'active',  -- draft = Vorschlag des Modells, noch nicht geprüft
        level INTEGER NOT NULL DEFAULT 0,  -- 0 = kann ich weniger gut; steigt mit „kann ich gut“
        last_seen TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX cards_module ON cards(module_id, status);
    """,
    """
    CREATE TABLE glossary (
        id INTEGER PRIMARY KEY,
        module_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
        term TEXT NOT NULL COLLATE NOCASE,
        definition TEXT NOT NULL,
        file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
        page INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (module_id, term)  -- derselbe Begriff aus mehreren Dateien: der erste bleibt
    );
    """,
    """
    -- Anonyme Nutzungsdaten (telemetry.py): nur Zahlen und Werte aus festen Listen, nie Inhalte
    CREATE TABLE events (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,  -- Unix-Zeit
        session_id TEXT NOT NULL,  -- zufällig je App-Start
        name TEXT NOT NULL,
        props TEXT NOT NULL,  -- JSON
        sent INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX events_unsent ON events(sent);
    """,
    """
    -- Der Schalter bleibt auch nach dem Löschen der letzten ausgewählten Datei gesetzt.
    ALTER TABLE chats ADD COLUMN files_only INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE chat_files (
        chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        PRIMARY KEY (chat_id, file_id)
    );
    """,
    """
    CREATE TABLE jobs (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('cards', 'glossary', 'summary')),
        file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
        file TEXT NOT NULL,
        module_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
        count INTEGER NOT NULL,
        status TEXT NOT NULL,
        error TEXT,
        created INTEGER NOT NULL DEFAULT 0,
        received INTEGER NOT NULL DEFAULT 0,
        started REAL NOT NULL,
        attempt INTEGER NOT NULL DEFAULT 0,
        next_batch INTEGER NOT NULL DEFAULT 0,
        total INTEGER NOT NULL DEFAULT 0,
        source_hash TEXT,
        result TEXT,
        note_id INTEGER REFERENCES files(id) ON DELETE SET NULL
    );
    CREATE UNIQUE INDEX jobs_active_file ON jobs(kind, file_id) WHERE status IN ('waiting', 'running');
    CREATE TABLE job_parts (
        job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        batch INTEGER NOT NULL,
        content TEXT NOT NULL,
        PRIMARY KEY (job_id, batch)
    );
    """,
    """
    CREATE TABLE notebooks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        module_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
        name TEXT NOT NULL COLLATE NOCASE,
        description TEXT NOT NULL DEFAULT '',
        name_key TEXT NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (module_id, name_key)
    );
    CREATE TABLE notebook_files (
        notebook_id INTEGER NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
        file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('source', 'note')),
        included INTEGER NOT NULL DEFAULT 1 CHECK (included IN (0, 1)),
        PRIMARY KEY (notebook_id, file_id)
    );
    ALTER TABLE chats ADD COLUMN notebook_id INTEGER REFERENCES notebooks(id) ON DELETE CASCADE;
    CREATE INDEX chats_notebook ON chats(notebook_id);
    ALTER TABLE files ADD COLUMN source_url TEXT;
    """,
    """
    ALTER TABLE folders ADD COLUMN fach TEXT;  -- nur Module: Fachpaket (fach.FAECHER, z. B. jura)
    """,
    """
    ALTER TABLE files ADD COLUMN transcribe_with TEXT;  -- 'groq': Aufnahme auf ihren ausdrücklichen Wunsch über Groq abschreiben
    """,
    """
    -- JSON-Liste von Anbietern (providers.ANBIETER), die Ausschnitte bekommen dürfen.
    -- NULL = erbt vom Elternordner (Modul: nur lokal), [] = ausdrücklich nur lokal. Nächste Einstellung gewinnt.
    ALTER TABLE folders ADD COLUMN freigabe TEXT;
    """,
    """
    ALTER TABLE chats ADD COLUMN model TEXT;  -- letzte Modellwahl im Chat; NULL = Standard des Bereichs
    ALTER TABLE messages ADD COLUMN model TEXT;  -- Modell, das die Antwort geschrieben hat
    """,
    """
    -- Von Moodle schon geholte Dateien (moodle.file_key): auch gelöschte holt „Neu aus Moodle“ nicht wieder
    CREATE TABLE moodle_files (url TEXT PRIMARY KEY, fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    """,
    """
    -- Erinnerungen über die Nutzerin (memory.py): liegen in Vivi, nicht im Modell; jedes Chat-Modell bekommt sie
    CREATE TABLE memories (
        id INTEGER PRIMARY KEY,
        text TEXT NOT NULL,
        kategorie TEXT NOT NULL DEFAULT 'profil' CHECK (kategorie IN ('profil', 'studium', 'lernstil', 'termin', 'schwierigkeit')),
        module_id INTEGER REFERENCES folders(id) ON DELETE CASCADE,  -- NULL = gilt überall
        quelle TEXT NOT NULL CHECK (quelle IN ('manuell', 'chat')),  -- manuell = „Merk dir …“/Einstellungen, chat = automatisch
        chat_id INTEGER REFERENCES chats(id) ON DELETE SET NULL,
        nur_lokal INTEGER NOT NULL DEFAULT 0,  -- nie an Cloud-Modelle
        angepinnt INTEGER NOT NULL DEFAULT 0,  -- immer mitgeben, auch bei vielen Erinnerungen
        -- vorschlag = automatisch gefunden, wartet auf ihr OK; ersetzt/archiviert bleiben für „Rückgängig“ und die Eval
        status TEXT NOT NULL DEFAULT 'aktiv' CHECK (status IN ('aktiv', 'vorschlag', 'ersetzt', 'archiviert')),
        ersetzt_durch INTEGER REFERENCES memories(id) ON DELETE SET NULL,
        gesehen INTEGER NOT NULL DEFAULT 1,  -- 0: automatisch gemerkt, Hinweis im Chat noch nicht bestätigt
        vektor BLOB,  -- bge-m3 (float32), erst ab vielen Erinnerungen berechnet
        vektor_modell TEXT,
        erstellt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        geaendert TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        zuletzt_benutzt TEXT
    );
    CREATE INDEX memories_status ON memories(status);
    ALTER TABLE messages ADD COLUMN memories TEXT;  -- JSON [{id, text}]: Erinnerungen, die diese Antwort bekommen hat
    ALTER TABLE messages ADD COLUMN memory_checked INTEGER NOT NULL DEFAULT 0;  -- ihre Nachricht schon auf Fakten geprüft
    """,
    """
    -- Bis 1.0.6 bekam die Datei, die beim Beenden der App gerade gelesen wurde, dauerhaft diesen Fehler: noch einmal einlesen
    UPDATE files SET status = 'pending', error = NULL WHERE status = 'error' AND error LIKE 'Beim Lesen ist das Programm abgestürzt%';
    """,
    """
    -- Antwort unvollständig: '' = gestoppt oder Vivi geschlossen, sonst die Fehlermeldung. NULL = fertig
    ALTER TABLE messages ADD COLUMN aborted TEXT;
    """,
    """
    -- Meldungen („Fehler oder Idee melden“), die noch nicht angekommen sind (feedback.py)
    CREATE TABLE reports (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
    """,
]


def connect(path: Path) -> sqlite3.Connection:
    # check_same_thread=False: FastAPI öffnet die Verbindung (Dependency) und bearbeitet die Anfrage oft in
    # verschiedenen Threads. Sicher, weil jede Verbindung nur einer Anfrage gehört und nie gleichzeitig benutzt wird.
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode = WAL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(f"BEGIN; {sql}; PRAGMA user_version = {number}; COMMIT;")
