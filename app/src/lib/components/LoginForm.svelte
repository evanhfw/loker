<script lang="ts">
	import { untrack } from 'svelte';
	import { fade, fly } from 'svelte/transition';
	import { MOTION, motionDuration } from '#lib/motion';

	let {
		googleHref = '/api/app/auth/google/start',
		initialError = '',
	}: { googleHref?: string; initialError?: string } = $props();

	let email = $state('');
	let phase = $state<'idle' | 'sending' | 'sent' | 'error'>(
		untrack(() => (initialError ? 'error' : 'idle')),
	);
	let error = $state(untrack(() => initialError));

	async function handleSubmit(event: SubmitEvent) {
		event.preventDefault();
		if (phase === 'sending') return;
		const value = email.trim();
		if (!value) {
			error = 'Enter your email address.';
			phase = 'error';
			return;
		}
		phase = 'sending';
		error = '';
		try {
			const response = await fetch('/api/app/auth/magic-link', {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify({ email: value }),
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const message =
					data &&
					typeof data === 'object' &&
					'error' in data &&
					typeof data.error === 'string'
						? data.error
						: 'Could not send the sign-in link. Try again.';
				error = message;
				phase = 'error';
				return;
			}
			phase = 'sent';
		} catch {
			error = 'Network error. Check your connection and try again.';
			phase = 'error';
		}
	}
</script>

<div class="space-y-5">
	{#if phase === 'sent'}
		<section
			role="status"
			aria-live="polite"
			transition:fade={{ duration: motionDuration(MOTION.base) }}
			class="rounded-2xl border border-emerald-200 bg-emerald-50 p-5"
		>
			<h2 class="text-base font-semibold text-emerald-900">Check your email</h2>
			<p class="mt-1.5 text-sm leading-relaxed text-emerald-800">
				If <span class="font-semibold break-all">{email.trim()}</span> can sign in, we sent a magic link.
				Open it on this device to finish signing in. The link is single-use and expires in 15 minutes.
			</p>
			<button
				type="button"
				onclick={() => {
					phase = 'idle';
					error = '';
				}}
				class="mt-3 rounded-lg border border-emerald-300 bg-white px-3 py-2 text-sm font-semibold text-emerald-900 transition hover:bg-emerald-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-700"
			>
				Use a different email
			</button>
		</section>
	{:else}
		<form onsubmit={handleSubmit} class="space-y-4" novalidate>
			<div>
				<label for="login-email" class="block text-sm font-medium text-slate-800">
					Email address
				</label>
				<input
					id="login-email"
					name="email"
					type="email"
					inputmode="email"
					autocomplete="email"
					required
					maxlength="254"
					placeholder="you@example.com"
					bind:value={email}
					disabled={phase === 'sending'}
					aria-invalid={phase === 'error' && Boolean(error)}
					aria-describedby={error ? 'login-error' : undefined}
					class="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 shadow-sm placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60"
				/>
			</div>
			{#if error}
				<p
					id="login-error"
					role="alert"
					transition:fly={{ y: -4, duration: motionDuration(MOTION.fast) }}
					class="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-800"
				>
					{error}
				</p>
			{/if}
			<button
				type="submit"
				disabled={phase === 'sending'}
				aria-busy={phase === 'sending'}
				class="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
			>
				{#if phase === 'sending'}
					<span
						class="loker-spin inline-block h-3.5 w-3.5 rounded-full border-2 border-white/40 border-t-white"
						aria-hidden="true"
					></span>
				{/if}
				{phase === 'sending' ? 'Sending magic link…' : 'Email me a magic link'}
			</button>
		</form>

		<div class="flex items-center gap-3 text-xs font-medium uppercase tracking-wide text-slate-400">
			<span class="h-px flex-1 bg-slate-200" aria-hidden="true"></span>
			or
			<span class="h-px flex-1 bg-slate-200" aria-hidden="true"></span>
		</div>

		<a
			href={googleHref}
			class="motion-press inline-flex w-full items-center justify-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm font-semibold text-slate-800 shadow-sm transition hover:border-indigo-300 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
		>
			<svg viewBox="0 0 24 24" class="h-4 w-4" aria-hidden="true">
				<path
					fill="#4285F4"
					d="M23.5 12.3c0-.8-.1-1.6-.2-2.3H12v4.5h6.5a5.6 5.6 0 0 1-2.4 3.6v3h3.9c2.3-2.1 3.5-5.2 3.5-8.8Z"
				/>
				<path
					fill="#34A853"
					d="M12 24c3.2 0 5.9-1.1 7.9-2.9l-3.9-3c-1.1.7-2.4 1.2-4 1.2-3.1 0-5.7-2.1-6.6-4.9H1.4v3.1A12 12 0 0 0 12 24Z"
				/>
				<path
					fill="#FBBC05"
					d="M5.4 14.4a7.2 7.2 0 0 1 0-4.6V6.7H1.4a12 12 0 0 0 0 10.8l4-3.1Z"
				/>
				<path
					fill="#EA4335"
					d="M12 4.8c1.8 0 3.3.6 4.6 1.8l3.4-3.4A11.5 11.5 0 0 0 12 0 12 12 0 0 0 1.4 6.7l4 3.1C6.3 6.9 8.9 4.8 12 4.8Z"
				/>
			</svg>
			Continue with Google
		</a>
	{/if}
</div>
