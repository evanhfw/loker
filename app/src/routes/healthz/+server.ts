export function GET() {
	return new Response(JSON.stringify({ status: 'ok', service: 'loker-app' }), {
		headers: { 'content-type': 'application/json' },
	});
}
