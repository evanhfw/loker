<script lang="ts">
	import { goto } from '$app/navigation';
	import { fly } from 'svelte/transition';
	import StatusToast from './StatusToast.svelte';
	import { MOTION, motionDuration } from '#lib/motion';

	let confirming = $state(false);
	let busy = $state(false);
	let error = $state('');

	async function requestDelete() {
		if (busy) return;
		busy = true;
		error = '';
		try {
			const response = await fetch('/api/app/auth/account/delete', {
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
						: 'Could not request account deletion. Try again.';
				error = message;
				return;
			}
			await goto('/login?deleted=1', { invalidateAll: true });
		} catch {
			error = 'Network error. Check your connection and try again.';
		} finally {
			busy = false;
		}
	}
</script>

<section class="rounded-2xl border border-red-200 bg-white p-5" aria-labelledby="delete-account-heading">
	<h2 id="delete-account-heading" class="text-base font-semibold text-slate-900">Delete account</h2>
	<p class="mt-1 text-sm text-slate-600">
		This permanently deletes your account, sessions, profile, facts, CV metadata and stored CV
		objects, tailored documents, queues, and email suppression records. This cannot be undone.
	</p>
	{#if !confirming}
		<button
			type="button"
			onclick={() => {
				confirming = true;
				error = '';
			}}
			class="mt-3 rounded-lg border border-red-300 bg-white px-3.5 py-2 text-sm font-semibold text-red-700 transition hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600"
		>
			Delete account
		</button>
	{:else}
		<div
			in:fly={{ y: -4, duration: motionDuration(MOTION.base) }}
			class="mt-3 rounded-xl border border-red-200 bg-red-50 p-3.5"
			role="alertdialog"
			aria-label="Confirm account deletion"
		>
			<p class="text-sm font-medium text-red-900">Delete your Loker account?</p>
			<div class="mt-3 flex flex-wrap gap-2">
				<button
					type="button"
					onclick={requestDelete}
					disabled={busy}
					class="rounded-lg bg-red-700 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-red-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-700 disabled:opacity-60"
				>
					{busy ? 'Requesting…' : 'Yes, delete my account'}
				</button>
				<button
					type="button"
					onclick={() => (confirming = false)}
					disabled={busy}
					class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
				>
					Cancel
				</button>
			</div>
		</div>
	{/if}
	<StatusToast message={error} tone="error" className="mt-3" />
</section>
