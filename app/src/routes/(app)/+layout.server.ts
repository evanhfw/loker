import { redirect } from '@sveltejs/kit';
import { clientFromEvent } from '#lib/server/go';
import type { DailyPicksFeed } from '#lib/types';
import type { LayoutServerLoad } from './$types';

export const load: LayoutServerLoad = async ({ locals, url, request, cookies }) => {
	if (!locals.user) {
		throw redirect(303, `/login?next=${encodeURIComponent(url.pathname)}`);
	}
	let dailyPicks: DailyPicksFeed | null = null;
	try {
		const client = clientFromEvent({ request, cookies });
		const result = await client.json<DailyPicksFeed>('GET', '/v1/me/daily-picks');
		if (result.ok && result.data) dailyPicks = result.data;
	} catch {
		dailyPicks = null;
	}
	return { user: locals.user, dailyPicks };
};
