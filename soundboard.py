"""Soundboard: every Halo announcer clip of the group on one page (/soundboard).

The clips are the same files the rest of the site uses (static/sounds/ and the
name callouts in callouts.py), so there is nothing new to keep in sync: a clip
added to callouts.CALLOUTS shows up here too. Clips that are not tied to a
gamertag yet go in EXTRAS.

The page only downloads a clip when someone taps it (preload="none"), so the
board weighs the same with 5 clips or 50. Gamerpics come from the DB when it is
there; without it the tiles show initials and the page still works.
"""

import callouts

# Clips that are not a Tree's gamertag callout: label -> file under static/sounds/.
GROUP = [
    ("Welcome to Trees in Space", "welcome-to-trees-in-space.mp3"),
]

# Name clips with no gamertag in callouts.CALLOUTS yet: label -> file under static/sounds/names/.
# When that Tree says which gamertag is theirs, move it to callouts.CALLOUTS.
EXTRAS = {
    "LayingPipe": "laying-pipe.mp3",
}


def page_data(url_for, pics=None):
    """{"group": [...], "trees": [...]} with one {label, src, gamertag?, gamerpic?} per clip."""
    pics = pics or {}
    group = [{"label": label, "src": url_for("static", filename=f"sounds/{fn}")}
             for label, fn in GROUP]
    trees = []
    for gt, fn in callouts.CALLOUTS.items():
        trees.append({"label": gt, "gamertag": gt,
                      "src": url_for("static", filename=f"sounds/names/{fn}"),
                      "gamerpic": pics.get(callouts.key(gt))})
    for label, fn in EXTRAS.items():
        trees.append({"label": label, "gamertag": None,
                      "src": url_for("static", filename=f"sounds/names/{fn}"),
                      "gamerpic": None})
    trees.sort(key=lambda t: t["label"].lower())
    return {"group": group, "trees": trees}
