-- Wektory fragmentów (pgvector) i opis konfiguracji, która je wytworzyła.
-- Liczba wymiarów (1024, bge-m3) jest częścią typu kolumny i indeksu HNSW:
-- jej zmiana oznacza nową migrację, a nie edycję tego pliku.
CREATE TABLE embedding_configs (
    id text PRIMARY KEY, -- <model>@<wymiary>
    config jsonb NOT NULL,
    config_sha256 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- chunk_id celowo nie ma klucza obcego do chunks: ponowny import migawki usuwa
-- i wstawia fragmenty od nowa, a wektory mają to przetrwać. Wektor jest ważny tylko,
-- gdy text_sha256 zgadza się z chunks.text_sha256.
CREATE TABLE chunk_embeddings (
    embedding_config_id text NOT NULL REFERENCES embedding_configs (id),
    chunk_id text NOT NULL,
    chunk_set_id text NOT NULL,
    text_sha256 text NOT NULL,
    embedding vector(1024) NOT NULL,
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (embedding_config_id, chunk_id)
);

-- Parametry indeksu powtarzają stałe HNSW_M i HNSW_EF_CONSTRUCTION
-- z app/embeddings_index.py (wchodzą do hasha konfiguracji przebiegu).
CREATE INDEX chunk_embeddings_hnsw_idx ON chunk_embeddings
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

-- Ponowne użycie wektorów dla tekstów już zakodowanych.
CREATE INDEX chunk_embeddings_text_sha256_idx ON chunk_embeddings (text_sha256);
