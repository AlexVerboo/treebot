"""The bot's texts in English and Spanish (gallery uploads for now: upload! / subir!).

The command word decides the language: upload! answers in English, subir! in Spanish, and every
later answer about that upload stays in the language it was started in (media.lang). Both
languages must have the same keys (tests/test_uploads.py checks it).
"""

MESSAGES = {
    "en": {
        "usage": ("🎬 To add a clip or capture to the gallery, send the video or photo with "
                  "upload! in the same message. Optional: a title, @mentions, night <date>, "
                  "game <infinite|mcc|halo 5> and #tags. E.g.: upload! Killtacular 🔥 @Hidan "
                  "night monday #clutch"),
        "need_media": ("📎 I can't see older messages: send the photo or video again with "
                       "upload! in the same message."),
        "not_linked": "🌲 Tell me who you are first: iam! <your Xbox gamertag>",
        "bad_date": ("📅 I didn't get the date \"{text}\". Try: tonight, yesterday, monday, "
                     "last friday, dec 1, 12/01 (month/day) or 2026-12-01."),
        "future_date": "📅 \"{text}\" hasn't happened yet 🙂",
        "bad_game": "🎮 The gallery is Halo only: game infinite, game mcc or game halo 5.",
        "unknown_people": "👀 I don't know {names} yet (they need iam! <gamertag>).",
        "ready": "Ready to add",
        "files": "{n} files",
        "night": "Night of {day}",
        "night_games": "{n} games · {record}",
        "night_one_game": "1 game · {record}",
        "night_no_games": "no group games",
        "with": "With: {names}",
        "howto": ("Reply confirm! to publish or cancel! to drop it. To fix it, reply to this "
                  "message with night <date>, game <name>, title <text>, @mentions or #tags. "
                  "Expires in {hours} h."),
        "clip": "Clip",
        "capture": "Capture",
        "confirmed": "✅ Added to the night of {day} → {url}",
        "confirmed_many": "✅ {n} added to the night of {day} → {url}",
        "cancelled": "🗑️ Dropped [{code}].",
        "expired": "⌛ [{code}] expired. Send upload! again with the photo or video.",
        "already": "👍 [{code}] is already in the gallery → {url}",
        "nothing": "🤷 You have nothing waiting for confirm!.",
        "which": "🤔 You have several waiting: {codes}. Say confirm! <code> (or cancel! <code>).",
        "unknown_code": "🤷 I don't have anything waiting with the code {code}.",
        "not_yours": "✋ [{code}] is {owner}'s: only they (or an admin) can do that.",
        "off": "🎬 The gallery is closed right now 🔥 try later.",
        "image_failed": "⚠️ I couldn't save the picture right now, try confirm! [{code}] again later.",
    },
    "es": {
        "usage": ("🎬 Para agregar un clip o captura a la galería, manda el video o la foto con "
                  "subir! en el mismo mensaje. Opcional: un título, @menciones, noche <fecha>, "
                  "juego <infinite|mcc|halo 5> y #tags. Ej.: subir! Killtacular 🔥 @Hidan "
                  "noche lunes #clutch"),
        "need_media": ("📎 No puedo ver mensajes anteriores: manda otra vez la foto o el video "
                       "con subir! en el mismo mensaje."),
        "not_linked": "🌲 Primero dime quién eres: iam! <tu gamertag de Xbox>",
        "bad_date": ("📅 No entendí la fecha \"{text}\". Prueba: hoy, ayer, lunes, el viernes "
                     "pasado, 1 dic, 01/12 (día/mes) o 2026-12-01."),
        "future_date": "📅 \"{text}\" todavía no pasa 🙂",
        "bad_game": "🎮 La galería es solo de Halo: juego infinite, juego mcc o juego halo 5.",
        "unknown_people": "👀 Todavía no conozco a {names} (les falta iam! <gamertag>).",
        "ready": "Listo para agregar",
        "files": "{n} archivos",
        "night": "Noche del {day}",
        "night_games": "{n} partidas · {record}",
        "night_one_game": "1 partida · {record}",
        "night_no_games": "sin partidas del grupo",
        "with": "Con: {names}",
        "howto": ("Responde confirmar! para publicar o cancelar! para descartar. Para corregir, "
                  "responde a este mensaje con noche <fecha>, juego <nombre>, título <texto>, "
                  "@menciones o #tags. Vence en {hours} h."),
        "clip": "Clip",
        "capture": "Captura",
        "confirmed": "✅ Agregado a la noche del {day} → {url}",
        "confirmed_many": "✅ {n} agregados a la noche del {day} → {url}",
        "cancelled": "🗑️ Descartado [{code}].",
        "expired": "⌛ [{code}] ya venció. Manda subir! otra vez con la foto o el video.",
        "already": "👍 [{code}] ya está en la galería → {url}",
        "nothing": "🤷 No tienes nada esperando confirmar!.",
        "which": ("🤔 Tienes varios esperando: {codes}. Di confirmar! <código> "
                  "(o cancelar! <código>)."),
        "unknown_code": "🤷 No tengo nada pendiente con el código {code}.",
        "not_yours": "✋ [{code}] es de {owner}: solo él (o un admin) puede hacer eso.",
        "off": "🎬 La galería está cerrada ahorita 🔥 intenta más tarde.",
        "image_failed": ("⚠️ No pude guardar la imagen ahorita, intenta confirmar! [{code}] "
                         "más tarde."),
    },
}


def t(lang, key, **kw):
    lang = lang if lang in MESSAGES else "en"
    return MESSAGES[lang][key].format(**kw)
