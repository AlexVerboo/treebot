-- 011_shenanigans: data for /shenanigans (Perfect Games, Hold the Flag, 69 Club).
--   matches.variant_name                 public name of the game variant ('One Flag CTF'...), so
--                                        One Flag can be told apart from plain CTF (mode_category
--                                        is 'CTF' for both). NULL for matches stored before this.
--   match_rivals.present_at_completion   whether that player was still there when the game ended:
--   match_rivals.left_in_progress        a perfect game = every human of the other team left.
--                                        NULL for rows stored before this; the Database task
--                                        shenanigans-backfill fills the group wins again.
ALTER TABLE matches ADD COLUMN variant_name text;
ALTER TABLE match_rivals ADD COLUMN present_at_completion boolean;
ALTER TABLE match_rivals ADD COLUMN left_in_progress boolean;
