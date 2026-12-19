# Loker — UI/UX Prototype (full dummy data)

Static SPA prototype for the Loker AI-assisted job-finding product. All data is dummy
(no backend/API). Built with Vite + React 19 + TypeScript + Tailwind CSS v4 + React Router.

## Run

```bash
cd web
npm install
npm run dev          # http://localhost:5173
npm run build        # production build
npm run preview      # preview build
```

## Tailnet preview

- URL (tailnet only): **https://z6.afrino-hake.ts.net:9130/** — `tailscale serve` port 9130
  proxies to Vite preview on `127.0.0.1:4173`.
- Background service: `systemctl --user status loker-prototype.service`
  (unit di `systemd/loker-prototype.service`, salinan di `~/.config/systemd/user/`).

## Routes

- `/jobs` — public discover list; single-column clean, upload prompt, match ranking once "signed in"
- `/jobs/:id` — job detail (AI summary, structured requirements, match breakdown, similar jobs, closed state, report closed)
- `/tailor/:jobId` and `/tailor/custom` — Resume Studio with yellow/red Fact Check (Download PDF locks when red claim unresolved)
- `/tracker` — applications list with status tabs (Saved, Resume Ready, Applied, Interview, Outcome)
- `/profile` — Base Resume (single source of facts) editor

Use the floating **Demo Switcher** (bottom-right) to jump between dummy states:
Public Visitor · Matched User (Raka) · CV Parse Failed · Quota 0/5 · Red/Yellow Draft · Closed Job View · Reset Demo Data.
