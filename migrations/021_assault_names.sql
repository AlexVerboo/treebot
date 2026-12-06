-- 021_assault_names: one name per map and Assault by its real name, everywhere on the site.
--
-- Halo files Assault as "Minigame" and gives it its own map versions ("Thunderhead Assault",
-- "Deadlock Sentry Defense"). New games are stored with the base map and the Assault name
-- (ingest.stored_mode, records_updater.clean_map_name); this renames the stored ones the same
-- way (records_updater.assault_mode: ranked and legacy variants keep "Minigame").
-- Rerun nights-backfill afterwards so the saved night summaries pick the names up.

UPDATE matches SET mode = CASE
        WHEN variant_name ILIKE ANY (ARRAY['%multi-bomb%', '%multibomb%']) THEN 'Assault: Multibomb'
        WHEN variant_name ILIKE ANY (ARRAY['%one bomb%', '%single bomb%']) THEN 'Assault: Single Bomb'
        WHEN variant_name ILIKE '%neutral bomb%' THEN 'Assault: Neutral Bomb'
        ELSE mode END
WHERE mode_category = 'MINIGAME' AND mode = 'Minigame' AND variant_name IS NOT NULL
  AND NOT (variant_name ILIKE ANY (ARRAY['%ranked%', '%legacy%']))
  AND NOT (coalesce(playlist_name, '') ILIKE ANY (ARRAY['%ranked%', '%legacy%']));

UPDATE matches SET map_name = regexp_replace(map_name, '\s+(Assault|Sentry Defense)\s*$', '', 'i')
WHERE map_name ~* '\S\s+(Assault|Sentry Defense)\s*$';

UPDATE night_games ng SET mode = m.mode
FROM matches m WHERE m.match_id = ng.match_id AND ng.mode = 'Minigame' AND m.mode <> 'Minigame';

UPDATE night_games SET map = regexp_replace(map, '\s+(Assault|Sentry Defense)\s*$', '', 'i')
WHERE map ~* '\S\s+(Assault|Sentry Defense)\s*$';
