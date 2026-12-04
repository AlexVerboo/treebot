-- 014_tree_since: roughly when each member joined the group (tree_since.py, rule B).
--   tree_since          the date shown on the site: tree_since_manual if set, else the calculated one
--   tree_era            'Halo 5' (before Halo Infinite's launch, 15 Nov 2021) or 'Infinite'
--   tree_since_source   'calculated' | 'manual' (the optional "Tree since (override)" column of
--                       the Members sheet, empty by default)
--   tree_since_calc     what the rule gives, kept even when a manual date wins
--   first_h5_with_tree / first_inf_with_tree   first day they shared a match (Halo 5) or a team
--                       (Infinite, night date) with another member: a fun fact, not a join date
--   tree_since_at       last recompute (end of halo5-history, member-history, history blocks and
--                       the "tree-since" Database task)
ALTER TABLE players
    ADD COLUMN IF NOT EXISTS tree_since date,
    ADD COLUMN IF NOT EXISTS tree_era text,
    ADD COLUMN IF NOT EXISTS tree_since_source text,
    ADD COLUMN IF NOT EXISTS tree_since_calc date,
    ADD COLUMN IF NOT EXISTS first_h5_with_tree date,
    ADD COLUMN IF NOT EXISTS first_inf_with_tree date,
    ADD COLUMN IF NOT EXISTS tree_since_at timestamptz;
