# Directory sites: daily refresh

Keeps Daniel's 16 directory websites (Cloudflare Pages projects in account c52d4a99df796c54e477605f02dbfcf8)
up to date every day without Grok Bot or any computer being on.

How it works

1. `.github/workflows/refresh.yml` (this repo, daily 09:05 UTC) downloads each site's last published snapshot
   from the release `current`, pulls fresh data from that site's free public sources (`python run.py fetch`),
   rebuilds the site on top of the snapshot (`python run.py build`), and uploads every changed site back to
   the release `current`. Small working data lives in `state/<project>/` and is committed each day.
2. `markbabyname123/civic-sites/.github/workflows/directory-deploy.yml` (daily 11:15 UTC) deploys whatever the
   refresh published today to the same Pages projects with `wrangler pages deploy` (that repo holds the
   Cloudflare token), then pings IndexNow for the pages that changed (`python run.py indexnow`).

Rules the code follows

- Nothing is deleted. An item that ends, expires, or drops out of its source keeps its page with a note.
- Sitemap `lastmod` moves to today only for pages whose text changed; new pages are added to the sitemap.
- Canonicals, the GA tag, the Search Console file, robots.txt, the IndexNow key file and the 301 from the old
  pages.dev address (`functions/<project>/_middleware.js`) are kept as published.
- Free public sources only, no paid APIs, no scraping of sites whose terms forbid it.
- Each site stays under the Cloudflare Pages free limit of 20,000 files (the build fails instead).

Run one site by hand: `python run.py fetch <project>` then `python run.py build <project> --zips zips --work work`
(put the snapshot zip at `zips/<project>.zip` first: `gh release download current -p <project>.zip -D zips`).
The untouched Dec 8, 2026 snapshots are in the release `original-2026-12-08`.

`vendor/` holds the sites' own original generators where they survived (Free Events USA, Scholarship
Deadline Tracker), copied from their build workspaces.
