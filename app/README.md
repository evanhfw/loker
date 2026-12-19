# Loker — app (SvelteKit)

Part of the [Loker monorepo](../README.md). Authenticated workspace built with **SvelteKit 3 + Svelte 5 + Tailwind CSS v4**, managed with **Bun**.

```bash
bun install
bun run dev
bun run build
bun run check
```

Public content pages (landing, jobs list/detail, SEO) stay in the Astro app at [`../web`](../web). This app owns onboarding, Bank Profil, Resume Studio, Daily Picks, tracker, settings.

Current state: minimal scaffold (root + `/login` placeholder). Real screens and Go API integration are tracked in GitHub Issues. Secrets are host-provided; see [`../.env.example`](../.env.example).
