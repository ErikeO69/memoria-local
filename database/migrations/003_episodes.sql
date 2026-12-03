-- Episodios: grupos de acontecimientos que cuentan el mismo hecho o experiencia.
-- Solo existen aquí cuando TÚ los aceptas (o los creas a mano); las propuestas de la IA viven en ai.db.
CREATE TABLE episodes (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    theme TEXT,
    summary TEXT NOT NULL,
    period_text TEXT,
    differences TEXT,
    notes TEXT,
    origin TEXT NOT NULL DEFAULT 'ia_aceptado',   -- ia_aceptado | manual
    proposal_ref TEXT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE TABLE episode_members (
    episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    quote TEXT,
    message_id INTEGER,
    PRIMARY KEY (episode_id, event_id)
);
