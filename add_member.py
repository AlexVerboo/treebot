"""
Agrega un miembro nuevo: lo busca en Xbox (para usar el gamertag exacto) y lo escribe
en la columna Gamertag de "Trees in Space Members" y en la hoja "Roles".

Se corre desde GitHub Actions: workflow "Add member" (pide el gamertag). Cuando lo arranca el
bot por "iam!", también recibe el ID y el nombre de GroupMe: los escribe en la fila del miembro
y avisa en GroupMe cómo salió (GROUPME_BOT_ID).
Mismas variables de entorno que records_updater.py. Requiere Python 3.11+.
"""

import argparse
import asyncio
import os
import sys

import requests

import sheets
from records_updater import api, log, short_err
from player_stats_updater import ensure_roles_sheet


async def xbox_gamertag(gamertag):
    from aiohttp import ClientSession
    from spnkr import AzureApp, HaloInfiniteClient
    import halo_auth

    app = AzureApp(os.environ["AZURE_CLIENT_ID"], os.environ["AZURE_CLIENT_SECRET"],
                   "https://localhost")
    async with ClientSession() as session:
        player = await halo_auth.login(session, app)
        client = HaloInfiniteClient(session=session,
                                    spartan_token=player.spartan_token.token,
                                    clearance_token=player.clearance_token.token)
        user = await api(client.profile.get_user_by_gamertag, gamertag)
        return user.gamertag


def post(text):
    """Mensaje a GroupMe (solo cuando el alta viene de iam!)."""
    bot_id = os.getenv("GROUPME_BOT_ID")
    if not bot_id:
        log("---- GroupMe ----\n" + text)
        return
    try:
        requests.post("https://api.groupme.com/v3/bots/post",
                      json={"bot_id": bot_id, "text": text}, timeout=10).raise_for_status()
    except Exception as e:
        log(f"(no pude avisar en GroupMe: {short_err(e)})")


def main(gamertag, groupme_id="", groupme_name=""):
    typed = gamertag
    try:
        gamertag = asyncio.run(xbox_gamertag(gamertag))
        log(f"Encontrado en Xbox como '{gamertag}'")
    except Exception as e:
        if groupme_id:
            post(f"I couldn't find '{typed}' on Xbox 🤔 Check how it's spelled and send "
                 "iam! <gamertag> again.")
        sys.exit(f"No encontré '{gamertag}' en Xbox ({short_err(e)}). Revisa cómo se escribe.")

    book = sheets._get_book()
    ws = book.worksheet(sheets.MEMBERS_SHEET)
    rows = ws.get_all_values()
    cols, start = sheets.members_layout(rows)
    members = sheets.member_rows(rows)
    current = [m["gamertag"] for m in members]
    if gamertag.lower() in (c.lower() for c in current):
        log(f"'{gamertag}' ya estaba en {sheets.MEMBERS_SHEET}")
    else:
        row = max([m["row"] for m in members] + [start]) + 1
        ws.update_cell(row, cols["gamertag"] + 1, gamertag)
        log(f"Agregado a {sheets.MEMBERS_SHEET}, fila {row}")
        current.append(gamertag)
        members.append({"gamertag": gamertag, "groupme_id": "", "row": row})
    ensure_roles_sheet(book, current)
    if groupme_id:
        link(members, gamertag, groupme_id, groupme_name)


def link(members, gamertag, groupme_id, groupme_name):
    """Liga el ID de GroupMe con el miembro (sin pisar el de otra persona) y avisa."""
    key = sheets._gt_key(gamertag)
    owner = next((m for m in members if m["groupme_id"] == str(groupme_id)), None)
    if owner and sheets._gt_key(owner["gamertag"]) != key:
        post(f"You're already linked to {owner['gamertag']}, so I didn't touch {gamertag}. "
             "My boss has to fix it.")
        return
    row = next(m for m in members if sheets._gt_key(m["gamertag"]) == key)
    if row["groupme_id"] and row["groupme_id"] != str(groupme_id):
        post(f"{gamertag} is already linked to someone else. I told my boss 👀")
        return
    sheets.link_groupme(row["row"], groupme_id, groupme_name)
    log(f"GroupMe {groupme_name} ({groupme_id}) ligado a {gamertag}")
    post(f"🌲 {gamertag} is officially a Tree in Space! I'm saving your last 90 days of "
         "games now (try mystats! in a few minutes) and the rest of your history, Halo 5 "
         "included, over the next hour or two.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Agrega un miembro a Trees in Space")
    ap.add_argument("gamertag")
    ap.add_argument("--groupme-id", default="")
    ap.add_argument("--groupme-name", default="")
    args = ap.parse_args()
    if not args.gamertag.strip():
        sys.exit('Uso: python add_member.py "Gamertag" [--groupme-id ID --groupme-name NOMBRE]')
    main(args.gamertag.strip(), args.groupme_id.strip(), args.groupme_name.strip())
