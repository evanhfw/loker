<script lang="ts">
	import { fly } from 'svelte/transition';
	import StatusToast from './StatusToast.svelte';
	import { MOTION, motionDuration } from '#lib/motion';
	import type { CV } from '#lib/types';
	import { formatBytes, MAX_CV_BYTES, validateCvFile } from '#lib/validation';

	let {
		onUploaded,
		disabled = false,
		disabledReason = '',
	}: {
		onUploaded?: (cv: CV) => void | Promise<void>;
		disabled?: boolean;
		disabledReason?: string;
	} = $props();

	let input: HTMLInputElement | undefined = $state();
	let dragActive = $state(false);
	let selectedFile = $state<File | null>(null);
	let error = $state('');
	let uploading = $state(false);

	function selectFile(file: File | null) {
		error = '';
		if (disabled) return;
		if (!file) {
			selectedFile = null;
			return;
		}
		const validation = validateCvFile(file);
		if (validation) {
			selectedFile = null;
			error = validation;
			return;
		}
		selectedFile = file;
	}

	function handleInput(event: Event) {
		const target = event.currentTarget as HTMLInputElement;
		selectFile(target.files?.[0] ?? null);
	}

	function handleDrop(event: DragEvent) {
		event.preventDefault();
		dragActive = false;
		if (disabled || uploading) return;
		selectFile(event.dataTransfer?.files?.[0] ?? null);
	}

	async function upload() {
		if (disabled || uploading) return;
		if (!selectedFile) {
			error = 'Choose a PDF or DOCX file first.';
			return;
		}
		const validation = validateCvFile(selectedFile);
		if (validation) {
			error = validation;
			return;
		}
		uploading = true;
		error = '';
		try {
			const body = new FormData();
			body.append('file', selectedFile, selectedFile.name);
			const response = await fetch('/api/app/cvs/upload', {
				method: 'POST',
				headers: { accept: 'application/json' },
				body,
			});
			const data: unknown = await response.json().catch(() => null);
			if (!response.ok) {
				const message =
					data &&
					typeof data === 'object' &&
					'error' in data &&
					typeof data.error === 'string'
						? data.error
						: 'Could not upload the CV. Try again.';
				error = message;
				return;
			}
			selectedFile = null;
			if (input) input.value = '';
			await onUploaded?.(data as CV);
		} catch {
			error = 'Network error while uploading. Check your connection and try again.';
		} finally {
			uploading = false;
		}
	}
</script>

<div class="space-y-3">
	{#if disabled && disabledReason}
		<p class="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
			{disabledReason}
		</p>
	{/if}
	<div
		role="group"
		aria-label="CV upload drop zone"
		aria-busy={uploading}
		data-drag-active={dragActive}
		class="loker-dropzone rounded-2xl border-2 border-dashed p-5 text-center sm:p-6 {dragActive
			? 'border-indigo-500 bg-indigo-50'
			: 'border-slate-300 bg-white'} {disabled ? 'opacity-60' : ''}"
		ondragover={(event) => {
			event.preventDefault();
			if (!disabled && !uploading) dragActive = true;
		}}
		ondragleave={() => (dragActive = false)}
		ondrop={handleDrop}
	>
		<p class="text-sm font-semibold text-slate-900">Upload your CV</p>
		<p class="mt-1 text-xs text-slate-500">
			PDF or DOCX, up to 2 MB. Text-based files work best.
		</p>
		<div class="mt-4 flex flex-wrap items-center justify-center gap-2">
			<label
				for="cv-file-input"
				class="cursor-pointer rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-800 shadow-sm transition hover:border-indigo-300 hover:bg-slate-50 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-indigo-600 {disabled || uploading
					? 'pointer-events-none opacity-60'
					: ''}"
			>
				Choose file
			</label>
			<input
				bind:this={input}
				id="cv-file-input"
				type="file"
				accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
				class="sr-only"
				disabled={disabled || uploading}
				onchange={handleInput}
			/>
			<span class="text-xs text-slate-500">or drag and drop here</span>
		</div>
		{#if selectedFile}
			<p
				transition:fly={{ y: -4, duration: motionDuration(MOTION.fast) }}
				class="mt-3 truncate text-sm font-medium text-slate-800"
				title={selectedFile.name}
			>
				{selectedFile.name} <span class="font-normal text-slate-500">({formatBytes(selectedFile.size)})</span>
			</p>
		{/if}
	</div>

	<StatusToast message={error} tone="error" />

	<button
		type="button"
		onclick={upload}
		disabled={disabled || uploading || !selectedFile}
		class="inline-flex w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white transition hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
	>
		{uploading ? 'Uploading…' : `Upload and parse CV (max ${formatBytes(MAX_CV_BYTES)})`}
	</button>
</div>
