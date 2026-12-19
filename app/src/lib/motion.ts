export const MOTION = {
	fast: 150,
	base: 180,
	slow: 220,
	max: 250,
	ease: 'cubic-bezier(0.16, 1, 0.3, 1)',
	staggerStep: 30,
	staggerMax: 150,
} as const;

export interface MotionEnvironment {
	matchMedia?: (query: string) => { matches: boolean } | null;
}

function environment(env?: MotionEnvironment): MotionEnvironment | undefined {
	if (env) return env;
	return typeof window === 'undefined' ? undefined : (window as unknown as MotionEnvironment);
}

export function prefersReducedMotion(env?: MotionEnvironment): boolean {
	const target = environment(env);
	if (!target?.matchMedia) return false;
	return Boolean(target.matchMedia('(prefers-reduced-motion: reduce)')?.matches);
}

export function motionDuration(ms: number = MOTION.base, env?: MotionEnvironment): number {
	const target = environment(env);
	if (!target || prefersReducedMotion(target)) return 0;
	return Math.min(MOTION.max, Math.max(0, Math.round(ms)));
}

export function motionDelay(
	index: number,
	step: number = MOTION.staggerStep,
	max: number = MOTION.staggerMax,
	env?: MotionEnvironment,
): number {
	const target = environment(env);
	if (!target || prefersReducedMotion(target)) return 0;
	return Math.min(Math.max(0, Math.round(index)) * step, max);
}
