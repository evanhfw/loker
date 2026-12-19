<script lang="ts">
	import { untrack } from 'svelte';
	import { fade, fly } from 'svelte/transition';
	import { motionDuration } from '#lib/motion';
	import type {
		Application,
		ApplicationEvent,
		ApplicationStage,
		Preferences,
		SavedJob,
	} from '#lib/types';
	import { APPLICATION_STAGES, stageLabel } from '#lib/validation';
	import ApplicationCard from './ApplicationCard.svelte';
	import SavedJobsList from './SavedJobsList.svelte';

	let {
		initialSaved = [],
		initialApplications = [],
		initialEvents = {},
		preferences = null,
		savedNotice = false,
		jobsHref = null,
	}: {
		initialSaved?: SavedJob[];
		initialApplications?: Application[];
		initialEvents?: Record<string, ApplicationEvent[]>;
		preferences?: Preferences | null;
		savedNotice?: boolean;
		jobsHref?: string | null;
	} = $props();

	let savedJobs = $state<SavedJob[]>(untrack(() => initialSaved));
	let applications = $state<Application[]>(untrack(() => initialApplications));
	let eventsByApplication = $state<Record<string, ApplicationEvent[]>>(
		untrack(() => ({ ...initialEvents })),
	);
	let section = $state<'tracker' | 'saved'>('tracker');
	let stageFilter = $state<'all' | ApplicationStage>('all');
	let notice = $state(untrack(() => (savedNotice ? 'Job saved to your tracker.' : '')));

	let stageCounts = $derived.by(() => {
		const counts: Record<string, number> = { all: applications.length };
		for (const stage of APPLICATION_STAGES) counts[stage] = 0;
		for (const app of applications) counts[app.stage] = (counts[app.stage] ?? 0) + 1;
		return counts;
	});
	let visibleApplications = $derived(
		stageFilter === 'all'
			? applications
			: applications.filter((app) => app.stage === stageFilter),
	);

	async function refreshEvents(id: string): Promise<ApplicationEvent[]> {
		try {
			const response = await fetch(
				`/api/app/applications/${encodeURIComponent(id)}/events?limit=100`,
				{ headers: { accept: 'application/json' } },
			);
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok || !body || typeof body !== 'object' || !('items' in body)) return [];
			return Array.isArray(body.items) ? (body.items as ApplicationEvent[]) : [];
		} catch {
			return [];
		}
	}

	function handleSavedUpdated(updated: SavedJob) {
		savedJobs = savedJobs.map((job) => (job.job_key === updated.job_key ? updated : job));
	}

	function handleSavedRemoved(jobKey: number) {
		savedJobs = savedJobs.filter((job) => job.job_key !== jobKey);
	}

	async function handleTracked(app: Application) {
		if (!applications.some((item) => item.id === app.id)) {
			applications = [app, ...applications];
		}
		eventsByApplication = { ...eventsByApplication, [app.id]: await refreshEvents(app.id) };
		notice = 'Job added to your tracker.';
		section = 'tracker';
	}

	function handleApplicationUpdate(updated: Application, events: ApplicationEvent[]) {
		applications = applications.map((app) => (app.id === updated.id ? updated : app));
		eventsByApplication = { ...eventsByApplication, [updated.id]: events };
	}

	function handleApplicationDelete(id: string) {
		applications = applications.filter((app) => app.id !== id);
		const next = { ...eventsByApplication };
		delete next[id];
		eventsByApplication = next;
		notice = 'Application removed.';
	}
</script>

<div class="space-y-5">
	<header class="space-y-1.5">
		<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">Tracker</p>
		<h1 class="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
			Saved jobs and applications
		</h1>
		<p class="max-w-2xl text-sm text-slate-600">
			Save roles, move applications through stages, keep notes, and review the full history
			after every update.
		</p>
	</header>

	{#if notice}
		<p
			role="status"
			aria-live="polite"
			transition:fade={{ duration: motionDuration(180) }}
			class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
		>
			{notice}
		</p>
	{/if}

	<nav aria-label="Tracker sections" class="flex flex-wrap gap-2">
		<button
			type="button"
			aria-pressed={section === 'tracker'}
			onclick={() => (section = 'tracker')}
			class="rounded-xl px-3.5 py-2 text-sm font-semibold transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {section ===
			'tracker'
				? 'bg-indigo-600 text-white shadow-sm'
				: 'border border-slate-200 bg-white text-slate-700 hover:bg-slate-50'}"
		>
			Tracker
			<span class="ml-1 rounded-full bg-white/20 px-1.5 text-xs">{applications.length}</span>
		</button>
		<button
			type="button"
			aria-pressed={section === 'saved'}
			onclick={() => (section = 'saved')}
			class="rounded-xl px-3.5 py-2 text-sm font-semibold transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {section ===
			'saved'
				? 'bg-indigo-600 text-white shadow-sm'
				: 'border border-slate-200 bg-white text-slate-700 hover:bg-slate-50'}"
		>
			Saved jobs
			<span class="ml-1 rounded-full bg-slate-100 px-1.5 text-xs text-slate-700">
				{savedJobs.length}
			</span>
		</button>
	</nav>

	{#if section === 'saved'}
		<section aria-labelledby="saved-jobs-heading" class="space-y-4">
			<div class="flex flex-wrap items-end justify-between gap-3">
				<div>
					<h2 id="saved-jobs-heading" class="text-lg font-semibold text-slate-900">
						Saved jobs
					</h2>
					<p class="mt-1 text-sm text-slate-600">
						Bookmarked roles with private notes. Start tracking when you are ready to apply.
					</p>
				</div>
				{#if jobsHref}
					<a
						href={jobsHref}
						class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Browse jobs
					</a>
				{/if}
			</div>
			<SavedJobsList
				jobs={savedJobs}
				{applications}
				onUpdated={handleSavedUpdated}
				onRemoved={handleSavedRemoved}
				onTracked={handleTracked}
			/>
		</section>
	{:else}
		<section aria-labelledby="applications-heading" class="space-y-4">
			<div class="flex flex-wrap items-end justify-between gap-3">
				<div>
					<h2 id="applications-heading" class="text-lg font-semibold text-slate-900">
						Applications
					</h2>
					<p class="mt-1 text-sm text-slate-600">
						Update a stage, add notes or a follow-up date, and open the history on each card.
					</p>
				</div>
			</div>

			<div class="flex flex-wrap gap-1.5" aria-label="Filter applications by stage">
				<button
					type="button"
					aria-pressed={stageFilter === 'all'}
					onclick={() => (stageFilter = 'all')}
					class="rounded-full border px-3 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {stageFilter ===
					'all'
						? 'border-indigo-300 bg-indigo-50 font-semibold text-indigo-900'
						: 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}"
				>
					All ({stageCounts.all ?? 0})
				</button>
				{#each APPLICATION_STAGES as stage (stage)}
					<button
						type="button"
						aria-pressed={stageFilter === stage}
						onclick={() => (stageFilter = stage)}
						class="rounded-full border px-3 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {stageFilter ===
						stage
							? 'border-indigo-300 bg-indigo-50 font-semibold text-indigo-900'
							: 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}"
					>
						{stageLabel(stage)} ({stageCounts[stage] ?? 0})
					</button>
				{/each}
			</div>

			{#if applications.length === 0}
				<div
					id="tracker-applications"
					class="rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center"
				>
					<p class="text-sm font-semibold text-slate-800">No applications tracked yet.</p>
					<p class="mx-auto mt-1 max-w-md text-xs text-slate-500">
						Save a job, then choose “Track application” to move it through stages here.
					</p>
					{#if savedJobs.length > 0}
						<button
							type="button"
							onclick={() => (section = 'saved')}
							class="mt-3 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
						>
							Open saved jobs
						</button>
					{/if}
				</div>
			{:else if visibleApplications.length === 0}
				<div
					id="tracker-applications"
					class="rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center"
				>
					<p class="text-sm font-semibold text-slate-800">
						No applications in {stageLabel(stageFilter)}.
					</p>
					<button
						type="button"
						onclick={() => (stageFilter = 'all')}
						class="mt-3 rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Show all stages
					</button>
				</div>
			{:else}
				<div id="tracker-applications" class="space-y-3">
					{#each visibleApplications as app (app.id)}
						<div in:fly={{ y: 6, duration: motionDuration(180) }}>
							<ApplicationCard
								application={app}
								events={eventsByApplication[app.id] ?? []}
								emailReminders={Boolean(preferences?.email_reminders)}
								onUpdate={handleApplicationUpdate}
								onDelete={handleApplicationDelete}
							/>
						</div>
					{/each}
				</div>
			{/if}
		</section>
	{/if}
</div>
