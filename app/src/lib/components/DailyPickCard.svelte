<script lang="ts">
	import { fade } from 'svelte/transition';
	import { motionDuration } from '#lib/motion';
	import {
		DISMISS_REASONS,
		formatEmploymentType,
		formatWorkArrangement,
		jobSnapshotValue,
		pickJobHref,
		pickStatusLabel,
		pickWhyLines,
	} from '#lib/picks';
	import type { DailyPick, DismissReason } from '#lib/types';

	let {
		pick,
		webOrigin,
		readOnly = false,
		onMarkRead,
		onSave,
		onDismiss,
	}: {
		pick: DailyPick;
		webOrigin: string;
		readOnly?: boolean;
		onMarkRead?: (pick: DailyPick) => Promise<string | null>;
		onSave?: (pick: DailyPick) => Promise<string | null>;
		onDismiss?: (pick: DailyPick, reason: DismissReason) => Promise<string | null>;
	} = $props();

	let showReasons = $state(false);
	let busy = $state<'' | 'read' | 'save' | 'dismiss'>('');
	let error = $state('');

	let title = $derived(jobSnapshotValue(pick.job_snapshot, 'title') || 'Job opportunity');
	let company = $derived(jobSnapshotValue(pick.job_snapshot, 'company') || 'Company not listed');
	let location = $derived(jobSnapshotValue(pick.job_snapshot, 'location'));
	let summary = $derived(jobSnapshotValue(pick.job_snapshot, 'summary'));
	let salary = $derived(jobSnapshotValue(pick.job_snapshot, 'salary_display'));
	let workMode = $derived(
		formatWorkArrangement(jobSnapshotValue(pick.job_snapshot, 'work_arrangement')),
	);
	let employment = $derived(
		formatEmploymentType(jobSnapshotValue(pick.job_snapshot, 'employment_type')),
	);
	let href = $derived(pickJobHref(pick.job_snapshot, webOrigin));
	let whyLines = $derived(pickWhyLines(pick));
	let skills = $derived(
		pick.matched_skills.length > 0 ? pick.matched_skills : (pick.why?.skills ?? []),
	);
	let meta = $derived([location, workMode, employment, salary].filter(Boolean));

	async function markRead() {
		if (!onMarkRead || busy) return;
		busy = 'read';
		error = '';
		const message = await onMarkRead(pick);
		busy = '';
		if (message) error = message;
	}

	async function save() {
		if (!onSave || busy || pick.status === 'saved') return;
		busy = 'save';
		error = '';
		const message = await onSave(pick);
		busy = '';
		if (message) error = message;
	}

	async function dismiss(reason: DismissReason) {
		if (!onDismiss || busy) return;
		busy = 'dismiss';
		error = '';
		const message = await onDismiss(pick, reason);
		busy = '';
		if (message) {
			error = message;
			return;
		}
		showReasons = false;
	}
</script>

<article
	class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition hover:border-indigo-200 hover:shadow-md sm:p-5"
	aria-label={`${title} at ${company}`}
>
	<div class="flex flex-wrap items-start justify-between gap-3">
		<div class="min-w-0 flex-1">
			<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">{company}</p>
			<h2 class="mt-1 break-words text-lg font-bold tracking-tight text-slate-900">
				{#if href}
					<a
						href={href}
						class="rounded-sm hover:text-indigo-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						{title}
					</a>
				{:else}
					{title}
				{/if}
			</h2>
			{#if meta.length > 0}
				<p class="mt-1 text-sm text-slate-600">{meta.join(' · ')}</p>
			{/if}
		</div>
		<span
			class="shrink-0 rounded-full border px-2.5 py-1 text-xs font-semibold {pick.status === 'new'
				? 'border-indigo-200 bg-indigo-50 text-indigo-800'
				: 'border-slate-200 bg-slate-50 text-slate-600'}"
		>
			{pickStatusLabel(pick.status)}
		</span>
	</div>

	{#if summary}
		<p class="mt-3 break-words text-sm leading-relaxed text-slate-700">{summary}</p>
	{/if}

	<div class="mt-4 rounded-xl border border-indigo-100 bg-indigo-50/70 p-3.5">
		<h3 class="text-xs font-semibold uppercase tracking-wide text-indigo-800">Why this pick</h3>
		{#if skills.length > 0}
			<ul class="mt-2 flex flex-wrap gap-1.5" aria-label="Matched skills">
				{#each skills as skill (skill)}
					<li
						class="rounded-full border border-indigo-200 bg-white px-2.5 py-1 text-xs font-medium text-indigo-800"
					>
						{skill}
					</li>
				{/each}
			</ul>
		{/if}
		{#if whyLines.length > 0}
			<ul class="mt-2 space-y-1 text-sm text-slate-700">
				{#each whyLines as line (line)}
					<li>{line}</li>
				{/each}
			</ul>
		{/if}
	</div>

	{#if error}
		<p
			role="alert"
			transition:fade={{ duration: motionDuration(160) }}
			class="mt-3 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
		>
			{error}
		</p>
	{/if}

	<div class="mt-4 flex flex-wrap items-center gap-2">
		{#if href}
			<a
				href={href}
				class="inline-flex items-center justify-center rounded-xl bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
			>
				Tailor / Apply
			</a>
		{/if}
		{#if !readOnly}
			<button
				type="button"
				onclick={save}
				disabled={busy !== '' || pick.status === 'saved'}
				class="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				{pick.status === 'saved' ? 'Saved' : busy === 'save' ? 'Saving…' : 'Save'}
			</button>
			{#if pick.status === 'new'}
				<button
					type="button"
					onclick={markRead}
					disabled={busy !== ''}
					class="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
				>
					{busy === 'read' ? 'Marking…' : 'Mark read'}
				</button>
			{/if}
			<button
				type="button"
				aria-expanded={showReasons}
				onclick={() => {
					showReasons = !showReasons;
					error = '';
				}}
				disabled={busy !== ''}
				class="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:border-red-200 hover:bg-red-50 hover:text-red-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				Not for me
			</button>
		{/if}
	</div>

	{#if showReasons && !readOnly}
		<div
			transition:fade={{ duration: motionDuration(150) }}
			class="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5"
		>
			<p class="text-xs font-semibold text-slate-700">Pick a reason chip</p>
			<div class="mt-2 flex flex-wrap gap-2">
				{#each DISMISS_REASONS as reason (reason.value)}
					<button
						type="button"
						onclick={() => dismiss(reason.value)}
						disabled={busy !== ''}
						class="rounded-full border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:border-red-300 hover:bg-red-50 hover:text-red-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:cursor-not-allowed disabled:opacity-60"
					>
						{reason.label}
					</button>
				{/each}
			</div>
			<p class="mt-2 text-xs text-slate-500">Hidden jobs will not appear in future Daily Picks.</p>
		</div>
	{/if}
</article>
