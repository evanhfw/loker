# Loker — web

Part of the [Loker monorepo](../README.md). Public web app built with **Astro 7 + Svelte 5 islands + Tailwind CSS v4**, managed with **Bun**.

```bash
bun install
bun run dev
bun run build
```

Current state: minimal scaffold (index page + one hydrated Svelte test island). Server requests emit OpenTelemetry spans, JSON logs, and Prometheus metrics on `/metrics` (service `loker-web`); `GO_API_URL` is used by `/api/status` with W3C trace propagation. Real pages, SEO, and landing-page animation are tracked in the monorepo GitHub Issues. Observability env vars are in [`../docs/observability.md`](../docs/observability.md); secrets are host-provided ([`../.env.example`](../.env.example)).
