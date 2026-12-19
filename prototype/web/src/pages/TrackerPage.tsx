import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ExternalLink,
  FileCheck2,
  FolderKanban,
  Plus,
  Sparkles,
} from 'lucide-react';
import { useDemo } from '../context/DemoContext';
import { ApplicationStage } from '../types';
import { CompanyAvatar, FitBadge } from '../components/JobCard';
import { EmptyTrackerSpot } from '../components/SpotIllustrations';

const STAGES: ('All' | ApplicationStage)[] = [
  'All',
  'Saved',
  'Resume Ready',
  'Applied',
  'Interview',
  'Offer',
  'Rejected',
];

const SELECTABLE_STAGES: ApplicationStage[] = [
  'Saved',
  'Resume Ready',
  'Applied',
  'Interview',
  'Offer',
  'Rejected',
];

const STAGE_DOT_COLORS: Record<ApplicationStage, string> = {
  Saved: 'bg-[#94A3B8]',
  'Resume Ready': 'bg-[#0EA5E9]',
  Applied: 'bg-[#4F46E5]',
  Interview: 'bg-[#38BDF8]',
  Offer: 'bg-[#10B981]',
  Rejected: 'bg-[#CBD5E1]',
};

export const TrackerPage: React.FC = () => {
  const {
    isLoggedIn,
    applications,
    jobs,
    drafts,
    tailorQuotaRemaining,
    getMatchForJob,
    upsertApplicationStage,
    openAuthModal,
  } = useDemo();

  const [activeTab, setActiveTab] = useState<'All' | ApplicationStage>('All');

  const counts = useMemo(() => {
    const map: Record<string, number> = { All: applications.length };
    STAGES.slice(1).forEach((s) => {
      map[s] = applications.filter((a) => a.stage === s).length;
    });
    return map;
  }, [applications]);

  const closedSavedCount = useMemo(
    () =>
      applications.filter((a) => {
        const j = jobs.find((item) => item.id === a.jobId);
        return j?.status === 'closed';
      }).length,
    [applications, jobs]
  );

  const redDraftCount = useMemo(
    () =>
      applications.filter((a) =>
        drafts[a.jobId]?.bullets.some((b) => b.status === 'unverified')
      ).length,
    [applications, drafts]
  );

  if (!isLoggedIn) {
    return (
      <div className="loker-card p-8 text-center space-y-3">
        <div className="mx-auto flex justify-center">
          <EmptyTrackerSpot className="h-16 w-16" />
        </div>
        <h1 className="text-lg font-bold text-[#0F172A]">Track every application in one list</h1>
        <p className="text-xs text-[#64748B] max-w-md mx-auto leading-relaxed">
          Sign in and upload your resume to save jobs, keep tailored PDFs attached to each role, and
          spot closed postings before wasting effort.
        </p>
        <button
          type="button"
          onClick={() => openAuthModal('Sign in to access your Application Tracker.')}
          className="rounded-[10px] bg-[#4F46E5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#4338CA]"
        >
          Sign In & Upload Resume
        </button>
      </div>
    );
  }

  const visibleItems =
    activeTab === 'All'
      ? applications
      : applications.filter((item) => item.stage === activeTab);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
      {/* LEFT MAIN COLUMN: Header + Filter Pills + Application Rows */}
      <div className="lg:col-span-8 space-y-5 min-w-0">
        <header className="space-y-1">
          <h1 className="text-xl font-bold tracking-tight text-[#0F172A]">Tracker</h1>
          <p className="text-xs text-[#64748B]">
            Saved and adapted roles automatically appear here. Update your stage in one click as you
            hear back.
          </p>
        </header>

        {/* Horizontal Status Filter Tabs with Subtle Status Dots */}
        <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
          {STAGES.map((stage) => {
            const isActive = activeTab === stage;
            const dotColor = stage !== 'All' ? STAGE_DOT_COLORS[stage] : null;

            return (
              <button
                key={stage}
                type="button"
                onClick={() => setActiveTab(stage)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition ${
                  isActive
                    ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                    : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
                }`}
              >
                {dotColor && <span className={`h-2 w-2 rounded-full ${dotColor}`} />}
                <span>{stage}</span>
                <span
                  className={`rounded-full px-1.5 py-0.2 text-[10px] font-semibold ${
                    isActive ? 'bg-white text-[#3730A3]' : 'bg-[#F1F5F9] text-[#475569]'
                  }`}
                >
                  {counts[stage] ?? 0}
                </span>
              </button>
            );
          })}
        </div>

        {/* List Rows */}
        {visibleItems.length > 0 ? (
          <div className="space-y-2.5">
            {visibleItems.map((item) => {
              const job = jobs.find((j) => j.id === item.jobId);
              if (!job) return null;
              const isClosed = job.status === 'closed';
              const match = getMatchForJob(job);
              const hasDraft = Boolean(drafts[job.id]) || item.hasTailoredDraft;
              const hasRedInDraft = drafts[job.id]?.bullets.some(
                (b) => b.status === 'unverified'
              );

              return (
                <div
                  key={item.jobId}
                  className={`rounded-[16px] border bg-white p-4 sm:p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition ${
                    isClosed
                      ? 'border-[#FDE68A] bg-[#FFFBEB]/35'
                      : 'border-[#E2E8F0] hover:border-[#C7D2FE]'
                  }`}
                >
                  <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                    <div className="flex items-start gap-3.5 min-w-0">
                      <CompanyAvatar company={job.company} logoUrl={job.logoUrl} />
                      <div className="space-y-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-[#475569]">
                            {job.company.trim()}
                          </span>
                          {match && <FitBadge tier={match.tier} />}
                          {isClosed && (
                            <span className="inline-flex items-center gap-1 rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-2 py-0.5 text-[11px] font-medium text-[#92400E]">
                              <AlertTriangle className="h-3 w-3 text-[#D97706]" />
                              Closed ({job.closedCheckedDate})
                            </span>
                          )}
                        </div>

                        <Link
                          to={`/jobs/${job.id}`}
                          className="block font-heading text-base font-bold text-[#0F172A] hover:text-[#4F46E5] transition-colors"
                        >
                          {job.title}
                        </Link>

                        <div className="flex flex-wrap items-center gap-2 text-xs text-[#64748B]">
                          <span className="inline-flex items-center gap-1.5 font-medium text-[#475569]">
                            <span
                              className={`h-2 w-2 rounded-full ${STAGE_DOT_COLORS[item.stage]}`}
                            />
                            {item.stage}
                          </span>
                          <span>·</span>
                          <span>
                            {job.location} ({job.workSetup})
                          </span>
                          <span>·</span>
                          <span>Updated {item.updatedAtLabel}</span>
                        </div>

                        {item.note && <p className="text-xs text-[#475569] pt-1">{item.note}</p>}
                      </div>
                    </div>

                    {/* Right Actions: Status Dropdown + Draft / Similar Shortcut */}
                    <div className="flex flex-wrap sm:flex-col items-center sm:items-end gap-2 shrink-0">
                      <select
                        aria-label={`Change stage for ${job.title}`}
                        value={item.stage}
                        onChange={(e) =>
                          upsertApplicationStage(job.id, e.target.value as ApplicationStage)
                        }
                        className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 text-xs font-medium text-[#0F172A] focus:border-[#4F46E5] focus:bg-white focus:outline-none"
                      >
                        {SELECTABLE_STAGES.map((st) => (
                          <option key={st} value={st}>
                            {st}
                          </option>
                        ))}
                      </select>

                      <div className="flex items-center gap-2">
                        {isClosed ? (
                          <Link
                            to={`/jobs/${job.id}`}
                            className="inline-flex items-center gap-1 rounded-[10px] border border-[#FDE68A] bg-[#FFFBEB] px-2.5 py-1 text-xs font-medium text-[#92400E] hover:bg-amber-100/70"
                          >
                            See 3 similar active jobs →
                          </Link>
                        ) : (
                          <>
                            <Link
                              to={`/tailor/${job.id}`}
                              className="inline-flex items-center gap-1 rounded-[10px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] hover:border-[#C7D2FE] hover:bg-[#F8FAFC]"
                            >
                              <FileCheck2 className="h-3.5 w-3.5 text-[#4F46E5]" />
                              {hasDraft
                                ? hasRedInDraft
                                  ? 'Review Draft (1 Red)'
                                  : 'Open PDF Draft'
                                : 'Adapt Resume'}
                            </Link>
                            <a
                              href={job.applyUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 rounded-[10px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs text-[#475569] hover:text-[#0F172A]"
                            >
                              {job.sourceName}
                              <ExternalLink className="h-3 w-3" />
                            </a>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="loker-card p-8 text-center space-y-2">
            <div className="mx-auto mb-2 flex justify-center">
              <EmptyTrackerSpot className="h-16 w-16" />
            </div>
            <p className="font-heading text-sm font-bold text-[#0F172A]">
              No applications in "{activeTab}" yet
            </p>
            <p className="text-xs text-[#64748B]">
              Browse verified active roles to save openings or tailor your resume.
            </p>
            <Link
              to="/jobs"
              className="mt-2 inline-flex items-center rounded-[10px] bg-[#4F46E5] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#4338CA]"
            >
              Explore Jobs
            </Link>
          </div>
        )}
      </div>

      {/* RIGHT STICKY RAIL: Funnel / Status Summary + Adapt External JD */}
      <aside className="lg:col-span-4 lg:sticky lg:top-20 space-y-4">
        <div className="loker-card p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <FolderKanban className="h-4 w-4 text-[#4F46E5]" />
              <h2 className="text-sm font-bold text-[#0F172A]">Pipeline Summary</h2>
            </div>
            <span className="rounded-full bg-[#EEF2FF] px-2.5 py-0.5 text-[11px] font-semibold text-[#3730A3]">
              {applications.length} tracked
            </span>
          </div>

          <div className="space-y-1.5">
            {SELECTABLE_STAGES.map((st) => {
              const count = counts[st] ?? 0;
              const isSelected = activeTab === st;
              return (
                <button
                  key={st}
                  type="button"
                  onClick={() => setActiveTab(isSelected ? 'All' : st)}
                  className={`flex w-full items-center justify-between rounded-[9px] border px-3 py-1.5 text-xs transition ${
                    isSelected
                      ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                      : 'border-[#E2E8F0] bg-[#F8FAFC] text-[#475569] hover:bg-white'
                  }`}
                >
                  <span className="inline-flex items-center gap-2">
                    <span className={`h-2 w-2 rounded-full ${STAGE_DOT_COLORS[st]}`} />
                    <span>{st}</span>
                  </span>
                  <span className="font-semibold text-[#0F172A]">{count}</span>
                </button>
              );
            })}
          </div>

          {(redDraftCount > 0 || closedSavedCount > 0) && (
            <div className="space-y-1.5 border-t border-[#F1F5F9] pt-3 text-[11px]">
              {redDraftCount > 0 && (
                <p className="rounded-[8px] border border-[#FECACA] bg-[#FEF2F2] px-2.5 py-1.5 text-[#991B1B]">
                  • {redDraftCount} draft has a red Fact Check claim awaiting review before PDF
                  export.
                </p>
              )}
              {closedSavedCount > 0 && (
                <p className="rounded-[8px] border border-[#FDE68A] bg-[#FFFBEB] px-2.5 py-1.5 text-[#92400E]">
                  • {closedSavedCount} saved role closed on source — see 3 active alternatives.
                </p>
              )}
            </div>
          )}

          <div className="border-t border-[#F1F5F9] pt-3.5 space-y-2">
            <Link
              to="/tailor/custom"
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-4 py-2.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#4338CA]"
            >
              <Plus className="h-3.5 w-3.5" />
              Adapt external JD
            </Link>
            <p className="flex items-center justify-center gap-1 text-[11px] text-[#64748B]">
              <Sparkles className="h-3 w-3 text-[#0EA5E9]" />
              <span>{tailorQuotaRemaining} of 5 daily resume adapts left</span>
            </p>
          </div>
        </div>
      </aside>
    </div>
  );
};
