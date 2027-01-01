# CDN: Cloudflare in front of treesinspace.net (Free plan)

The domain already uses Cloudflare's name servers. The saved copies (`still.py`) go out with
`Cache-Control: public, max-age=0, s-maxage=600, stale-while-revalidate=3600`, so Cloudflare can
answer most visits without waking Render or Neon. Until the steps below are done, nothing changes.

1. **DNS** → the records of `treesinspace.net` and `www` that point to Render → Proxy status: **Proxied**.
2. **SSL/TLS** → Overview → **Full**. Never "Flexible": it makes an endless redirect with Render.
3. **Caching → Cache Rules → Create rule**, name "Saved copies":
   - Custom filter expression:
     ```
     (http.host in {"treesinspace.net" "www.treesinspace.net"}
       and not starts_with(http.request.uri.path, "/api/")
       and not starts_with(http.request.uri.path, "/manage")
       and not starts_with(http.request.uri.path, "/status")
       and not starts_with(http.request.uri.path, "/health")
       and not http.cookie contains "site_awake="
       and not http.cookie contains "session=")
     ```
   - Cache eligibility: **Eligible for cache**.
   - Edge TTL: **Use cache-control header if present, bypass cache if not**.
   - Browser TTL: **Respect origin**.

The cookie lines matter: without them, a logged-in Tree or somebody who woke the site could get
the public copy.

**Check:** `curl -sI https://treesinspace.net/ | grep -i cf-cache-status` twice: the second should say
`HIT`. New data shows within about 10 minutes of a job. To see it at once: Caching → Configuration
→ Purge Everything.

**Undo:** set the DNS records back to "DNS only".
