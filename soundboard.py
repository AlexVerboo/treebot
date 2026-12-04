"""Soundboard: every Halo announcer clip of the group on one page (/soundboard).

Two tabs: Sounds (the group's funny clips, static/sounds/fx/) and Trees (one
name callout per Tree). The "Welcome to Trees in Space" pad sits above both.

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

# The group's funny clips, in this order on the page: label -> file under static/sounds/fx/
# (mono MP3, 64 kbps, ~25 KB each). To add one: drop the file there and add a line.
SOUNDS = [
    ("Back Out", "back-out.mp3"),
    ("Broken Arrow", "broken-arrow.mp3"),
    ("Click Your Sticks", "click-your-sticks.mp3"),
    ("Clutch Touch", "clutch-touch.mp3"),
    ("Depot Defense", "depot-defense.mp3"),
    ("Do You Like New Shoes?", "new-shoes.mp3"),
    ("Don't Hold the Flag", "dont-hold-the-flag.mp3"),
    ("Ducks in a Bucket", "ducks-in-a-bucket.mp3"),
    ("Flies Water", "flies-water.mp3"),
    ("Golf Clap", "golf-clap.mp3"),
    ("Hold the Flag", "hold-the-flag.mp3"),
    ("Kevin James", "kevin-james.mp3"),
    ("One Shot with a Bullet on Your Name", "bullet-on-your-name.mp3"),
    ("Perfect Game", "perfect-game.mp3"),
    ("Player Left", "player-left.mp3"),
    ("Quick Cap", "quick-cap.mp3"),
    ("Rage Quit", "rage-quit.mp3"),
    ("Randoms", "randoms.mp3"),
    ("Randos", "randos.mp3"),
    ("Soft Off", "soft-off.mp3"),
    ("Spectacular 2026", "spectacular-2026.mp3"),
    ("That's Hot", "thats-hot.mp3"),
    ("This Is Not a Drill", "not-a-drill.mp3"),
    ("Very Happy F New Year", "happy-new-year.mp3"),
    ("Welcome to Infinite", "welcome-to-infinite.mp3"),
]

# Name clips with no gamertag in callouts.CALLOUTS yet: label -> file under static/sounds/names/.
# When that Tree says which gamertag is theirs, move it to callouts.CALLOUTS.
EXTRAS = {
    "LayingPipe": "laying-pipe.mp3",
}


def page_data(url_for, pics=None):
    """{"group", "sounds", "trees"}: one {label, src, gamertag?, gamerpic?} per clip."""
    pics = pics or {}
    group = [{"label": label, "src": url_for("static", filename=f"sounds/{fn}")}
             for label, fn in GROUP]
    sounds = [{"label": label, "src": url_for("static", filename=f"sounds/fx/{fn}")}
              for label, fn in SOUNDS]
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
    return {"group": group, "sounds": sounds, "trees": trees}
