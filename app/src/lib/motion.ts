import { browser } from '$app/env';

export function motionDuration(ms = 180): number {
	if (!browser) return 0;
	return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 0 : ms;
}
