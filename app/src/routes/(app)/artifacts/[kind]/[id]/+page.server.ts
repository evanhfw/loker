import { redirect } from '@sveltejs/kit';
import { clientFromEvent } from '#lib/server/go';
import type { CoverLetter, TailoredResume } from '#lib/types';
import type { PageServerLoad } from './$types';

const UUID_RE = /^[0-9a-fA-F-]{36}$/;

export const load: PageServerLoad = async (event) => {
	const kind = event.params.kind ?? '';
	const id = event.params.id ?? '';
	const empty = { error: '', kind, resume: null as TailoredResume | null, letter: null as CoverLetter | null };
	if ((kind !== 'resume' && kind !== 'cover') || !UUID_RE.test(id)) {
		return { ...empty, error: 'This artifact link is invalid.' };
	}
	const client = clientFromEvent(event);
	const result =
		kind === 'resume'
			? await client.json<TailoredResume>('GET', `/v1/me/tailored-resumes/${encodeURIComponent(id)}`)
			: await client.json<CoverLetter>('GET', `/v1/me/cover-letters/${encodeURIComponent(id)}`);
	if (result.status === 401) throw redirect(303, '/login');
	if (!result.ok || !result.data) {
		return {
			...empty,
			error:
				result.status === 404
					? 'This artifact could not be found or was removed.'
					: 'Could not load this artifact right now. Refresh to retry.',
		};
	}
	return {
		error: '',
		kind,
		resume: kind === 'resume' ? (result.data as TailoredResume) : null,
		letter: kind === 'cover' ? (result.data as CoverLetter) : null,
	};
};
