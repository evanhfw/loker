<script lang="ts">
	import { goto } from '$app/navigation';
	import { untrack } from 'svelte';
	import { fly } from 'svelte/transition';
	import CvUploader from '#lib/components/CvUploader.svelte';
	import ParseStatus from '#lib/components/ParseStatus.svelte';
	import FactReview from '#lib/components/FactReview.svelte';
	import PreferencesForm from '#lib/components/PreferencesForm.svelte';
	import StatusToast from '#lib/components/StatusToast.svelte';
	import { MOTION, motionDelay, motionDuration } from '#lib/motion';
	import type { CV, FactProposal, ListResponse, MeResponse, Preferences } from '#lib/types';
	import {
		formatBytes,
		isPendingParseStatus,
		MAX_CVS,
		mapParseError,
	} from '#lib/validation';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	let me = $state<MeResponse | null>(untrack(() => data.me));
	let preferences = $state<Preferences | null>(untrack(() => data.preferences));
	let cvs = $state<CV[]>(untrack(() => data.cvs ?? []));
	let proposals = $state<FactProposal[]>(untrack(() => data.proposals ?? []));
	let loadError = $state(untrack(() => data.loadError ?? ''));
	let step = $state<1 | 2 | 3>(
		untrack(() =>
			data.proposals && data.proposals.length > 0
				? 2
				: data.cvs && data.cvs.some((cv) => cv.status === 'parsed')
					? 2
					: 1,
		),
	);
	let refreshing = $state(false);
	let refreshError = $state('');
	let finishing = $state(false);
	let finishError = $state('');
	let approvedCount = $state(0);
	let seenParsed = untrack(
		() => new Set((data.cvs ?? []).filter((cv) => cv.status === 'parsed').map((cv) => cv.id)),
	);

	let pendingParses = $derived(cvs.some((cv) => isPendingParseStatus(cv.status)));
	let completed = $derived(Boolean(me?.profile.onboarding_completed_at));

	async function refreshProposals() {
		refreshing = true;
		refreshError = '';
		try {
			const response = await fetch('/api/app/proposals?status=pending', {
				headers: { accept: 'application/json' },
			});
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const message =
					body &&
					typeof body === 'object' &&
					'error' in body &&
					typeof body.error === 'string'
						? body.error
						: 'Could not refresh proposed facts. Try again.';
				refreshError = message;
				return;
			}
			const page = body as ListResponse<FactProposal>;
			proposals = Array.isArray(page.items) ? page.items : [];
		} catch {
			refreshError = 'Network error while refreshing proposed facts.';
		} finally {
			refreshing = false;
		}
	}

	async function handleCvsUpdate(items: CV[]) {
		const newlyParsed = items.filter(
			(cv) => cv.status === 'parsed' && !seenParsed.has(cv.id),
		);
		for (const cv of items) {
			if (cv.status === 'parsed') seenParsed.add(cv.id);
		}
		cvs = items;
		if (newlyParsed.length > 0) {
			await refreshProposals();
		}
	}

	async function handleUploaded(cv: CV) {
		cvs = [cv, ...cvs.filter((item) => item.id !== cv.id)];
	}

	async function finishOnboarding() {
		if (finishing) return;
		finishing = true;
		finishError = '';
		try {
			const response = await fetch('/api/app/onboarding/complete', {
				method: 'POST',
				headers: { accept: 'application/json' },
			});
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const message =
					body &&
					typeof body === 'object' &&
					'error' in body &&
					typeof body.error === 'string'
						? body.error
						: 'Could not finish onboarding. Try again.';
				finishError = message;
				return;
			}
			await goto('/profile?welcome=1', { invalidateAll: true });
		} catch {
			finishError = 'Network error while finishing onboarding. Try again.';
		} finally {
			finishing = false;
		}
	}
</script>

<svelte:head>
	<title>Onboarding — Loker</title>
</svelte:head>

<div class="space-y-6">
	<header class="space-y-2">
		<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">Onboarding</p>
		<h1 class="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
			Set up your profile from your CV
		</h1>
		<p class="max-w-2xl text-sm leading-relaxed text-slate-600">
			Upload a CV once. We extract proposed facts and show you every change before anything is saved.
		</p>
	</header>

	{#if loadError}
		<div role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
			{loadError}
			<a href="/onboarding" class="ml-2 font-semibold underline underline-offset-2">Refresh</a>
		</div>
	{/if}

	{#if completed}
		<div role="status" class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
			Onboarding is already complete. You can review new CV proposals here or manage your profile.
			<a href="/profile" class="ml-1 font-semibold underline underline-offset-2">Go to profile</a>
		</div>
	{/if}

	<ol class="grid gap-2 sm:grid-cols-3" aria-label="Onboarding steps">
		<li>
			<button
				type="button"
				onclick={() => (step = 1)}
				aria-current={step === 1 ? 'step' : undefined}
				class="motion-tab flex w-full items-center gap-2 rounded-xl border px-3 py-2.5 text-left text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {step === 1
					? 'border-indigo-300 bg-indigo-50 font-semibold text-indigo-900'
					: 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}"
			>
				<span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white text-xs font-bold ring-1 ring-current">1</span>
				Upload CV
			</button>
		</li>
		<li>
			<button
				type="button"
				onclick={() => (step = 2)}
				aria-current={step === 2 ? 'step' : undefined}
				class="motion-tab flex w-full items-center gap-2 rounded-xl border px-3 py-2.5 text-left text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {step === 2
					? 'border-indigo-300 bg-indigo-50 font-semibold text-indigo-900'
					: 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}"
			>
				<span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white text-xs font-bold ring-1 ring-current">2</span>
				Review facts
				{#if proposals.length > 0}
					<span class="ml-auto rounded-full bg-indigo-600 px-2 py-0.5 text-xs font-semibold text-white">
						{proposals.length}
					</span>
				{/if}
			</button>
		</li>
		<li>
			<button
				type="button"
				onclick={() => (step = 3)}
				aria-current={step === 3 ? 'step' : undefined}
				class="motion-tab flex w-full items-center gap-2 rounded-xl border px-3 py-2.5 text-left text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {step === 3
					? 'border-indigo-300 bg-indigo-50 font-semibold text-indigo-900'
					: 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}"
			>
				<span class="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-white text-xs font-bold ring-1 ring-current">3</span>
				Preferences &amp; finish
			</button>
		</li>
	</ol>

	{#if step === 1}
		<section
			in:fly={{ y: 6, duration: motionDuration(MOTION.base) }}
			class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
			aria-labelledby="upload-heading"
		>
			<h2 id="upload-heading" class="text-lg font-semibold text-slate-900">Upload your CV</h2>
			<p class="mt-1 text-sm text-slate-600">
				PDF or DOCX up to 2 MB. Parsing happens in the background; you will see proposed facts next.
			</p>
			<div class="mt-4 space-y-4">
				<CvUploader
					disabled={cvs.length >= MAX_CVS}
					disabledReason={`CV vault is full (${MAX_CVS} of ${MAX_CVS}). Remove a CV from your profile to upload another.`}
					onUploaded={handleUploaded}
				/>
				<ParseStatus {cvs} onUpdate={handleCvsUpdate} />
			</div>

			{#if cvs.length > 0}
				<ul class="mt-5 space-y-2">
					{#each cvs as cv, index (cv.id)}
						<li
							in:fly={{ y: 6, duration: motionDuration(MOTION.base), delay: motionDelay(index) }}
							class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-sm"
						>
							<span class="min-w-0">
								<span class="block truncate font-medium text-slate-900">{cv.file_name}</span>
								<span class="block text-xs text-slate-500">
									{formatBytes(cv.size_bytes)} · {cv.status === 'failed'
										? mapParseError(cv.parse_error)
										: cv.status === 'parsed'
											? 'Parsed'
											: cv.status === 'parsing'
												? 'Parsing…'
												: 'Queued'}
								</span>
							</span>
						</li>
					{/each}
				</ul>
			{/if}

			<div class="mt-6 flex flex-wrap gap-3">
				<button
					type="button"
					onclick={() => (step = 2)}
					disabled={pendingParses && proposals.length === 0}
					class="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
				>
					{pendingParses ? 'Waiting for parsing…' : 'Review proposed facts'}
				</button>
			</div>
		</section>
	{:else if step === 2}
		<section
			in:fly={{ y: 6, duration: motionDuration(MOTION.base) }}
			class="space-y-4"
			aria-labelledby="review-heading"
		>
			<div class="flex flex-wrap items-end justify-between gap-3">
				<div>
					<h2 id="review-heading" class="text-lg font-semibold text-slate-900">Review proposed facts</h2>
					<p class="mt-1 text-sm text-slate-600">
						Approve, edit, or discard each fact. Approved facts are written to your profile by the API.
					</p>
				</div>
				<button
					type="button"
					onclick={refreshProposals}
					disabled={refreshing}
					class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
				>
					{refreshing ? 'Refreshing…' : 'Refresh'}
				</button>
			</div>
			<StatusToast message={refreshError} tone="error" />
			{#if pendingParses}
				<ParseStatus {cvs} onUpdate={handleCvsUpdate} />
			{/if}
			<FactReview
				bind:proposals
				onApproved={() => (approvedCount += 1)}
				onDiscarded={() => {}}
				onRefresh={refreshProposals}
				{refreshing}
			/>
			{#if approvedCount > 0}
				<p role="status" class="text-xs font-medium text-emerald-700">
					{approvedCount} fact{approvedCount === 1 ? '' : 's'} approved.
				</p>
			{/if}
			<div class="flex flex-wrap gap-3">
				<button
					type="button"
					onclick={() => (step = 1)}
					class="rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Back
				</button>
				<button
					type="button"
					onclick={() => (step = 3)}
					class="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Continue to preferences
				</button>
			</div>
		</section>
	{:else}
		<section
			in:fly={{ y: 6, duration: motionDuration(MOTION.base) }}
			class="space-y-4"
			aria-labelledby="preferences-heading"
		>
			<div>
				<h2 id="preferences-heading" class="text-lg font-semibold text-slate-900">
					Preferences &amp; finish
				</h2>
				<p class="mt-1 text-sm text-slate-600">
					Tell us what roles to match. You can change these anytime in your profile.
				</p>
			</div>
			{#if preferences}
				<div class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
					<PreferencesForm
						initial={preferences}
						onSaved={(saved) => (preferences = saved)}
						submitLabel="Save preferences"
					/>
				</div>
			{:else}
				<p role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
					Preferences could not be loaded. Refresh the page and try again.
				</p>
			{/if}

			<StatusToast message={finishError} tone="error" />

			<div class="flex flex-wrap gap-3">
				<button
					type="button"
					onclick={() => (step = 2)}
					class="rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Back to review
				</button>
				<button
					type="button"
					onclick={finishOnboarding}
					disabled={finishing}
					class="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-60"
				>
					{finishing ? 'Finishing…' : 'Finish onboarding'}
				</button>
			</div>
		</section>
	{/if}
</div>
