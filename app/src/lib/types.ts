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
	email_reminders: boolean;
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

export type BankProfileScopeValue = 'profile' | string;

export interface BankProfileFactFields {
	kind: FactKind;
	organization: string | null;
	title: string | null;
	location: string | null;
	start_date: string | null;
	end_date: string | null;
	is_current: boolean;
	bullets: string[];
	skills: string[];
}

export interface BankProfileEvidence {
	source: 'user_message' | 'approved_fact' | 'profile';
	quote: string;
	fact_id?: string | null;
}

export interface BankProfileProposal {
	id: string;
	thread_id: string | null;
	scope: string;
	operation: 'edit' | 'new';
	target_fact_id: string | null;
	target_fact_version: number | null;
	kind: FactKind;
	before: BankProfileFactFields | null;
	proposed: BankProfileFactFields;
	evidence: BankProfileEvidence[];
	rationale: string;
	status: 'pending' | 'approved' | 'rejected';
	fact_bank_item_id: string | null;
	reviewed_at: string | null;
	created_at: string;
	updated_at: string;
}

export interface BankProfileProposalReviewResult {
	proposal: BankProfileProposal;
	fact: Fact | null;
}

export interface BankProfileChatMessage {
	id: string;
	role: 'user' | 'assistant';
	kind: 'message' | 'question' | 'guardrail' | 'error';
	content: string;
	created_at: string;
}

export interface BankProfileChatResponse {
	thread_id: string;
	scope: string;
	status: 'idle' | 'interrupted' | 'canceled';
	interrupted: boolean;
	reply: string;
	question: string;
	proposals: BankProfileProposal[];
}

export interface BankProfileChatHistory {
	scope: string;
	status: 'idle' | 'interrupted' | 'canceled';
	messages: BankProfileChatMessage[];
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

export type CoverLetterTone = 'professional' | 'friendly' | 'concise';
export type CoverLetterStatus = 'draft' | 'approved' | 'exported' | 'archived';

export interface CoverLetterClaim {
	text: string;
	fact_ids: string[];
}

export interface CoverLetterFlaggedClaim {
	text: string;
	reason: string;
	fact_ids: string[];
}

export interface CoverLetterFactCheck {
	ok: boolean;
	checked_facts: number;
	flagged_claims: CoverLetterFlaggedClaim[];
	claims: CoverLetterClaim[];
}

export interface CoverLetter {
	id: string;
	job_key: number | null;
	job_snapshot: Record<string, unknown>;
	custom_jd: string | null;
	tailored_resume_id: string | null;
	title: string | null;
	content: string;
	tone: CoverLetterTone;
	user_notes: string | null;
	claims: CoverLetterClaim[];
	fact_check: CoverLetterFactCheck;
	model: string | null;
	instructions: string | null;
	status: CoverLetterStatus;
	approved_at: string | null;
	generated_at: string | null;
	version: number;
	created_at: string;
	updated_at: string;
}

export interface CoverLetterVersion {
	id: string;
	cover_letter_id: string;
	version: number;
	title: string | null;
	content: string;
	tone: CoverLetterTone;
	claims: CoverLetterClaim[];
	fact_check: CoverLetterFactCheck;
	instructions: string | null;
	model: string | null;
	created_at: string;
}

export interface PreferencesDraft {
	targetRoles: string[];
	workModes: WorkSetup[];
	location: string;
	minSalary: string;
	currency: string;
	dailyPicks: boolean;
	emailReminders: boolean;
	level: '' | PreferredLevel;
}

export type ApplicationStage =
	| 'saved'
	| 'resume_ready'
	| 'applied'
	| 'interview'
	| 'offer'
	| 'rejected'
	| 'withdrawn';

export interface SavedJob {
	job_key: number;
	job_snapshot: Record<string, unknown>;
	note: string | null;
	version: number;
	saved_at: string;
	updated_at: string;
}

export interface Application {
	id: string;
	job_key: number;
	job_snapshot: Record<string, unknown>;
	stage: ApplicationStage;
	tailored_resume_id: string | null;
	cover_letter_id: string | null;
	note: string | null;
	applied_at: string | null;
	next_follow_up_at: string | null;
	version: number;
	created_at: string;
	updated_at: string;
}

export interface ApplicationEvent {
	id: string;
	application_id: string;
	kind:
		| 'created'
		| 'stage_changed'
		| 'note_updated'
		| 'follow_up_updated'
		| 'resume_updated'
		| 'cover_letter_updated'
		| 'details_updated';
	from_stage: ApplicationStage | null;
	to_stage: ApplicationStage | null;
	note: string | null;
	metadata: Record<string, unknown>;
	created_at: string;
}

export interface TailoredResume {
	id: string;
	job_key: number | null;
	job_snapshot: Record<string, unknown>;
	custom_jd: string | null;
	target_title: string | null;
	content: unknown;
	fact_check: unknown;
	status: string;
	approved_at: string | null;
	version: number;
	created_at: string;
	updated_at: string;
}
