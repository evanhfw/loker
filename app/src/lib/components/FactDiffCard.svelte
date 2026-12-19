<script lang="ts">
	import { tick, untrack } from 'svelte';
	import StatusToast from './StatusToast.svelte';
	import type { EditableFact, FactKind, FactProposal } from '#lib/types';
	import {
		diffEditable,
		editablesEqual,
		editableToLines,
		editableToSkills,
		parseLines,
		parseSkills,
		proposalToEditable,
		validateEditableFact,
		factKindLabel,
	} from '#lib/validation';

	let {
		proposal,
		pending = null,
		onApprove,
		onDiscard,
	}: {
		proposal: FactProposal;
		pending?: 'approve' | 'discard' | null;
		onApprove: (proposal: FactProposal, edit: EditableFact | null) => void | Promise<void>;
		onDiscard: (proposal: FactProposal) => void | Promise<void>;
	} = $props();

	const KIND_OPTIONS: FactKind[] = [
		'experience',
		'education',
		'project',
		'skill',
		'certification',
		'achievement',
		'summary',
	];

	let original = $derived(proposalToEditable(proposal));
	let draft = $state<EditableFact>(untrack(() => proposalToEditable(proposal)));
	let editing = $state(false);
	let error = $state('');
	let confirmDiscard = $state(false);
	let firstInput: HTMLInputElement | undefined = $state();
	let bulletsText = $state(untrack(() => editableToLines(draft)));
	let skillsText = $state(untrack(() => editableToSkills(draft)));

	let edited = $derived(!editablesEqual(original, draft));
	let diffs = $derived(diffEditable(original, draft));

	async function startEdit() {
		draft = proposalToEditable(proposal);
		bulletsText = editableToLines(draft);
		skillsText = editableToSkills(draft);
		error = '';
		confirmDiscard = false;
		editing = true;
		await tick();
		firstInput?.focus();
	}

	function syncLists() {
		draft.bullets = parseLines(bulletsText);
		draft.skills = parseSkills(skillsText);
	}

	function saveEdit() {
		syncLists();
		const validation = validateEditableFact(draft);
		if (validation) {
			error = validation;
			return;
		}
		error = '';
		editing = false;
	}

	function cancelEdit() {
		draft = proposalToEditable(proposal);
		bulletsText = editableToLines(draft);
		skillsText = editableToSkills(draft);
		error = '';
		editing = false;
	}

	function approve() {
		if (pending) return;
		syncLists();
		const validation = validateEditableFact(draft);
		if (validation) {
			error = validation;
			editing = true;
			return;
		}
		error = '';
		void onApprove(proposal, edited ? { ...draft } : null);
	}

	function discard() {
		if (pending) return;
		if (!confirmDiscard) {
			confirmDiscard = true;
			return;
		}
		confirmDiscard = false;
		void onDiscard(proposal);
	}
</script>

<article
	class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-opacity duration-150 sm:p-5 {pending
		? 'opacity-80'
		: ''}"
	aria-label={`Proposed ${factKindLabel(proposal.kind)} fact`}
	aria-busy={Boolean(pending)}
>
	<header class="flex flex-wrap items-start justify-between gap-2">
		<div class="flex flex-wrap items-center gap-2">
			<span class="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
				{factKindLabel(proposal.kind)}
			</span>
			<span
				class="rounded-full px-2.5 py-0.5 text-xs font-semibold {edited
					? 'border border-amber-200 bg-amber-50 text-amber-900'
					: 'border border-emerald-200 bg-emerald-50 text-emerald-800'}"
			>
				{edited ? 'Before → After' : '+ New Fact'}
			</span>
		</div>
		<span class="text-xs font-medium text-slate-500">
			Confidence {Math.round(proposal.confidence * 100)}%
		</span>
	</header>

	{#if editing}
		<div class="mt-4 grid gap-3 sm:grid-cols-2">
			<div class="sm:col-span-2">
				<label for={`kind-${proposal.id}`} class="block text-xs font-semibold text-slate-700">Kind</label>
				<select
					id={`kind-${proposal.id}`}
					bind:value={draft.kind}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				>
					{#each KIND_OPTIONS as kind}
						<option value={kind}>{factKindLabel(kind)}</option>
					{/each}
				</select>
			</div>
			<div>
				<label for={`title-${proposal.id}`} class="block text-xs font-semibold text-slate-700">Title</label>
				<input
					bind:this={firstInput}
					id={`title-${proposal.id}`}
					type="text"
					maxlength="200"
					bind:value={draft.title}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
			</div>
			<div>
				<label for={`organization-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Organization
				</label>
				<input
					id={`organization-${proposal.id}`}
					type="text"
					maxlength="200"
					bind:value={draft.organization}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
			</div>
			<div>
				<label for={`location-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Location
				</label>
				<input
					id={`location-${proposal.id}`}
					type="text"
					maxlength="200"
					bind:value={draft.location}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
			</div>
			<div class="flex items-end">
				<label class="inline-flex items-center gap-2 text-sm text-slate-800">
					<input
						type="checkbox"
						checked={draft.is_current}
						onchange={(event) => {
							draft.is_current = (event.currentTarget as HTMLInputElement).checked;
							if (draft.is_current) draft.end_date = '';
						}}
						class="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
					/>
					Current role
				</label>
			</div>
			<div>
				<label for={`start-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Start date (YYYY-MM-DD)
				</label>
				<input
					id={`start-${proposal.id}`}
					type="text"
					inputmode="numeric"
					placeholder="2024-01-01"
					bind:value={draft.start_date}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
			</div>
			<div>
				<label for={`end-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					End date (YYYY-MM-DD)
				</label>
				<input
					id={`end-${proposal.id}`}
					type="text"
					inputmode="numeric"
					placeholder="2025-01-01"
					disabled={draft.is_current}
					bind:value={draft.end_date}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:bg-slate-100"
				/>
			</div>
			<div class="sm:col-span-2">
				<label for={`bullets-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Bullets (one per line)
				</label>
				<textarea
					id={`bullets-${proposal.id}`}
					rows="3"
					bind:value={bulletsText}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				></textarea>
			</div>
			<div class="sm:col-span-2">
				<label for={`skills-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Skills (comma separated)
				</label>
				<input
					id={`skills-${proposal.id}`}
					type="text"
					bind:value={skillsText}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
			</div>
		</div>
	{:else if edited}
		<div class="mt-4 space-y-2">
			{#each diffs as diff (diff.label)}
				<div class="rounded-xl border border-slate-200 bg-slate-50 p-3">
					<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">{diff.label}</p>
					<div class="mt-1.5 grid gap-2 sm:grid-cols-2">
						<div>
							<p class="text-xs font-semibold text-slate-500">Before</p>
							<p class="mt-0.5 whitespace-pre-wrap break-words text-sm text-slate-600 line-through decoration-slate-400">
								{diff.before}
							</p>
						</div>
						<div>
							<p class="text-xs font-semibold text-indigo-700">After</p>
							<p class="mt-0.5 whitespace-pre-wrap break-words text-sm font-medium text-slate-900">
								{diff.after}
							</p>
						</div>
					</div>
				</div>
			{/each}
		</div>
	{:else}
		<div class="mt-4 space-y-2 text-sm">
			{#if proposal.title}
				<p class="font-semibold text-slate-900">{proposal.title}</p>
			{/if}
			{#if proposal.organization || proposal.location}
				<p class="text-slate-600">
					{[proposal.organization, proposal.location].filter(Boolean).join(' · ')}
				</p>
			{/if}
			{#if proposal.start_date || proposal.end_date || proposal.is_current}
				<p class="text-xs text-slate-500">
					{proposal.start_date ?? '—'} – {proposal.is_current ? 'Present' : (proposal.end_date ?? '—')}
				</p>
			{/if}
			{#if proposal.bullets.length > 0}
				<ul class="list-disc space-y-1 pl-5 text-slate-700">
					{#each proposal.bullets as bullet, index (index)}
						<li class="break-words">{bullet}</li>
					{/each}
				</ul>
			{/if}
			{#if proposal.skills.length > 0}
				<ul class="flex flex-wrap gap-1.5 pt-1">
					{#each proposal.skills as skill (skill)}
						<li class="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
							{skill}
						</li>
					{/each}
				</ul>
			{/if}
		</div>
	{/if}

	<section class="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-3">
		<h3 class="text-xs font-semibold uppercase tracking-wide text-slate-500">Source evidence</h3>
		{#if proposal.source_snippet}
			<blockquote class="mt-1.5 whitespace-pre-wrap break-words text-sm text-slate-700">
				{proposal.source_snippet}
			</blockquote>
		{:else}
			<p class="mt-1.5 text-sm text-slate-500">No source snippet was provided.</p>
		{/if}
	</section>

	<StatusToast message={error} tone="error" className="mt-3" />

	<footer class="mt-4 flex flex-wrap gap-2">
		{#if editing}
			<button
				type="button"
				onclick={saveEdit}
				disabled={Boolean(pending)}
				class="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				Save changes
			</button>
			<button
				type="button"
				onclick={cancelEdit}
				disabled={Boolean(pending)}
				class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				Cancel
			</button>
		{:else}
			<button
				type="button"
				onclick={approve}
				disabled={Boolean(pending)}
				class="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				{pending === 'approve' ? 'Approving…' : 'Approve fact'}
			</button>
			<button
				type="button"
				onclick={startEdit}
				disabled={Boolean(pending)}
				class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				Edit
			</button>
			<button
				type="button"
				onclick={discard}
				onblur={() => (confirmDiscard = false)}
				disabled={Boolean(pending)}
				class="rounded-lg border border-red-200 bg-white px-3.5 py-2 text-sm font-semibold text-red-700 transition hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				{pending === 'discard' ? 'Discarding…' : confirmDiscard ? 'Confirm discard' : 'Discard'}
			</button>
		{/if}
	</footer>
</article>
