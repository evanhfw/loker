<script lang="ts">
  let clicks = $state(0);
</script>

<section class="relative overflow-hidden px-6 py-24">
  <div
    class="pointer-events-none absolute -top-32 right-0 h-80 w-80 rounded-full bg-indigo-200/60 blur-3xl"
    aria-hidden="true"
  ></div>
  <div class="relative mx-auto max-w-3xl">
    <p class="mb-4 text-sm font-semibold tracking-wide text-indigo-600 uppercase">
      Astro · Svelte 5 · Tailwind v4 · Bun
    </p>
    <h1 class="text-4xl font-bold tracking-tight text-slate-900 sm:text-6xl">
      Find work that fits.
      <span class="text-indigo-600">Prepare the application.</span>
    </h1>
    <p class="mt-6 max-w-2xl text-lg leading-8 text-slate-600">
      Loker is the job-seeking workspace: curated jobs, a CV bank, AI-assisted tailoring, and
      application prep.
    </p>
    <div class="mt-8 flex flex-wrap items-center gap-4">
      <a
        href="/jobs"
        class="rounded-xl bg-indigo-600 px-5 py-3 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700"
      >
        Browse jobs
      </a>
      <button
        type="button"
        class="rounded-xl border border-slate-200 bg-white px-5 py-3 text-sm font-semibold text-slate-700 transition hover:border-indigo-200 hover:text-indigo-700"
        onclick={() => (clicks += 1)}
      >
        Svelte island works{clicks > 0 ? ` · ${clicks}` : ''}
      </button>
    </div>
  </div>
</section>
