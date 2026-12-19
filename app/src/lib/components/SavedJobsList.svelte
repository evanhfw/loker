<script lang="ts">
	import { untrack } from 'svelte';
	import { fade } from 'svelte/transition';
	import { motionDuration } from '#lib/motion';
	import type { Application, SavedJob } from '#lib/types';
	import { formatDateTime, snapshotText } from '#lib/validation';

	let {
		jobs,
		applications = [],
		onUpdated,
		onRemoved,
		onTracked,
	}: {
		jobs: SavedJob[];
		applications?: Application[];
		onUpdated: (job: SavedJob) => void;
		onRemoved: (jobKey: number) => void;
		onTracked: (app: Application) => void;
	} = $props();

	let error = $state('');
	let notice = $state('');
	let busyKey = $state<number | null>(null);
	let confirmKey = $state<number | null>(null);
	let noteDrafts = $state<Record<number, string>>(
		untrack(() => Object.fromEntries(jobs.map((job) => [job.job_key, job.note ?? '']))),
	);

	function tracked(jobKey: number): boolean {
		return applications.some((app) => app.job_key === jobKey);
	}

	function safeHttpUrl(raw: string): string | null {
		if (!raw) return null;
		try {
			const url = new URL(raw);
			return url.protocol === 'http:' || url.protocol === 'https:' ? url.toString() : null;
		} catch {
			return null;
		}
	}

	function jobTitle(job: SavedJob): string {
		return snapshotText(job.job_snapshot, 'title') || `Job #${job.job_key}`;
	}
	function jobCompany(job: SavedJob): string {
		return snapshotText(job.job_snapshot, 'company') || `Job #${job.job_key}`;
	}
	function jobLocation(job: SavedJob): string {
		return snapshotText(job.job_snapshot, 'location');
	}
	function jobApplyUrl(job: SavedJob): string | null {
		return safeHttpUrl(snapshotText(job.job_snapshot, 'apply_url'));
	}

	async function saveNote(job: SavedJob) {
		if (busyKey) return;
		const raw = noteDrafts[job.job_key] ?? '';
		const note = raw.trim() ? raw.trim() : null;
		if ((note ?? '') === (job.note ?? '')) return;
		busyKey = job.job_key;
		error = '';
		notice = '';
		try {
			const response = await fetch(`/api/app/saved-jobs/${job.job_key}`, {
				method: 'PATCH',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify({ version: job.version, note }),
			});
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				error =
					body &&
					typeof body === 'object' &&
					'error' in body &&
					typeof body.error === 'string'
						? body.error
						: 'Could not update this saved job. Try again.';
				return;
			}
			const updated = body as SavedJob;
			noteDrafts[job.job_key] = updated.note ?? '';
			notice = 'Saved job note updated.';
			onUpdated(updated);
		} catch {
			error = 'Network error while updating this saved job. Try again.';
		} finally {
			busyKey = null;
		}
	}

	async function remove(job: SavedJob) {
		if (busyKey) return;
		if (confirmKey !== job.job_key) {
			confirmKey = job.job_key;
			return;
		}
		confirmKey = null;
		busyKey = job.job_key;
		error = '';
		notice = '';
		try {
			const response = await fetch(`/api/app/saved-jobs/${job.job_key}`, {
				method: 'DELETE',
				headers: { accept: 'application/json' },
			});
			if (response.status === 204) {
				onRemoved(job.job_key);
				notice = 'Removed from saved jobs.';
				return;
			}
			const body: unknown = await response.json().catch(() => null);
			error =
				body &&
				typeof body === 'object' &&
				'error' in body &&
				typeof body.error === 'string'
					? body.error
					: 'Could not remove this saved job. Try again.';
		} catch {
			error = 'Network error while removing this saved job. Try again.';
		} finally {
			busyKey = null;
		}
	}

	async function track(job: SavedJob) {
		if (busyKey) return;
		busyKey = job.job_key;
		error = '';
		notice = '';
		try {
			const response = await fetch('/api/app/applications', {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify({
					job_key: job.job_key,
					job_snapshot: job.job_snapshot,
					note: job.note,
					stage: 'saved',
				}),
			});
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				error =
					body &&
					typeof body === 'object' &&
					'error' in body &&
					typeof body.error === 'string'
						? body.error
						: 'Could not start tracking this job. Try again.';
				return;
			}
			const app = body as Application;
			notice = 'Job added to your tracker.';
			onTracked(app);
		} catch {
			error = 'Network error while starting the tracker. Try again.';
		} finally {
			busyKey = null;
		}
	}
</script>

<div class="space-y-4">
	{#if error}
		<p
			role="alert"
			transition:fade={{ duration: motionDuration(160) }}
			class="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
		>
			{error}
		</p>
	{/if}
	{#if notice}
		<p
			role="status"
			aria-live="polite"
			transition:fade={{ duration: motionDuration(160) }}
			class="rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800"
		>
			{notice}
		</p>
	{/if}

	{#if jobs.length === 0}
		<div class="rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center">
			<p class="text-sm font-semibold text-slate-800">No saved jobs yet.</p>
			<p class="mx-auto mt-1 max-w-md text-xs text-slate-500">
				Use the Save button on any job card or job detail page to keep it here for later.
			</p>
		</div>
	{:else}
		<ul class="space-y-3" aria-label="Saved jobs">
			{#each jobs as job (job.job_key)}
				<li transition:fade={{ duration: motionDuration(160) }}>
					<article
						class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5"
						aria-label={`Saved ${jobTitle(job)}`}
					>
						<div class="flex flex-wrap items-start justify-between gap-3">
							<div class="min-w-0">
								<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">
									{jobCompany(job)}
								</p>
								<h3 class="mt-0.5 break-words text-base font-semibold text-slate-900">
									{jobTitle(job)}
								</h3>
								<p class="mt-1 text-xs text-slate-500">
									{jobLocation(job) ? `${jobLocation(job)} · ` : ''}Saved {formatDateTime(job.saved_at)}
								</p>
							</div>
							<div class="flex flex-wrap items-center gap-2">
								{#if jobApplyUrl(job)}
									<a
										href={jobApplyUrl(job)}
										target="_blank"
										rel="noopener noreferrer nofollow"
										class="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
									>
										Apply ↗
									</a>
								{/if}
								{#if tracked(job.job_key)}
									<a
										href="#tracker-applications"
										class="rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
									>
										Tracked
									</a>
								{:else}
									<button
										type="button"
										onclick={() => track(job)}
										disabled={busyKey === job.job_key}
										class="rounded-lg bg-indigo-600 px-2.5 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
									>
										{busyKey === job.job_key ? 'Starting…' : 'Track application'}
									</button>
								{/if}
								<button
									type="button"
									onclick={() => remove(job)}
									onblur={() => {
										if (confirmKey === job.job_key) confirmKey = null;
									}}
									disabled={busyKey === job.job_key}
									class="rounded-lg border border-red-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-red-700 transition hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:opacity-60"
								>
									{busyKey === job.job_key ? 'Working…' : confirmKey === job.job_key ? 'Confirm remove' : 'Remove'}
								</button>
							</div>
						</div>

						<div class="mt-3">
							<label
								for={`saved-note-${job.job_key}`}
								class="block text-xs font-semibold uppercase tracking-wide text-slate-500"
							>
								Note
							</label>
							<textarea
								id={`saved-note-${job.job_key}`}
								rows="2"
								maxlength="4000"
								bind:value={noteDrafts[job.job_key]}
								placeholder="Why this role stands out, referral contact, deadline…"
								class="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
							></textarea>
							<button
								type="button"
								onclick={() => saveNote(job)}
								disabled={
									busyKey === job.job_key ||
									((noteDrafts[job.job_key] ?? '').trim() || '') === (job.note ?? '')
								}
								class="mt-2 rounded-xl bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
							>
								{busyKey === job.job_key ? 'Saving…' : 'Save note'}
							</button>
						</div>
					</article>
				</li>
			{/each}
		</ul>
	{/if}
</div>
