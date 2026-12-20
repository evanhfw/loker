<script lang="ts">
	import BankProfileProposalCard from './BankProfileProposalCard.svelte';
	import type {
		BankProfileChatHistory,
		BankProfileChatMessage,
		BankProfileProposal,
		CV,
		EditableFact,
		Fact,
		FactKind,
	} from '#lib/types';
	import { activeChatCvs, editableToPayload, MAX_CVS } from '#lib/validation';

	let {
		open,
		cvs,
		onClose,
		onFactApproved,
	}: {
		open: boolean;
		cvs: CV[];
		onClose: () => void;
		onFactApproved?: (fact: Fact) => void;
	} = $props();

	let scope = $state('profile');
	let messages = $state<BankProfileChatMessage[]>([]);
	let proposals = $state<BankProfileProposal[]>([]);
	let input = $state('');
	let loading = $state(false);
	let sending = $state(false);
	let interrupted = $state(false);
	let question = $state('');
	let error = $state('');
	let actionError = $state('');
	let loadError = $state('');
	let notice = $state('');
	let pendingText = $state('');
	let failedMessage = $state('');
	let busyProposalId = $state('');
	let textarea: HTMLTextAreaElement | undefined = $state();
	let logElement: HTMLDivElement | undefined = $state();
	let loadToken = 0;
	let sendGeneration = 0;
	let activeAbort: AbortController | null = null;

	let scopes = $derived([
		{ value: 'profile', label: 'Profile (all facts)' },
		...activeChatCvs(cvs).map((cv) => ({
			value: cv.id,
			label: `${cv.file_name}${cv.status === 'parsed' ? '' : ' (not parsed yet)'}`,
		})),
	]);

	$effect(() => {
		if (open && !scopes.some((item) => item.value === scope)) {
			scope = 'profile';
		}
	});

	$effect(() => {
		if (!open) return;
		const currentScope = scope;
		void refreshScope(currentScope);
	});

	$effect(() => {
		if (!open) return;
		const timer = setTimeout(() => textarea?.focus(), 0);
		return () => clearTimeout(timer);
	});

	$effect(() => {
		void messages.length;
		void proposals.length;
		void pendingText;
		if (logElement) logElement.scrollTop = logElement.scrollHeight;
	});

	function isRecord(value: unknown): value is Record<string, unknown> {
		return typeof value === 'object' && value !== null && !Array.isArray(value);
	}

	function errorMessage(value: unknown, fallback: string): string {
		if (isRecord(value) && typeof value.error === 'string' && value.error.trim()) {
			return value.error;
		}
		return fallback;
	}

	function isFactKind(value: unknown): value is FactKind {
		return (
			typeof value === 'string' &&
			[
				'experience',
				'education',
				'project',
				'skill',
				'certification',
				'achievement',
				'summary',
			].includes(value)
		);
	}

	function isChatMessage(value: unknown): value is BankProfileChatMessage {
		return (
			isRecord(value) &&
			typeof value.id === 'string' &&
			(value.role === 'user' || value.role === 'assistant') &&
			typeof value.content === 'string' &&
			typeof value.created_at === 'string'
		);
	}

	function isProposal(value: unknown): value is BankProfileProposal {
		return (
			isRecord(value) &&
			typeof value.id === 'string' &&
			typeof value.scope === 'string' &&
			(value.operation === 'edit' || value.operation === 'new') &&
			isFactKind(value.kind) &&
			isRecord(value.proposed) &&
			Array.isArray(value.evidence) &&
			(value.status === 'pending' || value.status === 'approved' || value.status === 'rejected') &&
			typeof value.created_at === 'string' &&
			typeof value.updated_at === 'string'
		);
	}

	function isFact(value: unknown): value is Fact {
		return (
			isRecord(value) &&
			typeof value.id === 'string' &&
			isFactKind(value.kind) &&
			typeof value.version === 'number' &&
			typeof value.verified === 'boolean'
		);
	}

	function parseHistory(value: unknown): BankProfileChatHistory | null {
		if (!isRecord(value) || !Array.isArray(value.messages)) return null;
		const status =
			value.status === 'interrupted' || value.status === 'canceled' ? value.status : 'idle';
		return {
			scope: typeof value.scope === 'string' ? value.scope : 'profile',
			status,
			messages: value.messages.filter(isChatMessage),
		};
	}

	function parseProposalPage(value: unknown): BankProfileProposal[] {
		if (!isRecord(value) || !Array.isArray(value.items)) return [];
		return value.items.filter(isProposal);
	}

	function lastQuestion(items: BankProfileChatMessage[]): string {
		for (let index = items.length - 1; index >= 0; index -= 1) {
			const item = items[index];
			if (item.role === 'assistant' && item.kind === 'question') return item.content;
		}
		return '';
	}

	async function refreshScope(targetScope: string, silent = false) {
		const token = ++loadToken;
		if (!silent) {
			loading = true;
			loadError = '';
			error = '';
			actionError = '';
			notice = '';
			failedMessage = '';
			interrupted = false;
			question = '';
		}
		try {
			const [historyResponse, proposalsResponse] = await Promise.all([
				fetch(`/api/app/bank-profile/chat?scope=${encodeURIComponent(targetScope)}`, {
					headers: { accept: 'application/json' },
				}),
				fetch(
					`/api/app/bank-profile/proposals?status=pending&scope=${encodeURIComponent(targetScope)}`,
					{ headers: { accept: 'application/json' } },
				),
			]);
			const [historyBody, proposalsBody] = await Promise.all([
				historyResponse.json().catch(() => null as unknown),
				proposalsResponse.json().catch(() => null as unknown),
			]);
			if (token !== loadToken) return;
			if (historyResponse.ok) {
				const history = parseHistory(historyBody);
				if (history) {
					messages = history.messages;
					interrupted = history.status === 'interrupted';
					question = interrupted ? lastQuestion(history.messages) : '';
				} else if (!silent) {
					loadError = 'Could not read the conversation history.';
				}
			} else if (!silent) {
				loadError = errorMessage(historyBody, 'Could not load the conversation history.');
			}
			if (proposalsResponse.ok) {
				proposals = parseProposalPage(proposalsBody);
			} else if (!silent) {
				loadError = errorMessage(proposalsBody, 'Could not load pending proposals.');
			}
		} catch {
			if (token === loadToken && !silent) {
				loadError = 'Network error while loading this conversation. Try again.';
			}
		} finally {
			if (token === loadToken) loading = false;
		}
	}

	async function sendMessage(rawText?: string) {
		const text = (rawText ?? input).trim();
		if (!text || sending) return;
		const retrying = rawText !== undefined && rawText === failedMessage;
		if (rawText === undefined) input = '';
		error = '';
		actionError = '';
		notice = '';
		failedMessage = '';
		pendingText = text;
		sending = true;
		const generation = ++sendGeneration;
		const controller = new AbortController();
		activeAbort = controller;
		try {
			const response = await fetch('/api/app/bank-profile/chat', {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify({ scope, message: text, retry: retrying }),
				signal: controller.signal,
			});
			const data: unknown = await response.json().catch(() => null);
			if (generation !== sendGeneration) return;
			if (!response.ok) {
				error = errorMessage(data, 'Could not send your message. Please try again.');
				failedMessage = text;
				return;
			}
			pendingText = '';
			await refreshScope(scope, true);
		} catch (err) {
			if (generation !== sendGeneration) return;
			if (err instanceof DOMException && err.name === 'AbortError') return;
			error = 'Network error while messaging the assistant. Check your connection and retry.';
			failedMessage = text;
		} finally {
			if (generation === sendGeneration) {
				sending = false;
				activeAbort = null;
				pendingText = '';
			}
		}
	}

	async function cancelChat() {
		++sendGeneration;
		activeAbort?.abort();
		activeAbort = null;
		sending = false;
		pendingText = '';
		failedMessage = '';
		error = '';
		actionError = '';
		try {
			const response = await fetch('/api/app/bank-profile/chat/cancel', {
				method: 'POST',
				headers: { 'content-type': 'application/json', accept: 'application/json' },
				body: JSON.stringify({ scope }),
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				error = errorMessage(data, 'Could not cancel the assistant. Please try again.');
				return;
			}
			notice = 'Conversation paused. Start a new request whenever you like.';
			interrupted = false;
			question = '';
			await refreshScope(scope, true);
		} catch {
			error = 'Network error while canceling. Check your connection and try again.';
		}
	}

	async function approveProposal(proposal: BankProfileProposal, edit: EditableFact | null) {
		if (busyProposalId) return;
		busyProposalId = proposal.id;
		actionError = '';
		notice = '';
		const body: Record<string, unknown> = edit ? editableToPayload(edit) : {};
		if (proposal.operation === 'edit' && proposal.target_fact_version !== null) {
			body.version = proposal.target_fact_version;
		}
		try {
			const response = await fetch(
				`/api/app/bank-profile/proposals/${encodeURIComponent(proposal.id)}/approve`,
				{
					method: 'POST',
					headers: { 'content-type': 'application/json', accept: 'application/json' },
					body: JSON.stringify(body),
				},
			);
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				actionError = errorMessage(data, 'Could not approve this fact. Refresh and try again.');
				return;
			}
			proposals = proposals.filter((item) => item.id !== proposal.id);
			notice = 'Fact approved and saved to your profile.';
			const fact = isRecord(data) && isFact(data.fact) ? data.fact : null;
			if (fact) onFactApproved?.(fact);
		} catch {
			actionError = 'Network error while approving this fact. Please try again.';
		} finally {
			busyProposalId = '';
		}
	}

	async function discardProposal(proposal: BankProfileProposal) {
		if (busyProposalId) return;
		busyProposalId = proposal.id;
		actionError = '';
		notice = '';
		try {
			const response = await fetch(
				`/api/app/bank-profile/proposals/${encodeURIComponent(proposal.id)}/reject`,
				{ method: 'POST', headers: { accept: 'application/json' } },
			);
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				actionError = errorMessage(data, 'Could not discard this proposal. Try again.');
				return;
			}
			proposals = proposals.filter((item) => item.id !== proposal.id);
			notice = 'Proposal discarded. Your profile was not changed.';
		} catch {
			actionError = 'Network error while discarding. Check your connection and try again.';
		} finally {
			busyProposalId = '';
		}
	}
</script>

<svelte:window
	onkeydown={(event) => {
		if (open && event.key === 'Escape') {
			event.preventDefault();
			onClose();
		}
	}}
/>

{#if open}
	<div class="fixed inset-0 z-40 flex justify-end">
		<button
			type="button"
			aria-label="Close Refine with AI"
			class="fixed inset-0 bg-slate-900/35"
			onclick={onClose}
		></button>
		<div
			role="dialog"
			aria-modal="true"
			aria-labelledby="bank-profile-chat-title"
			class="relative z-50 flex h-full w-full flex-col border-l border-slate-200 bg-white shadow-2xl sm:w-[384px]"
		>
			<header class="flex items-start justify-between gap-3 border-b border-slate-200 px-4 py-3.5">
				<div>
					<p class="text-[11px] font-semibold uppercase tracking-wide text-indigo-600">Bank Profile</p>
					<h2 id="bank-profile-chat-title" class="text-base font-bold text-slate-900">Refine with AI</h2>
					<p class="mt-0.5 text-xs text-slate-500">Proposes changes only. You approve every edit.</p>
				</div>
				<button
					type="button"
					onclick={onClose}
					aria-label="Close Refine with AI drawer"
					class="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-sm font-semibold text-slate-600 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
				>
					Close
				</button>
			</header>

			<div class="border-b border-slate-200 bg-slate-50 px-4 py-3">
				<label for="bank-profile-chat-scope" class="block text-xs font-semibold text-slate-700">
					Conversation scope
				</label>
				<select
					id="bank-profile-chat-scope"
					bind:value={scope}
					disabled={sending}
					class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60"
				>
					{#each scopes as item (item.value)}
						<option value={item.value}>{item.label}</option>
					{/each}
				</select>
				<p class="mt-1 text-[11px] text-slate-500">
					Separate history per profile or CV ({activeChatCvs(cvs).length}/{MAX_CVS} CV scopes).
				</p>
			</div>

			<div bind:this={logElement} class="flex-1 space-y-4 overflow-y-auto px-4 py-4">
				{#if loading}
					<p role="status" class="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-600">
						Loading conversation…
					</p>
				{/if}
				{#if loadError}
					<p role="alert" class="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
						{loadError}
					</p>
				{/if}

				{#if messages.length === 0 && !pendingText && proposals.length === 0 && !loading}
					<div class="rounded-2xl border border-dashed border-slate-300 bg-slate-50 px-4 py-4 text-sm text-slate-600">
						<p class="font-semibold text-slate-800">Refine a fact or fill a gap</p>
						<p class="mt-1 text-xs leading-relaxed">
							Ask to fix a date or title, replace a placeholder like [X]%, or add a missing fact.
							The assistant only creates proposals with evidence; your approved facts change after
							you approve them.
						</p>
					</div>
				{/if}

				{#if messages.length > 0 || pendingText}
					<ol role="log" aria-live="polite" aria-label="Conversation messages" class="space-y-3">
						{#each messages as message (message.id)}
							<li class={message.role === 'user' ? 'flex justify-end' : 'flex justify-start'}>
								<div
									class="max-w-[92%] rounded-2xl px-3.5 py-2.5 text-sm shadow-sm {message.role === 'user'
										? 'bg-indigo-600 text-white'
										: message.kind === 'question'
											? 'border border-indigo-200 bg-indigo-50 text-indigo-950'
											: 'border border-slate-200 bg-white text-slate-800'}"
								>
									{#if message.role === 'assistant'}
										<p class="mb-1 text-[10px] font-semibold uppercase tracking-wide {message.kind === 'question' ? 'text-indigo-700' : 'text-slate-500'}">
											{message.kind === 'question' ? 'Question from assistant' : 'Assistant'}
										</p>
									{/if}
									<p class="whitespace-pre-wrap break-words">{message.content}</p>
								</div>
							</li>
						{/each}
						{#if pendingText}
							<li class="flex justify-end">
								<div class="max-w-[92%] rounded-2xl bg-indigo-600 px-3.5 py-2.5 text-sm text-white opacity-80 shadow-sm">
									<p class="whitespace-pre-wrap break-words">{pendingText}</p>
									<p class="mt-1 text-[10px] font-medium text-indigo-100">
										{sending ? 'Assistant is thinking…' : 'Sending…'}
									</p>
								</div>
							</li>
						{/if}
					</ol>
				{/if}

				{#if proposals.length > 0}
					<section aria-labelledby="bank-profile-proposals-heading" class="space-y-3">
						<h3 id="bank-profile-proposals-heading" class="text-xs font-semibold uppercase tracking-wide text-slate-600">
							Pending proposals ({proposals.length})
						</h3>
						{#each proposals as proposal (proposal.id)}
							<BankProfileProposalCard
								{proposal}
								busy={busyProposalId === proposal.id}
								onApprove={approveProposal}
								onDiscard={discardProposal}
							/>
						{/each}
					</section>
				{/if}
			</div>

			<div class="space-y-2.5 border-t border-slate-200 bg-white px-4 py-3">
				{#if notice}
					<p role="status" aria-live="polite" class="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
						{notice}
					</p>
				{/if}
				{#if error}
					<div role="alert" class="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
						<p>{error}</p>
						{#if failedMessage}
							<button
								type="button"
								onclick={() => void sendMessage(failedMessage)}
								disabled={sending}
								class="mt-2 rounded-lg border border-red-300 bg-white px-2.5 py-1 text-xs font-semibold text-red-700 transition hover:bg-red-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:opacity-60"
							>
								Retry
							</button>
						{/if}
					</div>
				{/if}
				{#if actionError}
					<p role="alert" class="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
						{actionError}
					</p>
				{/if}
				{#if interrupted && question}
					<p class="rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-medium text-indigo-900">
						The assistant is waiting for your answer. Reply below or cancel this turn.
					</p>
				{/if}

				<form
					class="space-y-2"
					onsubmit={(event) => {
						event.preventDefault();
						void sendMessage();
					}}
				>
					<label for="bank-profile-chat-input" class="sr-only">Message to the Bank Profile assistant</label>
					<textarea
						bind:this={textarea}
						id="bank-profile-chat-input"
						rows="2"
						maxlength="4000"
						bind:value={input}
						disabled={sending}
						placeholder={interrupted ? 'Answer the assistant’s question…' : 'Ask to refine a fact…'}
						onkeydown={(event) => {
							if (event.key === 'Enter' && !event.shiftKey) {
								event.preventDefault();
								void sendMessage();
							}
						}}
						class="w-full resize-none rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:bg-slate-50 disabled:opacity-70"
					></textarea>
					<div class="flex flex-wrap items-center justify-between gap-2">
						<p class="text-[11px] text-slate-500">Enter to send · Shift+Enter for a new line</p>
						<div class="flex items-center gap-2">
							{#if sending || interrupted}
								<button
									type="button"
									onclick={() => void cancelChat()}
									disabled={busyProposalId !== ''}
									class="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:opacity-60"
								>
									Cancel
								</button>
							{/if}
							<button
								type="submit"
								disabled={sending || !input.trim()}
								class="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
							>
								{sending ? 'Thinking…' : interrupted ? 'Answer' : 'Send'}
							</button>
						</div>
					</div>
				</form>
			</div>
		</div>
	</div>
{/if}
