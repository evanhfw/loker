<script lang="ts">
	import { fly } from 'svelte/transition';
	import { MOTION, motionDuration } from '#lib/motion';

	let {
		message = '',
		tone = 'status',
		className = '',
	}: {
		message?: string;
		tone?: 'status' | 'error' | 'warning';
		className?: string;
	} = $props();

	const TONES = {
		status: 'border-emerald-200 bg-emerald-50 text-emerald-800',
		error: 'border-red-200 bg-red-50 text-red-800',
		warning: 'border-amber-200 bg-amber-50 text-amber-900',
	} as const;
</script>

{#if message}
	<p
		role={tone === 'error' ? 'alert' : 'status'}
		aria-live={tone === 'error' ? 'assertive' : 'polite'}
		transition:fly={{ y: -4, duration: motionDuration(MOTION.base) }}
		class="rounded-xl border px-3.5 py-2.5 text-sm {TONES[tone]} {className}"
	>
		{message}
	</p>
{/if}
