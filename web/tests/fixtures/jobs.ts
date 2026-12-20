export const RAW_JD_SENTINEL = 'RAW_JD_SENTINEL_DO_NOT_RENDER';
export const CLOSED_TITLE = 'Closed Role Should Be Hidden';
export const STALE_TITLE = 'Stale Role Should Be Hidden';
export const BROKEN_APPLY_TITLE = 'Broken Apply URL Should Be Hidden';

export interface RawSampleJob {
  job_key: number;
  slug: string;
  cluster_key: string;
  title: string;
  company: string;
  company_domain: string | null;
  company_logo_url: string | null;
  company_verified: boolean;
  location: string;
  work_arrangement: string;
  employment_type: string;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  salary_display: string;
  role_family: string | null;
  level: string | null;
  summary: string;
  skill_tags: string[];
  apply_url: string;
  source: string;
  verified: boolean;
  last_verified_at: string;
  posted_at: string;
  [key: string]: unknown;
}

export function makeRawJob(overrides: Partial<RawSampleJob> = {}): RawSampleJob {
  return {
    job_key: 1,
    slug: 'data-analyst-flip-1',
    cluster_key: 'cluster-1',
    title: 'Data Analyst',
    company: 'Flip',
    company_domain: 'flip.id',
    company_logo_url: 'https://cdn.example.test/logos/flip.svg',
    company_verified: true,
    location: 'Jakarta',
    work_arrangement: 'hybrid',
    employment_type: 'full_time',
    salary_min: 10000000,
    salary_max: 15000000,
    salary_currency: 'IDR',
    salary_display: 'IDR 10,000,000 - 15,000,000',
    role_family: 'data_ai',
    level: 'entry',
    summary: 'Data Analyst at Flip. Hybrid full-time role in Jakarta, listed via glints.',
    skill_tags: ['sql', 'python', 'bigquery', 'looker studio'],
    apply_url: 'https://flip.id/careers/data-analyst-1',
    source: 'glints',
    verified: true,
    last_verified_at: '2026-12-19T02:15:00Z',
    posted_at: '2026-12-18T09:00:00Z',
    ...overrides,
  };
}

export function buildSampleJobs(): RawSampleJob[] {
  const jobs: RawSampleJob[] = [
    makeRawJob({
      description: RAW_JD_SENTINEL,
      raw_description: RAW_JD_SENTINEL,
    }),
    makeRawJob({
      job_key: 2,
      slug: 'senior-risk-analyst-bank-jago-2',
      cluster_key: 'cluster-2',
      title: 'Senior Risk Analyst',
      company: 'Bank Jago',
      company_domain: 'jago.com',
      company_logo_url: null,
      location: 'Jakarta',
      work_arrangement: 'remote',
      employment_type: 'full_time',
      salary_min: 18000000,
      salary_max: 25000000,
      salary_display: 'IDR 18,000,000 - 25,000,000',
      role_family: 'risk_aml',
      level: 'senior',
      summary: 'Senior Risk Analyst at Bank Jago. Remote full-time role in Jakarta, listed via linkedin.',
      skill_tags: ['sql', 'aml', 'risk modeling'],
      apply_url: 'https://jago.com/careers/senior-risk-analyst-2',
      source: 'linkedin',
      last_verified_at: '2026-12-19T01:00:00Z',
      posted_at: '2026-12-17T09:00:00Z',
    }),
    makeRawJob({
      job_key: 3,
      slug: 'junior-analytics-engineer-mekari-3',
      cluster_key: 'cluster-3',
      title: 'Junior Analytics Engineer',
      company: 'Mekari',
      company_domain: 'mekari.com',
      location: 'Bandung',
      work_arrangement: 'remote',
      employment_type: 'contract',
      salary_min: 9000000,
      salary_max: 12000000,
      salary_display: 'IDR 9,000,000 - 12,000,000',
      role_family: 'data_ai',
      level: 'mid',
      summary: 'Junior Analytics Engineer at Mekari. Remote contract role in Bandung, listed via glints.',
      skill_tags: ['sql', 'dbt', 'data modeling'],
      apply_url: 'https://mekari.com/careers/analytics-engineer-3',
      source: 'glints',
      last_verified_at: '2026-12-18T10:00:00Z',
      posted_at: '2026-12-16T09:00:00Z',
    }),
    makeRawJob({
      job_key: 4,
      slug: 'aml-operations-associate-flip-4',
      cluster_key: 'cluster-4',
      title: 'AML Operations Associate',
      company: 'Flip',
      location: 'Jakarta',
      work_arrangement: 'onsite',
      employment_type: 'full_time',
      salary_min: 8000000,
      salary_max: 10000000,
      salary_display: 'IDR 8,000,000 - 10,000,000',
      role_family: 'risk_aml',
      level: 'entry',
      summary: 'AML Operations Associate at Flip. On-site full-time role in Jakarta, listed via kalibrr.',
      skill_tags: ['aml', 'kyc', 'operations'],
      apply_url: 'https://flip.id/careers/aml-operations-4',
      source: 'kalibrr',
      last_verified_at: '2026-12-17T12:00:00Z',
      posted_at: '2026-12-15T09:00:00Z',
    }),
    makeRawJob({
      job_key: 5,
      slug: 'program-manager-traveloka-5',
      cluster_key: 'cluster-5',
      title: 'Program Manager',
      company: 'Traveloka',
      location: 'Tangerang',
      work_arrangement: 'hybrid',
      employment_type: 'full_time',
      salary_min: null,
      salary_max: null,
      salary_currency: null,
      salary_display: 'Not disclosed',
      role_family: 'programs',
      level: 'lead',
      summary: 'Program Manager at Traveloka. Hybrid full-time role in Tangerang, listed via company careers.',
      skill_tags: ['program management', 'stakeholder management'],
      apply_url: 'https://traveloka.com/careers/program-manager-5',
      source: 'company_careers',
      company_verified: false,
      company_domain: 'traveloka.com',
      company_logo_url: 'https://cdn.example.test/logos/traveloka.svg',
      last_verified_at: '2026-12-16T08:00:00Z',
      posted_at: '2026-12-14T09:00:00Z',
    }),
    makeRawJob({
      job_key: 6,
      slug: 'finance-audit-associate-amartha-6',
      cluster_key: 'cluster-6',
      title: 'Finance Audit Associate',
      company: 'Amartha',
      location: 'Jakarta',
      work_arrangement: 'onsite',
      employment_type: 'internship',
      salary_display: 'Not disclosed',
      salary_min: null,
      salary_max: null,
      salary_currency: null,
      role_family: 'finance_audit',
      level: 'internship',
      summary: 'Finance Audit Associate at Amartha. On-site internship in Jakarta, listed via glints.',
      skill_tags: ['audit', 'excel'],
      apply_url: 'https://amartha.com/careers/finance-audit-6',
      source: 'glints',
      last_verified_at: '2026-12-15T08:00:00Z',
      posted_at: '2026-12-13T09:00:00Z',
    }),
  ];

  for (let index = 7; index <= 16; index += 1) {
    const remote = index % 3 === 0;
    const roleFamily = index % 2 === 0 ? 'risk_aml' : 'data_ai';
    const level = index % 4 === 0 ? 'mid' : 'entry';
    jobs.push(
      makeRawJob({
        job_key: index,
        slug: `analyst-role-${index}`,
        cluster_key: `cluster-${index}`,
        title: index % 2 === 0 ? `Risk Analyst ${index}` : `Data Analyst ${index}`,
        company: index % 2 === 0 ? 'OVO' : 'Xendit',
        company_domain: index % 2 === 0 ? 'ovo.id' : 'xendit.co',
        location: remote ? 'Remote Indonesia' : index % 2 === 0 ? 'Jakarta' : 'Yogyakarta',
        work_arrangement: remote ? 'remote' : 'hybrid',
        employment_type: index % 5 === 0 ? 'part_time' : 'full_time',
        salary_min: 7000000 + index * 250000,
        salary_max: 10000000 + index * 350000,
        salary_display: `IDR ${(7000000 + index * 250000).toLocaleString('en-US')} - ${(10000000 + index * 350000).toLocaleString('en-US')}`,
        role_family: roleFamily,
        level,
        summary: `${index % 2 === 0 ? 'Risk Analyst' : 'Data Analyst'} ${index}. Verified active role in Indonesia.`,
        skill_tags: index % 2 === 0 ? ['aml', 'sql'] : ['sql', 'python', 'analytics'],
        apply_url: `https://example.test/jobs/${index}`,
        source: index % 2 === 0 ? 'linkedin' : 'glints',
        last_verified_at: `2026-12-${String(19 - (index % 5)).padStart(2, '0')}T06:00:00Z`,
        posted_at: `2026-12-${String(12 - (index % 5)).padStart(2, '0')}T06:00:00Z`,
      }),
    );
  }

  jobs.push(
    makeRawJob({
      job_key: 900,
      slug: 'closed-role-900',
      title: CLOSED_TITLE,
      verified: false,
      status: 'closed',
      description: RAW_JD_SENTINEL,
    }),
    makeRawJob({
      job_key: 901,
      slug: 'stale-role-901',
      title: STALE_TITLE,
      verified: true,
      expires_at: '2000-01-01T00:00:00Z',
    }),
    makeRawJob({
      job_key: 902,
      slug: 'broken-apply-url-902',
      title: BROKEN_APPLY_TITLE,
      apply_url: 'javascript:alert(1)',
    }),
  );

  return jobs;
}
