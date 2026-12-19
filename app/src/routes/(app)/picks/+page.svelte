<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { untrack } from 'svelte';
	import { fade } from 'svelte/transition';
	import DailyPickCard from '#lib/components/DailyPickCard.svelte';
	import { motionDuration } from '#lib/motion';
	import { apiErrorMessage } from '#lib/picks';
	import type {
		DailyPick,
		DailyPicksFeed,
		DismissReason,
		Preferences,
	} from '#lib/types';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	let today = $state<DailyPicksFeed | null>(untrack(() => data.today));
	let yesterday = $state<DailyPicksFeed | null>(untrack(() => data.yesterday));
	let preferences = $state<Preferences | null>(untrack(() => data.preferences));
	let todayError = $state(untrack(() => data.todayError ?? ''));
	let yesterdayError = $state(untrack(() => data.yesterdayError ?? ''));
	let reviewBusy = $state(false);
	let reviewError = $state('');
	let notice = $state('');
	let webOrigin = untrack(() => data.webOrigin);

	let items = $derived(today?.items ?? []);
	let unreviewed = $derived(today?.unreviewed_count ?? 0);
	let allJobsHref = $derived(webOrigin ? `${webOrigin.replace(/\/+$/, '')}/jobs` : '/jobs');
	let dailyPicksPaused = $derived(preferences?.daily_picks_cadence === 'off');

	async function postJson<T>(
		path: string,
		body?: unknown,
	): Promise<{ ok: true; data: T } | { ok: false; error: string }> {
		const headers: Record<string, string> = { accept: 'application/json' };
		if (body !== undefined) headers['content-type'] = 'application/json';
		try {
			const response = await fetch(path, {
				method: 'POST',
				headers,
				body: body !== undefined ? JSON.stringify(body) : undefined,
			});
			const payload: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				return {
					ok: false,
					error: apiErrorMessage(payload, 'Could not update Daily Picks. Try again.'),
				};
			}
			return { ok: true, data: payload as T };
		} catch {
			return {
				ok: false,
				error: 'Network error while updating Daily Picks. Check your connection and try again.',
			};
		}
	}

	function refreshNav() {
		void invalidateAll().catch(() => undefined);
	}

	function replacePick(updated: DailyPick) {
		if (!today) return;
		const next = today.items.map((item) => (item.id === updated.id ? updated : item));
		const nextUnreviewed = next.filter((item) => item.status === 'new').length;
		today = {
			...today,
			items: next,
			total: next.length,
			unreviewed_count: nextUnreviewed,
			reviewed: nextUnreviewed === 0,
		};
	}

	async function markRead(pick: DailyPick): Promise<string | null> {
		const result = await postJson<DailyPick>(
			`/api/app/daily-picks/${encodeURIComponent(pick.id)}/viewed`,
		);
		if (!result.ok) return result.error;
		replacePick(result.data);
		notice = 'Marked read.';
		refreshNav();
		return null;
	}

	async function savePick(pick: DailyPick): Promise<string | null> {
		const result = await postJson<DailyPick>(
			`/api/app/daily-picks/${encodeURIComponent(pick.id)}/save`,
		);
		if (!result.ok) return result.error;
		replacePick(result.data);
		notice = 'Saved to your jobs.';
		refreshNav();
		return null;
	}

	async function dismissPick(pick: DailyPick, reason: DismissReason): Promise<string | null> {
		const result = await postJson<DailyPick>(
			`/api/app/daily-picks/${encodeURIComponent(pick.id)}/dismiss`,
			{ reason },
		);
		if (!result.ok) return result.error;
		if (!today) return null;
		const next = today.items.filter((item) => item.id !== pick.id);
		const nextUnreviewed = next.filter((item) => item.status === 'new').length;
		today = {
			...today,
			items: next,
			total: next.length,
			unreviewed_count: nextUnreviewed,
			reviewed: nextUnreviewed === 0,
		};
		notice = 'Hidden. This job will not appear in future Daily Picks.';
		refreshNav();
		return null;
	}

	async function reviewAll() {
		if (reviewBusy || unreviewed === 0) return;
		reviewBusy = true;
		reviewError = '';
		notice = '';
		const result = await postJson<DailyPicksFeed>('/api/app/daily-picks/review');
		reviewBusy = false;
		if (!result.ok) {
			reviewError = result.error;
			return;
		}
		today = result.data;
		notice = 'All picks marked read.';
		refreshNav();
	}
</script>

<svelte:head>
	<title>Daily Picks — Loker</title>
</svelte:head>

<div class="space-y-6">
	<header class="space-y-3">
		<div>
			<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">Jobs</p>
			<h1 class="mt-1 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
				Daily Picks
			</h1>
			<p class="mt-1.5 max-w-2xl text-sm leading-relaxed text-slate-600">
				A fresh short list generated once a day at 08:00 WIB. Every card explains why it fits
				your profile and preferences — no opaque match percentages.
			</p>
		</div>

		<div class="flex flex-wrap items-center justify-between gap-3">
			<div
				role="navigation"
				aria-label="Jobs views"
				class="inline-flex rounded-xl border border-slate-200 bg-white p-1 shadow-sm"
			>
				<a
					href="/picks"
					aria-current="page"
					class="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white"
				>
					Daily Picks ({today?.total ?? 0})
				</a>
				<a
					href={allJobsHref}
					class="rounded-lg px-3.5 py-2 text-sm font-semibold text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					All Jobs
				</a>
			</div>

			<div class="flex flex-wrap items-center gap-2">
				{#if unreviewed > 0}
					<button
						type="button"
						onclick={reviewAll}
						disabled={reviewBusy}
						class="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
					>
						{reviewBusy ? 'Marking…' : `Mark all read (${unreviewed})`}
					</button>
				{/if}
				<a
					href="/profile#preferences"
					class="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-600 transition hover:border-indigo-200 hover:text-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Preferences
				</a>
			</div>
		</div>
	</header>

	{#if dailyPicksPaused}
		<p class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
			Daily Picks email is off in Preferences. You can still review today’s in-app picks, and
			<a href="/profile#preferences" class="font-semibold underline underline-offset-2">
				turn the digest back on
			</a>
			any time.
		</p>
	{/if}

	{#if reviewError}
		<p
			role="alert"
			transition:fade={{ duration: motionDuration(160) }}
			class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
		>
			{reviewError}
		</p>
	{/if}

	{#if notice}
		<p
			role="status"
			aria-live="polite"
			transition:fade={{ duration: motionDuration(160) }}
			class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
		>
			{notice}
		</p>
	{/if}

	<section aria-labelledby="today-picks-heading" class="space-y-3">
		<div class="flex flex-wrap items-baseline justify-between gap-2">
			<h2 id="today-picks-heading" class="text-lg font-semibold text-slate-900">
				Today’s Picks
			</h2>
			{#if today}
				<p class="text-xs text-slate-500">
					{today.pick_date} · {today.total} picks · unreviewed {today.unreviewed_count} · expire
					after 7 days
				</p>
			{/if}
		</div>

		{#if todayError}
			<div role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
				{todayError}
				<a href="/picks" class="ml-2 font-semibold underline underline-offset-2">Refresh</a>
			</div>
		{:else if items.length === 0}
			<div class="rounded-2xl border border-dashed border-slate-300 bg-white px-5 py-10 text-center">
				<h3 class="text-base font-semibold text-slate-900">No picks for today yet</h3>
				<p class="mx-auto mt-2 max-w-md text-sm leading-relaxed text-slate-600">
					Daily Picks are generated once a day at 08:00 WIB from active public jobs matching
					your preferences. Keep your skills, target roles, location, and level up to date so
					the next batch fits you better.
				</p>
				<a
					href="/profile#preferences"
					class="mt-4 inline-flex rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Update preferences
				</a>
			</div>
		{:else}
			<ul class="space-y-4">
				{#each items as pick (pick.id)}
					<li>
						<DailyPickCard
							{pick}
							webOrigin={webOrigin ?? ''}
							onMarkRead={markRead}
							onSave={savePick}
							onDismiss={dismissPick}
						/>
					</li>
				{/each}
			</ul>
		{/if}
	</section>

	<section aria-label="Yesterday's Picks">
		<details class="group rounded-2xl border border-slate-200 bg-white shadow-sm">
			<summary
				class="flex cursor-pointer list-none items-center justify-between gap-3 rounded-2xl px-4 py-3.5 text-sm font-semibold text-slate-800 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 sm:px-5"
			>
				<span>Yesterday’s Picks ({yesterday?.total ?? 0})</span>
				<span
					aria-hidden="true"
					class="text-slate-400 transition-transform group-open:rotate-180"
				>
					⌄
				</span>
			</summary>
			<div class="border-t border-slate-200 p-4 sm:p-5">
				{#if yesterdayError}
					<p role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
						{yesterdayError}
					</p>
				{:else if !yesterday || yesterday.items.length === 0}
					<p class="text-sm text-slate-500">No picks from yesterday.</p>
				{:else}
					<ul class="space-y-3">
						{#each yesterday.items as pick (pick.id)}
							<li>
								<DailyPickCard {pick} webOrigin={webOrigin ?? ''} readOnly />
							</li>
						{/each}
					</ul>
				{/if}
			</div>
		</details>
	</section>
</div>
