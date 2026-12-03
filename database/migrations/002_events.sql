CREATE TABLE categories (
    key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    position INTEGER NOT NULL
);
INSERT INTO categories(key,label,position) VALUES
 ('personal','Personal',1),('familiar','Familiar',2),('consumo','Consumo',3),
 ('recuperacion','Recuperación',4),('psicologica','Psicológica',5),('fisica','Física',6),
 ('laboral','Laboral',7),('economica','Económica',8),('social','Social',9),('proyectos','Proyectos',10);

CREATE TABLE keywords (
    id INTEGER PRIMARY KEY,
    category_key TEXT NOT NULL REFERENCES categories(key) ON DELETE CASCADE,
    term TEXT NOT NULL,
    term_norm TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0.6,
    active INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'usuario',
    UNIQUE (category_key, term_norm)
);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    dedupe_key TEXT UNIQUE,
    category_key TEXT NOT NULL REFERENCES categories(key),
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendiente'
        CHECK (status IN ('pendiente','declarado','confirmado','contradictorio','hipotesis','descartado')),
    confidence REAL NOT NULL DEFAULT 0,
    terms TEXT,
    n_messages INTEGER NOT NULL DEFAULT 0,
    first_mention_at TEXT,
    last_mention_at TEXT,
    origin TEXT NOT NULL DEFAULT 'regla',   -- regla | ia | manual
    notes TEXT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE INDEX idx_events_status ON events(status);
CREATE INDEX idx_events_category ON events(category_key);

CREATE TABLE event_sources (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    fragment TEXT NOT NULL,
    matched_terms TEXT,
    PRIMARY KEY (event_id, message_id)
);

CREATE TABLE event_dates (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    date_from TEXT,
    date_to TEXT,
    precision TEXT NOT NULL,      -- exacta | mes | año | relativa | sin_año
    raw_expression TEXT,
    anchor_date TEXT,
    inferred INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'regla'
);
CREATE UNIQUE INDEX idx_event_dates_unique ON event_dates(
    event_id, COALESCE(message_id,0), COALESCE(raw_expression,''),
    COALESCE(date_from,''), COALESCE(date_to,''), precision, source);

CREATE TABLE reviews (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    action TEXT NOT NULL,
    old_status TEXT,
    new_status TEXT,
    note TEXT
);
