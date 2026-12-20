import type { RequestHandler } from './$types';
import { clientFromEvent, publicAppOrigin } from '#lib/server/go';

export const GET: RequestHandler = async (event) => {
	const client = clientFromEvent(event);
	const redirectUri = encodeURIComponent(publicAppOrigin(event.url.origin));
	try {
		const response = await client.request(
			'GET',
			`/v1/auth/google/start?redirect_uri=${redirectUri}`,
			{ redirect: 'manual' },
		);
		const location = response.headers.get('location');
		if (response.status >= 300 && response.status < 400 && location) {
			return new Response(null, {
				status: 302,
				headers: { location, 'cache-control': 'no-store' },
			});
		}
	} catch {
		// fall through to friendly login error state
	}
	return new Response(null, {
		status: 302,
		headers: { location: '/login?auth_error=oauth_failed', 'cache-control': 'no-store' },
	});
};
