import { redirect } from '@sveltejs/kit';
import { clientFromEvent, publicWebOrigin } from '#lib/server/go';
import type { DailyPicksFeed, Preferences } from '#lib/types';
import type { PageServerLoad } from './$types';

export const load: PageServerLoad = async (event) => {
	const client = clientFromEvent(event);
	const [today, yesterday, prefs] = await Promise.all([
		client.json<DailyPicksFeed>('GET', '/v1/me/daily-picks'),
		client.json<DailyPicksFeed>('GET', '/v1/me/daily-picks/yesterday'),
		client.json<Preferences>('GET', '/v1/me/preferences'),
	]);
	if ([today, yesterday, prefs].some((result) => result.status === 401)) {
		throw redirect(303, '/login');
	}
	return {
		today: today.ok && today.data ? today.data : null,
		todayError: today.ok
			? null
			: today.error || 'Could not load today’s Daily Picks. Refresh to try again.',
		yesterday: yesterday.ok && yesterday.data ? yesterday.data : null,
		yesterdayError: yesterday.ok
			? null
			: yesterday.error || 'Could not load yesterday’s Daily Picks.',
		preferences: prefs.ok ? prefs.data : null,
		webOrigin: publicWebOrigin(),
	};
};
