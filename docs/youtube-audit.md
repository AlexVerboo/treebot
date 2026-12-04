# YouTube upload: setup, Google verification and the YouTube API audit

Guía para encender la subida automática de videos ([`yt_upload.py`](../yt_upload.py)) y pasar los
dos trámites de Google. Las respuestas sugeridas van en inglés porque los formularios son en inglés.

## 0. Estado (4 dic 2026)

- [x] Proyecto de Google Cloud **Trees in Space** (`trees-in-space`), YouTube Data API v3 habilitada.
- [x] Google Auth Platform: app externa "Trees in Space", modo **Prueba**, página principal
      `https://treesinspace.net/`, `/privacy`, `/terms`, dominio autorizado `treesinspace.net`,
      sin logo. Único permiso: `https://www.googleapis.com/auth/youtube.upload` (sensible).
      Usuario de prueba: la cuenta dueña del canal.
- [x] Cliente OAuth **App de escritorio** (`treebot-uploader`), JSON descargado.
- [x] `treesinspace.net` verificado en Google Search Console (propiedad de dominio, Cloudflare).
- [ ] Secretos en GitHub y prueba en modo Prueba (paso 1).
- [ ] Video demo (paso 2).
- [ ] Verificación de Google (paso 3) y auditoría de YouTube (paso 4).

## 1. Encenderlo y probar (modo Prueba)

1. En tu compu: `python get_youtube_token.py client_secret_XXXX.json`. Elige el canal
   **Trees In Space**; "Configuración avanzada → Ir a Trees in Space" mientras la app no esté
   verificada. Copia el refresh token.
2. GitHub → Settings → Secrets and variables → Actions:
   - Secrets: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_UPLOAD_REFRESH_TOKEN`.
   - Variable: `YOUTUBE_AUTO_UPLOAD` = `1`. Para la primera prueba conviene
     `YT_PRIVACY` = `unlisted` o `private`.
3. Manda un clip al chat con `upload!` y confírmalo con `confirm!`.
4. Actions → **Upload to YouTube** → Run workflow (primero con "dry run" para ver la lista).
5. Lo esperado mientras el proyecto no está auditado: el video sube pero YouTube lo deja
   **privado** ("locked"). Si pediste `public`/`unlisted`, el job lo detecta, pone el candado y
   avisa en #bot-alerts. Con `YT_PRIVACY=private` no hay candado: sirve para grabar el demo.
   El clip sigue en el sitio desde GroupMe.
6. Después de la auditoría: Actions → **Database** → `youtube-unlock` (producción). El clip del
   candado se vuelve a subir; borra a mano en YouTube Studio la copia privada vieja.

Ojo: en modo Prueba el refresh token vence a los **7 días** (`invalid_grant` en el log). Repite
el paso 1.1 y actualiza el secreto. Cuando la app esté publicada y verificada ya no vence.

## 2. Video demo (sirve para los dos trámites)

Súbelo a YouTube como **no listado**, 2–4 minutos, en inglés (o con subtítulos en inglés):

1. treesinspace.net: portada → /media → /privacy y /terms (que se vea el dominio).
2. En el chat de GroupMe: un video con `upload! Test clip @Hidan MX`, el resumen del bot y `confirm!`.
3. La pantalla de consentimiento de Google al correr `get_youtube_token.py`: que se vea en la
   barra de direcciones el **client_id** completo, el nombre "Trees in Space" y el permiso
   "Manage your YouTube videos". Elegir el canal Trees In Space y aceptar.
4. GitHub Actions → **Upload to YouTube** corriendo; el log con el video subido.
5. YouTube Studio del canal con el video nuevo (título, descripción con los Trees y `#night`).
6. La página de la noche en treesinspace.net reproduciendo el video desde YouTube.
7. Cómo revocar: myaccount.google.com/permissions → Trees in Space → quitar acceso.

## 3. Verificación de Google (permiso sensible `youtube.upload`)

Google Auth Platform → **Público** → **Publicar app** → **Centro de verificación** → Preparar para la verificación.

- **App name / support email / logo:** Trees in Space, sin logo (un logo agrega revisión de marca).
- **Homepage / Privacy / Terms:** `https://treesinspace.net/`, `/privacy`, `/terms` (deben
  cargar sin iniciar sesión y mencionar YouTube; ya lo hacen).
- **Authorized domain:** `treesinspace.net` (ya verificado en Search Console con la misma cuenta).
- **Scope justification (youtube.upload):**

  > Trees in Space is a non-commercial website for a group of friends who play Halo together.
  > Members share their own gameplay clips in the group chat and explicitly confirm each one
  > for publication. A scheduled server job uploads those confirmed clips to the group's own
  > YouTube channel (Trees In Space) with videos.insert, so the website can play them. The app
  > only ever authorizes the channel owner's account, once, to obtain a refresh token; no
  > visitor or member signs in with Google. We request youtube.upload only because it is the
  > narrowest scope that allows uploading; we do not read, edit or delete any other data.

- **Demo video:** el enlace no listado del paso 2.

## 4. Auditoría de YouTube API Services

Formulario: *YouTube API Services – Audit and Quota Extension Form*
(https://support.google.com/youtube/contact/yt_api_form). Respuestas sugeridas:

- **Organization:** Trees in Space (hobby group, non-commercial). Contact: el correo del proyecto.
- **API client / project number:** el número del proyecto `trees-in-space` (Cloud Console →
  Panel), y el client ID de `treebot-uploader`.
- **Website:** https://treesinspace.net · **Privacy:** /privacy · **Terms:** /terms.
- **How the API is used:**

  > Server-to-server uploads only. Group members post their own Halo gameplay clips in our
  > group chat and must confirm each clip before anything is published. A GitHub Actions job
  > (a few times a day) downloads the confirmed clip and uploads it with videos.insert
  > (resumable upload) to our own channel, Trees In Space, using an OAuth refresh token of that
  > channel's owner. Metadata: title chosen by the member, description with the gamertags of
  > the players in the clip, the game and the game night date, Gaming category,
  > selfDeclaredMadeForKids=false, embeddable=true, public. The website then embeds the videos
  > with the standard YouTube player. We do not access any other user's data.

- **Data stored:** video id, title, description, publish date and thumbnail URL of our own
  channel's videos, linked to the gamertags of the players in each clip. No Google user data
  of anyone else. Tokens are stored only as encrypted GitHub Actions secrets.
- **Refresh / deletion:** the channel feed is read several times a day; videos removed from
  the channel are hidden on the site. Users can ask to remove a clip in the group chat; admins
  hide or delete it.
- **Quota:** the default 10,000 units/day is enough (at most 6 uploads/day; the job does 3 per
  run). No quota increase needed; pedir solo la auditoría de cumplimiento.
- **Screenshots / video:** el demo del paso 2 y capturas de /media, de una página de noche y de
  /privacy.

## 5. Después de aprobada

1. **Database** → `youtube-unlock` (producción) si hubo candado.
2. `YT_PRIVACY` = `public` (o borrar la variable).
3. Correr `get_youtube_token.py` otra vez y actualizar `YT_UPLOAD_REFRESH_TOKEN`: el token
   emitido en modo Prueba vence a los 7 días; el de la app publicada no.
4. **Database** → `youtube-status` para ver la cola.
