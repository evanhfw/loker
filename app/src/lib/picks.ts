import type { DailyPick, DismissReason, JobSnapshot } from './types';

export const DISMISS_REASONS: { value: DismissReason; label: string }[] = [
	{ value: 'not_relevant', label: 'Not relevant' },
	{ value: 'wrong_role', label: 'Different role' },
	{ value: 'wrong_location', label: 'Location does not work' },
	{ value: 'wrong_level', label: 'Seniority mismatch' },
	{ value: 'other', label: 'Other' },
];

export function dismissReasonLabel(reason: DismissReason | string | null | undefined): string {
	return DISMISS_REASONS.find((item) => item.value === reason)?.label ?? 'Not for me';
}

export function pickStatusLabel(status: DailyPick['status']): string {
	switch (status) {
		case 'new':
			return 'New';
		case 'viewed':
			return 'Read';
		case 'saved':
			return 'Saved';
		case 'applied':
			return 'Applied';
		default:
			return 'Dismissed';
	}
}

export function pickWhyLines(pick: DailyPick): string[] {
	const lines: string[] = [];
	const skills = pick.why?.skills ?? pick.matched_skills ?? [];
	if (skills.length > 0) {
		lines.push(`Matched skills: ${skills.join(', ')}`);
	}
	if (pick.why?.role) lines.push(`Role: ${pick.why.role}`);
	if (pick.why?.location) lines.push(`Location: ${pick.why.location}`);
	if (pick.why?.level) lines.push(`Level: ${pick.why.level}`);
	if (lines.length === 0 && pick.reason) lines.push(pick.reason);
	return lines;
}

export function jobSnapshotValue(snapshot: JobSnapshot | null | undefined, key: string): string {
	if (!snapshot) return '';
	const value = snapshot[key];
	return typeof value === 'string' ? value.trim() : '';
}

export function pickJobHref(
	snapshot: JobSnapshot | null | undefined,
	webOrigin: string,
): string {
	const slug = jobSnapshotValue(snapshot, 'slug');
	if (!slug) return '';
	const safeSlug = encodeURIComponent(slug);
	const origin = webOrigin.trim().replace(/\/+$/, '');
	return origin ? `${origin}/jobs/${safeSlug}` : `/jobs/${safeSlug}`;
}

export function formatWorkArrangement(value: string): string {
	switch (value) {
		case 'remote':
			return 'Remote';
		case 'hybrid':
			return 'Hybrid';
		case 'onsite':
			return 'On-site';
		default:
			return value;
	}
}

export function formatEmploymentType(value: string): string {
	const normalized = value.trim().toLowerCase();
	if (!normalized) return '';
	return normalized.replace(/_/g, ' ');
}

export function apiErrorMessage(payload: unknown, fallback: string): string {
	if (
		payload &&
		typeof payload === 'object' &&
		'error' in payload &&
		typeof payload.error === 'string' &&
		payload.error.trim()
	) {
		return payload.error;
	}
	return fallback;
}
