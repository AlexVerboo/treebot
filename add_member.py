"""
Agrega un miembro nuevo: lo busca en Xbox (para usar el gamertag exacto) y lo escribe
en la columna Gamertag de "Trees in Space Members" y en la hoja "Roles".

Se corre desde GitHub Actions: workflow "Add member" (pide el gamertag).
Mismas variables de entorno que records_updater.py. Requiere Python 3.11+.
"""

import asyncio
import os
import sys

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


def main(gamertag):
    try:
        gamertag = asyncio.run(xbox_gamertag(gamertag))
        log(f"Encontrado en Xbox como '{gamertag}'")
    except Exception as e:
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
    ensure_roles_sheet(book, current)


if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        sys.exit("Uso: python add_member.py \"Gamertag\"")
    main(sys.argv[1].strip())
