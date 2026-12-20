import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { clientFromEvent } from '#lib/server/go';
import type { User } from '#lib/types';

export const load: PageServerLoad = async (event) => {
	const token = event.url.searchParams.get('token')?.trim() ?? '';
	if (!token) {
		return {
			error: 'This sign-in link is missing a token. Request a new magic link.',
		};
	}
	const client = clientFromEvent(event);
	const result = await client.json<{ user: User }>('POST', '/v1/auth/magic-link/verify', {
		body: { token },
		csrf: true,
	});
	if (result.ok) {
		throw redirect(303, '/');
	}
	const error =
		result.status === 400
			? 'This sign-in link is invalid or has expired. Request a new one.'
			: result.status === 429
				? 'Too many attempts. Please wait and try again.'
				: 'Sign-in is temporarily unavailable. Please try again.';
	return { error };
};
