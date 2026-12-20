import { fetchUpstreamJSON } from '../../lib/server/loker-api';
import type { PublicJob, TailoredResume } from '../../lib/studio';
import type { PageServerLoad } from './$types';

function recordField(value: unknown, key: string): unknown {
	if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
	const record = value as Record<string, unknown>;
	return record[key];
}

function listField<T>(value: unknown, key: string): T[] {
	const list = recordField(value, key);
	return Array.isArray(list) ? (list as T[]) : [];
}

function numberField(value: unknown, key: string): number {
	const field = recordField(value, key);
	return typeof field === 'number' ? field : 0;
}

export const load: PageServerLoad = async (event) => {
	const [resumes, facts, jobs] = await Promise.all([
		fetchUpstreamJSON(event, '/v1/me/tailored-resumes?limit=20'),
		fetchUpstreamJSON(event, '/v1/me/facts?verified=true&limit=100'),
		fetchUpstreamJSON(event, '/v1/jobs?limit=100')
	]);
	const authRequired = facts.status === 401 || resumes.status === 401;
	const jobList: PublicJob[] = jobs.status === 200 ? listField<PublicJob>(jobs.data, 'jobs') : [];
	const resumeList: TailoredResume[] =
		resumes.status === 200 ? listField<TailoredResume>(resumes.data, 'items') : [];
	const factsCount = facts.status === 200 ? numberField(facts.data, 'total') : 0;
	return {
		authRequired,
		resumes: resumeList,
		factsCount,
		jobs: jobList,
		loadError:
			!authRequired && (resumes.status !== 200 || facts.status !== 200)
				? (resumes.error ?? facts.error ?? 'Could not load Resume Studio')
				: null
	};
};
