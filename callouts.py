"""Name callouts: short clips of the Halo medal announcer saying a Tree's name.

Files live in static/sounds/names/ (mono MP3, 64 kbps, ~20 KB each). Pages only
download a clip when someone clicks its 🔊 button (preload="none"), so adding
clips does not make any page heavier.

To add one: drop the MP3 in static/sounds/names/ and add "Gamertag": "file.mp3"
below. Keys are matched without spaces and case-insensitively, like the rest of
the site (so "hidan mx" and "Hidan MX" are the same Tree).
"""

CALLOUTS = {
    "Andrew Says Ni": "andrew-says-ni.mp3",
    "cam 680": "cam.mp3",
    "ChrisRtoocool": "chrisrtoocool.mp3",
    "Corpses Ashes": "corpses-ashes.mp3",
    "Dark Samurai112": "dark-samurai.mp3",
    "Dem0nChi3f669": "demon-chief.mp3",
    "ElPrimoJorge": "primo-jorge.mp3",
    "Hidan MX": "hidan.mp3",
    "Hmmvvee98": "hmmvee.mp3",
    "IntangibleFancy": "fancy.mp3",
    "JRush77": "jrush.mp3",
    "K00PA00": "koopa.mp3",
    "Kaboose416": "kaboose.mp3",
    "lPHAT BURRITOl": "burrito.mp3",
    "Lt PooperNooper": "ty-simon.mp3",
    "Man Of War": "man-o-war.mp3",
    "Nugezilla": "nugezilla.mp3",
    "Nutrageous427": "nutrageous.mp3",
    "Sinova": "sinova.mp3",
    "snakemagic com": "snakemagic.mp3",
    "TheDuDEwithAGuN": "dude-with-a-gun.mp3",
    "Verlock": "verlock.mp3",
    "Vinndicationn": "vindication.mp3",
    # Pending: laying-pipe.mp3 is in the folder; add its gamertag here once
    # that Tree tells us which one is theirs.
}


def key(gamertag):
    return "".join(str(gamertag or "").split()).lower()


def callout_map(url_for):
    """{normalized gamertag: clip URL} for the page script (_callouts.html)."""
    return {key(gt): url_for("static", filename=f"sounds/names/{fn}")
            for gt, fn in CALLOUTS.items()}
