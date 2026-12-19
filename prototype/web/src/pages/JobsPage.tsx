import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  CheckCircle2,
  FilePlus2,
  FileText,
  Mail,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from 'lucide-react';
import { useDemo } from '../context/DemoContext';
import { FitTier, Job, JobCategory, WorkSetup } from '../types';
import { JobCard } from '../components/JobCard';
import { EmptySearchSpot, HeroResumeMatchSpot } from '../components/SpotIllustrations';

const DAILY_PICK_REASONS: Record<string, string[]> = {
  'job-fr-3': ['Credit risk modeling', 'SQL + cohort analysis', 'Fresh grad welcome'],
  'job-fr-4': ['Payment risk ops', 'SQL + rule scoring', 'Remote · Indonesia'],
  'job-fr-5': ['KYC / EDD screening', 'PPATK / STR reporting', 'Entry level'],
  'job-da-2': ['Analytics engineering', 'Airflow + dbt', 'Hybrid · Jakarta'],
  'job-da-4': ['Business intelligence', 'SQL + Looker Studio', 'Fresh grad welcome'],
};

export const JobsPage: React.FC = () => {
  const {
    jobs,
    isLoggedIn,
    hasResume,
    storedCvs,
    baseResume,
    jobPreferences,
    dailyPicks,
    tailorQuotaRemaining,
    getMatchForJob,
    openAuthModal,
    markPickReviewed,
    dismissPick,
  } = useDemo();
  const navigate = useNavigate();

  const totalFacts = useMemo(
    () => baseResume.roles.reduce((sum, r) => sum + r.facts.length, 0),
    [baseResume.roles]
  );

  const activeCvsInMemory = useMemo(
    () => storedCvs.filter((cv) => cv.includeInAiMemory !== false),
    [storedCvs]
  );

  const [query, setQuery] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<'All' | JobCategory>('All');
  const [setupFilter, setSetupFilter] = useState<'All' | WorkSetup>('All');
  const [fitFilter, setFitFilter] = useState<'All' | FitTier>('All');

  const hasUnreadPicks = useMemo(
    () =>
      dailyPicks.jobIds.some(
        (id) => !dailyPicks.reviewedIds.includes(id) && !dailyPicks.dismissedIds.includes(id)
      ),
    [dailyPicks]
  );

  const [viewMode, setViewMode] = useState<'picks' | 'all'>(() =>
    isLoggedIn && hasResume && hasUnreadPicks ? 'picks' : 'all'
  );

  // If a visitor loads a demo state with 3 stored CVs while already on /jobs,
  // land on Daily Picks first whenever there are unreviewed picks.
  useEffect(() => {
    if (isLoggedIn && hasResume && hasUnreadPicks) {
      setViewMode('picks');
    }
    // Only on login/access transition; manual tab switches stay respected.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoggedIn, hasResume]);

  // Public listing strictly excludes closed/stale jobs
  const activeJobs = useMemo(() => jobs.filter((j) => j.status === 'active'), [jobs]);

  const pickJobs = useMemo(
    () =>
      dailyPicks.jobIds
        .map((id) => jobs.find((j) => j.id === id))
        .filter((j): j is Job => Boolean(j && j.status === 'active' && !dailyPicks.dismissedIds.includes(j.id))),
    [dailyPicks, jobs]
  );
  const unreviewedPickJobs = pickJobs.filter((j) => !dailyPicks.reviewedIds.includes(j.id));
  const reviewedPickJobs = pickJobs.filter((j) => dailyPicks.reviewedIds.includes(j.id));
  const showPickTabs = isLoggedIn && hasResume;

  const fitCounts = useMemo(() => {
    if (!isLoggedIn || !hasResume) {
      return { strong: 0, good: 0, partial: 0 };
    }
    let strong = 0;
    let good = 0;
    let partial = 0;
    activeJobs.forEach((j) => {
      const m = getMatchForJob(j);
      if (m?.tier === 'Strong Fit') strong += 1;
      else if (m?.tier === 'Good Fit') good += 1;
      else partial += 1;
    });
    return { strong, good, partial };
  }, [activeJobs, isLoggedIn, hasResume, getMatchForJob]);

  const filteredAndSortedJobs = useMemo(() => {
    const q = query.trim().toLowerCase();

    const list = activeJobs.filter((job) => {
      if (categoryFilter !== 'All' && job.category !== categoryFilter) return false;
      if (setupFilter !== 'All' && job.workSetup !== setupFilter) return false;

      const match = getMatchForJob(job);
      if (isLoggedIn && fitFilter !== 'All' && match?.tier !== fitFilter) return false;

      if (q) {
        const haystack = [
          job.title,
          job.company,
          job.location,
          ...job.mustHaveSkills,
          ...job.niceToHaveSkills,
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });

    if (!isLoggedIn) return list;

    return [...list].sort((a, b) => {
      const ma = getMatchForJob(a)?.scoreRatio ?? 0;
      const mb = getMatchForJob(b)?.scoreRatio ?? 0;
      return mb - ma;
    });
  }, [activeJobs, categoryFilter, setupFilter, fitFilter, query, isLoggedIn, getMatchForJob]);

  const clearFilters = () => {
    setQuery('');
    setCategoryFilter('All');
    setSetupFilter('All');
    setFitFilter('All');
  };

  const hasActiveFilters =
    query.trim() !== '' ||
    categoryFilter !== 'All' ||
    setupFilter !== 'All' ||
    fitFilter !== 'All';

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
      {/* LEFT MAIN COLUMN: Hero + Search/Filter + Job List */}
      <div className="lg:col-span-8 space-y-5 min-w-0">
        {showPickTabs && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div
              role="group"
              aria-label="Jobs view"
              className="inline-flex rounded-[12px] border border-[#E2E8F0] bg-white p-1 text-xs font-medium shadow-2xs"
            >
              <button
                type="button"
                onClick={() => setViewMode('picks')}
                className={`inline-flex items-center gap-1.5 rounded-[9px] px-3 py-1.5 transition ${
                  viewMode === 'picks'
                    ? 'bg-[#EEF2FF] font-semibold text-[#3730A3]'
                    : 'text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <Sparkles
                  className={`h-3.5 w-3.5 ${
                    viewMode === 'picks' ? 'text-[#4F46E5]' : 'text-[#94A3B8]'
                  }`}
                />
                Daily Picks
                {unreviewedPickJobs.length > 0 ? (
                  <span className="rounded-full border border-[#C7D2FE] bg-white px-1.5 py-0.5 text-[10px] font-semibold text-[#4338CA]">
                    {unreviewedPickJobs.length} new
                  </span>
                ) : (
                  <span className="text-[10px] font-medium text-[#64748B]">Caught up</span>
                )}
              </button>
              <button
                type="button"
                onClick={() => setViewMode('all')}
                className={`inline-flex items-center gap-1.5 rounded-[9px] px-3 py-1.5 transition ${
                  viewMode === 'all'
                    ? 'bg-[#EEF2FF] font-semibold text-[#3730A3]'
                    : 'text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                All Jobs
                <span className="rounded-full bg-[#F1F5F9] px-1.5 py-0.5 text-[10px] font-semibold text-[#475569]">
                  {activeJobs.length}
                </span>
              </button>
            </div>
            <span className="text-[11px] text-[#64748B]">Picks refresh every day at 08:00 WIB</span>
          </div>
        )}

        {!isLoggedIn || !hasResume ? (
          <section className="loker-card relative overflow-hidden p-5 sm:p-6">
            <div className="flex items-center justify-between gap-5">
              <div className="space-y-2 min-w-0">
                <div className="inline-flex items-center gap-1.5 rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-0.5 text-[11px] font-semibold text-[#3730A3]">
                  <Sparkles className="h-3 w-3 text-[#0EA5E9]" />
                  <span>4,975 verified active openings across Indonesia · Zero zombie listings</span>
                </div>
                <h1 className="text-xl sm:text-[26px] font-bold tracking-tight text-[#0F172A] leading-snug">
                  Verified active jobs across Indonesia—for every role & career stage.
                </h1>
                <p className="text-sm text-[#475569] leading-relaxed">
                  Explore real openings verified daily across every function—from tech, product, and
                  finance to operations, marketing, and entry-level roles. Stale and closed posts
                  stay hidden.
                </p>
              </div>
              <div className="hidden sm:flex shrink-0 items-center justify-center">
                <HeroResumeMatchSpot className="h-20 w-20" />
              </div>
            </div>
          </section>
        ) : (
          <section className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-[16px] border border-[#C7D2FE] bg-[#EEF2FF]/70 px-4 py-3.5 sm:px-5">
            <div className="flex items-start sm:items-center gap-2.5">
              <div className="mt-0.5 sm:mt-0 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] bg-white border border-[#C7D2FE] text-[#4F46E5]">
                <Sparkles className="h-4 w-4 text-[#0EA5E9]" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm font-semibold text-[#0F172A]">
                    Ranked for {baseResume.fullName}
                  </p>
                  <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-[11px] font-semibold text-[#065F46]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
                    {activeCvsInMemory.length} of {storedCvs.length || 3} CVs in AI memory
                  </span>
                </div>
                <p className="mt-0.5 text-xs text-[#475569]">
                  Unified Fact Bank active · {totalFacts} verified facts & {baseResume.skills.length}{' '}
                  skills across Risk, BI, and Academic CVs.
                </p>
              </div>
            </div>
          </section>
        )}

        {viewMode === 'picks' ? (
          <section className="space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-1 text-[11px] font-semibold text-[#4338CA]">
                    <Sparkles className="h-3 w-3 text-[#4F46E5]" />
                    Daily Picks
                  </span>
                  <span className="text-[11px] text-[#64748B]">{dailyPicks.updatedAtLabel}</span>
                </div>
                <h1 className="mt-2 font-heading text-xl font-bold tracking-tight text-[#0F172A]">
                  {unreviewedPickJobs.length > 0
                    ? `${unreviewedPickJobs.length} new role${
                        unreviewedPickJobs.length === 1 ? '' : 's'
                      } picked for you`
                    : "You're caught up on today's picks"}
                </h1>
                <p className="mt-1 text-xs leading-relaxed text-[#475569]">
                  {pickJobs.length} active match{pickJobs.length === 1 ? '' : 'es'} from{' '}
                  {dailyPicks.newJobsCount} fresh jobs checked today, curated from your CV Vault
                  and Unified Fact Bank.
                </p>
              </div>
              <Link
                to="/profile"
                className="inline-flex items-center gap-1.5 rounded-[10px] border border-[#E2E8F0] bg-white px-3 py-2 text-[11px] font-medium text-[#475569] transition hover:border-[#C7D2FE] hover:text-[#3730A3]"
              >
                <Mail className="h-3.5 w-3.5 text-[#4F46E5]" />
                Email digest: {jobPreferences.dailyPicksEmail || 'Daily'} · Manage
              </Link>
            </div>

            {unreviewedPickJobs.length > 0 && (
              <div className="space-y-3">
                <div className="flex items-center justify-between px-0.5">
                  <h2 className="text-xs font-bold uppercase tracking-wider text-[#475569]">
                    New today · {unreviewedPickJobs.length}
                  </h2>
                  <button
                    type="button"
                    onClick={() => setViewMode('all')}
                    className="text-[11px] font-medium text-[#4F46E5] hover:text-[#4338CA]"
                  >
                    Browse all {activeJobs.length} jobs
                  </button>
                </div>
                {unreviewedPickJobs.map((job) => (
                  <JobCard
                    key={job.id}
                    job={job}
                    onOpen={() => markPickReviewed(job.id)}
                    pickMeta={{
                      isNew: true,
                      reasons: DAILY_PICK_REASONS[job.id] || ['Matches your stored CVs'],
                      onDismiss: (reason) => dismissPick(job.id, reason),
                    }}
                  />
                ))}
              </div>
            )}

            {reviewedPickJobs.length > 0 && (
              <div className="space-y-3">
                <h2 className="px-0.5 text-xs font-bold uppercase tracking-wider text-[#94A3B8]">
                  Reviewed today · {reviewedPickJobs.length}
                </h2>
                {reviewedPickJobs.map((job) => (
                  <JobCard
                    key={job.id}
                    job={job}
                    pickMeta={{
                      isNew: false,
                      reasons: DAILY_PICK_REASONS[job.id] || ['Matches your stored CVs'],
                      onDismiss: (reason) => dismissPick(job.id, reason),
                    }}
                  />
                ))}
              </div>
            )}

            {pickJobs.length === 0 && (
              <div className="loker-card p-8 text-center">
                <div className="mx-auto mb-3 flex justify-center">
                  <EmptySearchSpot className="h-16 w-16" />
                </div>
                <p className="font-heading text-sm font-bold text-[#0F172A]">
                  {dailyPicks.jobIds.length > 0
                    ? 'No picks left today'
                    : 'No strong matches in the last 24h'}
                </p>
                <p className="mt-1 text-xs text-[#64748B]">
                  Next picks drop tomorrow at 08:00 WIB. You can still browse every active
                  verified role right now.
                </p>
                <button
                  type="button"
                  onClick={() => setViewMode('all')}
                  className="mt-4 inline-flex items-center rounded-[10px] bg-[#4F46E5] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-[#4338CA]"
                >
                  Browse all {activeJobs.length} active jobs
                </button>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[#E2E8F0] bg-white px-3.5 py-2.5 text-[11px] text-[#64748B]">
              <span>Only active, verified roles; stale & closed stay hidden. No duplicates.</span>
              <button
                type="button"
                onClick={() => setViewMode('all')}
                className="font-medium text-[#4F46E5] hover:text-[#4338CA]"
              >
                See All Jobs →
              </button>
            </div>
          </section>
        ) : (
          <>
        {/* Elevated Search Bar & Soft Indigo Filter Pills */}
        <section className="space-y-3">
          <div className="relative rounded-[12px] bg-white shadow-[0_4px_16px_-4px_rgba(15,23,42,0.06)]">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search any role, company, location, or skill (e.g. Analyst, Flip, SQL, Remote)..."
              className="w-full rounded-[10px] border border-[#E2E8F0] bg-white py-3 pl-10 pr-9 text-sm text-[#0F172A] placeholder:text-[#64748B] transition focus:border-[#4F46E5] focus:outline-none focus:ring-3 focus:ring-[#4F46E5]/12"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-[#64748B] hover:text-[#0F172A]"
                aria-label="Clear search"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {(['All', 'Data & AI', 'Finance, Risk & AML'] as const).map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setCategoryFilter(cat)}
                  className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                    categoryFilter === cat
                      ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                      : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
                  }`}
                >
                  {cat === 'All' ? 'All Roles' : cat}
                </button>
              ))}

              <span className="mx-0.5 text-[#CBD5E1]">|</span>

              {(['All', 'Remote', 'Hybrid', 'On-site'] as const).map((setup) => (
                <button
                  key={setup}
                  type="button"
                  onClick={() => setSetupFilter(setup)}
                  className={`rounded-full border px-2.5 py-1 text-xs font-medium transition ${
                    setupFilter === setup
                      ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                      : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
                  }`}
                >
                  {setup === 'All' ? 'Any Setup' : setup}
                </button>
              ))}
            </div>

            {isLoggedIn && (
              <select
                value={fitFilter}
                onChange={(e) => setFitFilter(e.target.value as 'All' | FitTier)}
                aria-label="Filter by fit tier"
                className="rounded-[10px] border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] focus:border-[#4F46E5] focus:outline-none"
              >
                <option value="All">All Fit Levels</option>
                <option value="Strong Fit">Strong Fit only</option>
                <option value="Good Fit">Good Fit only</option>
                <option value="Partial Fit">Partial Fit only</option>
              </select>
            )}
          </div>
        </section>

        {/* Results Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#64748B] px-0.5">
          <span>
            Showing{' '}
            <strong className="font-semibold text-[#0F172A]">{filteredAndSortedJobs.length}</strong>{' '}
            active verified roles (stale & closed hidden)
          </span>
          <div className="flex flex-wrap items-center gap-2.5">
            {hasActiveFilters && (
              <button
                type="button"
                onClick={clearFilters}
                className="font-medium text-[#4F46E5] hover:text-[#4338CA]"
              >
                Clear filters
              </button>
            )}
            <span className="hidden sm:inline">
              {isLoggedIn ? 'Sorted by: Best Fit' : 'Sorted by: Recently Verified'}
            </span>
          </div>
        </div>

        {/* Job Cards List */}
        {filteredAndSortedJobs.length > 0 ? (
          <div className="space-y-3">
            {filteredAndSortedJobs.map((job) => (
              <JobCard key={job.id} job={job} />
            ))}
          </div>
        ) : (
          <div className="loker-card p-8 text-center">
            <div className="mx-auto mb-3 flex justify-center">
              <EmptySearchSpot className="h-16 w-16" />
            </div>
            <p className="font-heading text-sm font-bold text-[#0F172A]">
              No active jobs match these filters
            </p>
            <p className="mt-1 text-xs text-[#64748B]">
              Try clearing "
              {setupFilter !== 'All' ? setupFilter : fitFilter !== 'All' ? fitFilter : query}" to
              browse all {activeJobs.length} verified openings across Indonesia.
            </p>
            <button
              type="button"
              onClick={clearFilters}
              className="mt-4 inline-flex items-center rounded-[10px] bg-[#4F46E5] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-[#4338CA]"
            >
              Reset all filters
            </button>
          </div>
        )}
          </>
        )}
      </div>

      {/* RIGHT STICKY RAIL: Stored CV / AI Context + Compact Fit & Actions */}
      <aside className="lg:col-span-4 lg:sticky lg:top-20 space-y-4">
        {isLoggedIn && hasResume ? (
          <>
            {/* Stored CV & AI Context Card */}
            <div className="loker-card p-5 space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-[11px] font-semibold text-[#065F46]">
                    <CheckCircle2 className="h-3 w-3 text-[#059669]" />
                    AI Memory Active
                  </span>
                  <h2 className="mt-2 text-sm font-bold text-[#0F172A]">{baseResume.fullName}</h2>
                  <p className="text-xs text-[#64748B]">{baseResume.headline}</p>
                </div>
                <span className="rounded-lg border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-1 text-[11px] font-semibold text-[#3730A3]">
                  {tailorQuotaRemaining}/5 adapts
                </span>
              </div>

              {/* Metrics Grid */}
              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-2">
                  <div className="text-sm font-bold text-[#0F172A]">{storedCvs.length || 3}</div>
                  <div className="text-[10px] font-medium text-[#64748B]">Stored CVs</div>
                </div>
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-2">
                  <div className="text-sm font-bold text-[#0F172A]">{totalFacts}</div>
                  <div className="text-[10px] font-medium text-[#64748B]">Verified facts</div>
                </div>
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-2">
                  <div className="text-sm font-bold text-[#0F172A]">
                    {baseResume.skills.length}
                  </div>
                  <div className="text-[10px] font-medium text-[#64748B]">Skills</div>
                </div>
              </div>

              {/* Active CVs Pill List */}
              <div className="space-y-1.5">
                <p className="text-[11px] font-semibold text-[#475569]">CV Vault sources</p>
                <div className="space-y-1">
                  {storedCvs.slice(0, 3).map((cv) => (
                    <div
                      key={cv.id || cv.fileName}
                      className="flex items-center justify-between gap-2 rounded-[8px] border border-[#F1F5F9] bg-[#F8FAFC] px-2.5 py-1.5 text-[11px]"
                    >
                      <span className="inline-flex items-center gap-1.5 truncate font-medium text-[#0F172A]">
                        <FileText className="h-3 w-3 shrink-0 text-[#4F46E5]" />
                        <span className="truncate">{cv.roleTag || cv.fileName}</span>
                      </span>
                      <span className="shrink-0 text-[10px] text-[#64748B]">
                        {cv.includeInAiMemory !== false ? 'In AI memory' : 'Muted'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-2 pt-0.5">
                <Link
                  to="/profile"
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-3.5 py-2 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#4338CA]"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  CV Insights & Vault
                </Link>
                <Link
                  to="/tailor/custom"
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#CBD5E1] bg-white px-3.5 py-2 text-xs font-medium text-[#0F172A] transition hover:border-[#94A3B8] hover:bg-[#F8FAFC]"
                >
                  <FilePlus2 className="h-3.5 w-3.5 text-[#4F46E5]" />
                  Adapt to External JD
                </Link>
              </div>
            </div>

            {/* Compact Quick Fit Filter & Verification Info */}
            <div className="loker-card p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#64748B]">
                  Quick Fit Filter
                </h3>
                {fitFilter !== 'All' && (
                  <button
                    type="button"
                    onClick={() => setFitFilter('All')}
                    className="text-[11px] font-medium text-[#4F46E5] hover:underline"
                  >
                    Show all
                  </button>
                )}
              </div>

              <div className="space-y-1.5 text-xs">
                {(
                  [
                    {
                      tier: 'Strong Fit' as FitTier,
                      count: fitCounts.strong,
                      dot: 'bg-[#10B981]',
                    },
                    {
                      tier: 'Good Fit' as FitTier,
                      count: fitCounts.good,
                      dot: 'bg-[#0EA5E9]',
                    },
                    {
                      tier: 'Partial Fit' as FitTier,
                      count: fitCounts.partial,
                      dot: 'bg-[#94A3B8]',
                    },
                  ] as const
                ).map((row) => (
                  <button
                    key={row.tier}
                    type="button"
                    onClick={() => setFitFilter(fitFilter === row.tier ? 'All' : row.tier)}
                    className={`flex w-full items-center justify-between rounded-[9px] border px-3 py-1.5 transition ${
                      fitFilter === row.tier
                        ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                        : 'border-[#E2E8F0] bg-white text-[#475569] hover:bg-[#F8FAFC]'
                    }`}
                  >
                    <span className="inline-flex items-center gap-2">
                      <span className={`h-2 w-2 rounded-full ${row.dot}`} />
                      <span>{row.tier}</span>
                    </span>
                    <span className="rounded-full bg-[#F1F5F9] px-2 py-0.5 text-[11px] font-semibold text-[#0F172A]">
                      {row.count}
                    </span>
                  </button>
                ))}
              </div>

              <p className="flex items-start gap-1.5 border-t border-[#F1F5F9] pt-2.5 text-[11px] leading-relaxed text-[#64748B]">
                <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[#059669] mt-0.5" />
                <span>
                  Every listing is checked daily against source portals. Closed postings move out of
                  browse immediately.
                </span>
              </p>
            </div>
          </>
        ) : (
          <div className="loker-card p-5 space-y-4">
            <div className="flex items-center gap-3">
              <HeroResumeMatchSpot className="h-12 w-12 shrink-0" />
              <div>
                <h2 className="text-sm font-bold text-[#0F172A]">
                  See your honest fit score before applying
                </h2>
                <p className="text-xs text-[#64748B]">1-step setup · Free ID beta</p>
              </div>
            </div>

            <p className="text-xs leading-relaxed text-[#475569]">
              Upload up to 5 role-specific CVs into your private vault. Loker merges your verified
              facts to rank active openings and plan interview-safe tailored resumes.
            </p>

            <button
              type="button"
              onClick={() =>
                openAuthModal('Upload your CV to unlock fit tiers and resume adaptation.')
              }
              className="inline-flex w-full items-center justify-center gap-2 rounded-[10px] bg-[#4F46E5] px-4 py-2.5 text-sm font-semibold text-white shadow-2xs transition hover:bg-[#4338CA]"
            >
              <Upload className="h-4 w-4" />
              Match My Resume
            </button>

            <button
              type="button"
              onClick={() =>
                openAuthModal(
                  'Upload your CV once to adapt it to an external job description.',
                  () => navigate('/tailor/custom')
                )
              }
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-3.5 py-2 text-xs font-medium text-[#475569] transition hover:border-[#CBD5E1] hover:text-[#0F172A]"
            >
              <FilePlus2 className="h-3.5 w-3.5 text-[#4F46E5]" />
              Have an external JD link? Paste JD
            </button>

            <div className="border-t border-[#F1F5F9] pt-3 space-y-1.5 text-[11px] text-[#64748B]">
              <p className="font-semibold text-[#334155]">Why candidates trust Loker:</p>
              <p>• Zero zombie jobs — closed roles removed daily</p>
              <p>• Multi-CV Fact Bank — never fabricates unverified skills</p>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
};
