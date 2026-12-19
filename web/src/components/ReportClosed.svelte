<script lang="ts">
  interface Props {
    slug: string;
    reported?: boolean;
    reportError?: boolean;
  }

  let { slug, reported = false, reportError = false }: Props = $props();

  type ReportState = 'idle' | 'submitting' | 'success' | 'error';
  let state = $state<ReportState>(reported ? 'success' : reportError ? 'error' : 'idle');
  let message = $state(reportError ? 'Could not send report. Try again.' : '');

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (state === 'submitting' || state === 'success') return;
    state = 'submitting';
    message = '';
    try {
      const response = await fetch(`/api/jobs/${encodeURIComponent(slug)}/report`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', accept: 'application/json' },
        body: JSON.stringify({ reason: 'closed' }),
      });
      const data: unknown = await response.json().catch(() => null);
      if (response.ok) {
        state = 'success';
        message = "Thanks — we'll re-check this listing.";
        return;
      }
      state = 'error';
      const apiError =
        data && typeof data === 'object' && 'error' in data && typeof data.error === 'string'
          ? data.error
          : '';
      message = apiError || 'Could not send report. Try again.';
    } catch {
      state = 'error';
      message = 'Could not send report. Try again.';
    }
  }
</script>

<div class="border-t border-[#F1F5F9] pt-3">
  <form
    method="post"
    action={`/api/jobs/${encodeURIComponent(slug)}/report`}
    onsubmit={handleSubmit}
    class="flex flex-wrap items-center justify-between gap-2 text-xs text-[#64748B]"
  >
    <span>Listing no longer open?</span>
    <button
      type="submit"
      disabled={state === 'submitting' || state === 'success'}
      class="inline-flex items-center gap-1 rounded-md px-1.5 py-1 font-medium text-[#64748B] transition hover:text-[#0F172A] disabled:cursor-default disabled:text-[#64748B]"
    >
      {state === 'submitting' ? 'Reporting…' : state === 'success' ? 'Reported' : 'Report closed'}
    </button>
  </form>
  {#if state === 'success'}
    <p role="status" class="mt-2 text-xs font-medium text-[#065F46]">
      {message || "Thanks — we'll re-check this listing."}
    </p>
  {/if}
  {#if state === 'error'}
    <p role="alert" class="mt-2 text-xs font-medium text-[#92400E]">
      {message || 'Could not send report. Try again.'}
    </p>
  {/if}
</div>
