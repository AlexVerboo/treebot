"""howto! in GroupMe and /howto on the site: picture guides (infographics).

The pictures live in static/howto/<name>.png and are made from howto_art/<name>.html with
make_howto.py. Today there is one guide, "upload" (how to send a video to GroupMe so it ends up
on TreesTV); howto! with no word shows it, and so does howto! upload / howto! video / howto! clips.

GroupMe only shows pictures in a bot message when they are on GroupMe's own image service
(i.groupme.com). Without that URL the bot sends a link to treesinspace.net/howto/<name>, whose
preview card shows the picture. To make the bot post the picture itself, put the i.groupme.com
URL of the PNG in Render as HOWTO_UPLOAD_IMAGE (the m.groupme.com/uploads/... address
the web app shows also works: it is turned into the i.groupme.com one) (HOWTO_<NAME>_IMAGE for other guides).
"""
import os
import re

GUIDES = {
    "upload": {
        "title": "How to put your clip on TreesTV",
        "description": ("Send a Halo video to the Trees in Space GroupMe chat and the bot adds it "
                        "to TreesTV: iam!, share from the Xbox app, ok / upload!, confirm!."),
        "alt": ("Steps: 0) iam! your gamertag once. 1) Xbox app, Captures, Share, GroupMe. "
                "2) Send the video to the chat and reply ok to the bot, or type upload! with a "
                "title, @Trees, night, game and #tags in the same message. 3) Reply confirm! "
                "(or cancel!); it expires in 24 h. 4) Watch it on treesinspace.net/media."),
        "text": "🎬 How to put your clip on TreesTV",
        "words": {"", "upload", "uploads", "video", "videos", "clip", "clips", "subir", "tv",
                  "treestv"},
    },
}
DEFAULT = "upload"


def guide_for(arg):
    """Name of the guide that matches what follows howto! ('' → the default), or None."""
    word = (arg or "").strip().lower().lstrip("!").strip()
    for name, guide in GUIDES.items():
        if word == name or word in guide["words"]:
            return name
    return None


# The URL GroupMe's web app shows (copy image address) → the image service URL bots must use:
# m.groupme.com/uploads/<id>/1080x2122.original.png → i.groupme.com/1080x2122.png.<id>
_WEB_URL = re.compile(r"^https?://m\.groupme\.com/uploads/([0-9a-f]+)/(\d+x\d+)(?:\.original)?\.(\w+)",
                      re.I)


def to_image_service(url):
    m = _WEB_URL.match(url or "")
    if m:
        ident, size, ext = m.groups()
        return f"https://i.groupme.com/{size}.{ext.lower()}.{ident}"
    return url


def groupme_image(name):
    """i.groupme.com URL of the picture if one is set in Render, else None."""
    url = (os.getenv(f"HOWTO_{name.upper()}_IMAGE") or "").strip()
    return to_image_service(url) or None


def reply(arg, base_url):
    """(text, image_url or None) for howto! <arg>."""
    name = guide_for(arg)
    if not name:
        options = " · ".join(f"howto! {n}" for n in GUIDES)
        return f"🤔 I only have these guides: {options}", None
    page = f"{base_url}/howto/{name}"
    image = groupme_image(name)
    if image:
        return f"{GUIDES[name]['text']} (full size: {page})", image
    return f"{GUIDES[name]['text']} 👇\n{page}", None
