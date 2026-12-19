# Loker — web

Part of the [Loker monorepo](../README.md). Public web app built with **Astro 7 + Svelte 5 islands + Tailwind CSS v4**, managed with **Bun**.

```bash
bun install
bun run dev
bun run build
```

Current state: minimal scaffold (index page + one hydrated Svelte test island). Real pages, SEO, and landing-page animation are tracked in the monorepo GitHub Issues. Secrets are host-provided; see [`../.env.example`](../.env.example).

Public job pages consume the Go API (`PUBLIC_API_ORIGIN`, e.g. `/v1/jobs` and `/v1/jobs/{slug}`) using the safe fields documented in [`../docs/public-job-contract.md`](../docs/public-job-contract.md). `web/` must not query Postgres `loker` or z6 directly, and must never render raw JD/description text.
