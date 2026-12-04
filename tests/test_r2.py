"""r2.py: AWS Signature V4 and the WebP compression of the gallery images."""

import datetime as dt
import io

from PIL import Image

import r2


def test_signature_matches_aws_example():
    # AWS SigV4 test suite, "get-vanilla"
    now = dt.datetime(2015, 8, 30, 12, 36, 0, tzinfo=dt.timezone.utc)
    headers = r2.sign("GET", "example.amazonaws.com", "/", {}, r2.sha256_hex(b""),
                      "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", now,
                      region="us-east-1", service="service")
    assert headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        "SignedHeaders=host;x-amz-date, "
        "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")
    assert headers["x-amz-date"] == "20150830T123600Z"


def test_put_signs_payload_and_cache_headers(monkeypatch):
    for k, v in {"R2_ACCOUNT_ID": "acc", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "s",
                 "R2_BUCKET": "bucket"}.items():
        monkeypatch.setenv(k, v)
    calls = []

    class R:
        status_code = 200
        text = ""

    def fake(method, url, data=None, headers=None, timeout=None):
        calls.append((method, url, data, headers))
        return R()

    monkeypatch.setattr(r2.requests, "request", fake)
    assert r2.put("img/2026/12/1-x.webp", b"abc")
    method, url, data, headers = calls[0]
    assert method == "PUT" and url == "https://acc.r2.cloudflarestorage.com/bucket/img/2026/12/1-x.webp"
    assert data == b"abc" and headers["x-amz-content-sha256"] == r2.sha256_hex(b"abc")
    assert "cache-control" in headers["Authorization"] and headers["content-type"] == "image/webp"


def test_url_for(monkeypatch):
    for v in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_PUBLIC_BASE"):
        monkeypatch.delenv(v, raising=False)
    assert r2.url_for("img/a.webp") is None
    for v in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.setenv(v, "x")
    assert r2.url_for("img/a.webp") == "/m/img/a.webp"
    monkeypatch.setenv("R2_PUBLIC_BASE", "https://media.treesinspace.net/")
    assert r2.url_for("img/a.webp") == "https://media.treesinspace.net/img/a.webp"


def _jpeg(size, exif_date=None):
    img = Image.new("RGB", size, (30, 90, 160))
    buf = io.BytesIO()
    kw = {}
    if exif_date:
        exif = Image.Exif()
        exif[r2.EXIF_DATETIME] = exif_date
        exif[0x8825] = {1: "N"}          # a GPS block that must not survive
        kw["exif"] = exif
    img.save(buf, "JPEG", quality=95, **kw)
    return buf.getvalue()


def test_compress_4k_capture():
    out = r2.compress(_jpeg((3840, 2160), "2026:12:01 22:15:03"))
    assert (out["width"], out["height"]) == (1920, 1080)
    main = Image.open(io.BytesIO(out["main"]))
    thumb = Image.open(io.BytesIO(out["thumb"]))
    assert main.format == "WEBP" and main.size == (1920, 1080)
    assert thumb.size == (480, 270)
    assert not main.getexif()                       # no EXIF / GPS left
    assert out["taken_at"] == dt.datetime(2026, 12, 1, 22, 15, 3,
                                          tzinfo=dt.timezone(dt.timedelta(hours=-6)))


def test_compress_small_and_tall_images():
    small = r2.compress(_jpeg((800, 600)))
    assert (small["width"], small["height"]) == (800, 600) and small["taken_at"] is None
    tall = r2.compress(_jpeg((1080, 4000)))
    assert tall["height"] <= 2560 and tall["width"] <= 1080
