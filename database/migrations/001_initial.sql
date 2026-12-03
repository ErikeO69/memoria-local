CREATE TABLE sources (
    id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    original_name TEXT NOT NULL,
    member_path TEXT,
    parent_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
    fmt TEXT,
    origin TEXT,
    size_bytes INTEGER,
    stored_path TEXT,
    imported_at TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT
);

CREATE TABLE conversations (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    ext_id TEXT,
    title TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE (source_id, ext_id)
);

CREATE TABLE messages (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    speaker TEXT NOT NULL CHECK (speaker IN ('user','assistant','contact')),
    author_label TEXT,
    sent_at TEXT,          -- UTC ISO-8601; NULL si el origen no trae fecha (nunca se inventa)
    sent_at_raw TEXT,      -- fecha tal como aparecía en el origen
    text TEXT NOT NULL,
    kind TEXT NOT NULL,    -- text | voz | nota | correo
    modality TEXT NOT NULL DEFAULT 'indeterminado',
    on_active_branch INTEGER NOT NULL DEFAULT 1,
    ext_id TEXT,
    dedupe_key TEXT UNIQUE
);
CREATE INDEX idx_messages_conv ON messages(conversation_id, seq);
CREATE INDEX idx_messages_source ON messages(source_id);
CREATE INDEX idx_messages_sent ON messages(sent_at);

CREATE VIRTUAL TABLE messages_fts USING fts5(
    text, content='messages', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER messages_au AFTER UPDATE OF text ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE import_log (
    id INTEGER PRIMARY KEY,
    source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);

CREATE TABLE people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    relation TEXT,
    notes TEXT
);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
