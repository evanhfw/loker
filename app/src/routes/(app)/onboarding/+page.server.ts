import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { clientFromEvent } from '#lib/server/go';
import type { CV, FactProposal, ListResponse, MeResponse, Preferences } from '#lib/types';

export const load: PageServerLoad = async (event) => {
	const client = clientFromEvent(event);
	const [me, prefs, cvs, proposals] = await Promise.all([
		client.json<MeResponse>('GET', '/v1/me'),
		client.json<Preferences>('GET', '/v1/me/preferences'),
		client.json<ListResponse<CV>>('GET', '/v1/me/cvs?limit=100'),
		client.json<ListResponse<FactProposal>>('GET', '/v1/me/fact-proposals?status=pending&limit=100'),
	]);
	if ([me, prefs, cvs, proposals].some((result) => result.status === 401)) {
		throw redirect(303, '/login');
	}
	if (!me.ok || !me.data) {
		return {
			loadError: 'We could not load your profile. Refresh to try again.',
			me: null,
			preferences: null,
			cvs: [] as CV[],
			proposals: [] as FactProposal[],
		};
	}
	const partialFailure = !prefs.ok || !cvs.ok || !proposals.ok;
	return {
		loadError: partialFailure
			? 'Some onboarding data could not be loaded. Refresh to retry.'
			: null,
		me: me.data,
		preferences: prefs.ok ? prefs.data : null,
		cvs: cvs.ok && cvs.data ? cvs.data.items : [],
		proposals: proposals.ok && proposals.data ? proposals.data.items : [],
	};
};
