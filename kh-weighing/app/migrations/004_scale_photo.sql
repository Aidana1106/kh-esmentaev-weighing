-- ИИ-функция «Вес с фото табло» (#63, ADR-004). Фото не храним – только что распознала модель,
-- чтобы считать, как часто весовщик исправляет её ответ (мониторинг качества в эксплуатации).
ALTER TABLE trips
    ADD COLUMN gross_ocr_kg integer CHECK (gross_ocr_kg BETWEEN 0 AND 100000),  -- вес, который подставила модель
    ADD COLUMN ocr_conf     real    CHECK (ocr_conf BETWEEN 0 AND 1);            -- уверенность модели
