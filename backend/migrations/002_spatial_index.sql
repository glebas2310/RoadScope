CREATE VIRTUAL TABLE road_bounds USING rtree(row_id, west, east, south, north);
INSERT INTO road_bounds
SELECT segment.rowid,
       min(json_extract(vertex.value, '$[0]')), max(json_extract(vertex.value, '$[0]')),
       min(json_extract(vertex.value, '$[1]')), max(json_extract(vertex.value, '$[1]'))
FROM road_segments segment, json_each(segment.coordinates) vertex
GROUP BY segment.rowid;
CREATE TRIGGER road_bounds_insert AFTER INSERT ON road_segments
BEGIN
    INSERT INTO road_bounds
    SELECT NEW.rowid,
           min(json_extract(value, '$[0]')), max(json_extract(value, '$[0]')),
           min(json_extract(value, '$[1]')), max(json_extract(value, '$[1]'))
    FROM json_each(NEW.coordinates);
END;
CREATE TRIGGER road_bounds_delete AFTER DELETE ON road_segments
BEGIN
    DELETE FROM road_bounds WHERE row_id = OLD.rowid;
END;
