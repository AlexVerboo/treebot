# Dónde vive cada secreto

Mapa de las llaves y tokens de tree bot: dónde están, qué se rompe si fallan y cómo se renuevan.
Aquí **nunca** van valores, solo nombres. La página `/status` (solo admins) revisa casi todo esto
sola; lo que no puede revisar está marcado con ⚠.

Lugares:
- **Render** → servicio treebot → *Environment* (el sitio y el bot de GroupMe).
- **GitHub** → AlexVerboo/treebot → *Settings → Secrets and variables → Actions* (los workflows).
- **Tu computadora**: los JSON de clientes OAuth (no van al repo).

## Los que vencen solos (los peligrosos)

| Secreto | Dónde | Vence | Si falla | Cómo renovar |
|---|---|---|---|---|
| `GH_DISPATCH_TOKEN` | Render | Según lo creaste (los fine-grained vencen; máx. 1 año). `/status` muestra la fecha. | `ggs!`, el post de la noche, el resumen de las 6 am, el historial y la subida a YouTube no arrancan solos (el cron de GitHub sigue de respaldo, horas tarde). | github.com → Settings → Developer settings → Fine-grained tokens → nuevo, solo repo treebot, permiso **Actions: Read and write**. Pégalo en Render. |
| `GH_SECRETS_TOKEN` | GitHub | Igual que el anterior. ⚠ `/status` no lo ve (no está en Render); probablemente vence cerca de `GH_DISPATCH_TOKEN`. | El token de Halo deja de guardarse renovado → en ~90 días el login de Halo muere. Llega alerta a #bot-alerts (máx. 1 al día). | Fine-grained token, solo repo treebot, permiso **Secrets: Read and write**. Pégalo en el secreto de GitHub. |
| `HALO_REFRESH_TOKEN` | GitHub | ~90 días, pero se **renueva solo** en cada workflow (halo_auth.py) mientras `GH_SECRETS_TOKEN` funcione. | No entran partidas nuevas: ingest, récords, premios de la noche. `/status` → "Last ingestion" en rojo. | En tu compu: `pip install spnkr` y `python get_halo_token.py`; pega el resultado en el secreto. |
| `AZURE_CLIENT_SECRET` | GitHub | ⚠ Los secretos de apps de Azure vencen (máx. 24 meses). Revisa la fecha en Azure Portal → App registrations → tu app → Certificates & secrets. | Igual que el de Halo: nadie puede iniciar sesión. | Crear un secreto nuevo en esa misma pantalla, actualizar `AZURE_CLIENT_SECRET` y, por si acaso, correr `get_halo_token.py` otra vez. |
| `YT_UPLOAD_REFRESH_TOKEN` | GitHub | ⚠ **7 días** mientras la app de Google esté en modo "Prueba"; no vence cuando esté publicada/verificada. | "Upload to YouTube" falla; los videos se quedan en la cola (`/status` → YouTube queue). | `python get_youtube_token.py client_secret_XXXX.json` en tu compu (cuenta/canal Trees In Space) y actualizar el secreto. |

## Los que no vencen (salvo que los cambies)

| Secreto | Dónde | Si falla | Notas |
|---|---|---|---|
| `DATABASE_URL` (Render) / `NEON_PROD_POOLER` (GitHub) | Ambos | Sin base de datos: el sitio cae a v1, no se guardan partidas. | Cadena *pooled* de Neon (host con `-pooler`). Si rotas la contraseña en Neon, cambia **los dos**. `NEON_DEV_POOLER` solo lo usa Database → dev. |
| `GROUPME_BOT_ID` | Ambos | El bot no puede publicar. | dev.groupme.com → Bots. |
| `WEBHOOK_TOKEN` | Render | Opcional; protege el webhook. | Si lo cambias, cambia también el `?token=` de la callback URL en dev.groupme.com. |
| `SESSION_SECRET` | Render | /manage sin login. | Si lo cambias, todos tienen que volver a hacer `login!`. |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` | Render | No se guardan capturas ni se suben videos desde /manage. | Token "treebot-render" en Cloudflare → R2 → Manage API tokens (Object Read & Write, bucket treesinspace-media). La regla CORS del bucket está en `docs/r2-cors.md`. |
| `GOOGLE_CREDENTIALS_JSON` | Ambos | No se lee la hoja de Google (miembros, roles). | Llave de la cuenta de servicio del proyecto `lively-encoder-341421`. Las llaves de cuenta de servicio no vencen salvo que la organización lo exija. |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | GitHub | Sin subida a YouTube. | Cliente OAuth "treebot-uploader" (App de escritorio) del proyecto `trees-in-space`. |
| `HALO5_API_KEY` | GitHub | Portal /halo5 sin datos nuevos. | developer.haloapi.com → tu suscripción. |
| `DISCORD_ALERT_WEBHOOK` | Ambos | No llegan alertas a #bot-alerts (todo lo demás sigue). | Discord → canal → Integraciones → Webhooks. |

## Rutina sugerida

- **Cada mes:** abrir `/status`. Si algo sale en amarillo o rojo, la pista dice qué hacer.
- **Al crear un token de GitHub:** apuntar aquí abajo la fecha en que vence, y renovar
  `GH_DISPATCH_TOKEN` y `GH_SECRETS_TOKEN` juntos.
- **Cuando aprueben la auditoría de YouTube y publiques la app de Google:** volver a sacar
  `YT_UPLOAD_REFRESH_TOKEN` (el nuevo ya no vence) y correr Database → `youtube-unlock` si hay candado.

## Fechas de vencimiento conocidas

<!-- Llénalo cuando renueves algo. -->
- `GH_DISPATCH_TOKEN`: ver `/status`.
- `GH_SECRETS_TOKEN`: TODO.
- `AZURE_CLIENT_SECRET`: TODO.
