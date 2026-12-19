<script lang="ts">
	import { untrack } from 'svelte';
	import { fade } from 'svelte/transition';
	import { motionDuration } from '#lib/motion';
	import type { Application, ApplicationEvent } from '#lib/types';
	import {
		APPLICATION_STAGES,
		formatDateTime,
		fromLocalDateTimeInput,
		snapshotText,
		stageLabel,
		toLocalDateTimeInput,
	} from '#lib/validation';

	let {
		application,
		events = [],
		emailReminders = false,
		onUpdate,
		onDelete,
	}: {
		application: Application;
		events?: ApplicationEvent[];
		emailReminders?: boolean;
		onUpdate: (app: Application, events: ApplicationEvent[]) => void;
		onDelete: (id: string) => void;
	} = $props();

	let noteDraft = $state(untrack(() => application.note ?? ''));
	let followUpDraft = $state(untrack(() => toLocalDateTimeInput(application.next_follow_up_at)));
	let syncedVersion = untrack(() => application.version);
	let busy = $state<'' | 'stage' | 'note' | 'followup' | 'delete'>('');
	let error = $state('');
	let notice = $state('');
	let confirmDelete = $state(false);

	$effect(() => {
		const version = application.version;
		if (version !== syncedVersion) {
			syncedVersion = version;
			noteDraft = application.note ?? '';
			followUpDraft = toLocalDateTimeInput(application.next_follow_up_at);
		}
	});

	let title = $derived(snapshotText(application.job_snapshot, 'title') || `Job #${application.job_key}`);
	let company = $derived(snapshotText(application.job_snapshot, 'company'));
	let location = $derived(snapshotText(application.job_snapshot, 'location'));
	let applyUrl = $derived(safeHttpUrl(snapshotText(application.job_snapshot, 'apply_url')));
	let noteDirty = $derived((noteDraft.trim() || '') !== (application.note ?? ''));

	function safeHttpUrl(raw: string): string | null {
		if (!raw) return null;
		try {
			const url = new URL(raw);
			return url.protocol === 'http:' || url.protocol === 'https:' ? url.toString() : null;
		} catch {
			return null;
		}
	}

	function eventText(event: ApplicationEvent): string {
		const data = event.metadata ?? {};
		switch (event.kind) {
			case 'created':
				return event.to_stage
					? `Started tracking in ${stageLabel(event.to_stage)}`
					: 'Started tracking';
			case 'stage_changed':
				return `Stage changed from ${stageLabel(event.from_stage)} to ${stageLabel(event.to_stage)}`;
			case 'note_updated':
				return event.note ? `Note: ${event.note}` : 'Note cleared';
			case 'follow_up_updated': {
				const when = typeof data.next_follow_up_at === 'string' ? data.next_follow_up_at : '';
				return when ? `Follow-up set for ${formatDateTime(when)}` : 'Follow-up cleared';
			}
			case 'resume_updated':
				return data.tailored_resume_id ? 'Tailored resume linked' : 'Tailored resume unlinked';
			case 'cover_letter_updated':
				return data.cover_letter_id ? 'Cover letter linked' : 'Cover letter unlinked';
			case 'details_updated':
				return data.applied_at ? 'Applied date updated' : 'Application details updated';
			default:
				return 'Application updated';
		}
	}

	async function refreshEvents(id: string): Promise<ApplicationEvent[]> {
		const response = await fetch(`/api/app/applications/${encodeURIComponent(id)}/events?limit=100`, {
			headers: { accept: 'application/json' },
		});
		const body: unknown = await response.json().catch(() => null);
		if (!response.ok || !body || typeof body !== 'object' || !('items' in body)) return events;
		return Array.isArray(body.items) ? (body.items as ApplicationEvent[]) : events;
	}

	async function patchApplication(
		payload: Record<string, unknown>,
		kind: 'stage' | 'note' | 'followup',
		successMessage: string,
	) {
		if (busy) return;
		busy = kind;
		error = '';
		notice = '';
		try {
			const response = await fetch(
				`/api/app/applications/${encodeURIComponent(application.id)}`,
				{
					method: 'PATCH',
					headers: { 'content-type': 'application/json', accept: 'application/json' },
					body: JSON.stringify({ ...payload, version: application.version }),
				},
			);
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const message =
					body &&
					typeof body === 'object' &&
					'error' in body &&
					typeof body.error === 'string'
						? body.error
						: 'Could not update this application. Try again.';
				error = message;
				return;
			}
			const updated = body as Application;
			const nextEvents = await refreshEvents(updated.id);
			notice = successMessage;
			onUpdate(updated, nextEvents);
		} catch {
			error = 'Network error while updating this application. Try again.';
		} finally {
			busy = '';
		}
	}

	function changeStage(value: string) {
		if (value === application.stage) return;
		patchApplication({ stage: value }, 'stage', 'Stage updated.');
	}

	function saveNote() {
		if (!noteDirty) return;
		const note = noteDraft.trim() ? noteDraft.trim() : null;
		patchApplication({ note }, 'note', note ? 'Note saved.' : 'Note cleared.');
	}

	function saveFollowUp() {
		const next = fromLocalDateTimeInput(followUpDraft);
		if (followUpDraft.trim() && !next) {
			error = 'Enter a valid follow-up date and time.';
			return;
		}
		if ((next ?? null) === (application.next_follow_up_at ?? null)) {
			notice = 'Follow-up unchanged.';
			return;
		}
		patchApplication(
			{ next_follow_up_at: next },
			'followup',
			next ? 'Follow-up saved.' : 'Follow-up cleared.',
		);
	}

	function clearFollowUp() {
		followUpDraft = '';
		patchApplication({ next_follow_up_at: null }, 'followup', 'Follow-up cleared.');
	}

	async function remove() {
		if (busy) return;
		if (!confirmDelete) {
			confirmDelete = true;
			return;
		}
		confirmDelete = false;
		busy = 'delete';
		error = '';
		notice = '';
		try {
			const response = await fetch(
				`/api/app/applications/${encodeURIComponent(application.id)}`,
				{ method: 'DELETE', headers: { accept: 'application/json' } },
			);
			if (response.status === 204) {
				onDelete(application.id);
				return;
			}
			const body: unknown = await response.json().catch(() => null);
			error =
				body &&
				typeof body === 'object' &&
				'error' in body &&
				typeof body.error === 'string'
					? body.error
					: 'Could not remove this application. Try again.';
		} catch {
			error = 'Network error while removing this application. Try again.';
		} finally {
			busy = '';
		}
	}
</script>

<article
	id={`application-${application.id}`}
	class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5"
	aria-label={`${title} application`}
>
	<header class="flex flex-wrap items-start justify-between gap-3">
		<div class="min-w-0">
			<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">
				{company || `Job #${application.job_key}`}
			</p>
			<h3 class="mt-0.5 break-words text-base font-semibold text-slate-900">{title}</h3>
			<p class="mt-1 text-xs text-slate-500">
				{location ? `${location} · ` : ''}Updated {formatDateTime(application.updated_at)}
			</p>
		</div>
		<div class="flex flex-wrap items-center gap-2">
			{#if applyUrl}
				<a
					href={applyUrl}
					target="_blank"
					rel="noopener noreferrer nofollow"
					class="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Apply ↗
				</a>
			{/if}
			<button
				type="button"
				onclick={remove}
				disabled={busy === 'delete'}
				class="rounded-lg border border-red-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-red-700 transition hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:opacity-60"
			>
				{busy === 'delete' ? 'Removing…' : confirmDelete ? 'Confirm remove' : 'Remove'}
			</button>
		</div>
	</header>

	<div class="mt-4 grid gap-4 sm:grid-cols-2">
		<div>
			<label
				for={`stage-${application.id}`}
				class="block text-xs font-semibold uppercase tracking-wide text-slate-500"
			>
				Stage
			</label>
			<select
				id={`stage-${application.id}`}
				value={application.stage}
				onchange={(event) => changeStage((event.currentTarget as HTMLSelectElement).value)}
				disabled={busy === 'stage' || busy === 'delete'}
				class="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60"
			>
				{#each APPLICATION_STAGES as stage (stage)}
					<option value={stage}>{stageLabel(stage)}</option>
				{/each}
			</select>
		</div>

		<div>
			<label
				for={`followup-${application.id}`}
				class="block text-xs font-semibold uppercase tracking-wide text-slate-500"
			>
				Next follow-up
			</label>
			<div class="mt-1.5 flex flex-wrap gap-2">
				<input
					id={`followup-${application.id}`}
					type="datetime-local"
					bind:value={followUpDraft}
					disabled={busy === 'followup' || busy === 'delete'}
					class="min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60"
				/>
				<button
					type="button"
					onclick={saveFollowUp}
					disabled={busy === 'followup' || busy === 'delete'}
					class="rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
				>
					{busy === 'followup' ? 'Saving…' : 'Save follow-up'}
				</button>
				{#if followUpDraft}
					<button
						type="button"
						onclick={clearFollowUp}
						disabled={busy === 'followup' || busy === 'delete'}
						class="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-600 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
					>
						Clear
					</button>
				{/if}
			</div>
			<p class="mt-1 text-xs text-slate-500">
				{#if emailReminders}
					{#if application.next_follow_up_at}
						One email reminder is scheduled for this follow-up time.
					{:else}
						Add a follow-up date to schedule one email reminder.
					{/if}
				{:else}
					Email reminders are off. <a href="/profile#email" class="font-medium text-indigo-600 underline underline-offset-2">Turn them on in Profile</a>.
				{/if}
			</p>
		</div>
	</div>

	<div class="mt-4">
		<label
			for={`note-${application.id}`}
			class="block text-xs font-semibold uppercase tracking-wide text-slate-500"
		>
			Notes
		</label>
		<textarea
			id={`note-${application.id}`}
			rows="2"
			maxlength="4000"
			bind:value={noteDraft}
			placeholder="Interview prep, contacts, follow-up details…"
			class="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
		></textarea>
		<div class="mt-2 flex flex-wrap items-center gap-2">
			<button
				type="button"
				onclick={saveNote}
				disabled={!noteDirty || busy === 'note' || busy === 'delete'}
				class="rounded-xl bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
			>
				{busy === 'note' ? 'Saving…' : 'Save note'}
			</button>
			{#if application.tailored_resume_id}
				<a
					href={`/artifacts/resume/${application.tailored_resume_id}`}
					class="text-xs font-semibold text-indigo-600 underline underline-offset-2 hover:text-indigo-800"
				>
					Tailored resume
				</a>
			{/if}
			{#if application.cover_letter_id}
				<a
					href={`/artifacts/cover/${application.cover_letter_id}`}
					class="text-xs font-semibold text-indigo-600 underline underline-offset-2 hover:text-indigo-800"
				>
					Cover letter
				</a>
			{/if}
		</div>
	</div>

	{#if error}
		<p
			role="alert"
			transition:fade={{ duration: motionDuration(160) }}
			class="mt-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
		>
			{error}
		</p>
	{/if}
	{#if notice}
		<p
			role="status"
			aria-live="polite"
			transition:fade={{ duration: motionDuration(160) }}
			class="mt-3 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800"
		>
			{notice}
		</p>
	{/if}

	<details class="mt-4 border-t border-slate-100 pt-3">
		<summary class="cursor-pointer text-xs font-semibold text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600">
			History ({events.length})
		</summary>
		{#if events.length === 0}
			<p class="mt-2 text-xs text-slate-500">No history recorded yet.</p>
		{:else}
			<ol class="mt-2 space-y-2">
				{#each events as event (event.id)}
					<li class="break-words rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs text-slate-700">
						<span class="block">{eventText(event)}</span>
						<span class="mt-0.5 block text-[11px] text-slate-500">
							{formatDateTime(event.created_at)}
						</span>
					</li>
				{/each}
			</ol>
		{/if}
	</details>
</article>
