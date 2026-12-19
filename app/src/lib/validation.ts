import type {
	ApplicationStage,
	BankProfileFactFields,
	BankProfileProposal,
	CoverLetter,
	CoverLetterFactCheck,
	CV,
	EditableFact,
	FactProposal,
	Preferences,
	PreferencesDraft,
	WorkSetup,
	PreferredLevel,
} from './types';

export const MAX_CV_BYTES = 2 * 1024 * 1024;
export const MAX_CVS = 5;
export const MAX_TARGET_ROLES = 3;

const PDF_MIME = 'application/pdf';
const DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const PLACEHOLDER_RE = /\[\s*(?:x+|n+|number|metric)\s*\]/i;
const WORK_MODES: WorkSetup[] = ['remote', 'hybrid', 'onsite'];
const LEVELS: PreferredLevel[] = ['internship', 'entry', 'mid', 'senior', 'lead'];

export function normalizeCoverLetter(letter: CoverLetter): CoverLetter {
	const raw = (letter.fact_check ?? {}) as Partial<CoverLetterFactCheck>;
	const factCheck: CoverLetterFactCheck = {
		ok: Boolean(raw.ok),
		checked_facts: typeof raw.checked_facts === 'number' ? raw.checked_facts : 0,
		flagged_claims: Array.isArray(raw.flagged_claims) ? raw.flagged_claims : [],
		claims: Array.isArray(raw.claims) ? raw.claims : [],
	};
	return {
		...letter,
		claims: Array.isArray(letter.claims) ? letter.claims : [],
		fact_check: factCheck,
	};
}

export function validateCvFile(file: { name: string; size: number }): string | null {
	if (!file || !file.name.trim()) return 'Choose a PDF or DOCX file.';
	if (file.size <= 0) return 'File is empty. Choose a non-empty PDF or DOCX file.';
	if (file.size > MAX_CV_BYTES) return 'File must be 2 MB or smaller.';
	const name = file.name.trim().toLowerCase();
	if (!name.endsWith('.pdf') && !name.endsWith('.docx')) {
		return 'Only PDF and DOCX files are supported.';
	}
	return null;
}

export function mimeForFileName(name: string): string | null {
	const lower = name.trim().toLowerCase();
	if (lower.endsWith('.pdf')) return PDF_MIME;
	if (lower.endsWith('.docx')) return DOCX_MIME;
	return null;
}

export function hasPlaceholder(text: string): boolean {
	return PLACEHOLDER_RE.test(text);
}

export function proposalToEditable(proposal: FactProposal): EditableFact {
	return {
		kind: proposal.kind,
		organization: proposal.organization ?? '',
		title: proposal.title ?? '',
		location: proposal.location ?? '',
		start_date: proposal.start_date ?? '',
		end_date: proposal.end_date ?? '',
		is_current: proposal.is_current,
		bullets: [...proposal.bullets],
		skills: [...proposal.skills],
	};
}

export function bankFieldsToEditable(fields: BankProfileFactFields): EditableFact {
	return {
		kind: fields.kind,
		organization: fields.organization ?? '',
		title: fields.title ?? '',
		location: fields.location ?? '',
		start_date: fields.start_date ?? '',
		end_date: fields.end_date ?? '',
		is_current: fields.is_current,
		bullets: [...fields.bullets],
		skills: [...fields.skills],
	};
}

export function bankProposalToEditable(proposal: BankProfileProposal): EditableFact {
	return bankFieldsToEditable(proposal.proposed);
}

export function bankProposalBeforeEditable(proposal: BankProfileProposal): EditableFact | null {
	return proposal.before ? bankFieldsToEditable(proposal.before) : null;
}

export function activeChatCvs(cvs: CV[]): CV[] {
	return cvs
		.filter((cv) => !cv.deleted_at && cv.status !== 'deleted')
		.slice(0, MAX_CVS);
}

export function parseLines(text: string): string[] {
	return text
		.split(/\r?\n/)
		.map((line) => line.trim())
		.filter((line) => line.length > 0);
}

export function parseSkills(text: string): string[] {
	return text
		.split(',')
		.map((item) => item.trim())
		.filter((item) => item.length > 0);
}

export function editableToLines(edit: EditableFact): string {
	return edit.bullets.join('\n');
}

export function editableToSkills(edit: EditableFact): string {
	return edit.skills.join(', ');
}

export function editableToPayload(edit: EditableFact): Record<string, unknown> {
	return {
		kind: edit.kind,
		organization: edit.organization.trim() || null,
		title: edit.title.trim() || null,
		location: edit.location.trim() || null,
		start_date: edit.start_date.trim() || null,
		end_date: edit.end_date.trim() || null,
		is_current: edit.is_current,
		bullets: edit.bullets.map((b) => b.trim()).filter(Boolean),
		skills: edit.skills.map((s) => s.trim()).filter(Boolean),
	};
}

export function validateEditableFact(edit: EditableFact): string | null {
	const strings = [
		edit.organization,
		edit.title,
		edit.location,
		...edit.bullets,
		...edit.skills,
	];
	if (strings.some((value) => hasPlaceholder(value))) {
		return 'Replace placeholder values like [X]% before approving.';
	}
	const hasContent =
		edit.title.trim().length > 0 ||
		edit.organization.trim().length > 0 ||
		edit.bullets.some((b) => b.trim().length > 0) ||
		edit.skills.some((s) => s.trim().length > 0);
	if (!hasContent) return 'Add at least one title, organization, bullet, or skill before approving.';
	if (edit.is_current && edit.end_date.trim()) return 'Current roles cannot have an end date.';
	if (edit.start_date.trim() && !/^\d{4}-\d{2}-\d{2}$/.test(edit.start_date.trim())) {
		return 'Start date must be YYYY-MM-DD.';
	}
	if (edit.end_date.trim() && !/^\d{4}-\d{2}-\d{2}$/.test(edit.end_date.trim())) {
		return 'End date must be YYYY-MM-DD.';
	}
	return null;
}

export interface FieldDiff {
	label: string;
	before: string;
	after: string;
}

function displayList(values: string[]): string {
	return values.map((value) => value.trim()).filter(Boolean).join(' · ');
}

export function diffEditable(before: EditableFact, after: EditableFact): FieldDiff[] {
	const rows: FieldDiff[] = [];
	const compare = (label: string, oldValue: string, newValue: string) => {
		if (oldValue.trim() !== newValue.trim()) {
			rows.push({ label, before: oldValue || '—', after: newValue || '—' });
		}
	};
	compare('Title', before.title, after.title);
	compare('Organization', before.organization, after.organization);
	compare('Location', before.location, after.location);
	compare('Start date', before.start_date, after.start_date);
	compare('End date', before.end_date, after.end_date);
	compare(
		'Current role',
		before.is_current ? 'Yes' : 'No',
		after.is_current ? 'Yes' : 'No',
	);
	compare('Bullets', displayList(before.bullets), displayList(after.bullets));
	compare('Skills', displayList(before.skills), displayList(after.skills));
	return rows;
}

export function editablesEqual(a: EditableFact, b: EditableFact): boolean {
	return JSON.stringify(editableToPayload(a)) === JSON.stringify(editableToPayload(b));
}

export function preferencesToDraft(prefs: Preferences): PreferencesDraft {
	const roles = [...prefs.preferred_functions].slice(0, MAX_TARGET_ROLES);
	while (roles.length < MAX_TARGET_ROLES) roles.push('');
	return {
		targetRoles: roles,
		workModes: prefs.work_setups.filter((mode) => WORK_MODES.includes(mode)),
		location: prefs.preferred_location ?? '',
		minSalary: prefs.min_salary === null ? '' : String(prefs.min_salary),
		currency: prefs.salary_currency || 'IDR',
		dailyPicks: prefs.daily_picks_cadence === 'daily',
		emailReminders: Boolean(prefs.email_reminders),
		level: prefs.preferred_level ?? '',
	};
}

export function validatePreferencesDraft(draft: PreferencesDraft): string | null {
	const roles = draft.targetRoles.map((role) => role.trim()).filter(Boolean);
	if (roles.length > MAX_TARGET_ROLES) return `Add at most ${MAX_TARGET_ROLES} target roles.`;
	if (roles.some((role) => role.length > 80)) return 'Each target role must be 80 characters or fewer.';
	if (draft.workModes.some((mode) => !WORK_MODES.includes(mode))) {
		return 'Choose a supported work mode.';
	}
	if (draft.location.trim().length > 120) return 'Location must be 120 characters or fewer.';
	if (draft.minSalary.trim()) {
		const value = Number(draft.minSalary);
		if (!Number.isFinite(value) || !Number.isInteger(value) || value < 0) {
			return 'Minimum salary must be a whole number of 0 or more.';
		}
	}
	if (!/^[A-Za-z]{3}$/.test(draft.currency.trim())) {
		return 'Currency must be a 3-letter code.';
	}
	if (draft.level && !LEVELS.includes(draft.level)) return 'Choose a supported seniority level.';
	return null;
}

export function preferencesDraftToPayload(
	draft: PreferencesDraft,
	version: number,
): Record<string, unknown> {
	const roles = draft.targetRoles.map((role) => role.trim()).filter(Boolean).slice(0, MAX_TARGET_ROLES);
	const salaryRaw = draft.minSalary.trim();
	return {
		version,
		preferred_functions: roles,
		work_setups: draft.workModes,
		preferred_location: draft.location.trim() || null,
		min_salary: salaryRaw ? Number(salaryRaw) : null,
		salary_currency: draft.currency.trim().toUpperCase(),
		daily_picks_cadence: draft.dailyPicks ? 'daily' : 'off',
		email_reminders: draft.emailReminders,
		preferred_level: draft.level || null,
	};
}

const PARSE_ERROR_MESSAGES: Record<string, string> = {
	file_too_large: 'File is larger than 2 MB.',
	unsupported_file: 'Only text-based PDF and DOCX files are supported.',
	corrupted_file: "We couldn't read this file. It may be damaged.",
	encrypted_file: "Password-protected files aren't supported. Upload an unlocked PDF or DOCX.",
	empty_document: "This file looks scanned or has no selectable text. Try a text-based PDF or DOCX.",
	missing_object_key: 'The upload expired before parsing. Please upload the file again.',
	object_not_found: 'The upload was not found in storage. Please upload the file again.',
	hash_mismatch: 'The file changed during upload. Please try again.',
	storage_unavailable: 'File storage is unavailable right now. Please try again later.',
	storage_unconfigured: 'File storage is unavailable right now. Please try again later.',
	raw_delete_failed: 'Your CV was parsed, but cleanup is still pending.',
	parse_failed: "We couldn't parse this CV. Try a text-based PDF or DOCX.",
};

export function mapParseError(code: string | null | undefined): string {
	if (!code) return "We couldn't parse this CV. Please try again.";
	return PARSE_ERROR_MESSAGES[code] ?? "We couldn't parse this CV. Try a text-based PDF or DOCX.";
}

export function isPendingParseStatus(status: string): boolean {
	return status === 'uploaded' || status === 'parsing';
}

export function formatBytes(bytes: number | null | undefined): string {
	if (!bytes || bytes <= 0) return '—';
	if (bytes < 1024) return `${bytes} B`;
	if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
	return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function factKindLabel(kind: string): string {
	switch (kind) {
		case 'experience':
			return 'Experience';
		case 'education':
			return 'Education';
		case 'project':
			return 'Project';
		case 'skill':
			return 'Skill';
		case 'certification':
			return 'Certification';
		case 'achievement':
			return 'Achievement';
		case 'summary':
			return 'Summary';
		default:
			return kind;
	}
}


export const APPLICATION_STAGES: ApplicationStage[] = [
	'saved',
	'resume_ready',
	'applied',
	'interview',
	'offer',
	'rejected',
	'withdrawn',
];

const STAGE_LABELS: Record<ApplicationStage, string> = {
	saved: 'Saved',
	resume_ready: 'Resume ready',
	applied: 'Applied',
	interview: 'Interview',
	offer: 'Offer',
	rejected: 'Rejected',
	withdrawn: 'Withdrawn',
};

export function stageLabel(stage: string | null | undefined): string {
	return stage && stage in STAGE_LABELS ? STAGE_LABELS[stage as ApplicationStage] : (stage ?? 'Unknown');
}

export function snapshotText(
	snapshot: Record<string, unknown> | null | undefined,
	key: string,
): string {
	if (!snapshot) return '';
	const value = snapshot[key];
	return typeof value === 'string' ? value.trim() : '';
}

export function snapshotNumber(
	snapshot: Record<string, unknown> | null | undefined,
	key: string,
): number | null {
	if (!snapshot) return null;
	const value = snapshot[key];
	return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function formatDateTime(value: string | null | undefined): string {
	if (!value) return '';
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return '';
	return new Intl.DateTimeFormat('id-ID', {
		dateStyle: 'medium',
		timeStyle: 'short',
	}).format(date);
}

export function toLocalDateTimeInput(value: string | null | undefined): string {
	if (!value) return '';
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return '';
	const pad = (part: number) => String(part).padStart(2, '0');
	return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function fromLocalDateTimeInput(value: string): string | null {
	const trimmed = value.trim();
	if (!trimmed) return null;
	const date = new Date(trimmed);
	if (Number.isNaN(date.getTime())) return null;
	return date.toISOString();
}
