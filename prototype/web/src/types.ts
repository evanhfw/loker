export type JobCategory = 'Data & AI' | 'Finance, Risk & AML';
export type WorkSetup = 'Remote' | 'Hybrid' | 'On-site';
export type JobLevel = 'Entry / Fresh Grad' | 'Junior (1–3 yrs)' | 'Mid-Senior (3–6 yrs)';
export type JobStatus = 'active' | 'closed';
export type FitTier = 'Strong Fit' | 'Good Fit' | 'Partial Fit';

export interface Job {
  id: string;
  title: string;
  company: string;
  logoUrl?: string;
  category: JobCategory;
  location: string;
  workSetup: WorkSetup;
  level: JobLevel;
  minYears: number;
  salaryRange?: string;
  sourceName: 'LinkedIn' | 'Glints' | 'Kalibrr' | 'Tech in Asia' | 'Company Careers';
  applyUrl: string;
  sourcePostUrl: string;
  verifiedAtLabel: string;
  closedCheckedDate?: string;
  status: JobStatus;
  summarySentences: string[];
  mustHaveSkills: string[];
  niceToHaveSkills: string[];
  keyRequirements: string[];
  rawDescription: string[];
}

export interface ResumeFact {
  id: string;
  roleId: string;
  text: string;
  sourceCvId?: string;
  sourceBadge?: string; // e.g. 'from Risk CV', 'from BI CV', 'from Academic CV'
  approved?: boolean;
}

export interface ExperienceRole {
  id: string;
  title: string;
  company: string;
  period: string;
  location: string;
  kind?: 'work' | 'academic';
  facts: ResumeFact[];
}

export interface EducationItem {
  id: string;
  degree: string;
  institution: string;
  period: string;
  note: string;
}

export interface BaseResume {
  fullName: string;
  headline: string;
  email: string;
  phone: string;
  location: string;
  portfolioUrl: string;
  skills: string[];
  roles: ExperienceRole[];
  education: EducationItem[];
  lastUploadedFileName: string;
  lastUpdatedLabel: string;
}

export type StoredCvStatus = 'parsed_ready' | 'missing';

export interface StoredCv {
  id?: string;
  fileName: string;
  sizeLabel: string;
  roleTag?: string;
  shortSourceLabel?: string; // e.g. 'Risk CV', 'BI CV', 'Academic CV'
  uploadedAtLabel: string;
  parsedAtLabel: string;
  status: StoredCvStatus;
  factCount: number;
  includeInAiMemory?: boolean;
  storageKey: string;
}

export type DailyPicksCadence = 'Daily' | 'Weekly' | 'Off';

export interface DailyPicksState {
  jobIds: string[];
  reviewedIds: string[];
  dismissedIds: string[];
  dismissReasons?: Record<string, string>;
  newJobsCount: number;
  updatedAtLabel: string;
}

export interface JobPreferences {
  preferredFunctions: string[];
  preferredLocation: string;
  workSetups: WorkSetup[];
  preferredLevel: JobLevel;
  dailyPicksEmail?: DailyPicksCadence;
}

export type FactCheckStatus = 'verified' | 'warning' | 'unverified';

export interface TailoredBullet {
  id: string;
  roleId: string;
  text: string;
  sourceFactId: string | null;
  status: FactCheckStatus;
  statusNote?: string;
  userApproved?: boolean;
}

export interface TailoredDraft {
  jobId: string; // or 'custom'
  targetTitle: string;
  targetCompany: string;
  customJdText?: string;
  tailoredSummary: string;
  bullets: TailoredBullet[];
  updatedAtLabel: string;
  planSummaryNote?: string;
}

export type ApplicationStage =
  | 'Saved'
  | 'Resume Ready'
  | 'Applied'
  | 'Interview'
  | 'Offer'
  | 'Rejected';

export interface ApplicationItem {
  jobId: string;
  stage: ApplicationStage;
  updatedAtLabel: string;
  hasTailoredDraft: boolean;
  note?: string;
}

export interface JobMatchResult {
  tier: FitTier;
  matchedMustHave: string[];
  missingMustHave: string[];
  matchedNiceToHave: string[];
  scoreRatio: number;
}
