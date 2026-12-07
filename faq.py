"""FAQ page (/faq): the questions new (and old) Trees ask, in English and Spanish.

Each section has a title and items; each item has a stable id (used as #anchor, so links like
treesinspace.net/faq#iam keep working) and q / a in "en" and "es". Answers are trusted HTML
written here (links, <code>), so keep them short and never put user data in them.
tests/test_faq.py checks that both languages have every question and answer.

To add a question: append an item to the right section, in both languages.
"""
from markupsafe import Markup

SECTIONS = [
    {
        "id": "group",
        "title": {"en": "🌲 The group", "es": "🌲 El grupo"},
        "items": [
            {
                "id": "what",
                "q": {"en": "What is Trees in Space?",
                      "es": "¿Qué es Trees in Space?"},
                "a": {"en": "A group of friends who play Halo together on Xbox. It started in "
                            "Halo 5 and has had game nights in Halo Infinite since launch (Nov "
                            "2021). This site and TreeBot (the bot in our GroupMe chat) are a "
                            "hobby project of the group. Our story is on "
                            "<a href=\"/roots\">Trees Roots</a> and the "
                            "<a href=\"/halo5\">Halo 5 Archive</a>.",
                      "es": "Un grupo de amigos que juega Halo en Xbox. Empezó en Halo 5 y tiene "
                            "noches de juego en Halo Infinite desde su lanzamiento (nov 2021). "
                            "Este sitio y TreeBot (el bot de nuestro chat de GroupMe) son un "
                            "proyecto por gusto del grupo. Nuestra historia está en "
                            "<a href=\"/roots\">Trees Roots</a> y en el "
                            "<a href=\"/halo5\">Halo 5 Archive</a>."},
            },
            {
                "id": "join",
                "q": {"en": "How do I become a Tree?",
                      "es": "¿Cómo me vuelvo Tree?"},
                "a": {"en": "Being in the Trees in Space GroupMe chat is what makes you a Tree. "
                            "People get invited after playing with the group for a while. Once "
                            "you're in, send <code>iam! &lt;your gamertag&gt;</code> and the bot "
                            "adds you to the <a href=\"/members\">members</a>.",
                      "es": "Estar en el chat de GroupMe de Trees in Space es lo que te hace "
                            "Tree. Se invita a quien ya lleva un tiempo jugando con el grupo. "
                            "Ya adentro, manda <code>iam! &lt;tu gamertag&gt;</code> y el bot te "
                            "agrega a los <a href=\"/members\">miembros</a>."},
            },
            {
                "id": "honorary",
                "q": {"en": "What is an Honorary Tree?",
                      "es": "¿Qué es un Honorary Tree?"},
                "a": {"en": "Someone the group named who plays on our side but is not a Tree "
                            "(yet). They are on <a href=\"/wingmen\">Wingmen</a>; if they join "
                            "the chat they \"graduate\" and get their own player page.",
                      "es": "Alguien que el grupo nombró, que juega de nuestro lado pero (aún) "
                            "no es Tree. Están en <a href=\"/wingmen\">Wingmen</a>; si entran al "
                            "chat se \"gradúan\" y tienen su propia página de jugador."},
            },
            {
                "id": "when",
                "q": {"en": "When does the group play?",
                      "es": "¿Cuándo juega el grupo?"},
                "a": {"en": "Most nights, roughly 8 pm to 2 am Central time (Mexico City). The "
                            "<a href=\"/calendar\">calendar</a> has every night we played, who "
                            "came and the recap.",
                      "es": "Casi todas las noches, más o menos de 8 pm a 2 am hora del centro "
                            "(Ciudad de México). El <a href=\"/calendar\">calendario</a> tiene "
                            "cada noche que jugamos, quién vino y el resumen."},
            },
        ],
    },
    {
        "id": "bot",
        "title": {"en": "🤖 TreeBot & GroupMe", "es": "🤖 TreeBot y GroupMe"},
        "items": [
            {
                "id": "iam",
                "q": {"en": "How do I link my gamertag?",
                      "es": "¿Cómo ligo mi gamertag?"},
                "a": {"en": "Write <code>iam! &lt;gamertag&gt;</code> in the chat, once. That "
                            "links your GroupMe name to your Xbox gamertag, so "
                            "<code>mystats!</code>, the gallery and tags know who you are.",
                      "es": "Escribe <code>iam! &lt;gamertag&gt;</code> en el chat, una vez. "
                            "Eso liga tu nombre de GroupMe con tu gamertag de Xbox, para que "
                            "<code>mystats!</code>, la galería y las etiquetas sepan quién eres."},
            },
            {
                "id": "commands",
                "q": {"en": "What can the bot do?",
                      "es": "¿Qué puede hacer el bot?"},
                "a": {"en": "Send <code>menu!</code> for the full list. The favorites: "
                            "<code>ggs</code> (tonight's recap), <code>mystats!</code> (your "
                            "stats and your page), <code>wanted!</code> (top rivals), "
                            "<code>records! &lt;map or mode&gt;</code>, <code>howto!</code> "
                            "(picture guide for clips) and <code>snakemagic!</code>.",
                      "es": "Manda <code>menu!</code> para ver la lista completa. Los favoritos: "
                            "<code>ggs</code> (resumen de la noche), <code>mystats!</code> (tus "
                            "stats y tu página), <code>wanted!</code> (rivales top), "
                            "<code>records! &lt;mapa o modo&gt;</code>, <code>howto!</code> "
                            "(guía con imagen para clips) y <code>snakemagic!</code>."},
            },
            {
                "id": "ggs",
                "q": {"en": "What happens when someone says ggs?",
                      "es": "¿Qué pasa cuando alguien dice ggs?"},
                "a": {"en": "The bot posts the recap of the night (games, wins and losses, "
                            "awards) with a link to that night's page. It takes about a minute "
                            "and has a 5-minute cooldown. If nobody says ggs, the bot posts the "
                            "recap on its own at 6 am, only once per night.",
                      "es": "El bot publica el resumen de la noche (partidas, victorias y "
                            "derrotas, premios) con el link a la página de esa noche. Tarda "
                            "como un minuto y tiene 5 minutos de espera entre uno y otro. Si "
                            "nadie dice ggs, el bot publica el resumen solo a las 6 am, una "
                            "sola vez por noche."},
            },
            {
                "id": "silent",
                "q": {"en": "The bot didn't answer me. Why?",
                      "es": "El bot no me contestó. ¿Por qué?"},
                "a": {"en": "Commands must be the first thing in the message and spelled like "
                            "in <code>menu!</code>. Some need <code>iam!</code> first. If it "
                            "still stays quiet, tell an admin.",
                      "es": "Los comandos deben ir al inicio del mensaje y escritos como en "
                            "<code>menu!</code>. Algunos necesitan <code>iam!</code> antes. Si "
                            "sigue sin contestar, avísale a un admin."},
            },
        ],
    },
    {
        "id": "stats",
        "title": {"en": "📊 Stats, nights & awards", "es": "📊 Stats, noches y premios"},
        "items": [
            {
                "id": "group-game",
                "q": {"en": "What counts as a group game?",
                      "es": "¿Qué cuenta como partida del grupo?"},
                "a": {"en": "A game with 2 or more Trees on the same team. Nights, recaps, "
                            "awards and Shenanigans only count group games.",
                      "es": "Una partida con 2 o más Trees en el mismo equipo. Las noches, "
                            "resúmenes, premios y Shenanigans solo cuentan partidas del grupo."},
            },
            {
                "id": "night",
                "q": {"en": "Why is my 1 am game under the day before?",
                      "es": "¿Por qué mi partida de la 1 am sale en el día anterior?"},
                "a": {"en": "A night runs from 4 pm to 10 am the next morning (Mexico City "
                            "time), so everything after midnight belongs to the night it "
                            "started.",
                      "es": "Una noche va de las 4 pm a las 10 am del día siguiente (hora de "
                            "Ciudad de México), así que todo lo que pasa después de medianoche "
                            "es de la noche en que empezó."},
            },
            {
                "id": "update",
                "q": {"en": "When do the stats update?",
                      "es": "¿Cuándo se actualizan las stats?"},
                "a": {"en": "The bot pulls the night's games at about 2:47 am (Mexico City) and "
                            "posts the awards right after. <code>ggs</code> reads the latest "
                            "games when you ask. Pages can take up to 5 minutes to show "
                            "changes.",
                      "es": "El bot baja las partidas de la noche a eso de las 2:47 am (Ciudad "
                            "de México) y publica los premios justo después. <code>ggs</code> "
                            "lee las partidas más recientes cuando lo pides. Las páginas pueden "
                            "tardar hasta 5 minutos en mostrar cambios."},
            },
            {
                "id": "awards",
                "q": {"en": "How are the night's awards picked?",
                      "es": "¿Cómo se eligen los premios de la noche?"},
                "a": {"en": "👑 <b>MVP</b>: best personal score per game (KDA breaks ties). "
                            "📈 <b>Most improved</b>: biggest jump in KDA vs. your own 30-day "
                            "average. 🛡️ <b>Objective MVP</b>: most objective points (flags, "
                            "captures, scores) per objective game. 🤝 <b>Best duo</b>: best win "
                            "rate together, with 5+ games and at least 50 %. You need to play a "
                            "good part of the night's games to qualify. Only good news is "
                            "posted.",
                      "es": "👑 <b>MVP</b>: mejor personal score por partida (el KDA desempata). "
                            "📈 <b>Most improved</b>: el que más subió su KDA contra su propio "
                            "promedio de 30 días. 🛡️ <b>Objective MVP</b>: más puntos de "
                            "objetivo (banderas, capturas, scores) por partida de objetivo. "
                            "🤝 <b>Best duo</b>: mejor % de victorias juntos, con 5+ partidas y "
                            "al menos 50 %. Hay que jugar buena parte de las partidas de la "
                            "noche para calificar. Solo se publican buenas noticias."},
            },
            {
                "id": "records",
                "q": {"en": "Why doesn't my win count as a record?",
                      "es": "¿Por qué mi victoria no cuenta como récord?"},
                "a": {"en": "Group rule: a record only counts with at least 5 Trees on the "
                            "winning team. See every record on <a href=\"/records\">Records</a>.",
                      "es": "Regla del grupo: un récord solo cuenta con al menos 5 Trees en el "
                            "equipo ganador. Todos los récords están en "
                            "<a href=\"/records\">Records</a>."},
            },
            {
                "id": "wanted",
                "q": {"en": "How do Most Wanted bounties work?",
                      "es": "¿Cómo funcionan las recompensas de Most Wanted?"},
                "a": {"en": "Rivals we keep meeting in group games get a bounty: 100 cR per "
                            "game against us, +250 for every game they win, −150 for every game "
                            "we win. Anyone with 10+ encounters in a year shows up on their own; "
                            "the ones the group declares go on the "
                            "<a href=\"/blacklist\">Black List</a>. See "
                            "<a href=\"/most-wanted\">Most Wanted</a>.",
                      "es": "Los rivales que nos topamos seguido en partidas del grupo tienen "
                            "recompensa: 100 cR por partida contra nosotros, +250 por cada una "
                            "que ganan y −150 por cada una que ganamos. Quien tenga 10+ "
                            "encuentros en un año aparece solo; los que el grupo declara van a "
                            "la <a href=\"/blacklist\">Black List</a>. Mira "
                            "<a href=\"/most-wanted\">Most Wanted</a>."},
            },
            {
                "id": "shenanigans",
                "q": {"en": "What are Shenanigans?",
                      "es": "¿Qué son los Shenanigans?"},
                "a": {"en": "The games we tell stories about: <b>Perfect Games</b> (the whole "
                            "other team quit before the end), <b>Hold the Flag</b> (flag games "
                            "kept going on purpose) and the <b>69 Club</b> (Slayer games where "
                            "the other team ended on exactly 69). See "
                            "<a href=\"/shenanigans\">Shenanigans</a>.",
                      "es": "Las partidas de las que contamos historias: <b>Perfect Games</b> "
                            "(todo el otro equipo se salió antes del final), <b>Hold the "
                            "Flag</b> (partidas de bandera alargadas a propósito) y el "
                            "<b>69 Club</b> (partidas de Slayer donde el otro equipo terminó en "
                            "69 exactos). Mira <a href=\"/shenanigans\">Shenanigans</a>."},
            },
            {
                "id": "games",
                "q": {"en": "Which Halo games are on the site?",
                      "es": "¿Qué juegos de Halo hay en el sitio?"},
                "a": {"en": "Halo Infinite has the full stats. Halo 5 has its own "
                            "<a href=\"/halo5\">archive</a> (2015–2022). MCC games are being "
                            "saved and will show up on the site later. Clips from all three "
                            "go on TreesTV.",
                      "es": "Halo Infinite tiene las stats completas. Halo 5 tiene su propio "
                            "<a href=\"/halo5\">archivo</a> (2015–2022). Las partidas de MCC se "
                            "están guardando y aparecerán en el sitio más adelante. Los clips "
                            "de los tres van a TreesTV."},
            },
        ],
    },
    {
        "id": "clips",
        "title": {"en": "🎬 TreesTV (clips & captures)", "es": "🎬 TreesTV (clips y capturas)"},
        "items": [
            {
                "id": "upload",
                "q": {"en": "How do I put my clip on TreesTV?",
                      "es": "¿Cómo subo mi clip a TreesTV?"},
                "a": {"en": "Share it from the Xbox app to the GroupMe chat and reply "
                            "<code>ok</code> when the bot asks, or send it with "
                            "<code>upload!</code> plus a title, @Trees, night and #tags, then "
                            "<code>confirm!</code>. Step by step with pictures: "
                            "<a href=\"/howto/upload\">howto</a> (or <code>howto!</code> in the "
                            "chat).",
                      "es": "Compártelo desde la app de Xbox al chat de GroupMe y contesta "
                            "<code>ok</code> cuando el bot pregunte, o mándalo con "
                            "<code>subir!</code> más un título, @Trees, noche y #tags, y luego "
                            "<code>confirmar!</code>. Paso a paso con imágenes: "
                            "<a href=\"/howto/upload\">howto</a> (o <code>howto!</code> en el "
                            "chat)."},
            },
            {
                "id": "autoclips",
                "q": {"en": "Can my Xbox clips be added on their own?",
                      "es": "¿Mis clips de Xbox se pueden agregar solos?"},
                "a": {"en": "Yes, you choose: <code>autoclips! on</code> (added on their own), "
                            "<code>autoclips! ask</code> (offered in the morning post) or "
                            "<code>autoclips! off</code> (never).",
                      "es": "Sí, tú eliges: <code>autoclips! sí</code> (se agregan solos), "
                            "<code>autoclips! preguntar</code> (se ofrecen en el post de la "
                            "mañana) o <code>autoclips! no</code> (nunca)."},
            },
            {
                "id": "halo-only",
                "q": {"en": "Can I post clips from other games?",
                      "es": "¿Puedo subir clips de otros juegos?"},
                "a": {"en": "No, TreesTV is Halo only: Infinite, MCC and Halo 5.",
                      "es": "No, TreesTV es solo de Halo: Infinite, MCC y Halo 5."},
            },
            {
                "id": "manage",
                "q": {"en": "How do I fix or remove a clip?",
                      "es": "¿Cómo corrijo o quito un clip?"},
                "a": {"en": "Open <a href=\"/manage\">/manage</a>, tap Log in and send the code "
                            "it shows with <code>login! 123456</code> in the chat. You can edit "
                            "what you uploaded and tag Trees in anything. Or ask an admin.",
                      "es": "Abre <a href=\"/manage\">/manage</a>, toca Log in y manda el código "
                            "que te muestra con <code>entrar! 123456</code> en el chat. Puedes "
                            "editar lo que subiste y etiquetar Trees en lo que sea. O pídeselo a "
                            "un admin."},
            },
        ],
    },
    {
        "id": "site",
        "title": {"en": "📱 The site", "es": "📱 El sitio"},
        "items": [
            {
                "id": "app",
                "q": {"en": "Can I have the site as an app on my phone?",
                      "es": "¿Puedo tener el sitio como app en el celular?"},
                "a": {"en": "Yes: tap <b>Get the app</b> at the bottom of any page and follow "
                            "the guide for iPhone, Android or computer.",
                      "es": "Sí: toca <b>Get the app</b> abajo en cualquier página y sigue la "
                            "guía para iPhone, Android o computadora."},
            },
            {
                "id": "my-page",
                "q": {"en": "Where is my player page?",
                      "es": "¿Dónde está mi página de jugador?"},
                "a": {"en": "Tap your picture on <a href=\"/members\">Members</a>, search your "
                            "gamertag at the top, or send <code>mystats!</code> in the chat for "
                            "the link.",
                      "es": "Toca tu foto en <a href=\"/members\">Members</a>, busca tu gamertag "
                            "arriba, o manda <code>mystats!</code> en el chat para el link."},
            },
            {
                "id": "ideas",
                "q": {"en": "I have an idea for the site. Where do I send it?",
                      "es": "Tengo una idea para el sitio. ¿Dónde la mando?"},
                "a": {"en": "There's a Suggestion Box at the bottom of every page (every idea is "
                            "carefully reviewed 😏). For real: tell Hidan MX in the chat.",
                      "es": "Hay un buzón de sugerencias abajo en cada página (cada idea se "
                            "revisa con mucho cuidado 😏). Ya en serio: díselo a Hidan MX en el "
                            "chat."},
            },
            {
                "id": "admins",
                "q": {"en": "Who runs the site and what data does it keep?",
                      "es": "¿Quién lleva el sitio y qué datos guarda?"},
                "a": {"en": "The group's admins: Hidan MX, Man Of War, Vinndicationn and "
                            "Hmmvvee98. It only keeps the members' Halo stats, gamertags and the "
                            "clips they chose to publish; no ads, no tracking. Details in the "
                            "<a href=\"/privacy\">Privacy Policy</a> and "
                            "<a href=\"/terms\">Terms</a>.",
                      "es": "Los admins del grupo: Hidan MX, Man Of War, Vinndicationn y "
                            "Hmmvvee98. Solo guarda las stats de Halo de los miembros, sus "
                            "gamertags y los clips que decidieron publicar; sin anuncios ni "
                            "rastreo. Detalles en la <a href=\"/privacy\">Política de "
                            "privacidad</a> y los <a href=\"/terms\">Términos</a>."},
            },
        ],
    },
]

LANGS = ("en", "es")


def page_data(lang):
    """Sections in one language, answers marked safe for the template."""
    lang = lang if lang in LANGS else "en"
    return [{"id": s["id"], "title": s["title"][lang],
             "items": [{"id": i["id"], "q": i["q"][lang], "a": Markup(i["a"][lang])}
                       for i in s["items"]]}
            for s in SECTIONS]
