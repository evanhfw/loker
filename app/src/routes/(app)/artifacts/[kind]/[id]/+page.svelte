<script lang="ts">
	import { snapshotText } from '#lib/validation';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	function pretty(value: unknown): string {
		if (value === null || value === undefined) return '';
		if (typeof value === 'string') return value;
		try {
			return JSON.stringify(value, null, 2);
		} catch {
			return '';
		}
	}

	let title = $derived(
		data.kind === 'resume'
			? (data.resume?.target_title ?? '') ||
					snapshotText(data.resume?.job_snapshot, 'title') ||
					'Tailored resume'
			: (data.letter?.title ?? '') ||
					snapshotText(data.letter?.job_snapshot, 'title') ||
					'Cover letter',
	);
</script>

<svelte:head>
	<title>{title} — Loker</title>
</svelte:head>

<div class="space-y-5">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<div>
			<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">
				{data.kind === 'resume' ? 'Tailored resume' : 'Cover letter'}
			</p>
			<h1 class="mt-1 break-words text-2xl font-bold tracking-tight text-slate-900">{title}</h1>
		</div>
		<a
			href="/tracker"
			class="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
		>
			← Back to tracker
		</a>
	</div>

	{#if data.error}
		<div role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
			{data.error}
		</div>
	{:else if data.kind === 'resume' && data.resume}
		<section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6" aria-labelledby="resume-content-heading">
			<div class="flex flex-wrap gap-2 text-xs text-slate-500">
				<span class="rounded-full bg-slate-100 px-2.5 py-0.5 font-semibold text-slate-700">
					{data.resume.status}
				</span>
				{#if snapshotText(data.resume.job_snapshot, 'company')}
					<span>{snapshotText(data.resume.job_snapshot, 'company')}</span>
				{/if}
			</div>
			<h2 id="resume-content-heading" class="mt-3 text-sm font-semibold text-slate-900">
				Resume content
			</h2>
			<pre class="mt-2 whitespace-pre-wrap break-words rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-800">{pretty(data.resume.content) || 'No content yet.'}</pre>
			{#if data.resume.fact_check}
				<h2 class="mt-5 text-sm font-semibold text-slate-900">Fact check</h2>
				<pre class="mt-2 whitespace-pre-wrap break-words rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-800">{pretty(data.resume.fact_check)}</pre>
			{/if}
		</section>
	{:else if data.kind === 'cover' && data.letter}
		<section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6" aria-labelledby="cover-content-heading">
			<div class="flex flex-wrap gap-2 text-xs text-slate-500">
				<span class="rounded-full bg-slate-100 px-2.5 py-0.5 font-semibold text-slate-700">
					{data.letter.status}
				</span>
				{#if snapshotText(data.letter.job_snapshot, 'company')}
					<span>{snapshotText(data.letter.job_snapshot, 'company')}</span>
				{/if}
			</div>
			<h2 id="cover-content-heading" class="mt-3 text-sm font-semibold text-slate-900">
				Cover letter content
			</h2>
			<pre class="mt-2 whitespace-pre-wrap break-words rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-800">{data.letter.content || 'No content yet.'}</pre>
		</section>
	{/if}
</div>
