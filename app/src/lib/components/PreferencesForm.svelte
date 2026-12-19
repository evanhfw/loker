<script lang="ts">
	import { untrack } from 'svelte';
	import { fade } from 'svelte/transition';
	import { motionDuration } from '#lib/motion';
	import type { Preferences, PreferencesDraft, PreferredLevel, WorkSetup } from '#lib/types';
	import {
		MAX_TARGET_ROLES,
		preferencesDraftToPayload,
		preferencesToDraft,
		validatePreferencesDraft,
	} from '#lib/validation';

	let {
		initial,
		onSaved,
		submitLabel = 'Save preferences',
	}: {
		initial: Preferences;
		onSaved?: (prefs: Preferences) => void;
		submitLabel?: string;
	} = $props();

	const WORK_OPTIONS: { value: WorkSetup; label: string }[] = [
		{ value: 'remote', label: 'Remote' },
		{ value: 'hybrid', label: 'Hybrid' },
		{ value: 'onsite', label: 'On-site' },
	];
	const LEVEL_OPTIONS: { value: '' | PreferredLevel; label: string }[] = [
		{ value: '', label: 'Any level' },
		{ value: 'internship', label: 'Internship' },
		{ value: 'entry', label: 'Entry' },
		{ value: 'mid', label: 'Mid' },
		{ value: 'senior', label: 'Senior' },
		{ value: 'lead', label: 'Lead' },
	];

	let draft = $state<PreferencesDraft>(untrack(() => preferencesToDraft(initial)));
	let version = $state(untrack(() => initial.version));
	let status = $state<'idle' | 'saving' | 'saved' | 'error'>('idle');
	let message = $state('');

	function toggleWorkMode(mode: WorkSetup) {
		draft.workModes = draft.workModes.includes(mode)
			? draft.workModes.filter((item) => item !== mode)
			: [...draft.workModes, mode];
	}

	async function handleSubmit(event: SubmitEvent) {
		event.preventDefault();
		if (status === 'saving') return;
		const validation = validatePreferencesDraft(draft);
		if (validation) {
			message = validation;
			status = 'error';
			return;
		}
		status = 'saving';
		message = '';
		try {
			const response = await fetch('/api/app/preferences', {
				method: 'PATCH',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify(preferencesDraftToPayload(draft, version)),
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const text =
					data &&
					typeof data === 'object' &&
					'error' in data &&
					typeof data.error === 'string'
						? data.error
						: 'Could not save preferences. Try again.';
				message = text;
				status = 'error';
				return;
			}
			const saved = data as Preferences;
			version = saved.version;
			draft = preferencesToDraft(saved);
			status = 'saved';
			message = 'Preferences saved.';
			onSaved?.(saved);
		} catch {
			message = 'Network error while saving. Check your connection and try again.';
			status = 'error';
		}
	}
</script>

<form onsubmit={handleSubmit} class="space-y-6" novalidate>
	<fieldset class="space-y-3">
		<legend class="text-sm font-semibold text-slate-900">Target roles</legend>
		<p class="text-xs text-slate-500">Add up to {MAX_TARGET_ROLES} roles you want to be matched with.</p>
		<div class="grid gap-3 sm:grid-cols-3">
			{#each draft.targetRoles as _, index (index)}
				<div>
					<label for={`target-role-${index}`} class="block text-xs font-medium text-slate-600">
						Target role {index + 1}
					</label>
					<input
						id={`target-role-${index}`}
						type="text"
						maxlength="80"
						placeholder={index === 0 ? 'e.g. Data Analyst' : 'Optional'}
						bind:value={draft.targetRoles[index]}
						class="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
					/>
				</div>
			{/each}
		</div>
	</fieldset>

	<fieldset class="space-y-2">
		<legend class="text-sm font-semibold text-slate-900">Work mode</legend>
		<div class="flex flex-wrap gap-4">
			{#each WORK_OPTIONS as option (option.value)}
				<label class="inline-flex items-center gap-2 text-sm text-slate-800">
					<input
						type="checkbox"
						checked={draft.workModes.includes(option.value)}
						onchange={() => toggleWorkMode(option.value)}
						class="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
					/>
					{option.label}
				</label>
			{/each}
		</div>
	</fieldset>

	<div class="grid gap-4 sm:grid-cols-2">
		<div class="sm:col-span-2">
			<label for="preferred-location" class="block text-sm font-semibold text-slate-900">
				Preferred locations
			</label>
			<input
				id="preferred-location"
				type="text"
				maxlength="120"
				placeholder="e.g. Jakarta, Remote Indonesia"
				bind:value={draft.location}
				class="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
			/>
		</div>

		<div>
			<label for="preferred-level" class="block text-sm font-semibold text-slate-900">
				Seniority level
			</label>
			<select
				id="preferred-level"
				bind:value={draft.level}
				class="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
			>
				{#each LEVEL_OPTIONS as option (option.value)}
					<option value={option.value}>{option.label}</option>
				{/each}
			</select>
		</div>

		<div>
			<label for="min-salary" class="block text-sm font-semibold text-slate-900">
				Minimum salary (optional)
			</label>
			<div class="mt-1.5 flex gap-2">
				<input
					id="min-salary"
					type="text"
					inputmode="numeric"
					placeholder="10000000"
					bind:value={draft.minSalary}
					class="min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3 py-2.5 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
				<label for="salary-currency" class="sr-only">Currency</label>
				<select
					id="salary-currency"
					bind:value={draft.currency}
					class="w-24 rounded-xl border border-slate-300 bg-white px-2.5 py-2.5 text-sm text-slate-900 shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				>
					<option value="IDR">IDR</option>
					<option value="USD">USD</option>
					<option value="SGD">SGD</option>
				</select>
			</div>
		</div>
	</div>

	<div class="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
		<label class="flex items-start gap-3 text-sm text-slate-800">
			<input
				type="checkbox"
				checked={draft.dailyPicks}
				onchange={(event) => (draft.dailyPicks = (event.currentTarget as HTMLInputElement).checked)}
				class="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
			/>
			<span>
				<span class="block font-semibold text-slate-900">Email Daily Picks</span>
				<span class="mt-0.5 block text-xs text-slate-500">
					Get a daily email with matching roles, built from your approved facts.
				</span>
			</span>
		</label>
		<label class="flex items-start gap-3 border-t border-slate-200 pt-3 text-sm text-slate-800">
			<input
				type="checkbox"
				checked={draft.emailReminders}
				onchange={(event) =>
					(draft.emailReminders = (event.currentTarget as HTMLInputElement).checked)}
				class="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
			/>
			<span>
				<span class="block font-semibold text-slate-900">Email application reminders</span>
				<span class="mt-0.5 block text-xs text-slate-500">
					Optional one-time reminders when you set a follow-up date on a tracked application.
					Turn off anytime; suppressed addresses are never emailed.
				</span>
			</span>
		</label>
	</div>

	{#if message}
		<p
			role={status === 'error' ? 'alert' : 'status'}
			transition:fade={{ duration: motionDuration(160) }}
			class="rounded-xl border px-3.5 py-2.5 text-sm {status === 'error'
				? 'border-red-200 bg-red-50 text-red-800'
				: 'border-emerald-200 bg-emerald-50 text-emerald-800'}"
		>
			{message}
		</p>
	{/if}

	<button
		type="submit"
		disabled={status === 'saving'}
		class="inline-flex items-center justify-center rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
	>
		{status === 'saving' ? 'Saving…' : submitLabel}
	</button>
</form>
