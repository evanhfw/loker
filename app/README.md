# Loker — app (SvelteKit)

Part of the [Loker monorepo](../README.md). Authenticated workspace built with **SvelteKit 3 + Svelte 5 + Tailwind CSS v4**, managed with **Bun**.

```bash
bun install
bun run dev
bun run build
bun run check
```

Public content pages (landing, jobs list/detail, SEO) stay in the Astro app at [`../web`](../web). This app owns onboarding, Bank Profil, Resume Studio, Daily Picks, tracker, settings.

Current state: minimal scaffold (root + `/login` placeholder). Server requests emit OpenTelemetry spans, JSON logs, and Prometheus metrics on `/metrics` (service `loker-app`). Real screens and Go API integration are tracked in GitHub Issues. Observability env vars are in [`../docs/observability.md`](../docs/observability.md); secrets are host-provided ([`../.env.example`](../.env.example)).
