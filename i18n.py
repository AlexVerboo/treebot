"""The bot's texts in English and Spanish (gallery uploads: upload! / subir!; the manager /manage and login! / entrar!, keys p_*).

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
        "need_media": ("📎 I don't have that one: I only keep the photos and videos sent to the "
                       "chat in the last 30 days (since Dec 5, 2026). Send it again with upload! "
                       "in the same message."),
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
        "spotted": ("🎬 Halo clip? Ready to add it to TreesTV [{code}]: “{title}”\n"
                    "Reply ok to publish (or reply with title <text>, @Trees, night <date>, "
                    "game <name>). Not Halo? Ignore me, it expires in {hours} h."),
        "xbox_has_it": "👍 That clip already came from Xbox ({state}) → {url}",
        "xbox_state_approved": "on TreesTV",
        "xbox_state_uploading": "on its way to the channel",
        "nothing": "🤷 You have nothing waiting for confirm!.",
        "which": "🤔 You have several waiting: {codes}. Say confirm! <code> (or cancel! <code>).",
        "unknown_code": "🤷 I don't have anything waiting with the code {code}.",
        "not_yours": "✋ [{code}] is {owner}'s: only they (or an admin) can do that.",
        "off": "🎬 The gallery is closed right now 🔥 try later.",
        "image_failed": "⚠️ I couldn't save the picture right now, try confirm! [{code}] again later.",
        "login_off": "🔒 The gallery manager is off right now, try later.",
        "login_usage": "🔑 Open {url}, tap Log in and send the code it shows: login! 123456",
        "login_ok": "🔓 You're in, {gamertag}. Go back to the page 🌲",
        "login_expired": "⌛ That code expired: ask the page for a new one.",
        "login_unknown": "🤷 I don't know that code: check it on the page (6 digits).",
        "p_off": "The manager is off right now (no database or SESSION_SECRET). Try later.",
        "p_forbidden": "Not allowed from here.",
        "p_login": "Your session ended: log in again.",
        "p_missing": "That item is gone.",
        "p_field": "That change can't be made here.",
        "p_not_yours": "Only whoever uploaded it (or an admin) can change that. You can add Trees and #tags.",
        "p_status": "That status can't be set here.",
        "p_empty_title": "The title can't be empty.",
        "p_bad_game": "The gallery is Halo only: Infinite, MCC or Halo 5.",
        "p_bad_date": "I didn't get that date. Try: monday, last friday, dec 1, 12/01 or 2026-12-01.",
        "p_future_date": "That night hasn't happened yet 🙂",
        "p_bad_player": "One of those Trees is not a member.",
        "p_image_failed": "I couldn't save the picture right now. Try again later.",
        "p_bad_request": "Something is missing in the request.",
        "p_admins_only": "Only admins can do that.",
        "p_feed_delete": "Channel videos can't be deleted here (they would come back): hide it, or delete it on YouTube.",
        "p_cant_undo": "That change can't be undone any more.",
        "p_rename_same": "A rename can only change capitals and accents; to join two tags use Merge.",
        "p_no_r2": "Picture storage (Cloudflare R2) is not set up yet.",
        "p_limit": "That's {n} uploads in a day, the limit. Try tomorrow 🙂",
        "p_too_big": "That file is too big (25 MB max).",
        "p_not_image": "That file is not a picture I can read (JPG, PNG, WebP).",
        "p_bad_link": "That's not a YouTube link.",
        "p_video_private": "I can't see that video: it must be public or unlisted and allow embedding.",
        "p_need_night": "Pick the night of the clip.",
        "p_video_too_big": "That video is too big ({mb} MB max). Trim it on the Xbox or the phone first.",
        "p_not_video": "That file is not a video I can take (MP4, MOV, M4V, WebM, MKV).",
        "p_video_missing": "The video didn't arrive. Try sending it again.",
    },
    "es": {
        "usage": ("🎬 Para agregar un clip o captura a la galería, manda el video o la foto con "
                  "subir! en el mismo mensaje. Opcional: un título, @menciones, noche <fecha>, "
                  "juego <infinite|mcc|halo 5> y #tags. Ej.: subir! Killtacular 🔥 @Hidan "
                  "noche lunes #clutch"),
        "need_media": ("📎 No tengo ese: solo guardo las fotos y videos mandados al chat en los "
                       "últimos 30 días (desde el 5 dic 2026). Mándalo otra vez con subir! en el "
                       "mismo mensaje."),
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
        "spotted": ("🎬 ¿Clip de Halo? Listo para agregar a TreesTV [{code}]: “{title}”\n"
                    "Responde ok para publicarlo (o responde con título <texto>, @Trees, "
                    "noche <fecha>, juego <nombre>). ¿No es Halo? Ignórame, vence en {hours} h."),
        "xbox_has_it": "👍 Ese clip ya llegó desde Xbox ({state}) → {url}",
        "xbox_state_approved": "en TreesTV",
        "xbox_state_uploading": "subiendo al canal",
        "nothing": "🤷 No tienes nada esperando confirmar!.",
        "which": ("🤔 Tienes varios esperando: {codes}. Di confirmar! <código> "
                  "(o cancelar! <código>)."),
        "unknown_code": "🤷 No tengo nada pendiente con el código {code}.",
        "not_yours": "✋ [{code}] es de {owner}: solo él (o un admin) puede hacer eso.",
        "off": "🎬 La galería está cerrada ahorita 🔥 intenta más tarde.",
        "image_failed": ("⚠️ No pude guardar la imagen ahorita, intenta confirmar! [{code}] "
                         "más tarde."),
        "login_off": "🔒 El gestor de la galería está apagado ahorita, intenta más tarde.",
        "login_usage": "🔑 Abre {url}, toca Entrar y manda el código que te muestra: entrar! 123456",
        "login_ok": "🔓 Ya entraste, {gamertag}. Regresa a la página 🌲",
        "login_expired": "⌛ Ese código ya venció: pide otro en la página.",
        "login_unknown": "🤷 No conozco ese código: revísalo en la página (6 dígitos).",
        "p_off": "El gestor está apagado ahorita (sin base de datos o sin SESSION_SECRET). Intenta más tarde.",
        "p_forbidden": "No se permite desde aquí.",
        "p_login": "Se acabó tu sesión: vuelve a entrar.",
        "p_missing": "Ese elemento ya no existe.",
        "p_field": "Ese cambio no se puede hacer aquí.",
        "p_not_yours": "Solo quien lo subió (o un admin) puede cambiar eso. Tú puedes agregar Trees y #tags.",
        "p_status": "Ese estado no se puede poner aquí.",
        "p_empty_title": "El título no puede quedar vacío.",
        "p_bad_game": "La galería es solo de Halo: Infinite, MCC o Halo 5.",
        "p_bad_date": "No entendí esa fecha. Prueba: lunes, el viernes pasado, 1 dic, 01/12 o 2026-12-01.",
        "p_future_date": "Esa noche todavía no pasa 🙂",
        "p_bad_player": "Uno de esos Trees no es miembro.",
        "p_image_failed": "No pude guardar la imagen ahorita. Intenta más tarde.",
        "p_bad_request": "Falta algo en la petición.",
        "p_admins_only": "Solo los admins pueden hacer eso.",
        "p_feed_delete": "Los videos del canal no se borran aquí (regresarían): ocúltalo, o bórralo en YouTube.",
        "p_cant_undo": "Ese cambio ya no se puede deshacer.",
        "p_rename_same": "Renombrar solo cambia mayúsculas y acentos; para juntar dos tags usa Fusionar.",
        "p_no_r2": "El almacenamiento de imágenes (Cloudflare R2) todavía no está configurado.",
        "p_limit": "Ya van {n} subidas en un día, el límite. Intenta mañana 🙂",
        "p_too_big": "Ese archivo es muy grande (máx. 25 MB).",
        "p_not_image": "Ese archivo no es una imagen que pueda leer (JPG, PNG, WebP).",
        "p_bad_link": "Ese no es un enlace de YouTube.",
        "p_video_private": "No puedo ver ese video: debe ser público o no listado y permitir insertarse.",
        "p_need_night": "Elige la noche del clip.",
        "p_video_too_big": "Ese video es muy grande (máx. {mb} MB). Recórtalo antes en el Xbox o en el teléfono.",
        "p_not_video": "Ese archivo no es un video que pueda recibir (MP4, MOV, M4V, WebM, MKV).",
        "p_video_missing": "El video no llegó. Intenta mandarlo otra vez.",
    },
}


def t(lang, key, **kw):
    lang = lang if lang in MESSAGES else "en"
    return MESSAGES[lang][key].format(**kw)
