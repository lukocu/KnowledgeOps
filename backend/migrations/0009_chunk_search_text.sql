-- Rozdzielenie tekstu dowodowego od tekstu wyszukiwania (S-12). `chunks.text`
-- i offsety zostają tekstem cytatów i okien dowodu. BM25, FTS i wektory dopasowują
-- `search_text`: sam `text` albo kontekst z LLM, pustą linię i `text`.
-- Bez kontekstu `search_text = text`, więc istniejące wektory zostają ważne.
-- Kolejność ma znaczenie: dodanie kolumny generowanej STORED po UPDATE przepisuje
-- tabelę, więc stare wersje wierszy nie trafiają do nowych indeksów ani do
-- statystyk BM25.
DROP INDEX chunks_search_idx;

ALTER TABLE chunks ADD COLUMN context text NULL;
-- SHA-256 `search_text`; liczy go import.
ALTER TABLE chunks ADD COLUMN search_sha256 text;
UPDATE chunks SET search_sha256 = text_sha256;
ALTER TABLE chunks ALTER COLUMN search_sha256 SET NOT NULL;

ALTER TABLE chunks ADD COLUMN search_text text GENERATED ALWAYS AS (
    CASE WHEN context IS NULL THEN text ELSE context || E'\n\n' || text END
) STORED;

-- `tsv` ma treść `search_text`, ale powtarza jego wyrażenie: kolumna generowana nie
-- może odwoływać się do innej kolumny generowanej. Usunięcie kolumny usuwa też
-- indeks `chunks_tsv_idx`.
ALTER TABLE chunks DROP COLUMN tsv;
ALTER TABLE chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
    to_tsvector(
        'english',
        CASE WHEN context IS NULL THEN text ELSE context || E'\n\n' || text END
    )
) STORED;
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);

-- Jedyny indeks ParadeDB na tabeli, z tym samym tokenizerem co w 0001.
CREATE INDEX chunks_search_idx ON chunks USING paradedb (
    id,
    chunk_set_id,
    (search_text::pdb.simple('stemmer=english', 'stopwords_language=english'))
);

-- Wektor jest ważny tylko, gdy search_sha256 zgadza się z chunks.search_sha256.
-- Dotychczasowe wartości są równe, więc wystarczy zmiana nazw.
ALTER TABLE chunk_embeddings RENAME COLUMN text_sha256 TO search_sha256;
ALTER INDEX chunk_embeddings_text_sha256_idx
    RENAME TO chunk_embeddings_search_sha256_idx;
