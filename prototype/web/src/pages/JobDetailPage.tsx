import React, { useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  Bookmark,
  BookmarkCheck,
  Check,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileCheck2,
  Flag,
  Lock,
  MapPin,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { useDemo } from '../context/DemoContext';
import { getSimilarJobs } from '../data/mockData';
import { ApplicationStage } from '../types';
import { CompanyAvatar, FitBadge, JobCard } from '../components/JobCard';

const SELECTABLE_STAGES: ApplicationStage[] = [
  'Saved',
  'Resume Ready',
  'Applied',
  'Interview',
  'Offer',
  'Rejected',
];

export const JobDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const {
    jobs,
    isLoggedIn,
    tailorQuotaRemaining,
    drafts,
    getMatchForJob,
    getApplication,
    toggleSaveJob,
    upsertApplicationStage,
    reportJobClosed,
    ensureTailoredDraft,
    openAuthModal,
    showToast,
  } = useDemo();

  const [showApplyConfirmPrompt, setShowApplyConfirmPrompt] = useState(false);

  const job = jobs.find((j) => j.id === id);

  if (!job) {
    return (
      <div className="loker-card p-8 text-center">
        <p className="text-base font-bold text-[#0F172A]">Job not found</p>
        <p className="mt-1 text-xs text-[#64748B]">
          This link may be invalid or removed. Browse active verified roles instead.
        </p>
        <Link
          to="/jobs"
          className="mt-4 inline-flex items-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#4338CA]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Jobs
        </Link>
      </div>
    );
  }

  const isClosed = job.status === 'closed';
  const match = getMatchForJob(job);
  const app = getApplication(job.id);
  const existingDraft = drafts[job.id];
  const similarJobs = getSimilarJobs(job, jobs, 3);

  const quotaBlocked = isLoggedIn && !existingDraft && tailorQuotaRemaining <= 0;

  const handleAdaptResume = () => {
    if (isClosed) return;
    if (!isLoggedIn) {
      openAuthModal(
        `Upload your resume to adapt it for ${job.title} at ${job.company.trim()}.`,
        () => {
          const res = ensureTailoredDraft(job.id);
          if (res.ok) navigate(`/tailor/${job.id}`);
        }
      );
      return;
    }

    const res = ensureTailoredDraft(job.id);
    if (!res.ok && res.error) {
      showToast(res.error);
      return;
    }
    navigate(`/tailor/${job.id}`);
  };

  const handleApplyExternal = () => {
    if (isClosed) return;
    window.open(job.applyUrl, '_blank', 'noopener,noreferrer');
    setShowApplyConfirmPrompt(true);
  };

  const handleMarkApplied = () => {
    if (!isLoggedIn) {
      openAuthModal('Sign in to track your application status.', () => {
        upsertApplicationStage(job.id, 'Applied', `Applied on ${job.sourceName}`);
        setShowApplyConfirmPrompt(false);
      });
      return;
    }
    upsertApplicationStage(job.id, 'Applied', `Applied on ${job.sourceName}`);
    setShowApplyConfirmPrompt(false);
  };

  const handleSave = () => {
    if (!isLoggedIn) {
      openAuthModal(`Sign in to save "${job.title}" to Tracker.`, () => {
        toggleSaveJob(job.id);
      });
      return;
    }
    toggleSaveJob(job.id);
  };

  return (
    <div className="space-y-5">
      {/* Top Breadcrumb Bar + Attribution Meta on Right */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link
          to="/jobs"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#475569] hover:text-[#0F172A] transition"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          All verified jobs
        </Link>

        <span className="inline-flex items-center gap-1.5 text-xs text-[#64748B]">
          <Clock className="h-3.5 w-3.5 text-[#059669]" />
          <span>
            {job.sourceName} · {job.verifiedAtLabel}
          </span>
        </span>
      </div>

      {/* Closed Job Banner */}
      {isClosed && (
        <div className="rounded-[16px] border border-[#FDE68A] bg-[#FFFBEB] p-4 text-[#92400E]">
          <div className="flex items-start gap-3">
            <XCircle className="mt-0.5 h-5 w-5 shrink-0 text-[#D97706]" />
            <div className="space-y-1">
              <p className="text-sm font-semibold">
                Closed on source (checked {job.closedCheckedDate || 'recently'})
              </p>
              <p className="text-xs text-[#92400E]/90 leading-relaxed">
                This posting is no longer accepting applications on {job.sourceName} and has been
                hidden from public search. Direct apply is disabled—explore 3 active similar roles
                below.
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Post-Apply Confirmation Prompt ("Did you apply?") */}
      {showApplyConfirmPrompt && !isClosed && (
        <div className="rounded-[16px] border border-[#A7F3D0] bg-[#ECFDF5] p-4 text-[#065F46]">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-start gap-2.5">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#059669]" />
              <div>
                <p className="text-xs font-semibold">
                  Opened {job.sourceName} in a new tab—did you submit your application?
                </p>
                <p className="text-[11px] text-[#065F46]/85">
                  Keep your tracker accurate in one click so you don't apply twice.
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={handleMarkApplied}
                className="rounded-[10px] bg-[#065F46] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#047857]"
              >
                Mark as Applied
              </button>
              <button
                type="button"
                onClick={() => setShowApplyConfirmPrompt(false)}
                className="rounded-[10px] border border-[#A7F3D0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#065F46] hover:bg-emerald-100/50"
              >
                Not yet
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 2-Column Desktop Layout (<1024px collapses to single column, Apply rail drops cleanly below or integrates) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* LEFT MAIN COLUMN: Header + Role Summary + Structured Requirements + Job Description + Similar */}
        <div className="lg:col-span-8 space-y-6 min-w-0">
          <article className="loker-card p-5 sm:p-6 space-y-6">
            {/* Header with Right Attribution Meta */}
            <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
              <div className="flex items-start gap-3.5 min-w-0">
                <CompanyAvatar company={job.company} logoUrl={job.logoUrl} size="lg" />
                <div className="space-y-1.5 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-[#475569]">
                      {job.company.trim()}
                    </span>
                    <span className="text-[#CBD5E1]">·</span>
                    <span className="rounded-md bg-[#F1F5F9] px-2 py-0.5 text-xs font-medium text-[#475569]">
                      {job.category}
                    </span>
                    {match && <FitBadge tier={match.tier} />}
                  </div>
                  <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-[#0F172A]">
                    {job.title}
                  </h1>
                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-xs text-[#475569]">
                    <span className="inline-flex items-center gap-1 rounded-md bg-[#F1F5F9] px-2 py-0.5 font-medium">
                      <MapPin className="h-3.5 w-3.5 text-[#64748B]" />
                      {job.location} ({job.workSetup})
                    </span>
                    <span className="rounded-md bg-[#F1F5F9] px-2 py-0.5 font-medium">
                      {job.level}
                    </span>
                    {job.salaryRange && (
                      <span className="rounded-md bg-[#F1F5F9] px-2 py-0.5 font-semibold text-[#0F172A]">
                        {job.salaryRange}
                      </span>
                    )}
                  </div>
                </div>
              </div>

              <div className="shrink-0 text-xs text-[#64748B] sm:text-right">
                <span className="inline-flex items-center gap-1 rounded-full border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1 font-medium text-[#475569]">
                  {job.sourceName} · {job.verifiedAtLabel}
                </span>
              </div>
            </div>

            {/* Explainable Match Breakdown */}
            {match ? (
              <section className="rounded-[12px] border border-[#E2E8F0] bg-[#F8FAFC] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-xs font-bold uppercase tracking-wider text-[#64748B]">
                      Your Resume Fit Breakdown
                    </h2>
                    <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">
                      {match.tier} · {match.matchedMustHave.length} of {job.mustHaveSkills.length}{' '}
                      core skills in your Unified Fact Bank
                    </p>
                  </div>
                  {job.minYears > 2 && (
                    <span className="inline-flex items-center gap-1 rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-2.5 py-0.5 text-[11px] font-medium text-[#92400E]">
                      <AlertTriangle className="h-3 w-3 text-[#D97706]" />
                      Requires {job.minYears}+ yrs (you have ~1.5 yrs)
                    </span>
                  )}
                </div>

                <div className="grid sm:grid-cols-2 gap-3 pt-1">
                  <div>
                    <p className="text-[11px] font-medium text-[#64748B] mb-1.5">
                      Matched skills ({match.matchedMustHave.length})
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {match.matchedMustHave.length > 0 ? (
                        match.matchedMustHave.map((s) => (
                          <span
                            key={s}
                            className="inline-flex items-center gap-1 rounded-md border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-xs font-medium text-[#065F46]"
                          >
                            <Check className="h-3 w-3 text-[#059669]" />
                            {s}
                          </span>
                        ))
                      ) : (
                        <span className="text-xs text-[#64748B]">None detected yet</span>
                      )}
                    </div>
                  </div>

                  <div>
                    <p className="text-[11px] font-medium text-[#64748B] mb-1.5">
                      Missing core requirements ({match.missingMustHave.length})
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {match.missingMustHave.length > 0 ? (
                        match.missingMustHave.map((s) => (
                          <span
                            key={s}
                            className="rounded-md border border-dashed border-[#CBD5E1] bg-white px-2 py-0.5 text-xs font-medium text-[#475569]"
                          >
                            {s}
                          </span>
                        ))
                      ) : (
                        <span className="text-xs text-[#065F46] font-semibold">
                          All core skills covered!
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              </section>
            ) : (
              <section className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-[12px] border border-dashed border-[#C7D2FE] bg-[#EEF2FF]/50 p-4">
                <div>
                  <p className="text-sm font-semibold text-[#0F172A]">
                    See how your resume matches this role
                  </p>
                  <p className="text-xs text-[#475569]">
                    Check matched vs. missing skills before spending time on an application.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => openAuthModal(`Check your skill fit for ${job.title}.`)}
                  className="rounded-[10px] border border-[#C7D2FE] bg-white px-3.5 py-2 text-xs font-semibold text-[#4F46E5] hover:bg-[#EEF2FF] shrink-0 transition"
                >
                  Upload Resume to Check Fit
                </button>
              </section>
            )}

            {/* Role Summary — Caption strictly "AI-distilled summary" */}
            <section className="rounded-[12px] border border-[#C7D2FE]/80 border-l-[3px] border-l-[#4F46E5] bg-[#EEF2FF]/65 p-4 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="inline-flex items-center gap-1.5">
                  <Sparkles className="h-4 w-4 text-[#0EA5E9]" />
                  <h2 className="text-sm font-bold text-[#0F172A]">Role Summary</h2>
                </div>
                <span className="text-[11px] font-medium text-[#3730A3]">
                  AI-distilled summary
                </span>
              </div>
              <ul className="space-y-1.5 text-sm leading-relaxed text-[#0F172A]/90 list-disc pl-4">
                {job.summarySentences.map((sentence, i) => (
                  <li key={i}>{sentence}</li>
                ))}
              </ul>
            </section>

            {/* Structured Requirements */}
            <section className="space-y-3 border-t border-[#F1F5F9] pt-5">
              <h2 className="text-sm font-bold text-[#0F172A]">Structured Requirements</h2>
              <ul className="space-y-1.5 text-sm text-[#475569] list-disc pl-4">
                {job.keyRequirements.map((req, i) => (
                  <li key={i}>{req}</li>
                ))}
              </ul>

              <div className="pt-2 space-y-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs font-medium text-[#64748B] mr-1">Must-have:</span>
                  {job.mustHaveSkills.map((s) => {
                    const isMatched = match?.matchedMustHave.includes(s);
                    return (
                      <span
                        key={s}
                        className={
                          isMatched
                            ? 'inline-flex items-center gap-1 rounded-md border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-xs font-medium text-[#065F46]'
                            : 'rounded-md border border-[#E2E8F0] bg-[#F1F5F9] px-2 py-0.5 text-xs font-medium text-[#334155]'
                        }
                      >
                        {isMatched && <Check className="h-3 w-3 text-[#059669]" />}
                        {s}
                      </span>
                    );
                  })}
                </div>
                {job.niceToHaveSkills.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-medium text-[#64748B] mr-1">Nice-to-have:</span>
                    {job.niceToHaveSkills.map((s) => {
                      const isNiceMatched = match?.matchedNiceToHave.includes(s);
                      return (
                        <span
                          key={s}
                          className={
                            isNiceMatched
                              ? 'inline-flex items-center gap-1 rounded-md border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-xs font-medium text-[#065F46]'
                              : 'rounded-md border border-[#E2E8F0] bg-white px-2 py-0.5 text-xs text-[#64748B]'
                          }
                        >
                          {isNiceMatched && <Check className="h-3 w-3 text-[#059669]" />}
                          {s}
                        </span>
                      );
                    })}
                  </div>
                )}
              </div>
            </section>

            {/* Full Job Description — integrated cleanly without "From the original posting" or "raw" */}
            <section className="space-y-3 border-t border-[#F1F5F9] pt-5">
              <h2 className="text-sm font-bold text-[#0F172A]">Job Description</h2>
              <div className="space-y-3.5 text-sm leading-relaxed text-[#334155] whitespace-pre-line">
                {job.rawDescription.map((paragraph, idx) => (
                  <p key={idx}>{paragraph}</p>
                ))}
              </div>
              <div className="pt-2">
                <a
                  href={job.sourcePostUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-[#4F46E5] underline underline-offset-4 hover:text-[#4338CA]"
                >
                  Read full posting on {job.sourceName} ↗
                </a>
              </div>
            </section>
          </article>

          {/* Similar Active Jobs */}
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-[#0F172A]">
                {isClosed ? 'Active Similar Roles You Can Apply To Now' : 'Similar Verified Roles'}
              </h2>
              <span className="text-xs text-[#64748B]">3 active alternatives</span>
            </div>
            <div className="space-y-3">
              {similarJobs.map((sim) => (
                <JobCard key={sim.id} job={sim} compact />
              ))}
            </div>
          </section>
        </div>

        {/* RIGHT STICKY RAIL: Apply Card */}
        <aside className="lg:col-span-4 lg:sticky lg:top-20 space-y-4">
          <div className="loker-card p-5 space-y-4">
            <div className="flex items-start gap-3">
              <CompanyAvatar company={job.company} logoUrl={job.logoUrl} />
              <div className="min-w-0">
                <p className="text-xs font-semibold text-[#475569]">{job.company.trim()}</p>
                <h2 className="text-sm font-bold text-[#0F172A] leading-snug">{job.title}</h2>
                {match && (
                  <div className="mt-1.5">
                    <FitBadge tier={match.tier} />
                  </div>
                )}
              </div>
            </div>

            <dl className="space-y-2 border-y border-[#F1F5F9] py-3.5 text-xs">
              {job.salaryRange && (
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#64748B]">Salary</dt>
                  <dd className="font-semibold text-[#0F172A]">{job.salaryRange}</dd>
                </div>
              )}
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#64748B]">Level</dt>
                <dd className="font-medium text-[#0F172A]">{job.level}</dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#64748B]">Work setup</dt>
                <dd className="font-medium text-[#0F172A]">
                  {job.workSetup} · {job.location}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#64748B]">Verification</dt>
                <dd className="inline-flex items-center gap-1 font-medium text-[#065F46]">
                  <Clock className="h-3 w-3 text-[#059669]" />
                  {job.verifiedAtLabel}
                </dd>
              </div>
            </dl>

            {/* Primary & Secondary Action Buttons */}
            <div className="space-y-2">
              <button
                type="button"
                disabled={isClosed || quotaBlocked}
                onClick={handleAdaptResume}
                className="inline-flex w-full items-center justify-center gap-2 rounded-[10px] bg-[#4F46E5] px-4 py-2.5 text-sm font-semibold text-white shadow-2xs transition hover:bg-[#4338CA] disabled:cursor-not-allowed disabled:bg-[#E2E8F0] disabled:text-[#64748B]"
              >
                {quotaBlocked ? (
                  <>
                    <Lock className="h-4 w-4" />
                    Adapt Limit Reached (0/5)
                  </>
                ) : (
                  <>
                    <FileCheck2 className="h-4 w-4" />
                    {existingDraft ? 'Open Resume Studio' : 'Adapt Resume'}
                  </>
                )}
              </button>

              <button
                type="button"
                disabled={isClosed}
                onClick={handleApplyExternal}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#CBD5E1] bg-white px-4 py-2.5 text-sm font-medium text-[#0F172A] transition hover:border-[#94A3B8] hover:bg-[#F8FAFC] disabled:cursor-not-allowed disabled:border-[#E2E8F0] disabled:bg-[#F1F5F9] disabled:text-[#94A3B8]"
              >
                <span>Apply on {job.sourceName}</span>
                <ExternalLink className="h-3.5 w-3.5" />
              </button>

              {quotaBlocked ? (
                <p className="text-[11px] text-[#92400E] leading-relaxed">
                  Daily limit reached (5/5 tailored resumes used). Resets at 00:00 WIB. Direct apply
                  remains open.
                </p>
              ) : (
                isLoggedIn &&
                !isClosed && (
                  <p className="text-[11px] text-[#64748B] text-center">
                    {existingDraft
                      ? '✦ Draft saved (0 credits to re-open)'
                      : `✦ ${tailorQuotaRemaining} of 5 daily resume adapts left`}
                  </p>
                )
              )}
            </div>

            {/* Tracker Status Selector / Save Control */}
            <div className="border-t border-[#F1F5F9] pt-3.5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-[#475569]">Tracker status</span>
                {app ? (
                  <select
                    aria-label="Update tracker stage"
                    value={app.stage}
                    onChange={(e) =>
                      upsertApplicationStage(job.id, e.target.value as ApplicationStage)
                    }
                    className="rounded-[8px] border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-1 text-xs font-semibold text-[#3730A3] focus:border-[#4F46E5] focus:outline-none"
                  >
                    {SELECTABLE_STAGES.map((st) => (
                      <option key={st} value={st}>
                        {st}
                      </option>
                    ))}
                  </select>
                ) : (
                  <button
                    type="button"
                    onClick={handleSave}
                    className="inline-flex items-center gap-1.5 rounded-[8px] border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1 text-xs font-medium text-[#0F172A] hover:border-[#CBD5E1] hover:bg-[#F1F5F9]"
                  >
                    <Bookmark className="h-3.5 w-3.5 text-[#64748B]" />
                    Save to Tracker
                  </button>
                )}
              </div>

              {app && (
                <p className="flex items-center gap-1 text-[11px] text-[#64748B]">
                  <BookmarkCheck className="h-3.5 w-3.5 text-[#4F46E5]" />
                  <span>Tracked · updated {app.updatedAtLabel}</span>
                </p>
              )}
            </div>

            {/* Report Closed Action */}
            {!isClosed && (
              <div className="border-t border-[#F1F5F9] pt-3 flex items-center justify-between text-xs text-[#64748B]">
                <span>Listing no longer open?</span>
                <button
                  type="button"
                  onClick={() => reportJobClosed(job.id)}
                  className="inline-flex items-center gap-1 font-medium text-[#64748B] hover:text-[#0F172A] transition"
                >
                  <Flag className="h-3 w-3" />
                  Report closed
                </button>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
};
