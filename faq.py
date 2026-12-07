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
        "id": "start",
        "title": {"en": "🌱 New around here", "es": "🌱 Recién llegado"},
        "items": [
            {
                "id": "join",
                "q": {"en": "I've been playing with you guys. How do I become a Tree?",
                      "es": "Ya juego con ustedes. ¿Cómo me vuelvo Tree?"},
                "a": {"en": "There's no form, no tryout and no bribe big enough (people have "
                            "asked). We just watch how you mesh with the rest of the group, and "
                            "then we decide together. If one Tree isn't on board, we respect "
                            "that. <b>Trees First.</b> Once you're in the GroupMe chat, you're a "
                            "Tree: send <code>iam! &lt;your gamertag&gt;</code> and the bot does "
                            "the paperwork.",
                      "es": "No hay formulario, ni prueba, ni soborno suficiente (ya lo han "
                            "intentado). Vemos cómo te acoplas con el resto del grupo y lo "
                            "decidimos juntos. Si un Tree no está de acuerdo, se respeta su "
                            "opinión. <b>Trees First.</b> Ya en el chat de GroupMe eres Tree: "
                            "manda <code>iam! &lt;tu gamertag&gt;</code> y el bot hace el "
                            "papeleo."},
            },
            {
                "id": "honorary",
                "q": {"en": "The site calls me a Wingman / Honorary Tree. Is that good?",
                      "es": "El sitio me dice Wingman / Honorary Tree. ¿Eso es bueno?"},
                "a": {"en": "Very good. Wingmen are randoms who keep ending up on our team (and "
                            "apparently survive it). Honorary Trees are the ones the group named "
                            "on purpose. Find yourself on <a href=\"/wingmen\">Wingmen</a>.",
                      "es": "Muy bueno. Los Wingmen son randoms que siguen cayendo en nuestro "
                            "equipo (y al parecer sobreviven). Los Honorary Trees son los que el "
                            "grupo nombró a propósito. Búscate en "
                            "<a href=\"/wingmen\">Wingmen</a>."},
            },
            {
                "id": "app",
                "q": {"en": "Can I have this as an app on my phone?",
                      "es": "¿Puedo tener esto como app en el celular?"},
                "a": {"en": "Yes. Tap <b>Get the app</b> at the bottom of any page and follow the "
                            "guide for iPhone, Android or computer. No app store, no updates, no "
                            "\"allow notifications\" begging.",
                      "es": "Sí. Toca <b>Get the app</b> abajo en cualquier página y sigue la "
                            "guía para iPhone, Android o computadora. Sin tienda de apps, sin "
                            "actualizaciones y sin rogarte por notificaciones."},
            },
            {
                "id": "my-page",
                "q": {"en": "Where are my stats?",
                      "es": "¿Dónde están mis stats?"},
                "a": {"en": "Tap your picture on <a href=\"/members\">Members</a>, search your "
                            "gamertag in the bar at the top, or send <code>mystats!</code> in "
                            "the chat. Viewer discretion is advised.",
                      "es": "Toca tu foto en <a href=\"/members\">Members</a>, busca tu gamertag "
                            "en la barra de arriba, o manda <code>mystats!</code> en el chat. "
                            "Se recomienda discreción."},
            },
            {
                "id": "when",
                "q": {"en": "When do you guys play?",
                      "es": "¿Cuándo juegan?"},
                "a": {"en": "Most nights, roughly 8 pm to 2 am Central time, or until someone "
                            "says \"that's it for me boys\" and then plays three more. The "
                            "<a href=\"/calendar\">calendar</a> has every night, who showed up "
                            "and how it went.",
                      "es": "Casi todas las noches, más o menos de 8 pm a 2 am hora del centro, "
                            "o hasta que alguien dice \"that's it for me boys\" y luego juega "
                            "tres más. El <a href=\"/calendar\">calendario</a> tiene cada noche, "
                            "quién llegó y cómo nos fue."},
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
                "a": {"en": "Write <code>iam! &lt;gamertag&gt;</code> in the chat, once. Now the "
                            "bot knows who you are, which is more than some of us can say on a "
                            "Monday. It unlocks <code>mystats!</code>, clips and tags.",
                      "es": "Escribe <code>iam! &lt;gamertag&gt;</code> en el chat, una vez. "
                            "Ahora el bot sabe quién eres, que es más de lo que algunos podemos "
                            "decir un lunes. Con eso funcionan <code>mystats!</code>, los clips "
                            "y las etiquetas."},
            },
            {
                "id": "commands",
                "q": {"en": "What can the bot do?",
                      "es": "¿Qué puede hacer el bot?"},
                "a": {"en": "<code>menu!</code> has the full list. The hits: <code>ggs</code> "
                            "(tonight's recap), <code>mystats!</code>, <code>wanted!</code> "
                            "(who to hunt), <code>records! &lt;map or mode&gt;</code>, "
                            "<code>howto!</code> and <code>snakemagic!</code>. Asking it "
                            "<code>who is the best at halo?</code> is at your own risk.",
                      "es": "<code>menu!</code> tiene la lista completa. Los éxitos: "
                            "<code>ggs</code> (resumen de la noche), <code>mystats!</code>, "
                            "<code>wanted!</code> (a quién cazar), <code>records! &lt;mapa o "
                            "modo&gt;</code>, <code>howto!</code> y <code>snakemagic!</code>. "
                            "Preguntarle <code>who is the best at halo?</code> es bajo tu propio "
                            "riesgo."},
            },
            {
                "id": "ggs",
                "q": {"en": "What happens when someone says ggs?",
                      "es": "¿Qué pasa cuando alguien dice ggs?"},
                "a": {"en": "The bot posts the night's recap (games, W-L, awards) with a link to "
                            "that night's page. Give it about a minute, and it won't do it again "
                            "for 5. If everybody forgets to say ggs, the bot posts it on its own "
                            "at 6 am. Once. It's not a spammer.",
                      "es": "El bot publica el resumen de la noche (partidas, W-L, premios) con "
                            "el link a la página de esa noche. Tarda como un minuto y no lo "
                            "repite en 5. Si a todos se les olvida decir ggs, el bot lo publica "
                            "solo a las 6 am. Una vez. No es spammer."},
            },
            {
                "id": "silent",
                "q": {"en": "The bot ignored me. Rude?",
                      "es": "El bot me ignoró. ¿Grosero?"},
                "a": {"en": "Probably a typo: commands go first in the message and spelled like "
                            "in <code>menu!</code>. Some need <code>iam!</code> first. If it "
                            "still gives you the silent treatment, tell an admin.",
                      "es": "Seguro es un typo: los comandos van al inicio del mensaje y "
                            "escritos como en <code>menu!</code>. Algunos necesitan "
                            "<code>iam!</code> antes. Si te sigue aplicando la ley del hielo, "
                            "avísale a un admin."},
            },
        ],
    },
    {
        "id": "stats",
        "title": {"en": "📊 Stats, nights & awards", "es": "📊 Stats, noches y premios"},
        "items": [
            {
                "id": "group-game",
                "q": {"en": "Why doesn't my solo game show up on the night?",
                      "es": "¿Por qué mi partida solo no sale en la noche?"},
                "a": {"en": "Nights, recaps, awards and Shenanigans only count group games: 2 or "
                            "more Trees on the same team. Your solo games still count on your "
                            "own page, don't worry.",
                      "es": "Las noches, resúmenes, premios y Shenanigans solo cuentan partidas "
                            "del grupo: 2 o más Trees en el mismo equipo. Tus partidas solo sí "
                            "cuentan en tu página, tranquilo."},
            },
            {
                "id": "night",
                "q": {"en": "Why is my 1 am game under the day before?",
                      "es": "¿Por qué mi partida de la 1 am sale en el día anterior?"},
                "a": {"en": "A night runs from 4 pm to 10 am the next morning (Mexico City "
                            "time). Midnight doesn't end the night. Nobody here believes it "
                            "does.",
                      "es": "Una noche va de las 4 pm a las 10 am del día siguiente (hora de "
                            "Ciudad de México). La medianoche no termina la noche. Aquí nadie "
                            "cree eso."},
            },
            {
                "id": "update",
                "q": {"en": "I just played. Why isn't it on the site yet?",
                      "es": "Acabo de jugar. ¿Por qué no sale en el sitio?"},
                "a": {"en": "The bot pulls the night's games at about 2:47 am (Mexico City) and "
                            "posts the awards right after. <code>ggs</code> reads the latest "
                            "games when you ask. Pages can take up to 5 minutes to catch up.",
                      "es": "El bot baja las partidas de la noche a eso de las 2:47 am (Ciudad "
                            "de México) y publica los premios justo después. <code>ggs</code> "
                            "lee lo más reciente cuando lo pides. Las páginas pueden tardar "
                            "hasta 5 minutos en ponerse al día."},
            },
            {
                "id": "awards",
                "q": {"en": "How do I win MVP?",
                      "es": "¿Cómo gano MVP?"},
                "a": {"en": "👑 <b>MVP</b>: best personal score per game (KDA breaks ties). "
                            "📈 <b>Most improved</b>: biggest KDA jump vs. your own 30-day "
                            "average, so a bad month is a strategy. 🛡️ <b>Objective MVP</b>: "
                            "most flags, captures and scores per objective game. 🤝 <b>Best "
                            "duo</b>: best win rate together, 5+ games and at least 50 %. You "
                            "need to play a good part of the night to qualify. Only good news "
                            "gets posted; the \"Most Deaths\" award stays between friends.",
                      "es": "👑 <b>MVP</b>: mejor personal score por partida (el KDA desempata). "
                            "📈 <b>Most improved</b>: el que más sube su KDA contra su propio "
                            "promedio de 30 días, así que un mal mes es estrategia. 🛡️ "
                            "<b>Objective MVP</b>: más banderas, capturas y scores por partida "
                            "de objetivo. 🤝 <b>Best duo</b>: mejor % de victorias juntos, 5+ "
                            "partidas y al menos 50 %. Hay que jugar buena parte de la noche "
                            "para calificar. Solo se publican buenas noticias; el premio \"Most "
                            "Deaths\" se queda entre amigos."},
            },
            {
                "id": "records",
                "q": {"en": "We won big. Why isn't it a record?",
                      "es": "Ganamos con todo. ¿Por qué no es récord?"},
                "a": {"en": "House rule: a record needs at least 5 Trees on the winning team. "
                            "Three Trees and two randoms is a good game, not history. See them "
                            "all on <a href=\"/records\">Records</a>.",
                      "es": "Regla de la casa: un récord necesita al menos 5 Trees en el equipo "
                            "ganador. Tres Trees y dos randoms es una buena partida, no historia. "
                            "Todos están en <a href=\"/records\">Records</a>."},
            },
            {
                "id": "wanted",
                "q": {"en": "How do Most Wanted bounties work?",
                      "es": "¿Cómo funcionan las recompensas de Most Wanted?"},
                "a": {"en": "Rivals we keep meeting get a price on their head: 100 cR per game "
                            "against us, +250 every time they beat us, −150 every time we beat "
                            "them. 10+ encounters in a year and they show up on their own; the "
                            "truly personal ones go on the <a href=\"/blacklist\">Black "
                            "List</a>. Hunt them on <a href=\"/most-wanted\">Most Wanted</a>.",
                      "es": "Los rivales que nos topamos seguido tienen precio por su cabeza: "
                            "100 cR por partida contra nosotros, +250 cada vez que nos ganan y "
                            "−150 cada vez que les ganamos. Con 10+ encuentros en un año "
                            "aparecen solos; los que ya son personales van a la "
                            "<a href=\"/blacklist\">Black List</a>. Cázalos en "
                            "<a href=\"/most-wanted\">Most Wanted</a>."},
            },
            {
                "id": "shenanigans",
                "q": {"en": "What are Shenanigans?",
                      "es": "¿Qué son los Shenanigans?"},
                "a": {"en": "The games we brag about: <b>Perfect Games</b> (the whole other team "
                            "rage-quit), <b>Hold the Flag</b> (we could have scored, we chose "
                            "violence) and the <b>69 Club</b> (they finished on exactly 69. "
                            "Nice.). See <a href=\"/shenanigans\">Shenanigans</a>.",
                      "es": "Las partidas de las que presumimos: <b>Perfect Games</b> (todo el "
                            "otro equipo se salió de coraje), <b>Hold the Flag</b> (pudimos "
                            "anotar, elegimos la violencia) y el <b>69 Club</b> (terminaron en "
                            "69 exactos. Nice.). Mira <a href=\"/shenanigans\">Shenanigans</a>."},
            },
            {
                "id": "games",
                "q": {"en": "Does MCC or Halo 5 count?",
                      "es": "¿Cuenta MCC o Halo 5?"},
                "a": {"en": "Halo Infinite has the full stats. Halo 5 has its own "
                            "<a href=\"/halo5\">archive</a> (2015–2022), for the nostalgic. MCC "
                            "games are being saved and will show up later. Clips from all three "
                            "go on TreesTV.",
                      "es": "Halo Infinite tiene las stats completas. Halo 5 tiene su propio "
                            "<a href=\"/halo5\">archivo</a> (2015–2022), para los nostálgicos. "
                            "Las partidas de MCC se están guardando y saldrán más adelante. Los "
                            "clips de los tres van a TreesTV."},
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
                            "<code>ok</code> when the bot asks. Want it fancy? Send it with "
                            "<code>upload!</code> plus a title, @Trees, night and #tags, then "
                            "<code>confirm!</code>. Picture guide: <a href=\"/howto/upload\">"
                            "howto</a> (or <code>howto!</code> in the chat).",
                      "es": "Compártelo desde la app de Xbox al chat de GroupMe y contesta "
                            "<code>ok</code> cuando el bot pregunte. ¿Lo quieres elegante? "
                            "Mándalo con <code>subir!</code> más título, @Trees, noche y #tags, "
                            "y luego <code>confirmar!</code>. Guía con imágenes: "
                            "<a href=\"/howto/upload\">howto</a> (o <code>howto!</code> en el "
                            "chat)."},
            },
            {
                "id": "autoclips",
                "q": {"en": "Can my Xbox clips get there on their own?",
                      "es": "¿Mis clips de Xbox pueden llegar solos?"},
                "a": {"en": "Yes, your call: <code>autoclips! on</code> (they just show up), "
                            "<code>autoclips! ask</code> (offered in the morning post) or "
                            "<code>autoclips! off</code> (your fails stay private).",
                      "es": "Sí, tú decides: <code>autoclips! sí</code> (llegan solos), "
                            "<code>autoclips! preguntar</code> (se ofrecen en el post de la "
                            "mañana) o <code>autoclips! no</code> (tus fails se quedan en "
                            "privado)."},
            },
            {
                "id": "halo-only",
                "q": {"en": "Can I post clips from other games?",
                      "es": "¿Puedo subir clips de otros juegos?"},
                "a": {"en": "No. TreesTV is Halo only: Infinite, MCC and Halo 5. Your Fortnite "
                            "dance stays with you.",
                      "es": "No. TreesTV es solo de Halo: Infinite, MCC y Halo 5. Tu bailecito "
                            "de Fortnite se queda contigo."},
            },
            {
                "id": "manage",
                "q": {"en": "I typed the title wrong. How do I fix or remove a clip?",
                      "es": "Escribí mal el título. ¿Cómo corrijo o quito un clip?"},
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
        "title": {"en": "🛰️ Behind the scenes", "es": "🛰️ Detrás de cámaras"},
        "items": [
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
                "id": "built",
                "q": {"en": "How was this site made?",
                      "es": "¿Cómo se hizo este sitio?"},
                "a": {"en": "With a lot of game nights, a Google Sheet that got out of hand and "
                            "Hidan MX. The whole story (Halo API, bot, database, versions) is "
                            "on <a href=\"https://alexverboonen.com/cv/en/labs/trees-in-space.html\" "
                            "target=\"_blank\" rel=\"noopener\">his CV</a> ↗.",
                      "es": "Con muchas noches de juego, una hoja de Google que se salió de "
                            "control y Hidan MX. La historia completa (API de Halo, bot, base "
                            "de datos, versiones) está en <a "
                            "href=\"https://alexverboonen.com/cv/es/labs/trees-in-space.html\" "
                            "target=\"_blank\" rel=\"noopener\">su CV</a> ↗."},
            },
            {
                "id": "admins",
                "q": {"en": "Who's in charge, and what do you keep about me?",
                      "es": "¿Quién manda aquí y qué guardan de mí?"},
                "a": {"en": "The admins: Hidan MX, Man Of War, Vinndicationn and Hmmvvee98. We "
                            "keep your Halo stats, your gamertag and the clips you chose to "
                            "publish. No ads, no tracking, no selling your K/D to anyone (nobody "
                            "would buy it). Details: <a href=\"/privacy\">Privacy</a> and "
                            "<a href=\"/terms\">Terms</a>.",
                      "es": "Los admins: Hidan MX, Man Of War, Vinndicationn y Hmmvvee98. "
                            "Guardamos tus stats de Halo, tu gamertag y los clips que decidiste "
                            "publicar. Sin anuncios, sin rastreo, sin vender tu K/D a nadie "
                            "(nadie lo compraría). Detalles: <a href=\"/privacy\">Privacidad</a> "
                            "y <a href=\"/terms\">Términos</a>."},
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
