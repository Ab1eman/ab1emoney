-- 016: «На руках» — должник без обещания: учитывать его долг в прогнозе (галочка владельца, по умолчанию снята).
ALTER TABLE people ADD COLUMN in_forecast INTEGER NOT NULL DEFAULT 0;
