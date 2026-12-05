# R2 CORS rule (videos from /manage)

Clips uploaded in the gallery manager go from the phone **straight to the R2 bucket** with a
presigned URL (portal.py), never through Render. A browser only does that if the bucket says the
site is allowed, with a CORS rule. Pictures do not need it (they go through the server).

## Set it once (Cloudflare dashboard)

1. Cloudflare → **R2 Object Storage** → bucket **treesinspace-media** → **Settings**.
2. **CORS Policy** → **Add CORS policy** (or Edit) → paste this JSON → **Save**:

```json
[
  {
    "AllowedOrigins": [
      "https://treesinspace.net",
      "https://www.treesinspace.net",
      "https://treebot-vunp.onrender.com"
    ],
    "AllowedMethods": ["PUT", "GET", "HEAD"],
    "AllowedHeaders": ["content-type"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

Nothing else changes: the bucket stays private; only someone with a presigned URL (made by the
site for a logged-in Tree, valid 3 hours, one file) can upload, and the download links the
YouTube job uses last 7 days.

## How to tell it is missing

Choosing a clip in /manage → "Publish" stops at "Sending clip 1… 0%" and the browser console says
the request was blocked by CORS policy. Pictures keep working.

## Where the clip goes

`tmp-video/<year>/<month>/…` in R2 → the "Upload to YouTube" workflow (started at once with
GH_DISPATCH_TOKEN, else at its next run) copies it to the channel → the site deletes the R2 copy
the next time /manage is opened (at most every 10 minutes). Size limit: `PORTAL_VIDEO_MAX_MB`
on Render (1024), and `YT_MAX_MB` in GitHub (2048).
