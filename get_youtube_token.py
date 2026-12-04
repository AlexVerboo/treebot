"""
Corre esto UNA vez en tu computadora para obtener el YT_UPLOAD_REFRESH_TOKEN.

  python get_youtube_token.py client_secret_XXXX.json

(Solo usa la biblioteca estándar de Python.) El JSON es el que descargaste al crear el cliente
OAuth "App de escritorio" en el proyecto de Google Cloud "trees-in-space". También puedes dar
YT_CLIENT_ID y YT_CLIENT_SECRET como variables de entorno en lugar del archivo.

1) Se abre tu navegador con la pantalla de consentimiento de Google.
2) Elige la cuenta / el canal **Trees In Space** (si te pregunta qué canal, ese).
3) Mientras la app esté en modo "Prueba", Google avisa que no está verificada:
   "Configuración avanzada" -> "Ir a Trees in Space (no seguro)". Es tu propia app.
4) Acepta el permiso "Administrar tus videos de YouTube" (youtube.upload, el único que pide).
5) La terminal imprime el refresh token. Guárdalo como secreto YT_UPLOAD_REFRESH_TOKEN en
   GitHub (y YT_CLIENT_ID / YT_CLIENT_SECRET). No lo subas al repo ni lo pegues en el chat.

Ojo: en modo "Prueba" el refresh token vence a los 7 días. Cuando la app esté publicada y
verificada, corre esto otra vez y actualiza el secreto: ese ya no vence.
"""

import hashlib
import base64
import http.server
import json
import os
import secrets
import sys
import urllib.parse
import urllib.request
import webbrowser

SCOPE = "https://www.googleapis.com/auth/youtube.upload"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def client_from(argv):
    if len(argv) > 1:
        with open(argv[1], encoding="utf-8") as f:
            data = json.load(f)
        data = data.get("installed") or data.get("web") or data
        return data["client_id"], data["client_secret"]
    cid = os.getenv("YT_CLIENT_ID") or input("Client ID: ").strip()
    import getpass
    secret = os.getenv("YT_CLIENT_SECRET") or getpass.getpass("Client secret (no se ve): ").strip()
    return cid, secret


def main(argv):
    client_id, client_secret = client_from(argv)
    state = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" not in q and "error" not in q:
                self.send_response(404)
                self.end_headers()
                return
            result.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Listo. Vuelve a la terminal.</h2>".encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge.decode(), "code_challenge_method": "S256",
    })
    print("Abriendo el navegador. Si no se abre, copia este enlace:\n")
    print(url + "\n")
    webbrowser.open(url)
    while not result:
        server.handle_request()
    server.server_close()

    if result.get("error"):
        sys.exit(f"Google respondió: {result['error']}")
    if result.get("state") != state:
        sys.exit("El 'state' no coincide; vuelve a intentarlo.")
    body = urllib.parse.urlencode({
        "code": result["code"], "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier,
    }).encode()
    with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data=body)) as r:
        tokens = json.load(r)
    refresh = tokens.get("refresh_token")
    if not refresh:
        sys.exit("Google no devolvió refresh token. Quita el acceso de la app en "
                 "https://myaccount.google.com/permissions y vuelve a correr esto.")
    if SCOPE not in tokens.get("scope", ""):
        sys.exit(f"El permiso concedido no incluye youtube.upload: {tokens.get('scope')}")
    req = urllib.request.Request(
        "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
        headers={"Authorization": f"Bearer {tokens['access_token']}"})
    try:
        with urllib.request.urlopen(req) as r:
            items = json.load(r).get("items") or []
        for it in items:
            print(f"Canal autorizado: {it['snippet']['title']} ({it['id']})")
        if not items:
            print("Ojo: esa cuenta no tiene canal. Vuelve a correrlo y elige Trees In Space.")
    except Exception:
        # youtube.upload alone may not allow reading the channel; that is fine
        print("(No se pudo leer el nombre del canal con este permiso; revisa que elegiste "
              "Trees In Space.)")
    print("\nYT_UPLOAD_REFRESH_TOKEN (cópialo completo):\n")
    print(refresh)


if __name__ == "__main__":
    main(sys.argv)
