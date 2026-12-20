import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { clientFromEvent } from '#lib/server/go';
import type { MeResponse } from '#lib/types';

export const load: PageServerLoad = async (event) => {
	const token = event.url.searchParams.get('token');
	if (token) {
		throw redirect(303, `/login/verify?token=${encodeURIComponent(token)}`);
	}
	const authError = event.url.searchParams.get('auth_error');
	if (authError) {
		throw redirect(303, `/login?auth_error=${encodeURIComponent(authError)}`);
	}
	if (event.url.searchParams.get('deleted') === '1') {
		throw redirect(303, '/login?deleted=1');
	}
	if (event.locals.user) {
		const client = clientFromEvent(event);
		const me = await client.json<MeResponse>('GET', '/v1/me');
		if (me.ok && me.data?.profile.onboarding_completed_at) {
			throw redirect(303, '/profile');
		}
		throw redirect(303, '/onboarding');
	}
	if (event.url.searchParams.get('auth') === 'ok') {
		throw redirect(303, '/login?auth_error=oauth_failed');
	}
	return {};
};
