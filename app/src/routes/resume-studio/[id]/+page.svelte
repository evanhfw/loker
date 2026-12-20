<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import {
		apiDownload,
		apiJson,
		bulletPath,
		cloneContent,
		factById,
		factCheckLabel,
		findingsForPath,
		pathSeverity,
		periodLabel,
		resumeStatusLabel,
		type Fact,
		type FactCheck,
		type FactCheckFinding,
		type ResumeContent,
		type ShareResponse,
		type TailoredResume
	} from '../../../lib/studio';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	let resume = $state<TailoredResume | null>(untrack(() => data.resume));
	let facts = $state<Fact[]>(untrack(() => data.facts));
	let content = $state<ResumeContent>(untrack(() => cloneContent(data.resume?.content)));
	let selectedFactIds = $state<string[]>(
		untrack(() =>
			data.resume?.plan?.selected_fact_ids?.length
				? [...data.resume.plan.selected_fact_ids]
				: data.facts.map((fact) => fact.id)
		)
	);
	let planNotes = $state<string>(untrack(() => data.resume?.plan?.approval_notes ?? ''));
	let editMode = $state(false);
	let skillsText = $state(untrack(() => (data.resume?.content?.skills ?? []).join(', ')));
	let acknowledgeWarnings = $state(false);
	let busy = $state('');
	let errorMessage = $state('');
	let notice = $state('');
	let shareToken = $state('');
	let shareLink = $state('');

	const headerFields = [
		{ key: 'full_name', label: 'Full name', placeholder: 'Add your full name' },
		{ key: 'headline', label: 'Headline', placeholder: 'Add a headline' },
		{ key: 'email', label: 'Email', placeholder: 'Add your email' },
		{ key: 'phone', label: 'Phone', placeholder: 'Add your phone number' },
		{ key: 'location', label: 'Location', placeholder: 'Add your location' },
		{ key: 'portfolio_url', label: 'Portfolio', placeholder: 'Add a portfolio URL' },
		{ key: 'linkedin_url', label: 'LinkedIn', placeholder: 'Add a LinkedIn URL' }
	];

	let plan = $derived(resume?.plan ?? {});
	let factCheck = $derived<FactCheck>(
		resume?.fact_check ?? { status: 'passed', counts: { red: 0, yellow: 0 }, findings: [] }
	);
	let findings = $derived(factCheck.findings ?? []);
	let planApproved = $derived(Boolean(resume?.plan_approved_at));
	let isApproved = $derived(resume?.status === 'approved' || resume?.status === 'exported');
	let canExport = $derived(isApproved);
	let factCheckBlocked = $derived(factCheck.status === 'blocked');
	let factCheckWarning = $derived(factCheck.status === 'warning');

	function applyResume(next: TailoredResume) {
		resume = next;
		content = cloneContent(next.content);
		skillsText = (next.content?.skills ?? []).join(', ');
		if (next.plan?.selected_fact_ids?.length) {
			selectedFactIds = [...next.plan.selected_fact_ids];
		}
	}

	function updateHeader(key: string, event: Event) {
		if (!(event.currentTarget instanceof HTMLInputElement)) return;
		content.header[key] = event.currentTarget.value;
	}

	function updateSummary(event: Event) {
		if (!(event.currentTarget instanceof HTMLTextAreaElement)) return;
		content.summary.text = event.currentTarget.value;
	}

	function updateBullet(sectionIndex: number, bulletIndex: number, event: Event) {
		if (!(event.currentTarget instanceof HTMLTextAreaElement)) return;
		const bullet = content.sections[sectionIndex]?.bullets?.[bulletIndex];
		if (bullet) bullet.text = event.currentTarget.value;
	}

	function toggleFact(id: string, checked: boolean) {
		if (checked) {
			if (!selectedFactIds.includes(id)) selectedFactIds = [...selectedFactIds, id];
		} else {
			selectedFactIds = selectedFactIds.filter((factId) => factId !== id);
		}
	}

	function findingBadgeClass(severity: string): string {
		if (severity === 'red') return 'bg-rose-50 text-rose-700 ring-1 ring-rose-200';
		if (severity === 'yellow') return 'bg-amber-50 text-amber-800 ring-1 ring-amber-200';
		return 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200';
	}

	function findingsAt(path: string): FactCheckFinding[] {
		return findingsForPath(factCheck, path);
	}

	function severityAt(path: string): 'red' | 'yellow' | 'ok' {
		return pathSeverity(factCheck, path);
	}

	function startEdit() {
		if (!resume) return;
		content = cloneContent(resume.content);
		skillsText = (content.skills ?? []).join(', ');
		editMode = true;
		errorMessage = '';
		notice = '';
	}

	function cancelEdit() {
		if (resume) content = cloneContent(resume.content);
		editMode = false;
	}

	async function refreshResume() {
		if (!resume) return;
		const updated = await apiJson<TailoredResume>(`/api/v1/me/tailored-resumes/${resume.id}`);
		applyResume(updated);
	}

	async function approvePlan() {
		if (!resume) return;
		errorMessage = '';
		notice = '';
		if (selectedFactIds.length === 0) {
			errorMessage = 'Select at least one approved fact for the plan.';
			return;
		}
		busy = 'plan';
		try {
			const updated = await apiJson<TailoredResume>(
				`/api/v1/me/tailored-resumes/${resume.id}/plan/approve`,
				{
					method: 'POST',
					body: JSON.stringify({
						version: resume.version,
						selected_fact_ids: selectedFactIds,
						notes: planNotes.trim() || undefined
					})
				}
			);
			applyResume(updated);
			notice = 'Plan approved and draft generated. Review the fact check and diff next.';
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not draft resume.';
		} finally {
			busy = '';
		}
	}

	async function saveEdits() {
		if (!resume) return;
		errorMessage = '';
		notice = '';
		busy = 'save';
		content.skills = skillsText
			.split(',')
			.map((skill) => skill.trim())
			.filter((skill) => skill.length > 0);
		try {
			const updated = await apiJson<TailoredResume>(`/api/v1/me/tailored-resumes/${resume.id}`, {
				method: 'PATCH',
				body: JSON.stringify({ version: resume.version, content })
			});
			applyResume(updated);
			editMode = false;
			notice = 'Edits saved and re-verified.';
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not save edits.';
		} finally {
			busy = '';
		}
	}

	async function approveResume() {
		if (!resume) return;
		errorMessage = '';
		notice = '';
		if (factCheckBlocked) {
			errorMessage = 'Fix all red findings before approving.';
			return;
		}
		if (factCheckWarning && !acknowledgeWarnings) {
			errorMessage = 'Acknowledge the yellow warnings before approving.';
			return;
		}
		busy = 'approve';
		try {
			const query = new URLSearchParams({ version: String(resume.version) });
			if (acknowledgeWarnings) query.set('acknowledge_warnings', 'true');
			const updated = await apiJson<TailoredResume>(
				`/api/v1/me/tailored-resumes/${resume.id}/approve?${query.toString()}`,
				{ method: 'POST' }
			);
			applyResume(updated);
			notice = 'Resume approved. You can now export a PDF or create a share link.';
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not approve resume.';
		} finally {
			busy = '';
		}
	}

	async function downloadPdf() {
		if (!resume) return;
		errorMessage = '';
		notice = '';
		busy = 'export';
		try {
			const blob = await apiDownload(`/api/v1/me/tailored-resumes/${resume.id}/export`);
			const url = URL.createObjectURL(blob);
			const anchor = document.createElement('a');
			anchor.href = url;
			anchor.download = `resume-${resume.id.slice(0, 8)}.pdf`;
			anchor.click();
			URL.revokeObjectURL(url);
			await refreshResume();
			notice = 'ATS-friendly PDF exported.';
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not export PDF.';
		} finally {
			busy = '';
		}
	}

	async function createShare() {
		if (!resume) return;
		errorMessage = '';
		notice = '';
		busy = 'share';
		try {
			const share = await apiJson<ShareResponse>(
				`/api/v1/me/tailored-resumes/${resume.id}/share`,
				{ method: 'POST' }
			);
			shareToken = share.token;
			shareLink = `${window.location.origin}/api${share.share_url}`;
			await refreshResume();
			notice = 'Share link created. It is shown once here; revoke it any time.';
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not create share link.';
		} finally {
			busy = '';
		}
	}

	async function revokeShare() {
		if (!resume) return;
		errorMessage = '';
		notice = '';
		busy = 'share';
		try {
			await apiJson<void>(`/api/v1/me/tailored-resumes/${resume.id}/share`, { method: 'DELETE' });
			shareToken = '';
			shareLink = '';
			await refreshResume();
			notice = 'Share link revoked.';
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not revoke share link.';
		} finally {
			busy = '';
		}
	}

	async function discardResume() {
		if (!resume) return;
		if (!window.confirm('Discard this tailored resume? It will disappear from your studio.')) return;
		errorMessage = '';
		busy = 'discard';
		try {
			await apiJson<void>(
				`/api/v1/me/tailored-resumes/${resume.id}?version=${resume.version}`,
				{ method: 'DELETE' }
			);
			await goto('/resume-studio');
		} catch (error) {
			errorMessage = error instanceof Error ? error.message : 'Could not discard resume.';
		} finally {
			busy = '';
		}
	}
</script>

<svelte:head>
	<title>Resume Studio review — Loker</title>
</svelte:head>

<main class="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
	{#if data.authRequired || !resume}
		<section class="loker-card mx-auto max-w-lg p-8 text-center">
			<h1 class="font-heading text-xl font-bold text-slate-900">Sign in to review this resume</h1>
			<p class="mt-2 text-sm text-slate-600">Tailored drafts and approved resumes are private to your account.</p>
			<a href="/login" class="mt-5 inline-flex rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700">
				Sign in
			</a>
		</section>
	{:else}
		<header class="mb-6 flex flex-wrap items-start justify-between gap-4">
			<div class="min-w-0">
				<a href="/resume-studio" class="text-xs font-semibold uppercase tracking-[0.14em] text-indigo-600 hover:text-indigo-800">
					← Resume Studio
				</a>
				<h1 class="mt-2 font-heading text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
					{resume.target_title || (typeof resume.job_snapshot.title === 'string' ? resume.job_snapshot.title : 'Tailored resume')}
				</h1>
				<p class="mt-1 text-sm text-slate-600">
					{#if typeof resume.job_snapshot.company === 'string' && resume.job_snapshot.company}
						{resume.job_snapshot.company} ·{' '}
					{/if}
					Version {resume.version} · {resumeStatusLabel(resume.status)}
					{resume.share_active ? ' · Shared link active' : ' · Private'}
				</p>
			</div>
			<div class="flex flex-wrap gap-2">
				{#if planApproved && resume.status !== 'exported'}
					<button
						type="button"
						class="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-700 transition hover:border-indigo-200 hover:text-indigo-700"
						onclick={editMode ? cancelEdit : startEdit}
						disabled={busy !== ''}
					>
						{editMode ? 'Cancel edit' : 'Edit content'}
					</button>
				{/if}
				<button
					type="button"
					class="rounded-xl border border-rose-200 bg-white px-3.5 py-2 text-sm font-semibold text-rose-700 transition hover:bg-rose-50 disabled:opacity-50"
					onclick={discardResume}
					disabled={busy !== '' || resume.status === 'exported'}
				>
					Discard
				</button>
			</div>
		</header>

		{#if errorMessage}
			<p class="fade-panel mb-4 rounded-xl bg-rose-50 px-4 py-3 text-sm text-rose-800 ring-1 ring-rose-200">
				{errorMessage}
			</p>
		{/if}
		{#if notice}
			<p class="fade-panel mb-4 rounded-xl bg-emerald-50 px-4 py-3 text-sm text-emerald-800 ring-1 ring-emerald-200">
				{notice}
			</p>
		{/if}

		{#if !planApproved}
			<section class="fade-panel loker-card p-5 sm:p-6">
				<div class="flex flex-wrap items-start justify-between gap-3">
					<div>
						<p class="text-xs font-semibold uppercase tracking-[0.14em] text-indigo-600">Step 1 · Plan with AI</p>
						<h2 class="mt-1 font-heading text-xl font-bold text-slate-900">Review and approve the plan first</h2>
						<p class="mt-1 text-sm text-slate-600">
							Choose which approved facts the draft may use. No bullet is written until you approve.
						</p>
					</div>
					<span class="rounded-full bg-indigo-50 px-3 py-1 text-xs font-semibold text-indigo-700">
						{selectedFactIds.length} / {facts.length} facts selected
					</span>
				</div>

				{#if plan.summary}
					<p class="mt-4 rounded-xl bg-slate-50 px-4 py-3 text-sm text-slate-700">{plan.summary}</p>
				{/if}
				{#if (plan.notes ?? []).length > 0}
					<ul class="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-600">
						{#each plan.notes ?? [] as note}
							<li>{note}</li>
						{/each}
					</ul>
				{/if}
				{#if (plan.missing_fields ?? []).length > 0}
					<p class="mt-3 rounded-xl bg-amber-50 px-4 py-2.5 text-xs text-amber-800 ring-1 ring-amber-200">
						Missing profile data will stay as placeholders: {(plan.missing_fields ?? []).join(', ')}.
					</p>
				{/if}

				<div class="mt-5 space-y-2">
					<p class="text-sm font-semibold text-slate-800">Approved fact bank</p>
					{#each facts as fact (fact.id)}
						<label class="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3 transition hover:border-indigo-200">
							<input
								type="checkbox"
								class="mt-1 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
								checked={selectedFactIds.includes(fact.id)}
								onchange={(event) => {
									if (event.currentTarget instanceof HTMLInputElement) {
										toggleFact(fact.id, event.currentTarget.checked);
									}
								}}
							/>
							<span class="min-w-0 text-sm">
								<span class="font-semibold text-slate-900">
									{[fact.title, fact.organization].filter(Boolean).join(' — ') || fact.kind}
								</span>
								<span class="ml-2 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide text-slate-600">
									{fact.kind}
								</span>
								{#if fact.bullets?.length}
									<span class="mt-1 block text-xs leading-5 text-slate-500">{fact.bullets.join(' · ')}</span>
								{/if}
							</span>
						</label>
					{/each}
				</div>

				<label class="mt-5 block text-sm">
					<span class="font-semibold text-slate-700">Notes for the draft <span class="font-normal text-slate-400">(optional)</span></span>
					<textarea
						class="mt-1.5 min-h-20 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
						maxlength="1000"
						placeholder="e.g. Emphasize SQL dashboard impact"
						bind:value={planNotes}
					></textarea>
				</label>

				<button
					type="button"
					class="mt-5 inline-flex w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-50"
					onclick={approvePlan}
					disabled={busy !== ''}
				>
					{busy === 'plan' ? 'Drafting grounded resume…' : 'Approve plan & draft resume'}
				</button>
			</section>
		{:else}
			<div class="fade-panel space-y-5">
				<section class="loker-card p-5 sm:p-6">
					<div class="flex flex-wrap items-center justify-between gap-3">
						<div>
							<p class="text-xs font-semibold uppercase tracking-[0.14em] text-indigo-600">Step 2 · Deterministic fact check</p>
							<h2 class="mt-1 font-heading text-xl font-bold text-slate-900">{factCheckLabel(factCheck.status)}</h2>
						</div>
						<div class="flex gap-2">
							<span class="rounded-full px-3 py-1 text-xs font-semibold {findingBadgeClass('red')}">
								{factCheck.counts?.red ?? 0} red
							</span>
							<span class="rounded-full px-3 py-1 text-xs font-semibold {findingBadgeClass('yellow')}">
								{factCheck.counts?.yellow ?? 0} yellow
							</span>
						</div>
					</div>

					{#if findings.length > 0}
						<ul class="mt-4 space-y-2">
							{#each findings as finding}
								<li class="rounded-xl px-3 py-2 text-xs {findingBadgeClass(finding.severity)}">
									<span class="font-bold uppercase">{finding.severity}</span>
									· <span class="font-semibold">{finding.code}</span>
									— {finding.message}
									{#if finding.path}
										<span class="opacity-70">({finding.path})</span>
									{/if}
								</li>
							{/each}
						</ul>
					{:else}
						<p class="mt-3 text-sm text-slate-600">
							Every bullet references an approved fact and no unsupported company, date, metric, or skill was found.
						</p>
					{/if}

					{#if factCheck.status === 'blocked'}
						<p class="mt-4 rounded-xl bg-rose-50 px-4 py-3 text-sm text-rose-800 ring-1 ring-rose-200">
							Red findings block approval and export. Edit the content to remove or ground every unsupported claim.
						</p>
					{:else if factCheckWarning && resume.status === 'draft'}
						<label class="mt-4 flex cursor-pointer items-start gap-2 rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200">
							<input
								type="checkbox"
								class="mt-0.5 h-4 w-4 rounded border-amber-300 text-indigo-600"
								bind:checked={acknowledgeWarnings}
							/>
							<span>I reviewed the yellow warnings (such as placeholders requiring my input).</span>
						</label>
					{/if}
				</section>

				{#if editMode}
					<section class="loker-card p-5 sm:p-6">
						<h2 class="font-heading text-lg font-bold text-slate-900">Edit content</h2>
						<p class="mt-1 text-xs text-slate-500">Saving re-runs the deterministic verifier and bumps the version.</p>
						<div class="mt-4 grid gap-3 sm:grid-cols-2">
							{#each headerFields as field}
								<label class="block text-xs">
									<span class="font-semibold text-slate-700">{field.label}</span>
									<input
										type="text"
										class="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2 text-sm text-slate-900 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
										placeholder={field.placeholder}
										value={content.header[field.key] ?? ''}
										oninput={(event) => updateHeader(field.key, event)}
									/>
								</label>
							{/each}
						</div>
						<label class="mt-4 block text-xs">
							<span class="font-semibold text-slate-700">Summary</span>
							<textarea
								class="mt-1 min-h-24 w-full rounded-xl border border-slate-200 px-3 py-2 text-sm text-slate-900 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
								value={content.summary.text}
								oninput={updateSummary}
							></textarea>
						</label>
						<label class="mt-3 block text-xs">
							<span class="font-semibold text-slate-700">Skills (comma separated; only approved fact skills)</span>
							<input
								type="text"
								class="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2 text-sm text-slate-900 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
								bind:value={skillsText}
							/>
						</label>
						<div class="mt-4 space-y-3">
							{#each content.sections as section, sIdx (section.fact_id ?? sIdx)}
								{#each section.bullets ?? [] as bullet, bIdx}
									<label class="block text-xs">
										<span class="font-semibold text-slate-700">
											{section.title || section.organization || section.kind} · bullet {bIdx + 1}
											<span class="font-normal text-slate-400">({bullet.fact_id})</span>
										</span>
										<textarea
											class="mt-1 min-h-16 w-full rounded-xl border border-slate-200 px-3 py-2 text-sm text-slate-900 outline-none focus:border-indigo-400 focus:ring-2 focus:ring-indigo-100"
											value={bullet.text}
											oninput={(event) => updateBullet(sIdx, bIdx, event)}
										></textarea>
									</label>
								{/each}
							{/each}
						</div>
						<div class="mt-5 flex flex-wrap gap-2">
							<button
								type="button"
								class="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-50"
								onclick={saveEdits}
								disabled={busy !== ''}
							>
								{busy === 'save' ? 'Saving & verifying…' : 'Save & re-verify'}
							</button>
							<button
								type="button"
								class="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 hover:border-indigo-200"
								onclick={cancelEdit}
							>
								Cancel
							</button>
						</div>
					</section>
				{/if}

				<section class="loker-card p-5 sm:p-6">
					<div class="flex flex-wrap items-center justify-between gap-3">
						<div>
							<p class="text-xs font-semibold uppercase tracking-[0.14em] text-indigo-600">Step 3 · Review diff & approve</p>
							<h2 class="mt-1 font-heading text-xl font-bold text-slate-900">Approved facts vs tailored draft</h2>
						</div>
						<span class="rounded-full px-3 py-1 text-xs font-semibold {findingBadgeClass(resume.status === 'approved' || resume.status === 'exported' ? 'ok' : 'yellow')}">
							{resumeStatusLabel(resume.status)}
						</span>
					</div>

					<div class="mt-5 rounded-xl border border-slate-200 p-4">
						<div class="flex items-center justify-between gap-2">
							<h3 class="text-xs font-bold uppercase tracking-wider text-slate-500">Header & summary</h3>
							{#if severityAt('header') !== 'ok' || severityAt('summary') !== 'ok'}
								<span class="text-xs font-semibold text-amber-700">Needs review</span>
							{/if}
						</div>
						<div class="mt-2 space-y-1 text-sm">
							{#each headerFields as field}
								<p class={content.header[field.key] ? 'text-slate-800' : 'font-medium text-amber-700'}>
									<span class="text-xs font-semibold uppercase tracking-wide text-slate-400">{field.label}:</span>
									{content.header[field.key] || `[${field.placeholder}]`}
								</p>
							{/each}
						</div>
						{#if content.summary.text}
							<p class="mt-3 text-sm leading-6 text-slate-700">{content.summary.text}</p>
							<p class="mt-1 text-[11px] text-slate-400">
								Sources: {content.summary.fact_ids.join(', ') || 'none'}
							</p>
						{/if}
					</div>

					<div class="mt-4 space-y-4">
						{#each content.sections as section, sIdx (section.fact_id ?? sIdx)}
							<div class="grid gap-3 rounded-xl border border-slate-200 p-4 md:grid-cols-2">
								<div class="rounded-lg bg-slate-50 p-3">
									<p class="text-[11px] font-bold uppercase tracking-wider text-slate-500">Approved fact source</p>
									<p class="mt-1 text-sm font-bold text-slate-900">
										{[section.title || factById(facts, section.fact_id)?.title, section.organization || factById(facts, section.fact_id)?.organization].filter(Boolean).join(' — ') || section.kind}
									</p>
									<p class="mt-0.5 text-xs text-slate-500">
										{periodLabel(section)}
										{section.location ? ` · ${section.location}` : ''}
										· <span class="font-mono">{section.fact_id}</span>
									</p>
									<ul class="mt-2 list-disc space-y-1 pl-4 text-xs leading-5 text-slate-600">
										{#each factById(facts, section.fact_id)?.bullets ?? [] as sourceBullet}
											<li>{sourceBullet}</li>
										{/each}
									</ul>
								</div>
								<div class="rounded-lg border border-slate-100 p-3">
									<p class="text-[11px] font-bold uppercase tracking-wider text-indigo-600">Tailored bullet</p>
									{#if (section.bullets ?? []).length === 0}
										<p class="mt-2 text-xs text-slate-500">No bullet selected for this fact.</p>
									{/if}
									<ul class="mt-2 space-y-2">
										{#each section.bullets ?? [] as bullet, bIdx}
											<li class="rounded-lg px-2.5 py-2 text-sm leading-6 {severityAt(bulletPath(sIdx, bIdx)) === 'red'
												? 'bg-rose-50 text-rose-900 ring-1 ring-rose-200'
												: severityAt(bulletPath(sIdx, bIdx)) === 'yellow'
													? 'bg-amber-50 text-amber-900 ring-1 ring-amber-200'
													: 'bg-white text-slate-800 ring-1 ring-slate-100'}">
												{bullet.text}
												<div class="mt-1 flex flex-wrap gap-1 text-[10px]">
													<span class="rounded bg-white/70 px-1.5 py-0.5 font-mono text-slate-500">
														fact: {bullet.fact_id ?? 'missing'}
													</span>
													{#if findingsAt(bulletPath(sIdx, bIdx)).length === 0}
														<span class="rounded bg-emerald-50 px-1.5 py-0.5 font-semibold text-emerald-700">verified</span>
													{:else}
														<span class="rounded bg-white/70 px-1.5 py-0.5 font-semibold text-slate-700">
															{findingsAt(bulletPath(sIdx, bIdx)).map((finding) => finding.code).join(', ')}
														</span>
													{/if}
												</div>
											</li>
										{/each}
									</ul>
								</div>
							</div>
						{/each}
					</div>

					<div class="mt-4">
						<p class="text-[11px] font-bold uppercase tracking-wider text-slate-500">Skills</p>
						<div class="mt-1.5 flex flex-wrap gap-1.5">
							{#each content.skills as skill, skillIdx}
								<span class="rounded-full px-2.5 py-1 text-xs font-semibold {findingBadgeClass(severityAt(`skills[${skillIdx}]`))}">
									{skill}
								</span>
							{/each}
						</div>
					</div>

					<div class="mt-5 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
						{#if resume.status === 'draft'}
							<button
								type="button"
								class="rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
								onclick={approveResume}
								disabled={busy !== '' || factCheckBlocked || (factCheckWarning && !acknowledgeWarnings)}
							>
								{busy === 'approve' ? 'Approving…' : 'Approve resume'}
							</button>
						{/if}
						{#if canExport}
							<button
								type="button"
								class="rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-700 disabled:opacity-50"
								onclick={downloadPdf}
								disabled={busy !== ''}
							>
								{busy === 'export' ? 'Rendering PDF…' : resume.status === 'exported' ? 'Download PDF again' : 'Export ATS PDF'}
							</button>
							{#if !resume.share_active}
								<button
									type="button"
									class="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 transition hover:border-indigo-200 hover:text-indigo-700 disabled:opacity-50"
									onclick={createShare}
									disabled={busy !== ''}
								>
									{busy === 'share' ? 'Creating link…' : 'Create private share link'}
								</button>
							{:else}
								<button
									type="button"
									class="rounded-xl border border-rose-200 bg-white px-4 py-2.5 text-sm font-semibold text-rose-700 transition hover:bg-rose-50 disabled:opacity-50"
									onclick={revokeShare}
									disabled={busy !== ''}
								>
									Revoke share link
								</button>
							{/if}
						{/if}
					</div>

					{#if canExport}
						<p class="mt-3 text-xs leading-5 text-slate-500">
							{resume.share_active
								? 'A share link is active. Revoke it to make the resume private again.'
								: 'Private by default. Sharing is optional and uses a revocable unguessable token.'}
						</p>
					{:else}
						<p class="mt-3 text-xs leading-5 text-slate-500">
							User approval is required before export or sharing. Yellow warnings need explicit acknowledgement; red findings block approval.
						</p>
					{/if}

					{#if shareLink}
						<div class="mt-4 rounded-xl bg-indigo-50 p-3 text-xs text-indigo-900 ring-1 ring-indigo-200">
							<p class="font-semibold">Share link (shown once)</p>
							<a class="mt-1 block break-all font-mono text-[11px] text-indigo-700 underline" href={shareLink} target="_blank" rel="noreferrer">
								{shareLink}
							</a>
							<p class="mt-1 text-[11px] text-indigo-700/80">Token: <span class="font-mono">{shareToken.slice(0, 8)}…</span></p>
						</div>
					{/if}
				</section>

				<section class="loker-card p-5 sm:p-6">
					<div class="mb-4 flex items-center justify-between">
						<h2 class="font-heading text-lg font-bold text-slate-900">ATS preview</h2>
						<span class="text-xs text-slate-500">Single column · selectable text</span>
					</div>
					<article class="ats-resume-sheet">
						<h1>{content.header.full_name || '[Add your full name]'}</h1>
						{#if content.header.headline}
							<p class="mt-1 font-semibold text-indigo-700">{content.header.headline}</p>
						{/if}
						<p class="ats-muted mt-2 text-sm">
							{[
								content.header.email,
								content.header.phone,
								content.header.location,
								content.header.portfolio_url,
								content.header.linkedin_url
							]
								.filter((value): value is string => Boolean(value))
								.join(' · ') || '[Add your contact details]'}
						</p>
						<hr class="ats-rule" />
						{#if content.summary.text}
							<h2>Summary</h2>
							<p>{content.summary.text}</p>
						{/if}
						{#each content.sections as section (section.fact_id ?? section.title)}
							<h2>{section.kind}</h2>
							<p class="font-bold">
								{[section.title, section.organization].filter(Boolean).join(' — ') || section.kind}
							</p>
							<p class="ats-muted text-sm">
								{[periodLabel(section), section.location].filter(Boolean).join(' · ')}
							</p>
							{#if (section.bullets ?? []).length > 0}
								<ul>
									{#each section.bullets ?? [] as bullet}
										<li>{bullet.text}</li>
									{/each}
								</ul>
							{/if}
						{/each}
						{#if content.skills.length > 0}
							<h2>Skills</h2>
							<p>{content.skills.join(', ')}</p>
						{/if}
					</article>
				</section>
			</div>
		{/if}
	{/if}
</main>
