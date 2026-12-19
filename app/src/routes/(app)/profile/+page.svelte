<script lang="ts">
	import { untrack } from 'svelte';
	import { fade, fly } from 'svelte/transition';
	import CvUploader from '#lib/components/CvUploader.svelte';
	import ParseStatus from '#lib/components/ParseStatus.svelte';
	import PreferencesForm from '#lib/components/PreferencesForm.svelte';
	import AccountDelete from '#lib/components/AccountDelete.svelte';
	import StatusToast from '#lib/components/StatusToast.svelte';
	import { MOTION, motionDelay, motionDuration } from '#lib/motion';
	import type { CV, ListResponse, MeResponse, Preferences } from '#lib/types';
	import {
		formatBytes,
		MAX_CVS,
		mapParseError,
	} from '#lib/validation';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	let me = $state<MeResponse | null>(untrack(() => data.me));
	let preferences = $state<Preferences | null>(untrack(() => data.preferences));
	let cvs = $state<CV[]>(untrack(() => data.cvs ?? []));
	let loadError = $state(untrack(() => data.loadError ?? ''));
	let vaultError = $state('');
	let deletingId = $state('');
	let confirmDeleteId = $state('');
	let exporting = $state(false);
	let exportError = $state('');
	let welcome = $state(untrack(() => data.welcome));

	async function exportData() {
		if (exporting) return;
		exporting = true;
		exportError = '';
		try {
			const response = await fetch('/api/app/export', {
				headers: { accept: 'application/json' },
			});
			if (!response.ok) {
				const body: unknown = await response.json().catch(() => null);
				const message =
					body &&
					typeof body === 'object' &&
					'error' in body &&
					typeof body.error === 'string'
						? body.error
						: 'Could not export your data. Try again.';
				exportError = message;
				return;
			}
			const blob = await response.blob();
			const url = URL.createObjectURL(blob);
			const link = document.createElement('a');
			link.href = url;
			link.download = 'loker-export.json';
			link.click();
			URL.revokeObjectURL(url);
		} catch {
			exportError = 'Network error while exporting your data. Try again.';
		} finally {
			exporting = false;
		}
	}

	async function handleCvsUpdate(items: CV[]) {
		cvs = items;
	}

	async function handleUploaded(cv: CV) {
		vaultError = '';
		cvs = [cv, ...cvs.filter((item) => item.id !== cv.id)];
	}

	async function removeCv(cv: CV) {
		if (deletingId) return;
		if (confirmDeleteId !== cv.id) {
			confirmDeleteId = cv.id;
			return;
		}
		confirmDeleteId = '';
		deletingId = cv.id;
		vaultError = '';
		const snapshot = [...cvs];
		cvs = cvs.filter((item) => item.id !== cv.id);
		try {
			const response = await fetch(
				`/api/app/cvs/${encodeURIComponent(cv.id)}?version=${encodeURIComponent(String(cv.version))}`,
				{ method: 'DELETE', headers: { accept: 'application/json' } },
			);
			if (response.status === 204) return;
			const body: unknown = await response.json().catch(() => null);
			cvs = snapshot;
			const message =
				body &&
				typeof body === 'object' &&
				'error' in body &&
				typeof body.error === 'string'
					? body.error
					: 'Could not remove this CV. Try again.';
			vaultError = message;
		} catch {
			cvs = snapshot;
			vaultError = 'Network error while removing this CV. Try again.';
		} finally {
			deletingId = '';
		}
	}
</script>

<svelte:head>
	<title>Profile — Loker</title>
</svelte:head>

<div class="space-y-6">
	<header class="space-y-1.5">
		<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">Profile</p>
		<h1 class="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
			CV vault, preferences, and account
		</h1>
		{#if me}
			<p class="text-sm text-slate-600">
				Signed in as <span class="font-medium text-slate-800">{me.user.email}</span>
			</p>
		{/if}
	</header>

	{#if welcome}
		<p
			role="status"
			transition:fade={{ duration: motionDuration(MOTION.base) }}
			class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
		>
			Onboarding complete. Your approved facts and preferences are saved.
			<button type="button" onclick={() => (welcome = false)} class="ml-2 font-semibold underline underline-offset-2">
				Dismiss
			</button>
		</p>
	{/if}

	{#if loadError}
		<div role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
			{loadError}
			<a href="/profile" class="ml-2 font-semibold underline underline-offset-2">Refresh</a>
		</div>
	{/if}

	<section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6" aria-labelledby="vault-heading">
		<div class="flex flex-wrap items-center justify-between gap-2">
			<div>
				<h2 id="vault-heading" class="text-lg font-semibold text-slate-900">CV vault</h2>
				<p class="mt-1 text-sm text-slate-600">
					Keep up to {MAX_CVS} CVs privately. Parsed facts still require your approval.
				</p>
			</div>
			<span class="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-semibold text-slate-700">
				{cvs.length}/{MAX_CVS} CVs
			</span>
		</div>

		<div class="mt-4 space-y-4">
			<CvUploader
				disabled={cvs.length >= MAX_CVS}
				disabledReason={`CV vault is full (${MAX_CVS} of ${MAX_CVS}). Remove a CV to upload another.`}
				onUploaded={handleUploaded}
			/>
			<ParseStatus {cvs} onUpdate={handleCvsUpdate} />
		</div>

		<StatusToast message={vaultError} tone="error" className="mt-4" />

		{#if cvs.length === 0}
			<p class="mt-4 text-sm text-slate-500">No CVs uploaded yet.</p>
		{:else}
			<ul class="mt-4 space-y-2.5">
				{#each cvs as cv, index (cv.id)}
					<li
						in:fly={{ y: 6, duration: motionDuration(MOTION.base), delay: motionDelay(index) }}
						out:fade={{ duration: motionDuration(MOTION.fast) }}
						class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3"
					>
						<div class="min-w-0 flex-1">
							<p class="truncate text-sm font-semibold text-slate-900">{cv.file_name}</p>
							<p class="mt-0.5 text-xs text-slate-500">
								{formatBytes(cv.size_bytes)} ·
								{cv.status === 'failed'
									? mapParseError(cv.parse_error)
									: cv.status === 'parsed'
										? 'Parsed'
										: cv.status === 'parsing'
											? 'Parsing…'
											: 'Queued'}
								{cv.include_in_ai_memory ? ' · Included in AI memory' : ' · Excluded from AI memory'}
							</p>
						</div>
						<button
							type="button"
							onclick={() => removeCv(cv)}
							onblur={() => {
								if (confirmDeleteId === cv.id) confirmDeleteId = '';
							}}
							disabled={deletingId === cv.id}
							class="rounded-lg border border-red-200 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 transition hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:opacity-60"
						>
							{deletingId === cv.id
								? 'Removing…'
								: confirmDeleteId === cv.id
									? 'Confirm remove'
									: 'Remove'}
						</button>
					</li>
				{/each}
			</ul>
		{/if}
	</section>

	<section
		id="preferences"
		class="scroll-mt-24 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6"
		aria-labelledby="prefs-heading"
	>
		<h2 id="prefs-heading" class="text-lg font-semibold text-slate-900">Job preferences</h2>
		<p class="mt-1 text-sm text-slate-600">
			Used for matching and Daily Picks. Update these anytime.
		</p>
		<div class="mt-4">
			{#if preferences}
				<PreferencesForm
					initial={preferences}
					onSaved={(saved) => (preferences = saved)}
					submitLabel="Save preferences"
				/>
			{:else}
				<p role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
					Preferences could not be loaded. Refresh the page and try again.
				</p>
			{/if}
		</div>
	</section>

	<section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6" aria-labelledby="export-heading">
		<h2 id="export-heading" class="text-lg font-semibold text-slate-900">Export your data</h2>
		<p class="mt-1 text-sm text-slate-600">
			Download your profile, preferences, facts, CV metadata, applications, tailored
			documents, and reports as JSON. Raw CV files are never included in the export.
		</p>
		<StatusToast message={exportError} tone="error" className="mt-3" />
		<button
			type="button"
			onclick={exportData}
			disabled={exporting}
			class="mt-3 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
		>
			{exporting ? 'Preparing export…' : 'Download my data'}
		</button>
	</section>

	<AccountDelete />
</div>
