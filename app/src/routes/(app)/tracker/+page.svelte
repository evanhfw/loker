<script lang="ts">
	import { untrack } from 'svelte';
	import TrackerBoard from '#lib/components/TrackerBoard.svelte';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	let loadError = $state(untrack(() => data.loadError ?? ''));
</script>

<svelte:head>
	<title>Tracker — Loker</title>
</svelte:head>

<div class="space-y-5">
	{#if loadError}
		<div
			role="alert"
			class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
		>
			{loadError}
			<a href="/tracker" class="ml-2 font-semibold underline underline-offset-2">Refresh</a>
		</div>
	{/if}

	<TrackerBoard
		initialSaved={data.savedJobs}
		initialApplications={data.applications}
		initialEvents={data.events}
		preferences={data.preferences}
		savedNotice={data.savedNotice}
		jobsHref={data.jobsHref}
	/>
</div>
