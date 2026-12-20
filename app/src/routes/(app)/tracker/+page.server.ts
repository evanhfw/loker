import { redirect } from '@sveltejs/kit';
import { clientFromEvent } from '#lib/server/go';
import type {
	Application,
	ApplicationEvent,
	ListResponse,
	Preferences,
	SavedJob,
} from '#lib/types';
import type { PageServerLoad } from './$types';

function safeWebOrigin(raw: string | undefined): string | null {
	const value = (raw ?? '').trim().replace(/\/+$/, '');
	if (!value) return null;
	try {
		const url = new URL(value);
		return url.protocol === 'http:' || url.protocol === 'https:' ? value : null;
	} catch {
		return null;
	}
}

export const load: PageServerLoad = async (event) => {
	const client = clientFromEvent(event);
	const [saved, apps, prefs] = await Promise.all([
		client.json<ListResponse<SavedJob>>('GET', '/v1/me/saved-jobs?limit=100'),
		client.json<ListResponse<Application>>('GET', '/v1/me/applications?limit=100'),
		client.json<Preferences>('GET', '/v1/me/preferences'),
	]);
	if ([saved, apps, prefs].some((result) => result.status === 401)) {
		throw redirect(303, '/login');
	}

	const errors: string[] = [];
	if (!saved.ok) errors.push('saved jobs');
	if (!apps.ok) errors.push('applications');
	if (!prefs.ok) errors.push('preferences');
	const applicationItems =
		apps.ok && apps.data && Array.isArray(apps.data.items) ? apps.data.items : [];
	const eventResults = await Promise.all(
		applicationItems.map((app) =>
			client.json<ListResponse<ApplicationEvent>>(
				'GET',
				`/v1/me/applications/${encodeURIComponent(app.id)}/events?limit=100`,
			),
		),
	);
	const events: Record<string, ApplicationEvent[]> = {};
	applicationItems.forEach((app, index) => {
		const result = eventResults[index];
		events[app.id] = result?.ok && result.data ? result.data.items : [];
	});

	const webOrigin = safeWebOrigin(process.env.PUBLIC_WEB_ORIGIN);
	return {
		loadError: errors.length
			? `Some tracker data could not be loaded (${errors.join(', ')}). Refresh to retry.`
			: null,
		savedJobs: saved.ok && saved.data ? saved.data.items : [],
		applications: applicationItems,
		events,
		preferences: prefs.ok ? prefs.data : null,
		savedNotice: event.url.searchParams.get('saved') === '1',
		jobsHref: webOrigin ? `${webOrigin}/jobs` : null,
	};
};
