<script lang="ts">
	import { fade, fly } from 'svelte/transition';
	import FactDiffCard from './FactDiffCard.svelte';
	import StatusToast from './StatusToast.svelte';
	import { MOTION, motionDelay, motionDuration } from '#lib/motion';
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
	let pending = $state<Record<string, 'approve' | 'discard'>>({});

	function setPending(id: string, action: 'approve' | 'discard' | null) {
		const next = { ...pending };
		if (action) next[id] = action;
		else delete next[id];
		pending = next;
	}

	async function approve(proposal: FactProposal, edit: EditableFact | null) {
		const index = proposals.findIndex((item) => item.id === proposal.id);
		if (index < 0 || pending[proposal.id]) return;
		error = '';
		notice = '';
		setPending(proposal.id, 'approve');
		try {
			const response = await fetch(`/api/app/proposals/${encodeURIComponent(proposal.id)}/approve`, {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify(edit ? editableToPayload(edit) : {}),
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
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
			proposals = proposals.filter((item) => item.id !== proposal.id);
			notice = 'Fact approved and saved to your profile.';
			onApproved?.(proposal, result.fact);
		} catch {
			error = 'Network error while approving. Check your connection and try again.';
		} finally {
			setPending(proposal.id, null);
		}
	}

	async function discard(proposal: FactProposal) {
		const index = proposals.findIndex((item) => item.id === proposal.id);
		if (index < 0 || pending[proposal.id]) return;
		error = '';
		notice = '';
		setPending(proposal.id, 'discard');
		try {
			const response = await fetch(`/api/app/proposals/${encodeURIComponent(proposal.id)}/reject`, {
				method: 'POST',
				headers: { accept: 'application/json' },
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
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
			proposals = proposals.filter((item) => item.id !== proposal.id);
			notice = 'Fact discarded.';
			onDiscarded?.(proposal);
		} catch {
			error = 'Network error while discarding. Check your connection and try again.';
		} finally {
			setPending(proposal.id, null);
		}
	}
</script>

<div class="space-y-4">
	<StatusToast message={error} tone="error" />
	<StatusToast message={notice} />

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
			{#each proposals as proposal, index (proposal.id)}
				<div
					in:fly={{ y: 8, duration: motionDuration(MOTION.base), delay: motionDelay(index) }}
					out:fade={{ duration: motionDuration(MOTION.fast) }}
				>
					<FactDiffCard
						{proposal}
						pending={pending[proposal.id] ?? null}
						onApprove={approve}
						onDiscard={discard}
					/>
				</div>
			{/each}
		</div>
	{/if}
</div>
