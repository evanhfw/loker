import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bookmark, BookmarkCheck, Check, Clock, MapPin, Sparkles } from 'lucide-react';
import { FitTier, Job } from '../types';
import { useDemo } from '../context/DemoContext';

/**
 * Controlled soft pastel palette for 44px company avatars.
 * Keeps yellow/amber and red strictly reserved for Fact Check warnings.
 */
const AVATAR_PALETTES = [
  'bg-[#EEF2FF] text-[#3730A3] border-[#C7D2FE]', // Soft Indigo
  'bg-[#F0F9FF] text-[#075985] border-[#BAE6FD]', // Soft Sky
  'bg-[#ECFDF5] text-[#065F46] border-[#A7F3D0]', // Soft Emerald
  'bg-[#F5F3FF] text-[#5B21B6] border-[#DDD6FE]', // Soft Violet
  'bg-[#ECFEFF] text-[#155E75] border-[#A5F3FC]', // Soft Cyan
  'bg-[#F1F5F9] text-[#334155] border-[#CBD5E1]', // Soft Slate
];

const getCompanyInitials = (companyName: string): string => {
  const cleaned = companyName
    .trim()
    .replace(/^PT\s+/i, '')
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .trim();
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return 'CO';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
};

const getCompanyPalette = (companyName: string): string => {
  let hash = 0;
  const trimmed = companyName.trim();
  for (let i = 0; i < trimmed.length; i += 1) {
    hash = (hash * 31 + trimmed.charCodeAt(i)) >>> 0;
  }
  return AVATAR_PALETTES[hash % AVATAR_PALETTES.length];
};

export const CompanyAvatar: React.FC<{
  company: string;
  logoUrl?: string;
  size?: 'md' | 'lg';
}> = ({ company, logoUrl, size = 'md' }) => {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [logoUrl]);

  const initials = getCompanyInitials(company);
  const palette = getCompanyPalette(company);
  const dims = size === 'lg' ? 'h-12 w-12 text-sm' : 'h-11 w-11 text-xs';

  if (logoUrl && !imgFailed) {
    return (
      <img
        src={logoUrl}
        alt={`${company.trim()} logo`}
        loading="lazy"
        onError={() => setImgFailed(true)}
        className={`${dims} shrink-0 rounded-xl object-cover select-none`}
      />
    );
  }

  return (
    <div
      aria-hidden="true"
      className={`flex ${dims} shrink-0 items-center justify-center rounded-xl border font-heading font-bold tracking-tight select-none ${palette}`}
    >
      {initials}
    </div>
  );
};

export const FitBadge: React.FC<{ tier: FitTier }> = ({ tier }) => {
  const styles: Record<FitTier, { pill: string; dot: string }> = {
    'Strong Fit': {
      pill: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]',
      dot: 'bg-[#10B981]',
    },
    'Good Fit': {
      pill: 'border-[#BAE6FD] bg-[#F0F9FF] text-[#075985]',
      dot: 'bg-[#0EA5E9]',
    },
    'Partial Fit': {
      pill: 'border-[#CBD5E1] bg-[#F1F5F9] text-[#334155]',
      dot: 'bg-[#94A3B8]',
    },
  };

  const current = styles[tier];

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${current.pill}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${current.dot}`} />
      {tier}
    </span>
  );
};

export const JobCard: React.FC<{
  job: Job;
  compact?: boolean;
  onOpen?: () => void;
  pickMeta?: {
    isNew: boolean;
    reasons: string[];
    onDismiss: (reason?: string) => void;
  };
}> = ({ job, compact = false, onOpen, pickMeta }) => {
  const { isLoggedIn, getMatchForJob, getApplication, toggleSaveJob, openAuthModal } = useDemo();
  const match = getMatchForJob(job);
  const app = getApplication(job.id);
  const [showPickReasons, setShowPickReasons] = useState(false);

  const handleSave = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!isLoggedIn) {
      openAuthModal(`Sign in to save "${job.title}" to your tracker.`, () => {
        toggleSaveJob(job.id);
      });
      return;
    }
    toggleSaveJob(job.id);
  };

  const stopCardNavigation = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
  };

  return (
    <Link
      to={`/jobs/${job.id}`}
      onClick={onOpen}
      className={`group loker-card-interactive block p-4 sm:p-5 ${
        pickMeta?.isNew ? 'border-l-[3px] border-l-[#4F46E5]' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-start gap-3.5 min-w-0">
          {/* Source of color #1: Self-hosted 44px company logo with initial fallback */}
          <CompanyAvatar company={job.company} logoUrl={job.logoUrl} />

          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold text-[#475569]">{job.company.trim()}</span>
              <span className="text-[#CBD5E1]">·</span>
              <span className="rounded-md bg-[#F1F5F9] px-1.5 py-0.5 text-[11px] font-medium text-[#475569]">
                {job.category}
              </span>
              {pickMeta?.isNew && (
                <span className="rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-1.5 py-0.5 text-[10px] font-semibold text-[#3730A3]">
                  New pick
                </span>
              )}
              {app && (
                <span className="rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-1.5 py-0.5 text-[11px] font-medium text-[#334155]">
                  Tracker: {app.stage}
                </span>
              )}
            </div>
            <h3 className="mt-1 text-base font-bold tracking-tight text-[#0F172A] transition-colors group-hover:text-[#4F46E5]">
              {job.title}
            </h3>
          </div>
        </div>

        {/* Source of color #2: Semantic Fit Badge + Neutral Bookmark */}
        <div className="flex items-center gap-2 shrink-0">
          {match && <FitBadge tier={match.tier} />}
          <button
            type="button"
            onClick={handleSave}
            aria-label={app ? 'Saved in Applications' : 'Save job'}
            className={`rounded-[10px] border p-1.5 transition ${
              app
                ? 'border-[#C7D2FE] bg-[#EEF2FF] text-[#4F46E5]'
                : 'border-[#E2E8F0] bg-white text-[#64748B] hover:border-[#CBD5E1] hover:text-[#0F172A]'
            }`}
          >
            {app ? <BookmarkCheck className="h-4 w-4" /> : <Bookmark className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {/* Strictly Neutral Metadata Chips (Color budget respected) */}
      <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs text-[#475569]">
        <span className="inline-flex items-center gap-1 rounded-md bg-[#F1F5F9] px-2 py-0.5 font-medium text-[#475569]">
          <MapPin className="h-3 w-3 text-[#64748B]" />
          {job.location} · {job.workSetup}
        </span>
        <span className="rounded-md bg-[#F1F5F9] px-2 py-0.5 font-medium text-[#475569]">
          {job.level}
        </span>
        {job.salaryRange && (
          <span className="rounded-md bg-[#F1F5F9] px-2 py-0.5 font-semibold text-[#0F172A]">
            {job.salaryRange}
          </span>
        )}
        <span className="inline-flex items-center gap-1 px-1.5 py-0.5 text-[11px] text-[#64748B]">
          <Clock className="h-3 w-3 text-[#64748B]" />
          {job.verifiedAtLabel} via {job.sourceName}
        </span>
      </div>

      {!compact && (
        <p className="mt-2.5 text-sm leading-relaxed text-[#475569] line-clamp-2">
          {job.summarySentences[0]} {job.summarySentences[1]}
        </p>
      )}

      {pickMeta && (
        <div className="mt-3 rounded-[10px] border border-[#C7D2FE] bg-[#EEF2FF]/55 px-2.5 py-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#4338CA]">
              <Sparkles className="h-3 w-3" />
              Why this pick
            </span>
            {pickMeta.reasons.map((reason) => (
              <span
                key={reason}
                className="rounded-md border border-[#C7D2FE] bg-white px-1.5 py-0.5 text-[10px] font-medium text-[#334155]"
              >
                {reason}
              </span>
            ))}
            <button
              type="button"
              onClick={(e) => {
                stopCardNavigation(e);
                setShowPickReasons((prev) => !prev);
              }}
              className="ml-auto rounded-md border border-[#C7D2FE] bg-white px-2 py-0.5 text-[10px] font-medium text-[#475569] transition hover:border-[#A5B4FC] hover:text-[#0F172A]"
            >
              Not for me
            </button>
          </div>
          {showPickReasons && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-[#C7D2FE]/70 pt-2">
              <span className="text-[10px] text-[#475569]">
                Hide this job? Optional reason:
              </span>
              {['Too junior', 'Wrong stack', 'Location', 'Just not interested'].map((reason) => (
                <button
                  key={reason}
                  type="button"
                  onClick={(e) => {
                    stopCardNavigation(e);
                    pickMeta.onDismiss(reason);
                  }}
                  className="rounded-md border border-[#C7D2FE] bg-white px-1.5 py-0.5 text-[10px] font-medium text-[#475569] transition hover:bg-[#EEF2FF] hover:text-[#3730A3]"
                >
                  {reason}
                </button>
              ))}
              <button
                type="button"
                onClick={(e) => {
                  stopCardNavigation(e);
                  pickMeta.onDismiss();
                }}
                className="text-[10px] font-medium text-[#64748B] underline underline-offset-2 hover:text-[#0F172A]"
              >
                Hide without reason
              </button>
            </div>
          )}
        </div>
      )}

      {/* Explainable Skill Breakdown — Neutral chips on card to preserve strict 2-color budget */}
      <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-[#F1F5F9] pt-2.5">
        {match ? (
          <>
            <span className="mr-1 text-xs font-medium text-[#475569]">
              {match.matchedMustHave.length} of {job.mustHaveSkills.length} core skills:
            </span>
            {match.matchedMustHave.map((skill) => (
              <span
                key={skill}
                className="inline-flex items-center gap-1 rounded-md border border-[#CBD5E1] bg-[#F8FAFC] px-2 py-0.5 text-[11px] font-medium text-[#0F172A]"
              >
                <Check className="h-3 w-3 text-[#059669]" />
                {skill}
              </span>
            ))}
            {match.missingMustHave.slice(0, 3).map((skill) => (
              <span
                key={skill}
                className="inline-flex items-center rounded-md border border-[#E2E8F0] bg-white px-2 py-0.5 text-[11px] text-[#64748B]"
              >
                Missing: {skill}
              </span>
            ))}
            {match.missingMustHave.length > 3 && (
              <span className="text-[11px] text-[#64748B]">
                +{match.missingMustHave.length - 3} more
              </span>
            )}
          </>
        ) : (
          job.mustHaveSkills.map((skill) => (
            <span
              key={skill}
              className="rounded-md border border-[#E2E8F0] bg-[#F8FAFC] px-2 py-0.5 text-[11px] font-medium text-[#475569]"
            >
              {skill}
            </span>
          ))
        )}
      </div>
    </Link>
  );
};
