import type { RequestHandler } from './$types';
import { clientFromEvent, userFacingError } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Enter a valid email address.' }, 400);
	}
	const email =
		body && typeof body === 'object' && 'email' in body && typeof body.email === 'string'
			? body.email.trim()
			: '';
	if (!email || email.length > 254) {
		return jsonResponse({ error: 'Enter a valid email address.' }, 400);
	}
	const client = clientFromEvent(event);
	const result = await client.json<{ message: string }>('POST', '/v1/auth/magic-link', {
		body: { email },
		csrf: true,
	});
	if (!result.ok) {
		const message =
			result.status === 503 || result.status === 502
				? 'Sign-in is temporarily unavailable. Please try again.'
				: userFacingError(result.status, { error: result.error });
		return jsonResponse({ error: message }, result.status);
	}
	return jsonResponse(
		{ message: 'If that email can sign in, a magic link has been sent.' },
		202,
	);
};
