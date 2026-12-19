import gsap from 'gsap';
import ScrollTrigger from 'gsap/ScrollTrigger';

/**
 * Dedicated landing-only motion module. Dynamically imported by
 * LandingMotion.svelte after load/idle so GSAP never ships on job pages or
 * blocks the hero's first paint.
 */
export function initLandingMotion(root: HTMLElement): () => void {
  gsap.registerPlugin(ScrollTrigger);

  const cleanups: Array<() => void> = [];

  const ctx = gsap.context(() => {
    const revealTargets = gsap.utils.toArray<HTMLElement>('[data-reveal]', root);
    revealTargets.forEach((el) => {
      if (el.getBoundingClientRect().top < window.innerHeight * 0.9) return;
      gsap.fromTo(
        el,
        { opacity: 0, y: 20 },
        {
          opacity: 1,
          y: 0,
          duration: 0.55,
          ease: 'power2.out',
          clearProps: 'transform',
          scrollTrigger: { trigger: el, start: 'top 90%', once: true },
        },
      );
    });

    const groups = gsap.utils.toArray<HTMLElement>('[data-reveal-group]', root);
    groups.forEach((group) => {
      if (group.getBoundingClientRect().top < window.innerHeight * 0.9) return;
      const items = Array.from(group.children).filter(
        (child): child is HTMLElement => child instanceof HTMLElement,
      );
      if (items.length === 0) return;
      gsap.fromTo(
        items,
        { opacity: 0, y: 20 },
        {
          opacity: 1,
          y: 0,
          duration: 0.5,
          stagger: 0.07,
          ease: 'power2.out',
          clearProps: 'transform',
          scrollTrigger: { trigger: group, start: 'top 88%', once: true },
        },
      );
    });

    gsap.utils.toArray<HTMLElement>('[data-spot-parallax]', root).forEach((el) => {
      const depth = Number(el.getAttribute('data-spot-parallax')) || 1;
      gsap.to(el, {
        y: -14 * depth,
        ease: 'none',
        scrollTrigger: {
          trigger: el,
          start: 'top bottom',
          end: 'bottom top',
          scrub: 0.5,
        },
      });
    });
  }, root);

  if (window.matchMedia('(pointer: fine)').matches) {
    const hero = root.querySelector<HTMLElement>('[data-hero]');
    const pieces = gsap.utils.toArray<HTMLElement>('[data-hero-float]', root);
    if (hero && pieces.length > 0) {
      const movers = pieces.map((el) => ({
        x: gsap.quickTo(el, 'x', { duration: 0.45, ease: 'power2.out' }),
        y: gsap.quickTo(el, 'y', { duration: 0.45, ease: 'power2.out' }),
        depth: Number(el.getAttribute('data-depth')) || 1,
      }));
      const onMove = (event: PointerEvent) => {
        const rect = hero.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return;
        const px = (event.clientX - rect.left) / rect.width - 0.5;
        const py = (event.clientY - rect.top) / rect.height - 0.5;
        for (const mover of movers) {
          mover.x(px * 12 * mover.depth);
          mover.y(py * 8 * mover.depth);
        }
      };
      const onLeave = () => {
        for (const mover of movers) {
          mover.x(0);
          mover.y(0);
        }
      };
      hero.addEventListener('pointermove', onMove);
      hero.addEventListener('pointerleave', onLeave);
      cleanups.push(() => {
        hero.removeEventListener('pointermove', onMove);
        hero.removeEventListener('pointerleave', onLeave);
        gsap.killTweensOf(pieces);
        gsap.set(pieces, { clearProps: 'transform' });
      });
    }
  }

  ScrollTrigger.refresh();

  return () => {
    for (const fn of cleanups) fn();
    ctx.revert();
  };
}
