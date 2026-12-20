export type FactCheckSeverity = 'red' | 'yellow';
export type FactCheckStatus = 'passed' | 'warning' | 'blocked';

export interface FactCheckFinding {
	severity: FactCheckSeverity;
	code: string;
	message: string;
	path?: string;
	fact_id?: string | null;
}

export interface FactCheck {
	status: FactCheckStatus;
	counts?: { red: number; yellow: number };
	findings?: FactCheckFinding[];
	bullet_fact_map?: { path: string; fact_id: string }[];
}

export interface ResumeBullet {
	text: string;
	fact_id: string | null;
}

export interface ResumeSection {
	kind: string;
	fact_id: string | null;
	organization?: string | null;
	title?: string | null;
	location?: string | null;
	start_date?: string | null;
	end_date?: string | null;
	is_current?: boolean;
	bullets?: ResumeBullet[];
	skills?: string[];
}

export interface ResumeContent {
	header: Record<string, string | null>;
	summary: { text: string; fact_ids: string[] };
	sections: ResumeSection[];
	skills: string[];
	placeholders?: { field: string; label: string }[];
}

export interface TailorPlan {
	target_title?: string | null;
	summary?: string;
	selected_fact_ids?: string[];
	sections?: { kind: string; fact_id: string; reason?: string }[];
	notes?: string[];
	missing_fields?: string[];
	approval_notes?: string;
}

export interface TailoredResume {
	id: string;
	job_key: number | null;
	job_snapshot: Record<string, unknown>;
	custom_jd: string | null;
	target_title: string | null;
	content: ResumeContent;
	fact_check: FactCheck;
	plan: TailorPlan;
	status: 'draft' | 'approved' | 'exported' | 'archived' | 'discarded';
	approved_at: string | null;
	plan_approved_at: string | null;
	share_active: boolean;
	shared_at: string | null;
	exported_at: string | null;
	version: number;
	created_at: string;
	updated_at: string;
}

export interface Fact {
	id: string;
	kind: string;
	organization?: string | null;
	title?: string | null;
	location?: string | null;
	start_date?: string | null;
	end_date?: string | null;
	is_current?: boolean;
	bullets?: string[];
	skills?: string[];
	verified?: boolean;
}

export interface PublicJob {
	job_key: number;
	slug: string;
	title: string;
	company: string;
	location: string;
	work_arrangement: string;
	summary: string;
	skill_tags: string[];
}

export interface ShareResponse {
	token: string;
	share_url: string;
	active: boolean;
	shared_at?: string | null;
}

export function resumeStatusLabel(status: TailoredResume['status']): string {
	switch (status) {
		case 'draft':
			return 'Draft — needs review';
		case 'approved':
			return 'Approved — ready to export';
		case 'exported':
			return 'Exported';
		case 'archived':
			return 'Archived';
		case 'discarded':
			return 'Discarded';
	}
}

export function factCheckLabel(status: FactCheckStatus): string {
	switch (status) {
		case 'passed':
			return 'Verified against approved facts';
		case 'warning':
			return 'Warnings need review';
		case 'blocked':
			return 'Blocked — unsupported claims found';
	}
}

export function bulletPath(sectionIndex: number, bulletIndex: number): string {
	return `sections[${sectionIndex}].bullets[${bulletIndex}]`;
}

export function findingsForPath(factCheck: FactCheck | null | undefined, path: string): FactCheckFinding[] {
	const findings = factCheck?.findings ?? [];
	return findings.filter((finding) => {
		const findingPath = finding.path ?? '';
		return findingPath === path || findingPath.startsWith(`${path}.`);
	});
}

export function pathSeverity(factCheck: FactCheck | null | undefined, path: string): 'red' | 'yellow' | 'ok' {
	const matches = findingsForPath(factCheck, path);
	if (matches.some((finding) => finding.severity === 'red')) return 'red';
	if (matches.some((finding) => finding.severity === 'yellow')) return 'yellow';
	return 'ok';
}

export function factById(facts: Fact[], id: string | null | undefined): Fact | undefined {
	if (!id) return undefined;
	return facts.find((fact) => fact.id === id);
}

export function cloneContent(content: ResumeContent | null | undefined): ResumeContent {
	const fallback: ResumeContent = { header: {}, summary: { text: '', fact_ids: [] }, sections: [], skills: [] };
	if (!content || typeof content !== 'object') return fallback;
	let copy: ResumeContent;
	try {
		copy = JSON.parse(JSON.stringify(content)) as ResumeContent;
	} catch {
		return fallback;
	}
	if (!copy || typeof copy !== 'object') return fallback;
	copy.header = copy.header ?? {};
	copy.sections = Array.isArray(copy.sections) ? copy.sections : [];
	copy.skills = Array.isArray(copy.skills) ? copy.skills : [];
	copy.summary = { text: copy.summary?.text ?? '', fact_ids: copy.summary?.fact_ids ?? [] };
	return copy;
}

export function formatDateLabel(value: string | null | undefined): string {
	if (!value) return '';
	return value.length > 7 ? value.slice(0, 7) : value;
}

export function periodLabel(section: ResumeSection): string {
	const start = formatDateLabel(section.start_date);
	const end = section.is_current ? 'Present' : formatDateLabel(section.end_date);
	if (start && end) return `${start} – ${end}`;
	return start || end;
}

export function readCookie(name: string): string {
	if (typeof document === 'undefined') return '';
	const prefix = `${name}=`;
	const found = document.cookie
		.split(';')
		.map((part) => part.trim())
		.find((part) => part.startsWith(prefix));
	return found ? decodeURIComponent(found.slice(prefix.length)) : '';
}

export async function ensureCsrfToken(): Promise<string> {
	let token = readCookie('loker_csrf');
	if (token) return token;
	await fetch('/api/v1/auth/csrf', { credentials: 'include' });
	token = readCookie('loker_csrf');
	return token;
}

export async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
	const method = (init.method ?? 'GET').toUpperCase();
	const headers = new Headers(init.headers);
	if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
	if (method !== 'GET' && method !== 'HEAD') {
		const csrf = await ensureCsrfToken();
		if (csrf) headers.set('X-CSRF-Token', csrf);
	}
	const response = await fetch(path, { ...init, method, headers, credentials: 'include' });
	if (!response.ok) {
		let message = `Request failed (${response.status})`;
		try {
			const body = (await response.json()) as { error?: string };
			if (body.error) message = body.error;
		} catch {
			// Non-JSON error body: keep the status message.
		}
		throw new Error(message);
	}
	if (response.status === 204) return undefined as T;
	return (await response.json()) as T;
}

export async function apiDownload(path: string): Promise<Blob> {
	const response = await fetch(path, { credentials: 'include' });
	if (!response.ok) {
		let message = `Request failed (${response.status})`;
		try {
			const body = (await response.json()) as { error?: string };
			if (body.error) message = body.error;
		} catch {
			// ignore
		}
		throw new Error(message);
	}
	return response.blob();
}
