import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom';
import {
  Briefcase,
  ChevronDown,
  ChevronUp,
  FilePlus2,
  FolderKanban,
  LogOut,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  UserCheck,
  X,
} from 'lucide-react';
import { DemoPreset, useDemo } from '../context/DemoContext';
import { AuthUploadModal } from './AuthUploadModal';

const getInitials = (fullName: string): string => {
  const parts = fullName.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return 'U';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
};

export const Layout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const {
    isLoggedIn,
    accountEmail,
    baseResume,
    dailyPicks,
    applications,
    drafts,
    tailorQuotaRemaining,
    parseQuotaRemaining,
    openAuthModal,
    signOut,
    toastMessage,
    clearToast,
    applyDemoPreset,
    activePreset,
    resetDemo,
  } = useDemo();

  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const navigate = useNavigate();
  const location = useLocation();

  const isWideStudio = location.pathname.startsWith('/tailor');
  const isJobsHome = location.pathname === '/jobs';

  // Close avatar dropdown on route navigation
  useEffect(() => {
    setAccountMenuOpen(false);
  }, [location.pathname]);

  // Close avatar dropdown on outside click or Escape
  useEffect(() => {
    if (!accountMenuOpen) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (accountMenuRef.current && !accountMenuRef.current.contains(e.target as Node)) {
        setAccountMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setAccountMenuOpen(false);
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [accountMenuOpen]);

  // Subtle non-numeric dot if user has an unfinished Resume Ready / unverified draft
  const hasUnfinishedDraft = useMemo(() => {
    if (!isLoggedIn) return false;
    return applications.some(
      (app) =>
        app.stage === 'Resume Ready' ||
        drafts[app.jobId]?.bullets.some((b) => b.status === 'unverified')
    );
  }, [isLoggedIn, applications, drafts]);

  const hasUnreadDailyPicks = useMemo(() => {
    if (!isLoggedIn) return false;
    return dailyPicks.jobIds.some(
      (id) => !dailyPicks.reviewedIds.includes(id) && !dailyPicks.dismissedIds.includes(id)
    );
  }, [isLoggedIn, dailyPicks]);

  const userInitials = useMemo(() => getInitials(baseResume.fullName), [baseResume.fullName]);
  const firstName = useMemo(
    () => baseResume.fullName.trim().split(/\s+/)[0] || 'Account',
    [baseResume.fullName]
  );

  const handleProtectedNav = (e: React.MouseEvent, targetPath: string, label: string) => {
    if (!isLoggedIn) {
      e.preventDefault();
      openAuthModal(`Sign in and upload your resume to access ${label}.`, () => {
        navigate(targetPath);
      });
    }
  };

  const presets: { id: DemoPreset; label: string; desc: string }[] = [
    { id: 'logged_out', label: '1. Public Visitor', desc: 'Logged out, 1-step upload modal' },
    {
      id: 'returning_stored',
      label: '2. Returning · CV Stored',
      desc: '3 CVs in Vault, zero re-upload',
    },
    { id: 'matched', label: '3. Freshly Matched', desc: 'Just uploaded CV, 3/5 adapts left' },
    { id: 'parse_failed', label: '4. CV Parse Failed', desc: 'Scanned PDF error state' },
    { id: 'quota_exhausted', label: '5. Quota 0/5 Left', desc: 'Daily limit hit, stored CV active' },
  ];

  return (
    <div className="min-h-screen flex flex-col bg-[#F8FAFC] text-[#0F172A]">
      {/* Ultra-Clean Top Header: Logo + 3 Primary Nav Items on Left, 1 Element on Right */}
      <header className="sticky top-0 z-30 border-b border-[#E2E8F0] bg-white/90 backdrop-blur-md no-print">
        <div
          className={`mx-auto flex h-14 items-center justify-between px-4 sm:px-6 ${
            isWideStudio ? 'max-w-7xl' : 'max-w-6xl'
          }`}
        >
          <div className="flex items-center gap-6">
            <Link to="/jobs" className="flex items-center gap-2 group">
              <span className="flex h-7 w-7 items-center justify-center rounded-[9px] bg-[#4F46E5] text-xs font-bold text-white shadow-2xs transition group-hover:bg-[#4338CA]">
                L
              </span>
              <span className="font-heading text-sm font-bold tracking-tight text-[#0F172A]">
                Loker
              </span>
              <span className="hidden sm:inline-block rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 text-[10px] font-semibold text-[#3730A3]">
                ID Beta
              </span>
            </Link>

            <nav className="hidden md:flex items-center gap-1 text-sm">
              <NavLink
                to="/jobs"
                className={({ isActive }) =>
                  `rounded-[10px] px-3 py-1.5 font-medium transition ${
                    isActive
                      ? 'bg-[#EEF2FF] text-[#3730A3]'
                      : 'text-[#475569] hover:bg-[#F1F5F9] hover:text-[#0F172A]'
                  }`
                }
              >
                Jobs
                {hasUnreadDailyPicks && (
                  <span
                    title="New Daily Picks ready"
                    className="ml-1.5 inline-block h-1.5 w-1.5 rounded-full bg-[#4F46E5] align-middle"
                  />
                )}
              </NavLink>
              <NavLink
                to="/tracker"
                onClick={(e) => handleProtectedNav(e, '/tracker', 'Tracker')}
                className={({ isActive }) =>
                  `inline-flex items-center gap-1.5 rounded-[10px] px-3 py-1.5 font-medium transition ${
                    isActive
                      ? 'bg-[#EEF2FF] text-[#3730A3]'
                      : 'text-[#475569] hover:bg-[#F1F5F9] hover:text-[#0F172A]'
                  }`
                }
              >
                <span>Tracker</span>
                {hasUnfinishedDraft && (
                  <span
                    title="Tailored resume draft ready to review"
                    className="h-1.5 w-1.5 rounded-full bg-[#D97706]"
                  />
                )}
              </NavLink>
              <NavLink
                to="/profile"
                onClick={(e) => handleProtectedNav(e, '/profile', 'Resume')}
                className={({ isActive }) =>
                  `rounded-[10px] px-3 py-1.5 font-medium transition ${
                    isActive
                      ? 'bg-[#EEF2FF] text-[#3730A3]'
                      : 'text-[#475569] hover:bg-[#F1F5F9] hover:text-[#0F172A]'
                  }`
                }
              >
                Resume
              </NavLink>
            </nav>
          </div>

          <div className="flex items-center">
            {isLoggedIn ? (
              <div className="relative" ref={accountMenuRef}>
                <button
                  type="button"
                  onClick={() => setAccountMenuOpen((prev) => !prev)}
                  aria-expanded={accountMenuOpen}
                  aria-haspopup="menu"
                  className="inline-flex items-center gap-1.5 rounded-full border border-[#E2E8F0] bg-white py-1 pl-1.5 pr-2.5 text-xs font-semibold text-[#0F172A] shadow-2xs transition hover:border-[#C7D2FE] hover:bg-[#F8FAFC]"
                >
                  <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[#4F46E5] text-[10px] font-bold text-white">
                    {userInitials}
                  </span>
                  <span className="text-[#CBD5E1]" aria-hidden="true">
                    ·
                  </span>
                  <span>{firstName}</span>
                  <ChevronDown
                    className={`h-3.5 w-3.5 text-[#64748B] transition-transform ${
                      accountMenuOpen ? 'rotate-180' : ''
                    }`}
                  />
                </button>

                {accountMenuOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 mt-2 w-60 rounded-[14px] border border-[#E2E8F0] bg-white p-1.5 shadow-xl z-40"
                  >
                    {/* User Identity + Daily Quota Status Row */}
                    <div className="px-2.5 py-2 border-b border-[#F1F5F9]">
                      <p className="truncate text-xs font-semibold text-[#0F172A]">
                        {baseResume.fullName}
                      </p>
                      <p className="truncate text-[11px] text-[#64748B]">{accountEmail}</p>
                      <div
                        title="Resets daily at 00:00 WIB"
                        className={`mt-2 flex items-center gap-1.5 rounded-[8px] border px-2 py-1 text-[11px] font-semibold ${
                          tailorQuotaRemaining === 0
                            ? 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]'
                            : 'border-[#C7D2FE] bg-[#EEF2FF] text-[#3730A3]'
                        }`}
                      >
                        <Sparkles
                          className={`h-3 w-3 shrink-0 ${
                            tailorQuotaRemaining === 0 ? 'text-[#D97706]' : 'text-[#0EA5E9]'
                          }`}
                        />
                        <span>✦ {tailorQuotaRemaining} of 5 daily adapts left</span>
                      </div>
                    </div>

                    <div className="py-1 space-y-0.5">
                      <Link
                        role="menuitem"
                        to="/tailor/custom"
                        onClick={() => setAccountMenuOpen(false)}
                        className="flex items-center gap-2 rounded-[9px] px-2.5 py-2 text-xs font-medium text-[#0F172A] hover:bg-[#F8FAFC] transition"
                      >
                        <FilePlus2 className="h-3.5 w-3.5 text-[#4F46E5]" />
                        <span>Paste external JD</span>
                      </Link>
                      <Link
                        role="menuitem"
                        to="/profile"
                        onClick={() => setAccountMenuOpen(false)}
                        className="flex items-center gap-2 rounded-[9px] px-2.5 py-2 text-xs font-medium text-[#0F172A] hover:bg-[#F8FAFC] transition"
                      >
                        <UserCheck className="h-3.5 w-3.5 text-[#475569]" />
                        <span>Stored CV & Preferences</span>
                      </Link>
                    </div>

                    <div className="border-t border-[#F1F5F9] pt-1">
                      <button
                        role="menuitem"
                        type="button"
                        onClick={() => {
                          setAccountMenuOpen(false);
                          signOut();
                        }}
                        className="flex w-full items-center gap-2 rounded-[9px] px-2.5 py-2 text-left text-xs font-medium text-[#64748B] hover:bg-[#F8FAFC] hover:text-[#0F172A] transition"
                      >
                        <LogOut className="h-3.5 w-3.5" />
                        <span>Sign out</span>
                      </button>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <button
                type="button"
                onClick={() =>
                  openAuthModal('Upload your CV once to see fit tiers across active jobs.')
                }
                className="inline-flex items-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-3.5 py-1.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#4338CA]"
              >
                Match My Resume
              </button>
            )}
          </div>
        </div>
      </header>

      {/* Toast Notification */}
      {toastMessage && (
        <div className="fixed top-16 left-1/2 z-50 -translate-x-1/2 px-4 w-full max-w-md no-print">
          <div className="flex items-center justify-between gap-3 rounded-[12px] border border-[#1E293B] bg-[#0F172A] px-4 py-2.5 text-xs font-medium text-white shadow-lg">
            <span>{toastMessage}</span>
            <button
              type="button"
              onClick={clearToast}
              className="text-[#94A3B8] hover:text-white shrink-0"
              aria-label="Dismiss notification"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Subtle Radial Indigo Top Glow exclusively on /jobs */}
      <div className={isJobsHome ? 'loker-hero-glow flex-1 flex flex-col' : 'flex-1 flex flex-col'}>
        {/* Main Content */}
        <main
          className={`mx-auto w-full flex-1 px-4 pt-6 pb-24 md:pb-16 sm:px-6 ${
            isWideStudio ? 'max-w-7xl' : 'max-w-6xl'
          }`}
        >
          {children}
        </main>
      </div>

      {/* Mobile Bottom Navigation — Clean 3 Primary Tabs: Jobs · Tracker · Resume */}
      <nav className="fixed bottom-0 inset-x-0 z-30 border-t border-[#E2E8F0] bg-white/95 backdrop-blur-md md:hidden no-print">
        <div className="grid grid-cols-3 h-14 text-[11px]">
          <NavLink
            to="/jobs"
            className={({ isActive }) =>
              `relative flex flex-col items-center justify-center gap-0.5 font-medium transition ${
                isActive ? 'text-[#4F46E5]' : 'text-[#64748B]'
              }`
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <span className="absolute top-0 h-0.5 w-10 rounded-b-full bg-[#4F46E5]" />
                )}
                <span className="relative">
                  <Briefcase className="h-4 w-4" />
                  {hasUnreadDailyPicks && (
                    <span className="absolute -right-1 -top-1 h-1.5 w-1.5 rounded-full bg-[#4F46E5]" />
                  )}
                </span>
                <span>Jobs</span>
              </>
            )}
          </NavLink>
          <NavLink
            to="/tracker"
            onClick={(e) => handleProtectedNav(e, '/tracker', 'Tracker')}
            className={({ isActive }) =>
              `relative flex flex-col items-center justify-center gap-0.5 font-medium transition ${
                isActive ? 'text-[#4F46E5]' : 'text-[#64748B]'
              }`
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <span className="absolute top-0 h-0.5 w-10 rounded-b-full bg-[#4F46E5]" />
                )}
                <div className="relative">
                  <FolderKanban className="h-4 w-4" />
                  {hasUnfinishedDraft && (
                    <span className="absolute -top-0.5 -right-1.5 h-1.5 w-1.5 rounded-full bg-[#D97706]" />
                  )}
                </div>
                <span>Tracker</span>
              </>
            )}
          </NavLink>
          <NavLink
            to="/profile"
            onClick={(e) => handleProtectedNav(e, '/profile', 'Resume')}
            className={({ isActive }) =>
              `relative flex flex-col items-center justify-center gap-0.5 font-medium transition ${
                isActive ? 'text-[#4F46E5]' : 'text-[#64748B]'
              }`
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <span className="absolute top-0 h-0.5 w-10 rounded-b-full bg-[#4F46E5]" />
                )}
                <UserCheck className="h-4 w-4" />
                <span>Resume</span>
              </>
            )}
          </NavLink>
        </div>
      </nav>

      {/* Floating Demo Switcher for Portfolio Review */}
      <div className="fixed bottom-16 right-3 md:bottom-4 md:right-4 z-40 no-print">
        {switcherOpen ? (
          <div className="w-72 rounded-[16px] border border-[#E2E8F0] bg-white p-3.5 shadow-xl">
            <div className="flex items-center justify-between border-b border-[#F1F5F9] pb-2">
              <div className="flex items-center gap-1.5">
                <SlidersHorizontal className="h-3.5 w-3.5 text-[#4F46E5]" />
                <span className="text-xs font-semibold text-[#0F172A]">Prototype Demo States</span>
              </div>
              <button
                type="button"
                onClick={() => setSwitcherOpen(false)}
                className="rounded-md p-1 text-[#64748B] hover:bg-[#F1F5F9] hover:text-[#0F172A]"
              >
                <ChevronDown className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-2.5 space-y-1.5">
              {presets.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => applyDemoPreset(p.id)}
                  className={`w-full rounded-[10px] border px-2.5 py-2 text-left transition ${
                    activePreset === p.id
                      ? 'border-[#4F46E5] bg-[#EEF2FF] text-[#3730A3]'
                      : 'border-[#E2E8F0] bg-[#F8FAFC] text-[#0F172A] hover:bg-[#F1F5F9]'
                  }`}
                >
                  <div className="text-xs font-semibold">{p.label}</div>
                  <div
                    className={`text-[11px] ${
                      activePreset === p.id ? 'text-[#4338CA]' : 'text-[#64748B]'
                    }`}
                  >
                    {p.desc}
                  </div>
                </button>
              ))}
            </div>

            <div className="mt-2.5 space-y-1.5 border-t border-[#F1F5F9] pt-2.5 text-[11px]">
              <div className="flex items-center justify-between text-[#64748B] px-1">
                <span>
                  Quotas: {parseQuotaRemaining}/1 parse · {tailorQuotaRemaining}/5 adapts
                </span>
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    if (!isLoggedIn) applyDemoPreset('matched');
                    navigate('/tailor/job-fr-2');
                    setSwitcherOpen(false);
                  }}
                  className="rounded-[10px] border border-[#FDE68A] bg-[#FFFBEB] px-2 py-1.5 font-medium text-[#92400E] hover:bg-amber-100/80 text-center"
                >
                  Red/Yellow Draft
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (!isLoggedIn) applyDemoPreset('matched');
                    navigate('/jobs/job-closed-1');
                    setSwitcherOpen(false);
                  }}
                  className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-2 py-1.5 font-medium text-[#475569] hover:bg-[#F1F5F9] text-center"
                >
                  Closed Job View
                </button>
              </div>
              <button
                type="button"
                onClick={resetDemo}
                className="mt-1 inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#E2E8F0] px-2.5 py-1.5 font-medium text-[#475569] hover:bg-[#F8FAFC]"
              >
                <RotateCcw className="h-3 w-3" />
                Reset Demo Data
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setSwitcherOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-full border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] shadow-md hover:border-[#C7D2FE] hover:bg-[#F8FAFC] transition"
          >
            <SlidersHorizontal className="h-3.5 w-3.5 text-[#4F46E5]" />
            <span>Demo Switcher</span>
            <ChevronUp className="h-3.5 w-3.5 text-[#64748B]" />
          </button>
        )}
      </div>

      <AuthUploadModal />
    </div>
  );
};
