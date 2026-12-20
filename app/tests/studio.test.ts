import { describe, expect, test } from 'bun:test';
import {
	bulletPath,
	cloneContent,
	factCheckLabel,
	pathSeverity,
	periodLabel,
	resumeStatusLabel
} from '../src/lib/studio';

describe('Resume Studio review helpers', () => {
	test('maps fact-check findings to bullet paths and severities', () => {
		const factCheck = {
			status: 'blocked' as const,
			counts: { red: 1, yellow: 1 },
			findings: [
				{
					severity: 'red' as const,
					code: 'unsupported_metric',
					message: 'unsupported number',
					path: 'sections[0].bullets[1].text'
				},
				{
					severity: 'yellow' as const,
					code: 'missing_field',
					message: 'phone missing',
					path: 'header.phone'
				}
			]
		};
		expect(bulletPath(0, 1)).toBe('sections[0].bullets[1]');
		expect(pathSeverity(factCheck, 'sections[0].bullets[1]')).toBe('red');
		expect(pathSeverity(factCheck, 'sections[0].bullets[0]')).toBe('ok');
		expect(pathSeverity(factCheck, 'header')).toBe('yellow');
	});

	test('clones content safely and fills missing summary/skills', () => {
		const original = {
			header: { full_name: 'Nadia' },
			sections: [],
			skills: ['SQL']
		} as unknown as Parameters<typeof cloneContent>[0];
		const copy = cloneContent(original);
		copy.header.full_name = 'Changed';
		copy.skills.push('Python');
		expect((original as { header: { full_name: string } }).header.full_name).toBe('Nadia');
		expect(copy.summary).toEqual({ text: '', fact_ids: [] });
		expect(copy.skills).toEqual(['SQL', 'Python']);
	});

	test('formats period labels and user-facing statuses', () => {
		expect(
			periodLabel({ kind: 'experience', fact_id: 'f1', start_date: '2023-01-01', end_date: null, is_current: true })
		).toBe('2023-01 – Present');
		expect(resumeStatusLabel('approved')).toContain('Approved');
		expect(factCheckLabel('blocked')).toContain('Blocked');
	});
});
