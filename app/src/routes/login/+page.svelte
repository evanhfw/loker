<script lang="ts">
	import LoginForm from '#lib/components/LoginForm.svelte';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
</script>

<svelte:head>
	<title>Sign in — Loker</title>
	<meta name="description" content="Sign in to Loker with Google or an email magic link." />
</svelte:head>

<section class="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4 py-12 sm:px-6">
	<div class="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
		<p class="text-sm font-semibold uppercase tracking-wide text-indigo-600">Loker</p>
		<h1 class="mt-2 text-3xl font-bold tracking-tight text-slate-900">Sign in</h1>
		<p class="mt-2 text-sm leading-relaxed text-slate-600">
			No passwords. Use Google or request a single-use magic link by email.
		</p>
		{#if data.accountDeleted}
			<p role="status" class="mt-4 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm text-slate-700">
				Your account has been scheduled for deletion and you have been signed out.
			</p>
		{/if}
		<div class="mt-6">
			<LoginForm googleHref={data.googleHref} initialError={data.authError} />
		</div>
		<p class="mt-6 text-xs leading-relaxed text-slate-500">
			By continuing you agree to keep your CV information accurate. Your profile facts are only saved
			after you approve them.
		</p>
	</div>
</section>
