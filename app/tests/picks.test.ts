import { afterEach, describe, expect, test } from 'bun:test';
import { load as loadPicksPage } from '../src/routes/(app)/picks/+page.server';
import {
	DISMISS_REASONS,
	apiErrorMessage,
	dismissReasonLabel,
	formatEmploymentType,
	formatWorkArrangement,
	pickJobHref,
	pickStatusLabel,
	pickWhyLines,
} from '../src/lib/picks';
import type { DailyPick, DailyPicksFeed } from '../src/lib/types';

const pick: DailyPick = {
	id: '11111111-1111-4111-8111-111111111111',
	job_key: 7,
	pick_date: '2026-12-20',
	rank: 1,
	reason: 'Skills: sql, python; Role: Data Analyst',
	matched_skills: ['sql', 'python'],
	why: {
		skills: ['sql', 'python'],
		role: 'Data Analyst',
		location: 'Jakarta',
		level: 'mid',
	},
	status: 'new',
	dismissed_reason: null,
	job_snapshot: {
		job_key: 7,
		slug: 'data-analyst-7',
		title: 'Data Analyst',
		company: 'Example Co',
		location: 'Jakarta',
		work_arrangement: 'hybrid',
		employment_type: 'full_time',
		salary_display: 'IDR 10,000,000',
		summary: 'Analyze data.',
		skill_tags: ['sql'],
	},
	viewed_at: null,
	dismissed_at: null,
	expires_at: '2026-12-27T01:00:00Z',
	created_at: '2026-12-20T01:00:00Z',
	updated_at: '2026-12-20T01:00:00Z',
};

describe('Daily Picks UI helpers', () => {
	test('formats reasons, status, and explainable why lines without percentages', () => {
		expect(DISMISS_REASONS.map((item) => item.value)).toEqual([
			'not_relevant',
			'wrong_role',
			'wrong_location',
			'wrong_level',
			'other',
		]);
		expect(dismissReasonLabel('wrong_location')).toBe('Location does not work');
		expect(dismissReasonLabel('unknown')).toBe('Not for me');
		expect(pickStatusLabel('new')).toBe('New');
		expect(pickStatusLabel('viewed')).toBe('Read');
		expect(pickStatusLabel('saved')).toBe('Saved');
		expect(pickWhyLines(pick)).toEqual([
			'Matched skills: sql, python',
			'Role: Data Analyst',
			'Location: Jakarta',
			'Level: mid',
		]);
		expect(pickWhyLines(pick).join(' ')).not.toContain('%');
		expect(
			pickWhyLines({
				...pick,
				why: { skills: [] },
				matched_skills: [],
				reason: 'Active role on Loker',
			}),
		).toEqual(['Active role on Loker']);
	});

	test('builds public job links from safe snapshots and formats metadata', () => {
		expect(pickJobHref(pick.job_snapshot, 'https://loker.example.com/')).toBe(
			'https://loker.example.com/jobs/data-analyst-7',
		);
		expect(pickJobHref({ slug: 'role/a?b=1' }, '')).toBe('/jobs/role%2Fa%3Fb%3D1');
		expect(pickJobHref({ title: 'No slug' }, 'https://loker.example.com')).toBe('');
		expect(formatWorkArrangement('remote')).toBe('Remote');
		expect(formatWorkArrangement('hybrid')).toBe('Hybrid');
		expect(formatWorkArrangement('onsite')).toBe('On-site');
		expect(formatEmploymentType('full_time')).toBe('full time');
		expect(apiErrorMessage({ error: 'reason is invalid' }, 'fallback')).toBe(
			'reason is invalid',
		);
		expect(apiErrorMessage(null, 'fallback')).toBe('fallback');
	});
});

describe('Daily Picks page load smoke', () => {
	const originalFetch = globalThis.fetch;
	const originalApi = process.env.GO_API_URL;

	afterEach(() => {
		globalThis.fetch = originalFetch;
		if (originalApi === undefined) delete process.env.GO_API_URL;
		else process.env.GO_API_URL = originalApi;
	});

	test('loads today, yesterday, and preferences through the Go API', async () => {
		process.env.GO_API_URL = 'http://api.test';
		const feed: DailyPicksFeed = {
			pick_date: '2026-12-20',
			timezone: 'Asia/Jakarta',
			items: [pick],
			total: 1,
			unreviewed_count: 1,
			reviewed: false,
		};
		const yesterday: DailyPicksFeed = {
			pick_date: '2026-12-19',
			timezone: 'Asia/Jakarta',
			items: [],
			total: 0,
			unreviewed_count: 0,
			reviewed: true,
		};
		globalThis.fetch = (async (input: RequestInfo | URL) => {
			const url = String(input);
			if (url.endsWith('/v1/me/daily-picks')) {
				return new Response(JSON.stringify(feed), {
					status: 200,
					headers: { 'content-type': 'application/json' },
				});
			}
			if (url.endsWith('/v1/me/daily-picks/yesterday')) {
				return new Response(JSON.stringify(yesterday), {
					status: 200,
					headers: { 'content-type': 'application/json' },
				});
			}
			if (url.endsWith('/v1/me/preferences')) {
				return new Response(
					JSON.stringify({
						user_id: '22222222-2222-4222-8222-222222222222',
						preferred_functions: [],
						role_families: [],
						preferred_location: null,
						work_setups: [],
						preferred_level: null,
						skills: [],
						min_salary: null,
						salary_currency: 'IDR',
						daily_picks_cadence: 'daily',
						version: 1,
						created_at: '2026-12-20T00:00:00Z',
						updated_at: '2026-12-20T00:00:00Z',
					}),
					{ status: 200, headers: { 'content-type': 'application/json' } },
				);
			}
			return new Response(JSON.stringify({ error: 'not found' }), { status: 404 });
		}) as typeof fetch;
		const result = (await loadPicksPage({
			request: new Request('http://app.test/picks', {
				headers: { cookie: 'loker_session=session-token' },
			}),
			cookies: { set() {}, delete() {} },
			url: new URL('http://app.test/picks'),
		} as never)) as {
			today: DailyPicksFeed | null;
			yesterday: DailyPicksFeed | null;
			preferences: { daily_picks_cadence: string } | null;
			todayError: string | null;
		};
		expect(result.today?.items[0].job_key).toBe(7);
		expect(result.today?.unreviewed_count).toBe(1);
		expect(result.yesterday?.total).toBe(0);
		expect(result.preferences?.daily_picks_cadence).toBe('daily');
		expect(result.todayError).toBeNull();
	});

	test('redirects to login when the session expires', async () => {
		process.env.GO_API_URL = 'http://api.test';
		globalThis.fetch = (async () =>
			new Response(JSON.stringify({ error: 'unauthenticated' }), {
				status: 401,
				headers: { 'content-type': 'application/json' },
			})) as typeof fetch;
		let caught: unknown;
		try {
			await loadPicksPage({
				request: new Request('http://app.test/picks'),
				cookies: { set() {}, delete() {} },
				url: new URL('http://app.test/picks'),
			} as never);
		} catch (error) {
			caught = error;
		}
		expect(caught).toMatchObject({ status: 303, location: '/login' });
	});
});
