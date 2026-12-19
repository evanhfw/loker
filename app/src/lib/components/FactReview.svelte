<script lang="ts">
	import { fade, fly } from 'svelte/transition';
	import FactDiffCard from './FactDiffCard.svelte';
	import { motionDuration } from '#lib/motion';
	import type { EditableFact, Fact, FactProposal } from '#lib/types';
	import { editableToPayload } from '#lib/validation';

	let {
		proposals = $bindable([]),
		onApproved,
		onDiscarded,
		onRefresh,
		refreshing = false,
	}: {
		proposals: FactProposal[];
		onApproved?: (proposal: FactProposal, fact: Fact | null) => void;
		onDiscarded?: (proposal: FactProposal) => void;
		onRefresh?: () => void;
		refreshing?: boolean;
	} = $props();

	let error = $state('');
	let notice = $state('');

	function compareProposals(a: FactProposal, b: FactProposal): number {
		return b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id);
	}

	async function approve(proposal: FactProposal, edit: EditableFact | null) {
		const index = proposals.findIndex((item) => item.id === proposal.id);
		if (index < 0) return;
		error = '';
		notice = '';
		proposals = proposals.filter((item) => item.id !== proposal.id);
		try {
			const response = await fetch(`/api/app/proposals/${encodeURIComponent(proposal.id)}/approve`, {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify(edit ? editableToPayload(edit) : {}),
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				proposals = [...proposals, proposal].sort(compareProposals);
				const message =
					data &&
					typeof data === 'object' &&
					'error' in data &&
					typeof data.error === 'string'
						? data.error
						: 'Could not approve this fact. Try again.';
				error = message;
				return;
			}
			const result =
				data && typeof data === 'object' && 'fact' in data
					? (data as { fact: Fact | null })
					: { fact: null };
			notice = 'Fact approved and saved to your profile.';
			onApproved?.(proposal, result.fact);
		} catch {
			proposals = [...proposals, proposal].sort(compareProposals);
			error = 'Network error while approving. Check your connection and try again.';
		}
	}

	async function discard(proposal: FactProposal) {
		const index = proposals.findIndex((item) => item.id === proposal.id);
		if (index < 0) return;
		error = '';
		notice = '';
		proposals = proposals.filter((item) => item.id !== proposal.id);
		try {
			const response = await fetch(`/api/app/proposals/${encodeURIComponent(proposal.id)}/reject`, {
				method: 'POST',
				headers: { accept: 'application/json' },
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				proposals = [...proposals, proposal].sort(compareProposals);
				const message =
					data &&
					typeof data === 'object' &&
					'error' in data &&
					typeof data.error === 'string'
						? data.error
						: 'Could not discard this fact. Try again.';
				error = message;
				return;
			}
			notice = 'Fact discarded.';
			onDiscarded?.(proposal);
		} catch {
			proposals = [...proposals, proposal].sort(compareProposals);
			error = 'Network error while discarding. Check your connection and try again.';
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

	{#if proposals.length === 0}
		<div class="rounded-2xl border border-dashed border-slate-300 bg-white p-6 text-center">
			<p class="text-sm font-medium text-slate-700">No pending facts to review.</p>
			<p class="mt-1 text-xs text-slate-500">
				Upload a CV or refresh to check for newly extracted proposals.
			</p>
			{#if onRefresh}
				<button
					type="button"
					onclick={onRefresh}
					disabled={refreshing}
					class="mt-3 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
				>
					{refreshing ? 'Refreshing…' : 'Refresh proposals'}
				</button>
			{/if}
		</div>
	{:else}
		<div class="space-y-4">
			{#each proposals as proposal (proposal.id)}
				<div transition:fly={{ y: 8, duration: motionDuration(180) }}>
					<FactDiffCard {proposal} onApprove={approve} onDiscard={discard} />
				</div>
			{/each}
		</div>
	{/if}
</div>
