<script lang="ts">
  import { onMount } from 'svelte';

  // Decorative hydration anchor. The GSAP module is imported only after
  // load/idle and only when the visitor has not asked for reduced motion.
  onMount(() => {
    const root = document.querySelector<HTMLElement>('[data-landing]');
    if (!root) return;

    const motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    let disposed = false;
    let loading = false;
    let cleanup = () => {};

    const start = () => {
      if (disposed || loading || motionQuery.matches) return;
      loading = true;
      void import('../lib/landing-motion')
        .then((module) => {
          loading = false;
          if (disposed || motionQuery.matches) return;
          cleanup = module.initLandingMotion(root);
        })
        .catch(() => {
          loading = false;
        });
    };

    const schedule = () => {
      if ('requestIdleCallback' in window) {
        window.requestIdleCallback(() => start(), { timeout: 1200 });
      } else {
        window.setTimeout(start, 150);
      }
    };

    const onLoad = () => schedule();
    if (document.readyState === 'complete') schedule();
    else window.addEventListener('load', onLoad, { once: true });

    const onMotionPreferenceChange = () => {
      if (motionQuery.matches) {
        cleanup();
        cleanup = () => {};
      } else {
        start();
      }
    };
    motionQuery.addEventListener('change', onMotionPreferenceChange);

    return () => {
      disposed = true;
      window.removeEventListener('load', onLoad);
      motionQuery.removeEventListener('change', onMotionPreferenceChange);
      cleanup();
    };
  });
</script>

<span class="landing-motion-anchor" aria-hidden="true"></span>
