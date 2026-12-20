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

Purposeful micro-interactions only: 150–250 ms, ease-out; buttons/tabs, drawer/chat open, diff-card enter/exit, card hover/press, toast, list reveal, skeleton/loading, progress. Use Svelte 5 built-ins (`svelte/transition`, `svelte/motion`, CSS) only — no animation library is loaded in the workspace.

### Motion tokens and primitives

`app/src/lib/motion.ts` and `app/src/app.css` expose the same small token set:

| Token | Value | Use |
| --- | --- | --- |
| `--motion-fast` / `MOTION.fast` | `150ms` | Press, errors, exits, chips |
| `--motion-base` / `MOTION.base` | `180ms` | Card enter, toast, step panels |
| `--motion-slow` / `MOTION.slow` | `220ms` | Reserved ceiling for larger surfaces |
| `--motion-ease` / `MOTION.ease` | `cubic-bezier(0.16, 1, 0.3, 1)` | Ease-out for every transition |
| `MOTION.max` | `250ms` | `motionDuration()` clamps anything above this |
| `MOTION.staggerStep` / `MOTION.staggerMax` | `30ms` / `150ms` | List stagger capped at 5 items |

Primitives:

- `motionDuration(ms, env?)` — returns a clamped duration; returns `0` for SSR/no-window and whenever `prefers-reduced-motion: reduce` matches.
- `motionDelay(index, step?, max?, env?)` — capped list stagger; `0` under reduced motion/SSR.
- `prefersReducedMotion(env?)` — checks `(prefers-reduced-motion: reduce)`; `MotionEnvironment` allows unit tests without a DOM.
- `.motion-tab` — tab/segmented-control transition; the active `[aria-current="page"|"step"]` or `[aria-pressed="true"]` item plays a short opacity/scale indicator (used in Daily Picks, tracker sections/filters, onboarding steps).
- `.motion-lift` — card hover lift (`translateY(-2px)`) and border/shadow easing (Daily Picks cards).
- `.loker-dropzone` — CV dropzone border/background easing plus a 1.01 scale while `data-drag-active="true"`.
- `.motion-press` — press scale for anchor CTAs; all enabled native `button`s also press to `scale(0.98)` under `prefers-reduced-motion: no-preference`.
- `.loker-progress` / `.loker-progress-bar` and `.loker-spin` — indeterminate progress and spinner primitives used by CV parse status and sign-in pending states.
- `StatusToast.svelte` — shared status/error banner with `role="status"`/`role="alert"`, matching `aria-live`, and a 180 ms `fly` enter/exit.

### Reuse patterns

- **Button press / tabs:** rely on `button:not(:disabled):active` and `.motion-tab`; no per-screen JS needed. Active state is communicated by `aria-current`/`aria-pressed`, not color alone.
- **Diff cards:** `FactReview` tracks pending actions per proposal and passes `pending` into `FactDiffCard`; buttons disable immediately and switch labels to `Approving…`/`Discarding…`, success removes the card with `out:fade`, and failures keep the card and announce via `StatusToast` (`role="alert"`). Enter uses `in:fly` (`y: 8`) with capped stagger. Editing still focuses the first input via `tick()` and returns focus normally.
- **Daily Picks reveal:** each pick `<li>` enters with `in:fly` (`y: 8`, `delay: motionDelay(index)`) and exits with `out:fade` on dismiss; cards use `.motion-lift`. `Yesterday’s Picks` only rotates its chevron via transform.
- **CV upload:** the dropzone uses `.loker-dropzone`; selecting a file uses a short `fly`; ParseStatus shows a spinner plus `role="progressbar"` indeterminate bar and announces status via `aria-live="polite"`. Upload/sign-in buttons expose `aria-busy` and pending labels immediately.
- **Toasts/errors:** use `StatusToast` for success/error outcomes; field-level errors (login email) stay associated with the input through `aria-describedby` and `role="alert"`. Never delay or hide errors behind animation.
- **Lists:** saved jobs, applications, CV lists, and fact proposals share `in:fly` + `out:fade` with `motionDelay(index)`; stagger stops growing after 5 items so large lists stay responsive.
- **Drawer/chat pattern (Refine with AI / Bank chat):** the chat drawer is delivered with issue #21, not present on this branch. When wiring it, follow this shape and keep close immediate (closing state flips synchronously; the outro only animates the leaving panel):

  ```svelte
  {#if open}
    <aside
      in:fly={{ x: 24, duration: motionDuration(MOTION.base) }}
      out:fly={{ x: 24, duration: motionDuration(MOTION.fast) }}
      role="dialog"
      aria-modal="true"
      aria-label="Refine with AI"
    >
      <!-- drawer content -->
    </aside>
  {/if}
  ```

  Use transform/opacity only (no height animation), make the backdrop `fade`, close on `Escape`, and return focus to the trigger after close. Do not trap input behind a pending animation.
- **Skeleton/loading:** prefer immediate pending labels plus `.loker-spin`/`loker-progress`; if a new async panel needs a skeleton, use a transform/opacity shimmer with fixed dimensions to avoid CLS and hide it from assistive tech unless it conveys status.

### Accessibility and reduced motion

- Focus rings are always `focus-visible:outline-2` with 2px offset; all controls remain keyboard-operable. Animations never remove elements from the tab order early.
- Async results use `role="status"`/`aria-live="polite"` or `role="alert"`; pending buttons set `aria-busy` and disabled state immediately.
- `prefers-reduced-motion: reduce` (CSS) collapses animation/transition durations to `0.01ms`, removes delays/iteration, stops the progress animation, and disables hover/press/dropzone transforms; `motionDuration`/`motionDelay` return `0` so Svelte transitions finish instantly. Task completion never depends on animation.
- No scroll hijacking, parallax, or page-load animation walls inside the workspace.

### Performance and CLS

- Motion uses only `transform`/`opacity`; no layout properties animate, and transitions do not change document flow.
- No new runtime dependency or animation library: Svelte transitions are compiler-included and CSS is in the single app stylesheet. `app/src/app.css` owns tokens/keyframes.
- Reference build (`bun run build`): single app CSS 27.6 kB raw / 6.1 KiB gzip including tokens/keyframes; no animation dependency chunk. All motion is transform/opacity or color/border/shadow transitions, so layout/CLS impact is 0 by construction.
- Stagger is capped at 150 ms total; only `in:` transitions run for newly added list items, so long lists do not re-animate on updates.
- Verify with `bun test` (motion token/helper tests), `bun run check`, `bun run build`; manual QA covers keyboard-only, reduced-motion, and throttled-mobile passes.

## Verification

- Manual reduced-motion pass, keyboard-only pass, and mobile throttle check are part of QA issue.
- Page/layout changes record lightweight performance notes; CI enforces the landing JS/animation budget with `bun run check:budget` after `web` build.
- App checks: `app/tests/motion.test.ts` covers tokens, duration clamping, stagger cap, and reduced-motion/SSR behavior; `bun test`, `bun run check`, and `bun run build` run in `app/`.
