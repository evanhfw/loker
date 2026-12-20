<script lang="ts">
	import { goto } from '$app/navigation';

	let busy = $state(false);
	let error = $state('');

	async function logout() {
		if (busy) return;
		busy = true;
		error = '';
		try {
			const response = await fetch('/api/app/auth/logout', {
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
						: 'Could not sign out. Try again.';
				error = message;
				return;
			}
			await goto('/login', { invalidateAll: true });
		} catch {
			error = 'Network error while signing out. Try again.';
		} finally {
			busy = false;
		}
	}
</script>

<div class="flex flex-col items-end gap-1">
	<button
		type="button"
		onclick={logout}
		disabled={busy}
		class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
	>
		{busy ? 'Signing out…' : 'Sign out'}
	</button>
	{#if error}
		<p role="alert" class="text-xs text-red-700">{error}</p>
	{/if}
</div>
