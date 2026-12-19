import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { clientFromEvent } from '#lib/server/go';
import type { CV, ListResponse, MeResponse, Preferences } from '#lib/types';

export const load: PageServerLoad = async (event) => {
	const client = clientFromEvent(event);
	const [me, prefs, cvs] = await Promise.all([
		client.json<MeResponse>('GET', '/v1/me'),
		client.json<Preferences>('GET', '/v1/me/preferences'),
		client.json<ListResponse<CV>>('GET', '/v1/me/cvs?limit=100'),
	]);
	if ([me, prefs, cvs].some((result) => result.status === 401)) {
		throw redirect(303, '/login');
	}
	if (!me.ok || !me.data) {
		return {
			loadError: 'We could not load your profile. Refresh to try again.',
			me: null,
			preferences: null,
			cvs: [] as CV[],
			welcome: event.url.searchParams.get('welcome') === '1',
		};
	}
	return {
		loadError:
			!prefs.ok || !cvs.ok ? 'Some profile data could not be loaded. Refresh to retry.' : null,
		me: me.data,
		preferences: prefs.ok ? prefs.data : null,
		cvs: cvs.ok && cvs.data ? cvs.data.items : [],
		welcome: event.url.searchParams.get('welcome') === '1',
	};
};
