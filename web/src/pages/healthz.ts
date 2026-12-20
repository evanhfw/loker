import type { APIRoute } from 'astro';

export const GET: APIRoute = () =>
	new Response(JSON.stringify({ status: 'ok', service: 'loker-web' }), {
		headers: { 'content-type': 'application/json' },
	});
