# Motion & UI animation

Motion supports the task; it does not replace it. The two frontends have different rules.

## Public site (`web/` — Astro)

- Landing (`web/src/pages/index.astro`) is server-rendered content with hero, how-it-works, featured jobs, resume/cover-letter value, and CTA sections in the Electric Indigo system. `LandingMotion.svelte` is the only Svelte island on `/` (`client:visible`); it dynamically imports `web/src/lib/landing-motion.ts` after load/idle. Only that module imports GSAP 3.15 + ScrollTrigger — never the shared layout or job pages.
- Hero animation uses CSS keyframes (transform-only for the LCP heading and lead paragraph so text paints immediately without JS); GSAP adds scroll reveals, spot-illustration parallax, and fine-pointer hero parallax. Animations use transform/opacity only so they cannot cause layout shift.
- No-JS content is fully visible: reveal elements are only pre-positioned inside the JS motion module, and CSS animations run without JavaScript. `prefers-reduced-motion: reduce` disables CSS animation/transitions and skips loading the GSAP module (also re-checked if the preference changes at runtime).
- Budgets enforced by `web/scripts/check-landing-budget.mjs` (`bun run check:budget`, CI step after build) and `web/tests/e2e/landing.pw.ts`:
  - Landing total external JS ≤ 75 KiB gzip; landing animation JS ≤ 50 KiB gzip (reference measurement: 60.0 KiB total / 43.4 KiB animation).
  - Job pages load zero animation library bytes (`/jobs`: 0 JS; `/jobs/[slug]`: only the Svelte `ReportClosed` island, ~16 KiB gzip).
  - Mobile LCP < 2.5s and CLS < 0.1 on throttled mobile (Playwright 4G + 4x CPU test; Lighthouse mobile command in `web/README.md`, reference LCP 1.8s, CLS 0, performance 92, accessibility/best-practices/SEO 100).
  - No external requests: system font stack (no webfont downloads), inline SVG illustrations, and no third-party scripts.
- Manual passes: keyboard-only focus rings, reduced-motion, 390px mobile overflow, and throttled-mobile check belong to QA; automated landing e2e tests cover no-JS visibility, animation isolation, reduced motion, local-only assets, keyboard skip-link focus, and throttled LCP/CLS.

## App (`app/` — SvelteKit)

- Purposeful micro-interactions only: 150–250 ms, ease-out; buttons/tabs, drawer/chat open, diff-card enter/exit, card hover/press, toast, list reveal, skeleton/loading, progress.
- Use Svelte 5 built-ins (`svelte/transition`, `svelte/motion`, CSS) first; keep shared interaction primitives small. No page-load animation walls or scroll hijacking inside the workspace.
- Animate transform/opacity, not layout properties; keep lists/tables responsive when data is large; respect `prefers-reduced-motion` globally.
- Motion must never hide errors, delay input, or block approval flows (facts, tailoring, cover letter). Pending states should be immediate and clear.

## Verification

- Manual reduced-motion pass, keyboard-only pass, and mobile throttle check are part of QA issue.
- Page/layout changes record lightweight performance notes; CI enforces the landing JS/animation budget with `bun run check:budget` after `web` build.
