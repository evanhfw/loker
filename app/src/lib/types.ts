export type FactKind =
	| 'experience'
	| 'education'
	| 'project'
	| 'skill'
	| 'certification'
	| 'achievement'
	| 'summary';

export type WorkSetup = 'remote' | 'hybrid' | 'onsite';
export type PreferredLevel = 'internship' | 'entry' | 'mid' | 'senior' | 'lead';
export type DailyPicksCadence = 'daily' | 'weekly' | 'off';
export type DailyPickStatus = 'new' | 'viewed' | 'saved' | 'dismissed' | 'applied';
export type DismissReason =
	| 'not_relevant'
	| 'wrong_role'
	| 'wrong_location'
	| 'wrong_level'
	| 'other';

export interface User {
	id: string;
	email: string;
	display_name?: string;
	avatar_url?: string;
	locale: string;
	email_verified: boolean;
	created_at: string;
}

export interface Profile {
	user_id: string;
	full_name: string | null;
	headline: string | null;
	phone: string | null;
	location: string | null;
	portfolio_url: string | null;
	linkedin_url: string | null;
	summary: string | null;
	skills: string[];
	years_experience: number | null;
	onboarding_completed_at: string | null;
	version: number;
	created_at: string;
	updated_at: string;
}

export interface MeResponse {
	user: User;
	profile: Profile;
}

export interface Preferences {
	user_id: string;
	preferred_functions: string[];
	role_families: string[];
	preferred_location: string | null;
	work_setups: WorkSetup[];
	preferred_level: PreferredLevel | null;
	skills: string[];
	min_salary: number | null;
	salary_currency: string;
	daily_picks_cadence: DailyPicksCadence;
	version: number;
	created_at: string;
	updated_at: string;
}

export type CVStatus = 'uploaded' | 'parsing' | 'parsed' | 'failed' | 'deleted';

export interface CV {
	id: string;
	file_name: string;
	role_tag: string | null;
	mime_type: string | null;
	size_bytes: number | null;
	sha256: string | null;
	r2_object_key: string | null;
	status: CVStatus;
	parse_error: string | null;
	include_in_ai_memory: boolean;
	uploaded_at: string;
	parsed_at: string | null;
	deleted_at: string | null;
	version: number;
	created_at: string;
	updated_at: string;
}

export interface FactProposal {
	id: string;
	source_cv_id: string | null;
	parser_version: string;
	kind: FactKind;
	organization: string | null;
	title: string | null;
	location: string | null;
	start_date: string | null;
	end_date: string | null;
	is_current: boolean;
	bullets: string[];
	skills: string[];
	source_snippet: string;
	confidence: number;
	status: 'pending' | 'approved' | 'rejected';
	fact_bank_item_id: string | null;
	reviewed_at: string | null;
	created_at: string;
	updated_at: string;
}

export interface Fact {
	id: string;
	kind: FactKind;
	organization: string | null;
	title: string | null;
	location: string | null;
	start_date: string | null;
	end_date: string | null;
	is_current: boolean;
	bullets: string[];
	skills: string[];
	source_cv_id: string | null;
	source: string;
	verified: boolean;
	verified_at: string | null;
	metadata: Record<string, unknown>;
	version: number;
	created_at: string;
	updated_at: string;
}

export interface FactProposalReviewResult {
	proposal: FactProposal;
	fact: Fact | null;
}

export interface ListResponse<T> {
	items: T[];
	limit: number;
	offset: number;
	total: number;
	has_more: boolean;
}

export interface JobSnapshot {
	job_key?: number;
	slug?: string;
	title?: string;
	company?: string;
	location?: string;
	work_arrangement?: string;
	employment_type?: string;
	salary_display?: string;
	summary?: string;
	skill_tags?: string[];
	apply_url?: string;
	role_family?: string | null;
	level?: string | null;
	posted_at?: string;
	[key: string]: unknown;
}

export interface DailyPickWhy {
	skills: string[];
	role?: string;
	location?: string;
	level?: string;
}

export interface DailyPick {
	id: string;
	job_key: number;
	pick_date: string;
	rank: number;
	reason: string;
	matched_skills: string[];
	why: DailyPickWhy;
	status: DailyPickStatus;
	dismissed_reason: DismissReason | null;
	job_snapshot: JobSnapshot;
	viewed_at: string | null;
	dismissed_at: string | null;
	expires_at: string;
	created_at: string;
	updated_at: string;
}

export interface DailyPicksFeed {
	pick_date: string;
	timezone: string;
	items: DailyPick[];
	total: number;
	unreviewed_count: number;
	reviewed: boolean;
}

export interface EditableFact {
	kind: FactKind;
	organization: string;
	title: string;
	location: string;
	start_date: string;
	end_date: string;
	is_current: boolean;
	bullets: string[];
	skills: string[];
}

export interface PreferencesDraft {
	targetRoles: string[];
	workModes: WorkSetup[];
	location: string;
	minSalary: string;
	currency: string;
	dailyPicks: boolean;
	level: '' | PreferredLevel;
}
