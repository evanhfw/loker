import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';

const AUTH_ERRORS: Record<string, string> = {
	cancelled: 'Google sign-in was cancelled.',
	oauth_failed: 'Google sign-in failed. Please try again or use a magic link.',
};

export const load: PageServerLoad = async ({ locals, url }) => {
	if (locals.user) {
		throw redirect(303, '/');
	}
	const code = url.searchParams.get('auth_error') ?? '';
	const error =
		code && code !== 'cancelled'
			? (AUTH_ERRORS[code] ?? AUTH_ERRORS.oauth_failed)
			: code === 'cancelled'
				? AUTH_ERRORS.cancelled
				: '';
	const deleted = url.searchParams.get('deleted') === '1';
	return {
		authError: error,
		accountDeleted: deleted,
		googleHref: '/api/app/auth/google/start',
	};
};
