<script lang="ts">
	import '../app.css';
	import favicon from '#lib/assets/favicon.svg';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
	<title>Loker — App</title>
	<meta name="description" content="Loker authenticated workspace: CV bank, Resume Studio, Daily Picks." />
</svelte:head>

{@render children()}
