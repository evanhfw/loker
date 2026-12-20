<script lang="ts">
	import { tick, untrack } from 'svelte';
	import type { BankProfileFactFields, BankProfileProposal, EditableFact, FactKind } from '#lib/types';
	import {
		bankProposalBeforeEditable,
		bankProposalToEditable,
		diffEditable,
		editableToLines,
		editableToSkills,
		editablesEqual,
		parseLines,
		parseSkills,
		validateEditableFact,
		factKindLabel,
	} from '#lib/validation';

	let {
		proposal,
		busy = false,
		onApprove,
		onDiscard,
	}: {
		proposal: BankProfileProposal;
		busy?: boolean;
		onApprove: (proposal: BankProfileProposal, edit: EditableFact | null) => void;
		onDiscard: (proposal: BankProfileProposal) => void;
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
	const EVIDENCE_LABELS: Record<string, string> = {
		user_message: 'Your message',
		approved_fact: 'Approved fact',
		profile: 'Profile',
	};

	let before = $derived(bankProposalBeforeEditable(proposal));
	let original = $derived(bankProposalToEditable(proposal));
	let draft = $state<EditableFact>(untrack(() => bankProposalToEditable(proposal)));
	let editing = $state(false);
	let error = $state('');
	let confirmDiscard = $state(false);
	let firstInput: HTMLInputElement | undefined = $state();
	let bulletsText = $state(untrack(() => editableToLines(draft)));
	let skillsText = $state(untrack(() => editableToSkills(draft)));

	let edited = $derived(!editablesEqual(original, draft));
	let diffs = $derived(before ? diffEditable(before, draft) : diffEditable(original, draft));

	async function startEdit() {
		draft = bankProposalToEditable(proposal);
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
		draft = bankProposalToEditable(proposal);
		bulletsText = editableToLines(draft);
		skillsText = editableToSkills(draft);
		error = '';
		editing = false;
	}

	function approve() {
		if (busy) return;
		syncLists();
		const validation = validateEditableFact(draft);
		if (validation) {
			error = validation;
			editing = true;
			return;
		}
		error = '';
		onApprove(proposal, edited ? { ...draft } : null);
	}

	function discard() {
		if (busy) return;
		if (!confirmDiscard) {
			confirmDiscard = true;
			return;
		}
		confirmDiscard = false;
		onDiscard(proposal);
	}
</script>

<article
	class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
	aria-label={proposal.operation === 'edit'
		? `Proposed edit to ${factKindLabel(proposal.kind)} fact`
		: `Proposed new ${factKindLabel(proposal.kind)} fact`}
>
	<header class="flex flex-wrap items-start justify-between gap-2">
		<div class="flex flex-wrap items-center gap-2">
			<span class="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
				{factKindLabel(proposal.kind)}
			</span>
			<span
				class="rounded-full border px-2.5 py-0.5 text-xs font-semibold {proposal.operation === 'edit'
					? 'border-sky-200 bg-sky-50 text-sky-800'
					: 'border-emerald-200 bg-emerald-50 text-emerald-800'}"
			>
				{proposal.operation === 'edit' ? 'Before → After' : '+ New Fact'}
			</span>
			{#if edited}
				<span class="rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-900">
					Edited by you
				</span>
			{/if}
		</div>
		<span class="text-[11px] font-medium text-slate-500">Nothing saved until you approve</span>
	</header>

	{#if editing}
		<div class="mt-4 grid gap-3">
			<div>
				<label for={`bp-kind-${proposal.id}`} class="block text-xs font-semibold text-slate-700">Kind</label>
				<select
					id={`bp-kind-${proposal.id}`}
					bind:value={draft.kind}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				>
					{#each KIND_OPTIONS as kind}
						<option value={kind}>{factKindLabel(kind)}</option>
					{/each}
				</select>
			</div>
			<div class="grid gap-3 sm:grid-cols-2">
				<div>
					<label for={`bp-title-${proposal.id}`} class="block text-xs font-semibold text-slate-700">Title</label>
					<input
						bind:this={firstInput}
						id={`bp-title-${proposal.id}`}
						type="text"
						maxlength="200"
						bind:value={draft.title}
						class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
					/>
				</div>
				<div>
					<label for={`bp-org-${proposal.id}`} class="block text-xs font-semibold text-slate-700">Organization</label>
					<input
						id={`bp-org-${proposal.id}`}
						type="text"
						maxlength="200"
						bind:value={draft.organization}
						class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
					/>
				</div>
				<div>
					<label for={`bp-loc-${proposal.id}`} class="block text-xs font-semibold text-slate-700">Location</label>
					<input
						id={`bp-loc-${proposal.id}`}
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
					<label for={`bp-start-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
						Start date (YYYY-MM-DD)
					</label>
					<input
						id={`bp-start-${proposal.id}`}
						type="text"
						inputmode="numeric"
						placeholder="2024-01-01"
						bind:value={draft.start_date}
						class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
					/>
				</div>
				<div>
					<label for={`bp-end-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
						End date (YYYY-MM-DD)
					</label>
					<input
						id={`bp-end-${proposal.id}`}
						type="text"
						inputmode="numeric"
						placeholder="2025-01-01"
						disabled={draft.is_current}
						bind:value={draft.end_date}
						class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:bg-slate-100"
					/>
				</div>
			</div>
			<div>
				<label for={`bp-bullets-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Bullets (one per line)
				</label>
				<textarea
					id={`bp-bullets-${proposal.id}`}
					rows="3"
					bind:value={bulletsText}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				></textarea>
			</div>
			<div>
				<label for={`bp-skills-${proposal.id}`} class="block text-xs font-semibold text-slate-700">
					Skills (comma separated)
				</label>
				<input
					id={`bp-skills-${proposal.id}`}
					type="text"
					bind:value={skillsText}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
				/>
			</div>
		</div>
	{:else if before && diffs.length > 0}
		<div class="mt-4 space-y-2">
			{#each diffs as diff (diff.label)}
				<div class="rounded-xl border border-slate-200 bg-slate-50 p-3">
					<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">{diff.label}</p>
					<div class="mt-1.5 grid gap-2">
						<div class="rounded-lg border border-red-100 bg-white px-2.5 py-2">
							<p class="text-[11px] font-semibold uppercase tracking-wide text-red-600">Before</p>
							<p class="mt-0.5 whitespace-pre-wrap break-words text-sm text-slate-600 line-through decoration-slate-400">
								{diff.before}
							</p>
						</div>
						<div class="rounded-lg border border-emerald-100 bg-white px-2.5 py-2">
							<p class="text-[11px] font-semibold uppercase tracking-wide text-emerald-700">After</p>
							<p class="mt-0.5 whitespace-pre-wrap break-words text-sm font-medium text-slate-900">
								{diff.after}
							</p>
						</div>
					</div>
				</div>
			{/each}
		</div>
	{:else if edited && diffs.length > 0}
		<div class="mt-4 space-y-2">
			{#each diffs as diff (diff.label)}
				<div class="rounded-xl border border-slate-200 bg-slate-50 p-3">
					<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">{diff.label}</p>
					<div class="mt-1.5 grid gap-2">
						<p class="text-sm text-slate-600"><span class="font-semibold">Before:</span> {diff.before}</p>
						<p class="text-sm font-medium text-slate-900"><span class="font-semibold">After:</span> {diff.after}</p>
					</div>
				</div>
			{/each}
		</div>
	{:else}
		{@render ProposalSummary(proposal.proposed)}
	{/if}

	<section class="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-3">
		<h3 class="text-xs font-semibold uppercase tracking-wide text-slate-500">Evidence &amp; source</h3>
		{#if proposal.evidence.length > 0}
			<ul class="mt-1.5 space-y-2">
				{#each proposal.evidence as item, index (index)}
					<li>
						<span class="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-600">
							{EVIDENCE_LABELS[item.source] ?? item.source}
						</span>
						<blockquote class="mt-1 whitespace-pre-wrap break-words text-sm text-slate-700">
							“{item.quote}”
						</blockquote>
					</li>
				{/each}
			</ul>
		{:else}
			<p class="mt-1.5 text-sm text-slate-500">No source evidence was provided.</p>
		{/if}
		{#if proposal.rationale}
			<p class="mt-2 text-xs text-slate-600"><span class="font-semibold">Why:</span> {proposal.rationale}</p>
		{/if}
	</section>

	{#if error}
		<p role="alert" class="mt-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
			{error}
		</p>
	{/if}

	<footer class="mt-4 flex flex-wrap gap-2">
		{#if editing}
			<button
				type="button"
				onclick={saveEdit}
				disabled={busy}
				class="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
			>
				Save changes
			</button>
			<button
				type="button"
				onclick={cancelEdit}
				disabled={busy}
				class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
			>
				Cancel
			</button>
		{:else}
			<button
				type="button"
				onclick={approve}
				disabled={busy}
				class="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
			>
				{busy ? 'Saving…' : 'Approve fact'}
			</button>
			<button
				type="button"
				onclick={startEdit}
				disabled={busy}
				class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
			>
				Edit
			</button>
			<button
				type="button"
				onclick={discard}
				onblur={() => (confirmDiscard = false)}
				disabled={busy}
				class="rounded-lg border border-red-200 bg-white px-3.5 py-2 text-sm font-semibold text-red-700 transition hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:opacity-60"
			>
				{confirmDiscard ? 'Confirm discard' : 'Discard'}
			</button>
		{/if}
	</footer>
</article>

{#snippet ProposalSummary(fields: BankProfileFactFields)}
	<div class="mt-4 space-y-2 text-sm">
		{#if fields.title}
			<p class="font-semibold text-slate-900">{fields.title}</p>
		{/if}
		{#if fields.organization || fields.location}
			<p class="text-slate-600">{[fields.organization, fields.location].filter(Boolean).join(' · ')}</p>
		{/if}
		{#if fields.start_date || fields.end_date || fields.is_current}
			<p class="text-xs text-slate-500">
				{fields.start_date ?? '—'} – {fields.is_current ? 'Present' : (fields.end_date ?? '—')}
			</p>
		{/if}
		{#if fields.bullets.length > 0}
			<ul class="list-disc space-y-1 pl-5 text-slate-700">
				{#each fields.bullets as bullet, index (index)}
					<li class="break-words">{bullet}</li>
				{/each}
			</ul>
		{/if}
		{#if fields.skills.length > 0}
			<ul class="flex flex-wrap gap-1.5 pt-1">
				{#each fields.skills as skill (skill)}
					<li class="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
						{skill}
					</li>
				{/each}
			</ul>
		{/if}
	</div>
{/snippet}
