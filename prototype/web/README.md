# Loker — UI/UX Prototype (full dummy data)

Static SPA prototype for the Loker AI-assisted job-finding product. All data is dummy
(no backend/API). Built with Vite + React 19 + TypeScript + Tailwind CSS v4 + React Router.

**Reference only — not deployed or served publicly.** Do not expose it via Tailscale,
nginx, or a systemd service; the old `loker-prototype.service` should be disabled on hosts.

## Local preview (optional, loopback only)

```bash
cd ~/developer/personal/loker/prototype/web
npm install
npm run dev          # http://localhost:5173
npm run build        # production build
npm run preview      # preview build (127.0.0.1 only)
```

## Routes

- `/jobs` — public discover list; single-column clean, upload prompt, match ranking once "signed in"
- `/jobs/:id` — job detail (AI summary, structured requirements, match breakdown, similar jobs, closed state, report closed)
- `/tailor/:jobId` and `/tailor/custom` — Resume Studio with yellow/red Fact Check (Download PDF locks when red claim unresolved)
- `/tracker` — applications list with status tabs (Saved, Resume Ready, Applied, Interview, Outcome)
- `/profile` — Base Resume (single source of facts) editor

Use the floating **Demo Switcher** (bottom-right) to jump between dummy states:
Public Visitor · Matched User (Raka) · CV Parse Failed · Quota 0/5 · Red/Yellow Draft · Closed Job View · Reset Demo Data.
