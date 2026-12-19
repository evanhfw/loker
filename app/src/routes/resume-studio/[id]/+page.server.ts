import { error } from '@sveltejs/kit';
import { fetchUpstreamJSON } from '../../../lib/server/loker-api';
import type { Fact, TailoredResume } from '../../../lib/studio';
import type { PageServerLoad } from './$types';

function listField<T>(value: unknown, key: string): T[] {
	if (!value || typeof value !== 'object' || Array.isArray(value)) return [];
	const record = value as Record<string, unknown>;
	const list = record[key];
	return Array.isArray(list) ? (list as T[]) : [];
}

export const load: PageServerLoad = async (event) => {
	const id = encodeURIComponent(event.params.id);
	const [resumeResult, factsResult] = await Promise.all([
		fetchUpstreamJSON(event, `/v1/me/tailored-resumes/${id}`),
		fetchUpstreamJSON(event, '/v1/me/facts?verified=true&limit=100')
	]);
	if (resumeResult.status === 401) {
		return { authRequired: true, resume: null as TailoredResume | null, facts: [] as Fact[] };
	}
	if (resumeResult.status === 404) {
		throw error(404, 'Resume not found');
	}
	if (resumeResult.status !== 200) {
		throw error(502, resumeResult.error ?? 'Could not load tailored resume');
	}
	const facts = factsResult.status === 200 ? listField<Fact>(factsResult.data, 'items') : [];
	return {
		authRequired: false,
		resume: resumeResult.data as TailoredResume,
		facts
	};
};
