-- Migawka podkorpusu (S-12): powiązanie z pełną migawką i hash listy dokumentów.
-- Pełne migawki mają obie kolumny puste. Bez klucza obcego: w bazie eksperymentu
-- wiersza pełnej migawki nie ma.
ALTER TABLE snapshots ADD COLUMN parent_snapshot_id text NULL;
ALTER TABLE snapshots ADD COLUMN subset_sha256 text NULL;
