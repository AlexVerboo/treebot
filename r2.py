"""Cloudflare R2 for the gallery's images (upload!/subir! now, the portal later).

R2 speaks the S3 API. Requests are signed here with AWS Signature V4 (a few lines of hmac, so no
boto3 on Render). Settings (Render → Environment):

    R2_ACCOUNT_ID         the Cloudflare account id (from the dashboard URL)
    R2_ACCESS_KEY_ID      token "treebot-render" (Object Read & Write, bucket treesinspace-media)
    R2_SECRET_ACCESS_KEY
    R2_BUCKET             treesinspace-media
    R2_PUBLIC_BASE        optional: a public URL of the bucket (e.g. https://media.treesinspace.net).
                          Without it the bucket stays private and the site serves the images
                          itself from /m/<key> (cached by browsers for a year).

Images are never stored as sent: compress() turns them into a WebP of at most 1920 px wide
(quality 80, ~200–400 KB for a 4K capture) plus a 480 px thumbnail, without EXIF/GPS. The original
is not kept (user's decision, Dec 3 2026).
"""

import datetime as dt
import hashlib
import hmac
import io
import os
import urllib.parse

import requests

REGION = "auto"
SERVICE = "s3"
MAX_INPUT_BYTES = 25 * 1024 * 1024
MAIN_BOX = (1920, 2560)        # max width x max height of the stored image
THUMB_BOX = (480, 640)
MAIN_QUALITY = 80
THUMB_QUALITY = 70


def _env(name):
    return (os.getenv(name) or "").strip()


def configured():
    return all(_env(v) for v in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
                                 "R2_BUCKET"))


def public_base():
    return _env("R2_PUBLIC_BASE").rstrip("/")


# ==============================
# AWS Signature V4 (pure: tested with AWS's own example)
# ==============================
def _hmac(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sha256_hex(data):
    return hashlib.sha256(data or b"").hexdigest()


def quote_path(path):
    return urllib.parse.quote(path, safe="/-_.~")


def sign(method, host, path, headers, payload_hash, access_key, secret_key, now,
         region=REGION, service=SERVICE, query=""):
    """The headers to send (the given ones + Authorization). `headers` must include x-amz-date
    and whatever else should be signed; host is added. `path` is already URI-encoded."""
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    all_headers = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    all_headers["host"] = host
    all_headers["x-amz-date"] = amz_date
    names = sorted(all_headers)
    canonical = "\n".join([
        method, path or "/", query,
        "".join(f"{n}:{all_headers[n]}\n" for n in names),
        ";".join(names), payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    k = _hmac(("AWS4" + secret_key).encode(), day)
    k = _hmac(k, region)
    k = _hmac(k, service)
    k = _hmac(k, "aws4_request")
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    out = {n: all_headers[n] for n in names if n != "host"}
    out["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                            f"SignedHeaders={';'.join(names)}, Signature={signature}")
    return out


def presign(method, host, path, access_key, secret_key, now, expires, region=REGION,
            service=SERVICE):
    """A presigned URL (query-string SigV4, UNSIGNED-PAYLOAD): whoever has it may do `method` on
    that object for `expires` seconds (max 7 days), with no other credentials. `path` is already
    URI-encoded. Only the host header is signed, so the browser may send any Content-Type."""
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    scope = f"{day}/{region}/{service}/aws4_request"
    params = {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{access_key}/{scope}",
              "X-Amz-Date": amz_date, "X-Amz-Expires": str(int(expires)),
              "X-Amz-SignedHeaders": "host"}
    query = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}"
                     for k, v in sorted(params.items()))
    canonical = "\n".join([method, path, query, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    k = _hmac(("AWS4" + secret_key).encode(), day)
    k = _hmac(k, region)
    k = _hmac(k, service)
    k = _hmac(k, "aws4_request")
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{path}?{query}&X-Amz-Signature={signature}"


# ==============================
# Bucket operations
# ==============================
def _request(method, key, data=b"", content_type=None, extra=None, timeout=30):
    host = f"{_env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com"
    path = quote_path(f"/{_env('R2_BUCKET')}/{key}")
    payload_hash = sha256_hex(data)
    headers = {"x-amz-content-sha256": payload_hash}
    if content_type:
        headers["content-type"] = content_type
    headers.update(extra or {})
    signed = sign(method, host, path, headers, payload_hash, _env("R2_ACCESS_KEY_ID"),
                  _env("R2_SECRET_ACCESS_KEY"), dt.datetime.now(dt.timezone.utc))
    return requests.request(method, f"https://{host}{path}", data=data or None, headers=signed,
                            timeout=timeout)


def put(key, data, content_type="image/webp", attempts=3):
    """Stores an object (immutable cache headers). Raises after `attempts` failures."""
    last = None
    for _ in range(attempts):
        try:
            r = _request("PUT", key, data, content_type,
                         {"cache-control": "public, max-age=31536000, immutable"})
            if r.status_code < 300:
                return True
            last = RuntimeError(f"R2 PUT {key} answered {r.status_code}: {r.text[:200]}")
        except requests.RequestException as e:
            last = e
    raise last


def get(key):
    """(bytes, content type) or None when the object does not exist."""
    r = _request("GET", key, timeout=20)
    if r.status_code == 404:
        return None
    if r.status_code >= 300:
        raise RuntimeError(f"R2 GET {key} answered {r.status_code}")
    return r.content, r.headers.get("content-type", "application/octet-stream")


def delete(key):
    r = _request("DELETE", key, timeout=20)
    return r.status_code < 300 or r.status_code == 404


MAX_PRESIGN = 7 * 24 * 3600      # SigV4's limit


def signed_url(key, method="GET", expires=3600, now=None):
    """Presigned URL of one object of the bucket (PUT to upload it from the browser, GET to read
    it without credentials, e.g. the YouTube job downloading a portal video)."""
    host = f"{_env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com"
    path = quote_path(f"/{_env('R2_BUCKET')}/{key}")
    return presign(method, host, path, _env("R2_ACCESS_KEY_ID"), _env("R2_SECRET_ACCESS_KEY"),
                   now or dt.datetime.now(dt.timezone.utc), min(int(expires), MAX_PRESIGN))


def head(key):
    """Size in bytes of an object, or None when it does not exist."""
    r = _request("HEAD", key, timeout=20)
    if r.status_code == 404:
        return None
    if r.status_code >= 300:
        raise RuntimeError(f"R2 HEAD {key} answered {r.status_code}")
    return int(r.headers.get("content-length") or 0)


def url_for(key):
    """Where the site shows an object: R2_PUBLIC_BASE/<key>, else the site's own /m/<key>."""
    if not key:
        return None
    base = public_base()
    if base:
        return f"{base}/{key}"
    return f"/m/{key}" if configured() else None


# ==============================
# Compression (Pillow)
# ==============================
EXIF_DATETIME_ORIGINAL = 36867
EXIF_DATETIME = 306
EXIF_IFD = 0x8769


def taken_at(img):
    """When the picture was taken (EXIF, Mexico City time when it has no zone), or None."""
    try:
        exif = img.getexif()
        raw = exif.get_ifd(EXIF_IFD).get(EXIF_DATETIME_ORIGINAL) or exif.get(EXIF_DATETIME)
        if not raw:
            return None
        when = dt.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S")
        return when.replace(tzinfo=dt.timezone(dt.timedelta(hours=-6)))
    except Exception:
        return None


def _webp(img, box, quality):
    out = img.copy()
    out.thumbnail(box)
    buf = io.BytesIO()
    out.save(buf, "WEBP", quality=quality, method=4)   # no exif= -> metadata is dropped
    return buf.getvalue(), out.size


def compress(data):
    """{main, thumb, width, height, taken_at} from the bytes of any image Pillow can read."""
    from PIL import Image, ImageOps
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("image too large")
    img = Image.open(io.BytesIO(data))
    when = taken_at(img)
    img = ImageOps.exif_transpose(img)
    img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P", "PA") else "RGB")
    main, (w, h) = _webp(img, MAIN_BOX, MAIN_QUALITY)
    thumb, _ = _webp(img, THUMB_BOX, THUMB_QUALITY)
    return {"main": main, "thumb": thumb, "width": w, "height": h, "taken_at": when}
