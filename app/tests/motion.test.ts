import { describe, expect, test } from 'bun:test';
import {
	MOTION,
	motionDelay,
	motionDuration,
	prefersReducedMotion,
	type MotionEnvironment,
} from '../src/lib/motion';

function env(reduced: boolean, seen?: string[]): MotionEnvironment {
	return {
		matchMedia: (query) => {
			seen?.push(query);
			return { matches: reduced };
		},
	};
}

describe('motion tokens and helpers', () => {
	test('keeps tokens inside the 150–250ms ease-out budget', () => {
		for (const value of [MOTION.fast, MOTION.base, MOTION.slow]) {
			expect(value).toBeGreaterThanOrEqual(150);
			expect(value).toBeLessThanOrEqual(250);
		}
		expect(MOTION.fast).toBeLessThan(MOTION.base);
		expect(MOTION.base).toBeLessThan(MOTION.slow);
		expect(MOTION.max).toBe(250);
		expect(MOTION.ease).toContain('cubic-bezier');
		expect(MOTION.staggerMax).toBeLessThanOrEqual(MOTION.max);
	});

	test('detects reduced motion through the standard media query', () => {
		const seen: string[] = [];
		expect(prefersReducedMotion(env(true, seen))).toBe(true);
		expect(seen).toEqual(['(prefers-reduced-motion: reduce)']);
		expect(prefersReducedMotion(env(false))).toBe(false);
		expect(prefersReducedMotion({})).toBe(false);
	});

	test('clamps durations and returns zero for reduced motion or SSR', () => {
		expect(motionDuration(undefined, env(false))).toBe(MOTION.base);
		expect(motionDuration(MOTION.fast, env(false))).toBe(MOTION.fast);
		expect(motionDuration(999, env(false))).toBe(MOTION.max);
		expect(motionDuration(-50, env(false))).toBe(0);
		expect(motionDuration(MOTION.base, env(true))).toBe(0);
		expect(motionDuration(MOTION.base)).toBe(0);
	});

	test('stagger stays capped and zero with reduced motion or SSR', () => {
		expect(motionDelay(0, undefined, undefined, env(false))).toBe(0);
		expect(motionDelay(1, undefined, undefined, env(false))).toBe(MOTION.staggerStep);
		expect(motionDelay(2, undefined, undefined, env(false))).toBe(MOTION.staggerStep * 2);
		expect(motionDelay(99, undefined, undefined, env(false))).toBe(MOTION.staggerMax);
		expect(motionDelay(-3, undefined, undefined, env(false))).toBe(0);
		expect(motionDelay(3, undefined, undefined, env(true))).toBe(0);
		expect(motionDelay(3)).toBe(0);
	});
});
