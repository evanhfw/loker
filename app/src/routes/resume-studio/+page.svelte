<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { apiJson, resumeStatusLabel, type TailoredResume } from '../../lib/studio';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	let mode = $state<'job' | 'custom'>(untrack(() => (data.jobs.length > 0 ? 'job' : 'custom')));
	let selectedJobKey = $state<string>(
		untrack(() => (data.jobs.length > 0 ? String(data.jobs[0].job_key) : ''))
	);
	let customJd = $state('');
	let targetTitle = $state('');
	let submitting = $state(false);
	let errorMessage = $state('');

	let selectedJob = $derived(data.jobs.find((job) => String(job.job_key) === selectedJobKey));

	function updatedLabel(value: string): string {
		const parsed = new Date(value);
		if (Number.isNaN(parsed.getTime())) return '';
		return parsed.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
	}

	function badgeClass(status: TailoredResume['status']): string {
		switch (status) {
			case 'approved':
			case 'exported':
				return 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200';
			case 'draft':
				return 'bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200';
			default:
				return 'bg-slate-100 text-slate-600 ring-1 ring-slate-200';
		}
	}

	function _unusedBadge(status: TailoredResume['status']): string {
		switch (status) {
			case 'approved':
			case 'exported':
				return 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200';
			case 'draft':
				return 'bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200';
			default:
				return 'bg-slate-100 text-slate-600 ring-1 ring-slate-200';
		}
	}

	async function submitPlan() {
		errorMessage = '';
		const payload: Record<string, unknown> = {};
		const title = targetTitle.trim();
		if (title) payload.target_title = title;
		if (mode === 'job') {
			if (!selectedJob) {
				errorMessage = 'Choose a job first, or switch to pasted JD.';
				return;
			}
			payload.job_key = selectedJob.job_key;
			payload.job_snapshot = selectedJob;
		} else {
			if (!customJd.trim()) {
				errorMessage = 'Paste a job description first.';
				return;
			}
			payload.custom_jd = customJd.trim();
		}
		submitting = true;
		try {
			const resume = await apiJson<TailoredResume>('/api/v1/me/tailored-resumes/plan', {
				method: 'POST',
				body: JSON.stringify(payload)
			});
			await goto(`/resume-studio/${resume.id}`);
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not create the plan.';
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head>
	<title>Resume Studio — Loker</title>
</svelte:head>

<main class="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
	<header class="mb-8 flex flex-wrap items-end justify-between gap-4">
		<div>
			<p class="text-xs font-semibold uppercase tracking-[0.16em] text-indigo-600">Resume Studio</p>
			<h1 class="mt-2 font-heading text-3xl font-bold tracking-tight text-slate-900">
				Plan with AI, grounded in your facts
			</h1>
			<p class="mt-2 max-w-2xl text-sm leading-6 text-slate-600">
				Every bullet maps to an approved fact. Review the plan, draft, and diff before anything
				is exported or shared.
			</p>
		</div>
		<a
			href="/"
			class="rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:border-indigo-200 hover:text-indigo-700"
		>
			Back to workspace
		</a>
	</header>

	{#if data.authRequired}
		<section class="loker-card p-8 text-center">
			<h2 class="font-heading text-xl font-bold text-slate-900">Sign in to open Resume Studio</h2>
			<p class="mt-2 text-sm text-slate-600">
				Tailoring uses your approved fact bank and private drafts.
			</p>
			<a
				href="/login"
				class="mt-5 inline-flex rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700"
			>
				Sign in
			</a>
		</section>
	{:else}
		<div class="grid gap-6 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)]">
			<section class="loker-card p-5 sm:p-6">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<h2 class="font-heading text-lg font-bold text-slate-900">New tailoring plan</h2>
					<span class="rounded-full bg-indigo-50 px-3 py-1 text-xs font-semibold text-indigo-700">
						5 / day · 1 run at a time
					</span>
				</div>
				<p class="mt-1 text-xs text-slate-500">
					{data.factsCount} approved fact{data.factsCount === 1 ? '' : 's'} available.
					Quota resets on a rolling 24-hour window.
				</p>

				<div class="mt-5 flex rounded-xl bg-slate-100 p-1 text-sm">
					<button
						type="button"
						class="flex-1 rounded-lg px-3 py-2 font-semibold transition {mode === 'job'
							? 'bg-white text-indigo-700 shadow-sm'
							: 'text-slate-600 hover:text-slate-900'}"
						onclick={() => (mode = 'job')}
					>
						Choose a job
					</button>
					<button
						type="button"
						class="flex-1 rounded-lg px-3 py-2 font-semibold transition {mode === 'custom'
							? 'bg-white text-indigo-700 shadow-sm'
							: 'text-slate-600 hover:text-slate-900'}"
						onclick={() => (mode = 'custom')}
					>
						Paste a JD
					</button>
				</div>

				<form class="mt-5 space-y-4" onsubmit={(event) => { event.preventDefault(); submitPlan(); }}>
					{#if mode === 'job'}
						<label class="block text-sm">
							<span class="font-semibold text-slate-700">Target job</span>
							<select
								class="mt-1.5 w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-900 outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
								bind:value={selectedJobKey}
							>
								{#each data.jobs as job (job.job_key)}
									<option value={String(job.job_key)}>
										{job.title} — {job.company} · {job.location}
									</option>
								{/each}
							</select>
						</label>
						{#if data.jobs.length === 0}
							<p class="rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800 ring-1 ring-amber-200">
								No public jobs loaded. Use “Paste a JD” to continue.
							</p>
						{/if}
					{:else}
						<label class="block text-sm">
							<span class="font-semibold text-slate-700">Job description</span>
							<textarea
								class="mt-1.5 min-h-44 w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm leading-6 text-slate-900 outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
								placeholder="Paste the job description from a portal, LinkedIn, or WhatsApp. It is treated as untrusted data."
								maxlength="20000"
								bind:value={customJd}
							></textarea>
						</label>
					{/if}

					<label class="block text-sm">
						<span class="font-semibold text-slate-700">Target title <span class="font-normal text-slate-400">(optional)</span></span>
						<input
							type="text"
							maxlength="200"
							class="mt-1.5 w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-900 outline-none transition focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
							placeholder="Senior Data Analyst"
							bind:value={targetTitle}
						/>
					</label>

					{#if errorMessage}
						<p class="rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-700 ring-1 ring-rose-200">
							{errorMessage}
						</p>
					{/if}

					<button
						type="submit"
						disabled={submitting || (mode === 'job' && !selectedJob)}
						class="inline-flex w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
					>
						{submitting ? 'Planning with AI…' : 'Plan with AI'}
					</button>
					<p class="text-xs leading-5 text-slate-500">
						The plan is created first. Nothing is drafted, approved, exported, or shared until
						you review each step.
					</p>
				</form>
			</section>

			<section class="space-y-4">
				<div class="flex items-center justify-between">
					<h2 class="font-heading text-lg font-bold text-slate-900">Your tailored resumes</h2>
					<span class="text-xs text-slate-500">Private by default</span>
				</div>
				{#if data.loadError}
					<p class="rounded-xl bg-rose-50 px-3 py-2 text-sm text-rose-700 ring-1 ring-rose-200">
						{data.loadError}
					</p>
				{/if}
				{#if data.resumes.length === 0}
					<div class="loker-card p-6 text-center">
						<p class="text-sm font-semibold text-slate-700">No drafts yet</p>
						<p class="mt-1 text-xs leading-5 text-slate-500">
							Start with a job or paste a JD. You will receive a plan to approve before the
							draft is generated.
						</p>
					</div>
				{:else}
					<ul class="space-y-3">
						{#each data.resumes as resume (resume.id)}
							<li>
								<a
									href="/resume-studio/{resume.id}"
									class="loker-card-interactive block p-4"
								>
									<div class="flex items-start justify-between gap-3">
										<div class="min-w-0">
											<p class="truncate text-sm font-bold text-slate-900">
												{resume.target_title || (typeof resume.job_snapshot.title === 'string' ? resume.job_snapshot.title : 'Tailored resume')}
											</p>
											<p class="mt-1 text-xs text-slate-500">
												{resume.plan_approved_at ? 'Draft ready for review' : 'Awaiting plan approval'}
												· v{resume.version} · {updatedLabel(resume.updated_at)}
											</p>
										</div>
										<span class="shrink-0 rounded-full px-2.5 py-1 text-[11px] font-semibold {badgeClass(resume.status)}">
											{resumeStatusLabel(resume.status)}
										</span>
									</div>
									{#if resume.fact_check?.status}
										<p class="mt-3 text-xs text-slate-500">
											Fact check: <span class="font-semibold text-slate-700">{resume.fact_check.status}</span>
											{#if resume.fact_check.counts}
												· {resume.fact_check.counts.red} red / {resume.fact_check.counts.yellow} yellow
											{/if}
										</p>
									{/if}
								</a>
							</li>
						{/each}
					</ul>
				{/if}
			</section>
		</div>
	{/if}
</main>
