<script lang="ts">
	import LogoutButton from '#lib/components/LogoutButton.svelte';
	import type { LayoutProps } from './$types';

	let { children, data }: LayoutProps = $props();
</script>

<svelte:head>
	<title>Workspace — Loker</title>
</svelte:head>

<div class="min-h-screen bg-slate-50 text-slate-900">
	<header class="border-b border-slate-200 bg-white">
		<div class="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
			<div class="flex flex-wrap items-center gap-3">
				<a
					href="/"
					class="rounded-md text-sm font-bold tracking-tight text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Loker
				</a>
				<nav aria-label="Workspace" class="flex items-center gap-1">
					<a
						href="/onboarding"
						class="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Onboarding
					</a>
					<a
						href="/picks"
						class="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
						aria-label={data.dailyPicks && data.dailyPicks.unreviewed_count > 0
							? `Jobs, ${data.dailyPicks.unreviewed_count} unreviewed Daily Picks`
							: 'Jobs'}
					>
						Jobs
						{#if data.dailyPicks && data.dailyPicks.unreviewed_count > 0}
							<span
								class="inline-block h-2 w-2 rounded-full bg-indigo-600"
								aria-hidden="true"
							></span>
						{/if}
					</a>
					<a
						href="/profile"
						class="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Profile
					</a>
					<a
						href="/tracker"
						class="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Tracker
					</a>
					<a
						href="/resume-studio"
						class="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Resume Studio
					</a>
					<a
						href="/cover-letters"
						class="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
					>
						Cover letters
					</a>
				</nav>
			</div>
			<div class="flex items-center gap-3">
				<span class="hidden max-w-[200px] truncate text-xs text-slate-500 sm:inline" title={data.user.email}>
					{data.user.email}
				</span>
				<LogoutButton />
			</div>
		</div>
	</header>
	<main class="mx-auto max-w-5xl px-4 py-6 sm:px-6 sm:py-8">
		{@render children()}
	</main>
</div>
