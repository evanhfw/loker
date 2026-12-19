import { describe, expect, test } from 'bun:test';
import {
	activeChatCvs,
	bankFieldsToEditable,
	bankProposalBeforeEditable,
	bankProposalToEditable,
	diffEditable,
	editableToPayload,
	hasPlaceholder,
	mapParseError,
	MAX_TARGET_ROLES,
	parseLines,
	parseSkills,
	preferencesDraftToPayload,
	preferencesToDraft,
	proposalToEditable,
	snapshotText,
	stageLabel,
	toLocalDateTimeInput,
	fromLocalDateTimeInput,
	validateCvFile,
	validateEditableFact,
	validatePreferencesDraft,
} from '../src/lib/validation';
import type {
	BankProfileProposal,
	CV,
	FactProposal,
	Preferences,
} from '../src/lib/types';

const proposal: FactProposal = {
	id: '11111111-1111-4111-8111-111111111111',
	source_cv_id: '22222222-2222-4222-8222-222222222222',
	parser_version: 'rules-v1',
	kind: 'experience',
	organization: 'Example Co',
	title: 'Data Analyst',
	location: 'Jakarta',
	start_date: '2024-01-01',
	end_date: null,
	is_current: true,
	bullets: ['Built SQL dashboards'],
	skills: ['SQL'],
	source_snippet: '<script>alert(1)</script> Built SQL dashboards',
	confidence: 0.85,
	status: 'pending',
	fact_bank_item_id: null,
	reviewed_at: null,
	created_at: '2026-12-19T10:00:00Z',
	updated_at: '2026-12-19T10:00:00Z',
};

const preferences: Preferences = {
	user_id: '33333333-3333-4333-8333-333333333333',
	preferred_functions: ['Data Analyst'],
	role_families: [],
	preferred_location: 'Jakarta',
	work_setups: ['remote', 'hybrid'],
	preferred_level: 'mid',
	skills: [],
	min_salary: 10000000,
	salary_currency: 'IDR',
	daily_picks_cadence: 'daily',
	email_reminders: true,
	version: 2,
	created_at: '2026-12-19T10:00:00Z',
	updated_at: '2026-12-19T10:00:00Z',
};

describe('CV file validation', () => {
	test('rejects empty, wrong type, and oversized files', () => {
		expect(validateCvFile({ name: '', size: 10 })).toContain('Choose');
		expect(validateCvFile({ name: 'cv.pdf', size: 0 })).toContain('empty');
		expect(validateCvFile({ name: 'cv.txt', size: 10 })).toContain('PDF and DOCX');
		expect(validateCvFile({ name: 'cv.pdf', size: 2 * 1024 * 1024 + 1 })).toContain('2 MB');
	});
	test('accepts PDF and DOCX files up to 2 MB', () => {
		expect(validateCvFile({ name: 'Ayu_CV.pdf', size: 2 * 1024 * 1024 })).toBeNull();
		expect(validateCvFile({ name: 'Ayu_CV.DOCX', size: 1024 })).toBeNull();
	});
});

describe('fact proposal editing', () => {
	test('detects placeholders without flagging real numbers', () => {
		expect(hasPlaceholder('Improved sales by [X]%')).toBe(true);
		expect(hasPlaceholder('Handled [N] tickets')).toBe(true);
		expect(hasPlaceholder('Saved [number] hours')).toBe(true);
		expect(hasPlaceholder('Improved API latency by 40 percent')).toBe(false);
		expect(hasPlaceholder('<script>alert(1)</script>')).toBe(false);
	});

	test('blocks placeholder and empty approvals but allows edited values', () => {
		const editable = proposalToEditable(proposal);
		expect(validateEditableFact(editable)).toBeNull();
		const placeholder = { ...editable, bullets: ['Improved sales by [X]%'] };
		expect(validateEditableFact(placeholder)).toContain('Replace placeholder');
		const empty = { ...editable, title: '', organization: '', bullets: [], skills: [] };
		expect(validateEditableFact(empty)).toContain('at least one');
		const fixed = { ...placeholder, bullets: ['Improved sales by 35%'] };
		expect(validateEditableFact(fixed)).toBeNull();
	});

	test('builds before/after diffs and approval payload', () => {
		const before = proposalToEditable(proposal);
		const after = { ...before, title: 'Senior Data Analyst', bullets: ['Built SQL dashboards', 'Automated reports'] };
		const diffs = diffEditable(before, after);
		expect(diffs.map((d) => d.label)).toEqual(['Title', 'Bullets']);
		expect(diffs[0].before).toBe('Data Analyst');
		expect(diffs[0].after).toBe('Senior Data Analyst');
		const payload = editableToPayload(after);
		expect(payload.title).toBe('Senior Data Analyst');
		expect(payload.organization).toBe('Example Co');
		expect((payload.bullets as string[]).length).toBe(2);
		expect(parseLines(' one \n\n two ')).toEqual(['one', 'two']);
		expect(parseSkills('SQL, Python , ')).toEqual(['SQL', 'Python']);
	});

	test('maps parse error codes to safe friendly text', () => {
		expect(mapParseError('empty_document')).toContain('scanned');
		expect(mapParseError('unknown_code')).toContain("couldn't parse");
		expect(mapParseError(null)).toContain("couldn't parse");
	});
});

const bankProposal: BankProfileProposal = {
	id: '44444444-4444-4444-8444-444444444444',
	thread_id: '55555555-5555-4555-8555-555555555555',
	scope: 'profile',
	operation: 'edit',
	target_fact_id: '66666666-6666-4666-8666-666666666666',
	target_fact_version: 2,
	kind: 'experience',
	before: {
		kind: 'experience',
		organization: 'Example Co',
		title: 'Data Analyst',
		location: 'Jakarta',
		start_date: '2024-01-01',
		end_date: null,
		is_current: true,
		bullets: ['Built SQL dashboards'],
		skills: ['SQL'],
	},
	proposed: {
		kind: 'experience',
		organization: 'Example Co',
		title: 'Senior Data Analyst',
		location: 'Jakarta',
		start_date: '2024-01-01',
		end_date: null,
		is_current: true,
		bullets: ['Built SQL dashboards'],
		skills: ['SQL'],
	},
	evidence: [
		{ source: 'user_message', quote: 'Senior Data Analyst', fact_id: null },
		{ source: 'approved_fact', quote: 'Data Analyst', fact_id: '66666666-6666-4666-8666-666666666666' },
	],
	rationale: 'Requested by user.',
	status: 'pending',
	fact_bank_item_id: null,
	reviewed_at: null,
	created_at: '2026-12-20T10:00:00Z',
	updated_at: '2026-12-20T10:00:00Z',
};

function makeCv(index: number, overrides: Partial<CV> = {}): CV {
	return {
		id: `${String(index).padStart(8, '0')}-1111-4111-8111-111111111111`,
		file_name: `cv-${index}.pdf`,
		role_tag: null,
		mime_type: 'application/pdf',
		size_bytes: 1024,
		sha256: null,
		r2_object_key: null,
		status: 'parsed',
		parse_error: null,
		include_in_ai_memory: true,
		uploaded_at: '2026-12-20T10:00:00Z',
		parsed_at: null,
		deleted_at: null,
		version: 1,
		created_at: '2026-12-20T10:00:00Z',
		updated_at: '2026-12-20T10:00:00Z',
		...overrides,
	};
}

describe('Bank Profile AI diff cards', () => {
	test('converts before/proposed facts into editable diff payloads', () => {
		const before = bankProposalBeforeEditable(bankProposal);
		expect(before?.title).toBe('Data Analyst');
		const proposed = bankProposalToEditable(bankProposal);
		expect(proposed.title).toBe('Senior Data Analyst');
		const diffs = diffEditable(before!, proposed);
		expect(diffs.map((diff) => diff.label)).toEqual(['Title']);
		expect(diffs[0].before).toBe('Data Analyst');
		expect(diffs[0].after).toBe('Senior Data Analyst');
		expect(bankFieldsToEditable(bankProposal.before!).skills).toEqual(['SQL']);
		const payload = editableToPayload({ ...proposed, title: ' Lead Data Analyst ' });
		expect(payload.title).toBe('Lead Data Analyst');
		expect(validateEditableFact(proposed)).toBeNull();
	});

	test('caps chat scopes to five active CVs and excludes deleted ones', () => {
		const cvs = [
			makeCv(1),
			makeCv(2, { deleted_at: '2026-12-20T11:00:00Z', status: 'deleted' }),
			makeCv(3),
			makeCv(4),
			makeCv(5),
			makeCv(6),
			makeCv(7),
		];
		const scoped = activeChatCvs(cvs);
		expect(scoped).toHaveLength(5);
		expect(scoped.map((cv) => cv.id)).toEqual([
			makeCv(1).id,
			makeCv(3).id,
			makeCv(4).id,
			makeCv(5).id,
			makeCv(6).id,
		]);
	});
});

describe('preferences form', () => {
	test('round-trips existing preferences into a draft', () => {
		const draft = preferencesToDraft(preferences);
		expect(draft.targetRoles.length).toBe(MAX_TARGET_ROLES);
		expect(draft.targetRoles[0]).toBe('Data Analyst');
		expect(draft.workModes).toEqual(['remote', 'hybrid']);
		expect(draft.dailyPicks).toBe(true);
		expect(draft.emailReminders).toBe(true);
		expect(draft.level).toBe('mid');
		expect(draft.minSalary).toBe('10000000');
		expect(validatePreferencesDraft(draft)).toBeNull();
	});

	test('caps target roles at three and maps daily picks toggle', () => {
		const draft = preferencesToDraft(preferences);
		draft.targetRoles = ['Role A', 'Role B', 'Role C'];
		draft.dailyPicks = false;
		draft.minSalary = '15000000';
		const payload = preferencesDraftToPayload(draft, 2);
		expect(payload.preferred_functions).toEqual(['Role A', 'Role B', 'Role C']);
		expect(payload.daily_picks_cadence).toBe('off');
		expect(payload.email_reminders).toBe(true);
		expect(payload.min_salary).toBe(15000000);
		expect(payload.version).toBe(2);
	});

	test('rejects invalid salary, currency, and too many roles', () => {
		const draft = preferencesToDraft(preferences);
		expect(validatePreferencesDraft({ ...draft, minSalary: '-1' })).toContain('Minimum salary');
		expect(validatePreferencesDraft({ ...draft, minSalary: '1.5' })).toContain('Minimum salary');
		expect(validatePreferencesDraft({ ...draft, currency: 'RUPIAH' })).toContain('Currency');
		expect(
			validatePreferencesDraft({ ...draft, targetRoles: ['A', 'B', 'C', 'D'] }),
		).toContain('at most 3');
	});
});


describe('tracker helpers', () => {
	test('maps application stages and snapshot values safely', () => {
		expect(stageLabel('resume_ready')).toBe('Resume ready');
		expect(stageLabel('withdrawn')).toBe('Withdrawn');
		expect(stageLabel(null)).toBe('Unknown');
		const snapshot = { title: ' Data Analyst ', company: 'Flip', salary: 10 };
		expect(snapshotText(snapshot, 'title')).toBe('Data Analyst');
		expect(snapshotText(snapshot, 'company')).toBe('Flip');
		expect(snapshotText(snapshot, 'salary')).toBe('');
		expect(snapshotText(null, 'title')).toBe('');
	});

	test('round-trips follow-up datetime-local values', () => {
		expect(fromLocalDateTimeInput('')).toBeNull();
		expect(fromLocalDateTimeInput('not-a-date')).toBeNull();
		const local = '2026-12-25T09:00';
		const iso = fromLocalDateTimeInput(local);
		expect(iso).toBe(new Date(local).toISOString());
		expect(toLocalDateTimeInput(iso)).toBe(local);
		expect(toLocalDateTimeInput(null)).toBe('');
	});
});
