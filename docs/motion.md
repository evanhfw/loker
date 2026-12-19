# Motion & UI animation

Motion supports the task; it does not replace it. The two frontends have different rules.

## Public site (`web/` — Astro)

- Landing may use expressive GSAP 3.15 + ScrollTrigger / Lenis storytelling: hero entrance, scroll reveals, job-card/spot-illustration transitions.
- Animation code is loaded only on the landing route (`client:visible` or a dedicated module). Never import GSAP in the shared layout or job pages.
- Content must remain visible without JS; animate transform/opacity; optimize LCP images/fonts.
- Budgets: landing LCP target <2.5s mobile, CLS <0.1, no blocking third-party scripts.
- `prefers-reduced-motion` disables non-essential movement; no flashing; accessible focus states.

## App (`app/` — SvelteKit)

- Purposeful micro-interactions only: 150–250 ms, ease-out; buttons/tabs, drawer/chat open, diff-card enter/exit, card hover/press, toast, list reveal, skeleton/loading, progress.
- Use Svelte 5 built-ins (`svelte/transition`, `svelte/motion`, CSS) first; keep shared interaction primitives small. No page-load animation walls or scroll hijacking inside the workspace.
- Animate transform/opacity, not layout properties; keep lists/tables responsive when data is large; respect `prefers-reduced-motion` globally.
- Motion must never hide errors, delay input, or block approval flows (facts, tailoring, cover letter). Pending states should be immediate and clear.

## Verification

- Manual reduced-motion pass, keyboard-only pass, and mobile throttle check are part of QA issue.
- Page/layout changes record lightweight performance notes; CI may enforce budgets once tooling exists.
