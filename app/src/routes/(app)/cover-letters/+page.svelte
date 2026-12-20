<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { fade } from 'svelte/transition';
	import { motionDuration } from '#lib/motion';
	import { normalizeCoverLetter } from '#lib/validation';
	import type {
		CoverLetter,
		CoverLetterFactCheck,
		CoverLetterTone,
		CoverLetterVersion,
		Fact,
		ListResponse,
		SavedJob,
	} from '#lib/types';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	const initialLetter = untrack(() => (data.coverLetters ?? [])[0] ?? null);
	let me = $state(untrack(() => data.me));
	let facts = $state<Fact[]>(untrack(() => data.facts ?? []));
	let savedJobs = $state<SavedJob[]>(untrack(() => data.savedJobs ?? []));
	let letters = $state<CoverLetter[]>(untrack(() => data.coverLetters ?? []));
	let loadError = $state(untrack(() => data.loadError ?? ''));
	let selectedId = $state(untrack(() => initialLetter?.id ?? ''));
	let versions = $state<CoverLetterVersion[]>([]);
	let versionsLoading = $state(false);
	let versionsError = $state('');

	let savedJobKey = $state('');
	let customTitle = $state('');
	let customCompany = $state('');
	let customJD = $state('');
	let notes = $state('');
	let genTone = $state<CoverLetterTone>('professional');
	let generating = $state(false);

	let editTitle = $state(untrack(() => initialLetter?.title ?? ''));
	let editContent = $state(untrack(() => initialLetter?.content ?? ''));
	let editTone = $state<CoverLetterTone>(untrack(() => initialLetter?.tone ?? 'professional'));
	let saving = $state(false);
	let approving = $state(false);
	let exporting = $state(false);
	let regenerating = $state(false);
	let regenInstructions = $state('');
	let regenTone = $state<CoverLetterTone>(untrack(() => initialLetter?.tone ?? 'professional'));
	let actionError = $state('');
	let message = $state('');
	let flagged = $state<CoverLetterFactCheck | null>(
		untrack(() => (initialLetter && !initialLetter.fact_check.ok ? initialLetter.fact_check : null)),
	);

	let active = $derived(letters.find((item) => item.id === selectedId) ?? letters[0] ?? null);
	let hasFacts = $derived(facts.length > 0);
	let hasTargetJob = $derived(
		Boolean(savedJobKey || customTitle.trim() || customCompany.trim() || customJD.trim()),
	);
	let dirty = $derived(
		active
			? editTitle !== (active.title ?? '') ||
					editContent !== active.content ||
					editTone !== active.tone
			: false,
	);

	function parseApiError(body: unknown): { error: string; factCheck: CoverLetterFactCheck | null } {
		if (!body || typeof body !== 'object') {
			return { error: 'Request failed. Please try again.', factCheck: null };
		}
		const record = body as Record<string, unknown>;
		const error =
			typeof record.error === 'string' && record.error
				? record.error
				: 'Request failed. Please try again.';
		const factCheck =
			record.fact_check && typeof record.fact_check === 'object'
				? (record.fact_check as CoverLetterFactCheck)
				: null;
		return { error, factCheck };
	}

	function savedJobLabel(job: SavedJob): string {
		const snapshot = job.job_snapshot ?? {};
		const title = typeof snapshot.title === 'string' && snapshot.title ? snapshot.title : '';
		const company = typeof snapshot.company === 'string' && snapshot.company ? snapshot.company : '';
		if (title && company) return `${title} - ${company}`;
		if (title) return title;
		return `Job #${job.job_key}`;
	}

	function replaceLetter(input: CoverLetter) {
		const updated = normalizeCoverLetter(input);
		letters = [updated, ...letters.filter((item) => item.id !== updated.id)];
	}

	function syncEditor(letter: CoverLetter | null) {
		editTitle = letter?.title ?? '';
		editContent = letter?.content ?? '';
		editTone = letter?.tone ?? 'professional';
		regenTone = letter?.tone ?? 'professional';
		flagged = letter && letter.fact_check && !letter.fact_check.ok ? letter.fact_check : null;
	}

	function selectLetter(letter: CoverLetter) {
		selectedId = letter.id;
		actionError = '';
		message = '';
		syncEditor(letter);
		void loadVersions(letter.id);
	}

	async function loadVersions(id: string) {
		versionsLoading = true;
		versionsError = '';
		try {
			const response = await fetch(
				`/api/app/cover-letters/${encodeURIComponent(id)}/versions?limit=100`,
				{ headers: { accept: 'application/json' } },
			);
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				versionsError = parseApiError(body).error;
				return;
			}
			const page = body as ListResponse<CoverLetterVersion>;
			if (selectedId === id) versions = Array.isArray(page.items) ? page.items : [];
		} catch {
			versionsError = 'Network error while loading history.';
		} finally {
			versionsLoading = false;
		}
	}

	async function generate() {
		if (generating || !hasFacts || !hasTargetJob) return;
		generating = true;
		actionError = '';
		message = '';
		flagged = null;
		const chosenJob = savedJobs.find((job) => String(job.job_key) === savedJobKey);
		const snapshot: Record<string, unknown> = chosenJob ? { ...chosenJob.job_snapshot } : {};
		if (!chosenJob) {
			if (customTitle.trim()) snapshot.title = customTitle.trim();
			if (customCompany.trim()) snapshot.company = customCompany.trim();
		}
		const payload: Record<string, unknown> = {
			job_snapshot: snapshot,
			tone: genTone,
		};
		if (chosenJob) payload.job_key = chosenJob.job_key;
		if (customJD.trim()) payload.custom_jd = customJD.trim();
		if (notes.trim()) payload.notes = notes.trim();
		try {
			const response = await fetch('/api/app/cover-letters/generate', {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify(payload),
			});
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const parsed = parseApiError(body);
				actionError = parsed.error;
				flagged = parsed.factCheck;
				return;
			}
			const created = normalizeCoverLetter(body as CoverLetter);
			replaceLetter(created);
			selectedId = created.id;
			syncEditor(created);
			message = 'Draft generated from your approved facts.';
			void loadVersions(created.id);
		} catch {
			actionError = 'Network error while generating the cover letter. Try again.';
		} finally {
			generating = false;
		}
	}

	async function save() {
		const letter = active;
		if (!letter || saving) return;
		saving = true;
		actionError = '';
		message = '';
		try {
			const response = await fetch(`/api/app/cover-letters/${encodeURIComponent(letter.id)}`, {
				method: 'PATCH',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify({
					version: letter.version,
					title: editTitle.trim() || null,
					content: editContent,
					tone: editTone,
				}),
			});
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const parsed = parseApiError(body);
				actionError = parsed.error;
				if (parsed.factCheck) flagged = parsed.factCheck;
				return;
			}
			const updated = normalizeCoverLetter(body as CoverLetter);
			replaceLetter(updated);
			syncEditor(updated);
			message = updated.fact_check.ok
				? 'Draft saved and verified against your approved facts.'
				: 'Draft saved, but some claims need attention before approval.';
			void loadVersions(updated.id);
		} catch {
			actionError = 'Network error while saving. Try again.';
		} finally {
			saving = false;
		}
	}

	async function approve() {
		const letter = active;
		if (!letter || approving) return;
		approving = true;
		actionError = '';
		message = '';
		flagged = null;
		try {
			const response = await fetch(
				`/api/app/cover-letters/${encodeURIComponent(letter.id)}/approve`,
				{
					method: 'POST',
					headers: { 'content-type': 'application/json', accept: 'application/json' },
					body: JSON.stringify({ version: letter.version }),
				},
			);
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const parsed = parseApiError(body);
				actionError = parsed.error;
				flagged = parsed.factCheck;
				return;
			}
			const updated = normalizeCoverLetter(body as CoverLetter);
			replaceLetter(updated);
			syncEditor(updated);
			message = 'Cover letter approved.';
		} catch {
			actionError = 'Network error while approving. Try again.';
		} finally {
			approving = false;
		}
	}

	async function exportPdf() {
		const letter = active;
		if (!letter || exporting) return;
		exporting = true;
		actionError = '';
		message = '';
		try {
			const response = await fetch(
				`/api/app/cover-letters/${encodeURIComponent(letter.id)}/export`,
				{ headers: { accept: 'application/pdf' } },
			);
			if (!response.ok) {
				const body: unknown = await response.json().catch(() => null);
				const parsed = parseApiError(body);
				actionError = parsed.error;
				if (parsed.factCheck) flagged = parsed.factCheck;
				return;
			}
			const blob = await response.blob();
			const url = URL.createObjectURL(blob);
			const link = document.createElement('a');
			link.href = url;
			link.download = `cover-letter-${letter.id}.pdf`;
			link.click();
			URL.revokeObjectURL(url);
			const refreshed = await fetch(`/api/app/cover-letters/${encodeURIComponent(letter.id)}`, {
				headers: { accept: 'application/json' },
			});
			if (refreshed.ok) {
				const updated = normalizeCoverLetter((await refreshed.json()) as CoverLetter);
				replaceLetter(updated);
				if (selectedId === updated.id) syncEditor(updated);
			}
			message = 'PDF exported with selectable text.';
		} catch {
			actionError = 'Network error while exporting PDF. Try again.';
		} finally {
			exporting = false;
		}
	}

	async function regenerate() {
		const letter = active;
		if (!letter || regenerating) return;
		const instructions = regenInstructions.trim();
		if (!instructions) {
			actionError = 'Add instructions for regeneration.';
			return;
		}
		regenerating = true;
		actionError = '';
		message = '';
		flagged = null;
		try {
			const response = await fetch(
				`/api/app/cover-letters/${encodeURIComponent(letter.id)}/regenerate`,
				{
					method: 'POST',
					headers: { 'content-type': 'application/json', accept: 'application/json' },
					body: JSON.stringify({
						version: letter.version,
						instructions,
						tone: regenTone,
					}),
				},
			);
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const parsed = parseApiError(body);
				actionError = parsed.error;
				flagged = parsed.factCheck;
				return;
			}
			const updated = normalizeCoverLetter(body as CoverLetter);
			replaceLetter(updated);
			syncEditor(updated);
			regenInstructions = '';
			message = 'Regenerated as a new draft version.';
			void loadVersions(updated.id);
		} catch {
			actionError = 'Network error while regenerating. Try again.';
		} finally {
			regenerating = false;
		}
	}

	async function restoreVersion(version: number) {
		const letter = active;
		if (!letter) return;
		actionError = '';
		message = '';
		try {
			const response = await fetch(
				`/api/app/cover-letters/${encodeURIComponent(letter.id)}/restore`,
				{
					method: 'POST',
					headers: { 'content-type': 'application/json', accept: 'application/json' },
					body: JSON.stringify({ version }),
				},
			);
			const body: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				actionError = parseApiError(body).error;
				return;
			}
			const updated = normalizeCoverLetter(body as CoverLetter);
			replaceLetter(updated);
			syncEditor(updated);
			message = `Restored version ${version} as version ${updated.version}.`;
			void loadVersions(updated.id);
		} catch {
			actionError = 'Network error while restoring. Try again.';
		}
	}

	onMount(() => {
		if (initialLetter) void loadVersions(initialLetter.id);
	});
</script>

<svelte:head>
	<title>Cover letters — Loker</title>
</svelte:head>

<div class="space-y-6">
	<header class="space-y-1.5">
		<p class="text-xs font-semibold uppercase tracking-wide text-indigo-600">Cover letters</p>
		<h1 class="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
			Grounded cover letters for your target jobs
		</h1>
		<p class="max-w-2xl text-sm leading-relaxed text-slate-600">
			Draft, edit, verify, approve, and export cover letters built only from your approved facts.
		</p>
	</header>

	<p class="rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-xs leading-relaxed text-indigo-900 sm:text-sm">
		Privacy: cover letters are private to your account ({me?.user.email ?? 'signed in'}). Only
		approved facts and the target job you select are used. Job descriptions are treated as
		untrusted input and are never written to public logs. Every generated claim is checked against
		your fact bank before approval.
	</p>

	{#if loadError}
		<div role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
			{loadError}
			<a href="/cover-letters" class="ml-2 font-semibold underline underline-offset-2">Refresh</a>
		</div>
	{/if}

	{#if !hasFacts}
		<section class="rounded-2xl border border-amber-200 bg-amber-50 p-5 shadow-sm sm:p-6" aria-labelledby="empty-facts-heading">
			<h2 id="empty-facts-heading" class="text-lg font-semibold text-amber-950">Add approved facts first</h2>
			<p class="mt-1.5 max-w-2xl text-sm text-amber-900">
				Cover letters only use facts you approved in your profile. Upload a CV and review the
				extracted facts, or add facts manually, before generating a letter.
			</p>
			<div class="mt-3 flex flex-wrap gap-2">
				<a href="/onboarding" class="rounded-lg bg-amber-900 px-3.5 py-2 text-sm font-semibold text-white hover:bg-amber-800">
					Review CV facts
				</a>
				<a href="/profile" class="rounded-lg border border-amber-300 bg-white px-3.5 py-2 text-sm font-semibold text-amber-900 hover:bg-amber-100">
					Open profile
				</a>
			</div>
		</section>
	{/if}

	<section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6" aria-labelledby="generate-heading">
		<h2 id="generate-heading" class="text-lg font-semibold text-slate-900">Generate a cover letter</h2>
		<p class="mt-1 text-sm text-slate-600">
			Pick a saved job or describe the target job/JD, optionally add notes and tone.
		</p>
		<form class="mt-4 grid gap-4 lg:grid-cols-2" onsubmit={(event) => { event.preventDefault(); void generate(); }}>
			<div class="space-y-3">
				<label class="block text-sm font-medium text-slate-700" for="saved-job">
					Saved job
				</label>
				<select
					id="saved-job"
					bind:value={savedJobKey}
					class="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
				>
					<option value="">Write target job or paste JD</option>
					{#each savedJobs as job (job.job_key)}
						<option value={String(job.job_key)}>{savedJobLabel(job)}</option>
					{/each}
				</select>
				{#if !savedJobKey}
					<div class="grid gap-3 sm:grid-cols-2">
						<label class="block text-sm font-medium text-slate-700" for="custom-title">
							Target job title
							<input
								id="custom-title"
								bind:value={customTitle}
								maxlength="160"
								placeholder="Data Analyst"
								class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
							/>
						</label>
						<label class="block text-sm font-medium text-slate-700" for="custom-company">
							Company
							<input
								id="custom-company"
								bind:value={customCompany}
								maxlength="160"
								placeholder="Contoh Nusantara"
								class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
							/>
						</label>
					</div>
				{/if}
				<label class="block text-sm font-medium text-slate-700" for="custom-jd">
					Job description / notes (optional, treated as untrusted)
					<textarea
						id="custom-jd"
						bind:value={customJD}
						rows="4"
						maxlength="20000"
						placeholder="Paste the target job description or key requirements…"
						class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
					></textarea>
				</label>
				{#if !hasTargetJob}
					<p class="text-xs text-amber-700">
						Choose a saved job or enter a target job title, company, or job description to enable
						generation.
					</p>
				{/if}
			</div>
			<div class="space-y-3">
				<label class="block text-sm font-medium text-slate-700" for="notes">
					User notes for this letter (optional)
					<textarea
						id="notes"
						bind:value={notes}
						rows="3"
						maxlength="4000"
						placeholder="Mention the weekly operations reporting work…"
						class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
					></textarea>
				</label>
				<label class="block text-sm font-medium text-slate-700" for="gen-tone">
					Tone
					<select
						id="gen-tone"
						bind:value={genTone}
						class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
					>
						<option value="professional">Professional</option>
						<option value="friendly">Friendly</option>
						<option value="concise">Concise</option>
					</select>
				</label>
				<button
					type="submit"
					disabled={!hasFacts || !hasTargetJob || generating}
					class="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
				>
					{generating ? 'Generating from approved facts…' : 'Generate cover letter'}
				</button>
				<p class="text-xs text-slate-500">
					Uses {facts.length} approved {facts.length === 1 ? 'fact' : 'facts'}. No unverified facts
					are sent.
				</p>
			</div>
		</form>
	</section>

	{#if actionError}
		<div role="alert" class="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
			{actionError}
		</div>
	{/if}
	{#if message}
		<p
			role="status"
			transition:fade={{ duration: motionDuration(180) }}
			class="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
		>
			{message}
		</p>
	{/if}

	{#if flagged && !flagged.ok}
		<div role="alert" class="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950">
			<p class="font-semibold">Claims flagged by the fact verifier</p>
			<ul class="mt-2 list-disc space-y-1 pl-5 text-xs sm:text-sm">
				{#each flagged.flagged_claims as item, index (index)}
					<li>
						<span class="font-medium">{item.text || 'Letter content'}</span>
						<span class="text-amber-800"> — {item.reason}</span>
					</li>
				{/each}
			</ul>
			<p class="mt-2 text-xs text-amber-800">
				Only claims supported by your approved facts can be approved. Edit the letter or
				regenerate it.
			</p>
		</div>
	{/if}

	<section class="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6" aria-labelledby="letters-heading">
		<h2 id="letters-heading" class="text-lg font-semibold text-slate-900">Your cover letters</h2>
		{#if letters.length === 0}
			<p class="mt-2 text-sm text-slate-500">
				No cover letters yet. Generate your first draft above; it stays private to your account
				until you choose to export it.
			</p>
		{:else}
			<div class="mt-4 grid gap-5 lg:grid-cols-[260px,1fr]">
				<ul class="space-y-2" aria-label="Saved cover letters">
					{#each letters as letter (letter.id)}
						<li>
							<button
								type="button"
								onclick={() => selectLetter(letter)}
								aria-current={letter.id === active?.id ? 'true' : undefined}
								class="w-full rounded-xl border px-3.5 py-3 text-left transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 {letter.id ===
								active?.id
									? 'border-indigo-300 bg-indigo-50'
									: 'border-slate-200 bg-white hover:bg-slate-50'}"
							>
								<span class="block truncate text-sm font-semibold text-slate-900">
									{letter.title || 'Untitled cover letter'}
								</span>
								<span class="mt-0.5 block text-xs text-slate-500">
									v{letter.version} · {letter.status} · {letter.tone}
								</span>
							</button>
						</li>
					{/each}
				</ul>

				{#if active}
					<div class="space-y-4">
						<div class="flex flex-wrap items-center justify-between gap-2">
							<div>
								<h3 class="text-base font-semibold text-slate-900">
									{active.title || 'Untitled cover letter'}
								</h3>
								<p class="text-xs text-slate-500">
									Version {active.version} · {active.status}
									{#if active.approved_at} · Approved {new Date(active.approved_at).toLocaleString()}{/if}
								</p>
							</div>
							<span class="rounded-full border px-2.5 py-1 text-xs font-semibold {active.fact_check.ok
								? 'border-emerald-200 bg-emerald-50 text-emerald-800'
								: 'border-amber-200 bg-amber-50 text-amber-900'}">
								{active.fact_check.ok
									? `Verified (${active.fact_check.checked_facts} facts)`
									: `${active.fact_check.flagged_claims.length} flagged claim(s)`}
							</span>
						</div>

						<div class="grid gap-4 xl:grid-cols-2">
							<div class="space-y-3">
								<label class="block text-sm font-medium text-slate-700" for="edit-title">
									Title
									<input
										id="edit-title"
										bind:value={editTitle}
										maxlength="160"
										class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
									/>
								</label>
								<label class="block text-sm font-medium text-slate-700" for="edit-tone">
									Tone
									<select
										id="edit-tone"
										bind:value={editTone}
										class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
									>
										<option value="professional">Professional</option>
										<option value="friendly">Friendly</option>
										<option value="concise">Concise</option>
									</select>
								</label>
								<label class="block text-sm font-medium text-slate-700" for="edit-content">
									Letter content
									<textarea
										id="edit-content"
										bind:value={editContent}
										rows="16"
										maxlength="12000"
										class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm leading-relaxed text-slate-900"
									></textarea>
								</label>
								<div class="flex flex-wrap gap-2">
									<button
										type="button"
										onclick={save}
										disabled={saving || !dirty}
										class="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-50"
									>
										{saving ? 'Saving…' : 'Save changes'}
									</button>
									<button
										type="button"
										onclick={approve}
										disabled={approving || active.fact_check.ok === false}
										class="rounded-lg border border-emerald-300 bg-emerald-50 px-3.5 py-2 text-sm font-semibold text-emerald-900 transition hover:bg-emerald-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-600 disabled:opacity-50"
									>
										{approving ? 'Verifying…' : 'Approve'}
									</button>
									<button
										type="button"
										onclick={exportPdf}
										disabled={exporting || !active.content.trim()}
										class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-50"
									>
										{exporting ? 'Exporting…' : 'Export PDF'}
									</button>
									<button
										type="button"
										onclick={() => syncEditor(active)}
										disabled={!dirty}
										class="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
									>
										Reset edits
									</button>
								</div>
							</div>

							<div class="rounded-xl border border-slate-200 bg-slate-50 p-4">
								<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">Preview</p>
								<article class="mt-3 rounded-lg bg-white p-5 font-serif text-slate-900 shadow-sm">
									<h4 class="text-lg font-bold">{editTitle || 'Cover letter'}</h4>
									<div class="mt-3 whitespace-pre-wrap text-sm leading-relaxed">{editContent}</div>
								</article>
								{#if active.claims.length > 0}
									<details class="mt-4 text-xs text-slate-600">
										<summary class="cursor-pointer font-semibold text-slate-700">
											Traceable claims ({active.claims.length})
										</summary>
										<ul class="mt-2 space-y-1">
											{#each active.claims as claim, index (index)}
												<li>
													<span class="text-slate-800">{claim.text}</span>
													<span class="text-slate-500"> — facts: {claim.fact_ids.join(', ')}</span>
												</li>
											{/each}
										</ul>
									</details>
								{/if}
							</div>
						</div>

						<div class="rounded-xl border border-slate-200 bg-slate-50 p-4">
							<h4 class="text-sm font-semibold text-slate-900">Regenerate with instructions</h4>
							<p class="mt-1 text-xs text-slate-600">
								Creates a new draft version; earlier versions stay available to restore.
							</p>
							<div class="mt-3 grid gap-3 sm:grid-cols-[1fr,auto,auto] sm:items-end">
								<label class="block text-sm font-medium text-slate-700" for="regen-instructions">
									Instructions
									<input
										id="regen-instructions"
										bind:value={regenInstructions}
										maxlength="4000"
										placeholder="Make it shorter and emphasize reporting"
										class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900"
									/>
								</label>
								<label class="block text-sm font-medium text-slate-700" for="regen-tone">
									Tone
									<select
										id="regen-tone"
										bind:value={regenTone}
										class="mt-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
									>
										<option value="professional">Professional</option>
										<option value="friendly">Friendly</option>
										<option value="concise">Concise</option>
									</select>
								</label>
								<button
									type="button"
									onclick={regenerate}
									disabled={regenerating || !regenInstructions.trim()}
									class="rounded-lg bg-slate-900 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
								>
									{regenerating ? 'Regenerating…' : 'Regenerate'}
								</button>
							</div>
						</div>

						<div class="rounded-xl border border-slate-200 bg-white p-4">
							<div class="flex items-center justify-between gap-2">
								<h4 class="text-sm font-semibold text-slate-900">Version history</h4>
								<button
									type="button"
									onclick={() => loadVersions(active.id)}
									disabled={versionsLoading}
									class="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
								>
									{versionsLoading ? 'Refreshing…' : 'Refresh'}
								</button>
							</div>
							{#if versionsError}
								<p role="alert" class="mt-2 text-xs text-red-700">{versionsError}</p>
							{/if}
							{#if versions.length === 0}
								<p class="mt-2 text-xs text-slate-500">No saved versions to restore yet.</p>
							{:else}
								<ul class="mt-3 space-y-2">
									{#each versions as version (version.id)}
										<li class="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5">
											<div class="min-w-0 flex-1">
												<p class="text-xs font-semibold text-slate-800">
													v{version.version} · {version.title || 'Untitled'}
													{#if version.version === active.version}
														<span class="ml-1 text-indigo-700">(current)</span>
													{/if}
												</p>
												<p class="mt-0.5 text-xs text-slate-500">
													{version.tone}
													{#if version.instructions} · {version.instructions}{/if}
												</p>
												<p class="mt-1 line-clamp-2 text-xs text-slate-600">{version.content}</p>
											</div>
											{#if version.version !== active.version}
												<button
													type="button"
													onclick={() => restoreVersion(version.version)}
													class="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
												>
													Restore
												</button>
											{/if}
										</li>
									{/each}
								</ul>
							{/if}
						</div>
					</div>
				{/if}
			</div>
		{/if}
	</section>
</div>
