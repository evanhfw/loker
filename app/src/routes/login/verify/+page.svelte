<script lang="ts">
	import type { PageData } from './$types';
	let { data }: { data: PageData } = $props();
</script>

<svelte:head><title>Signing in — Loker</title></svelte:head>

<section class="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-16">
	<div class="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
		<p class="text-sm font-semibold uppercase tracking-wide text-indigo-600">Loker</p>
		{#if data.error}
			<h1 class="mt-3 text-2xl font-bold tracking-tight text-slate-900">Could not sign in</h1>
			<p role="alert" class="mt-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
				{data.error}
			</p>
			<a
				href="/login"
				class="mt-5 inline-flex w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
			>
				Request a new sign-in link
			</a>
		{:else}
			<h1 class="mt-3 text-2xl font-bold tracking-tight text-slate-900">Signing you in…</h1>
			<p class="mt-3 text-sm text-slate-600">Checking your magic link. This only takes a moment.</p>
		{/if}
	</div>
</section>
