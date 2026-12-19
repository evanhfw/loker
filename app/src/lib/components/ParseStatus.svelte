<script lang="ts">
	import { fly } from 'svelte/transition';
	import { MOTION, motionDelay, motionDuration } from '#lib/motion';
	import type { CV } from '#lib/types';
	import { isPendingParseStatus, mapParseError } from '#lib/validation';

	let {
		cvs,
		onUpdate,
		intervalMs = 2000,
	}: {
		cvs: CV[];
		onUpdate: (items: CV[]) => void;
		intervalMs?: number;
	} = $props();

	let pollError = $state('');
	let timedOut = $state(false);
	let pending = $derived(cvs.filter((cv) => isPendingParseStatus(cv.status)));
	let failed = $derived(cvs.filter((cv) => cv.status === 'failed'));
	let pendingKey = $derived(pending.map((cv) => `${cv.id}:${cv.status}`).join(','));

	$effect(() => {
		const key = pendingKey;
		if (!key) {
			pollError = '';
			timedOut = false;
			return;
		}
		let cancelled = false;
		let timer: ReturnType<typeof setTimeout> | undefined;
		let attempts = 0;
		const poll = async () => {
			if (cancelled) return;
			attempts += 1;
			try {
				const response = await fetch('/api/app/cvs', { headers: { accept: 'application/json' } });
				const data: unknown = await response.json().catch(() => null);
				if (!response.ok) throw new Error('status unavailable');
				const items =
					data &&
					typeof data === 'object' &&
					'items' in data &&
					Array.isArray(data.items)
						? (data.items as CV[])
						: [];
				if (cancelled) return;
				pollError = '';
				onUpdate(items);
				if (!items.some((cv) => isPendingParseStatus(cv.status))) return;
				if (attempts >= 90) {
					timedOut = true;
					return;
				}
			} catch {
				if (cancelled) return;
				pollError = 'Could not check parsing status. Retrying…';
				if (attempts >= 90) {
					timedOut = true;
					return;
				}
			}
			if (!cancelled) timer = setTimeout(poll, intervalMs);
		};
		timer = setTimeout(poll, intervalMs);
		return () => {
			cancelled = true;
			if (timer) clearTimeout(timer);
		};
	});
</script>

{#if pending.length > 0 || failed.length > 0 || timedOut}
	<section aria-live="polite" class="space-y-2">
		{#each pending as cv, index (cv.id)}
			<div
				in:fly={{ y: 6, duration: motionDuration(MOTION.base), delay: motionDelay(index) }}
				class="rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-3 text-sm text-indigo-950"
			>
				<div class="flex items-center gap-3">
					<span
						class="loker-spin inline-block h-4 w-4 shrink-0 rounded-full border-2 border-indigo-300 border-t-indigo-700"
						aria-hidden="true"
					></span>
					<span class="min-w-0 flex-1">
						<span class="block truncate font-semibold">{cv.file_name}</span>
						<span class="block text-xs text-indigo-800">
							{cv.status === 'uploaded' ? 'Queued for parsing…' : 'Extracting facts from your CV…'}
						</span>
					</span>
				</div>
				<div
					role="progressbar"
					aria-label={`Parsing ${cv.file_name}`}
					class="loker-progress mt-2 h-1 rounded-full bg-indigo-200 text-indigo-600"
				>
					<div class="loker-progress-bar"></div>
				</div>
			</div>
		{/each}
		{#each failed as cv, index (cv.id)}
			<div
				role="alert"
				in:fly={{ y: 6, duration: motionDuration(MOTION.base), delay: motionDelay(index) }}
				class="rounded-xl border border-red-200 bg-red-50 px-3.5 py-3 text-sm text-red-800"
			>
				<p class="font-semibold break-words">{cv.file_name}</p>
				<p class="mt-0.5">{mapParseError(cv.parse_error)}</p>
			</div>
		{/each}
		{#if pollError && pending.length > 0}
			<p class="text-xs font-medium text-amber-800">{pollError}</p>
		{/if}
		{#if timedOut && pending.length > 0}
			<p role="alert" class="text-xs font-medium text-amber-900">
				Parsing is taking longer than expected. Refresh the page to check again.
			</p>
		{/if}
	</section>
{/if}
