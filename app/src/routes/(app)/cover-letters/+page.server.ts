import { redirect } from '@sveltejs/kit';
import type { PageServerLoad } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { normalizeCoverLetter } from '#lib/validation';
import type {
	CoverLetter,
	Fact,
	ListResponse,
	MeResponse,
	SavedJob,
} from '#lib/types';

export const load: PageServerLoad = async (event) => {
	const client = clientFromEvent(event);
	const [me, facts, savedJobs, coverLetters] = await Promise.all([
		client.json<MeResponse>('GET', '/v1/me'),
		client.json<ListResponse<Fact>>('GET', '/v1/me/facts?verified=true&limit=100'),
		client.json<ListResponse<SavedJob>>('GET', '/v1/me/saved-jobs?limit=100'),
		client.json<ListResponse<CoverLetter>>('GET', '/v1/me/cover-letters?limit=50'),
	]);
	if ([me, facts, savedJobs, coverLetters].some((result) => result.status === 401)) {
		throw redirect(303, '/login');
	}
	if (!me.ok || !me.data) {
		return {
			loadError: 'We could not load your workspace. Refresh to try again.',
			me: null,
			facts: [] as Fact[],
			savedJobs: [] as SavedJob[],
			coverLetters: [] as CoverLetter[],
		};
	}
	const partialFailure = !facts.ok || !savedJobs.ok || !coverLetters.ok;
	return {
		loadError: partialFailure
			? 'Some cover letter data could not be loaded. Refresh to retry.'
			: null,
		me: me.data,
		facts: facts.ok && facts.data ? facts.data.items : [],
		savedJobs: savedJobs.ok && savedJobs.data ? savedJobs.data.items : [],
		coverLetters:
			coverLetters.ok && coverLetters.data
				? coverLetters.data.items.map(normalizeCoverLetter)
				: [],
	};
};
