import React, { useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  Check,
  CheckCircle2,
  Download,
  FilePlus2,
  FileText,
  FolderSync,
  Layers,
  Lock,
  LogOut,
  Mail,
  Pencil,
  Plus,
  RefreshCw,
  Shield,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  User,
  X,
} from 'lucide-react';
import { useDemo } from '../context/DemoContext';
import { DailyPicksCadence, JobLevel, WorkSetup } from '../types';

type ProfileTab = 'insights' | 'vault' | 'preferences';

const FUNCTION_OPTIONS = [
  'Data & Analytics',
  'Risk, Fraud & Compliance',
  'Product & Tech',
  'Finance & Accounting',
  'Operations & Supply Chain',
  'Marketing & Growth',
];

const WORK_SETUP_OPTIONS: WorkSetup[] = ['Remote', 'Hybrid', 'On-site'];

const LEVEL_OPTIONS: JobLevel[] = [
  'Entry / Fresh Grad',
  'Junior (1–3 yrs)',
  'Mid-Senior (3–6 yrs)',
];

const LOCATION_OPTIONS = [
  'Jakarta / Remote Indonesia',
  'Greater Jakarta (Jabodetabek)',
  'Anywhere in Indonesia (Remote)',
  'Bandung / Surabaya / Yogyakarta',
];

const DAILY_PICKS_OPTIONS: DailyPicksCadence[] = ['Daily', 'Weekly', 'Off'];

const hasMetricInText = (text: string): boolean => /\d/.test(text);

export const ProfilePage: React.FC = () => {
  const {
    isLoggedIn,
    accountEmail,
    storedCvs,
    jobPreferences,
    baseResume,
    jobs,
    parseQuotaRemaining,
    tailorQuotaRemaining,
    downloadStoredCv,
    replaceStoredCv,
    removeStoredCv,
    addStoredCvToVault,
    updateStoredCvRoleTag,
    toggleStoredCvMemory,
    toggleFactApproved,
    updateJobPreferences,
    updateBaseResumeSkills,
    updateFactText,
    addFactToRole,
    deleteFactFromRole,
    signOut,
    deleteAccountDemo,
    openAuthModal,
    showToast,
  } = useDemo();

  const [activeSubTab, setActiveSubTab] = useState<ProfileTab>('insights');

  // Vault states
  const [editingTagCvId, setEditingTagCvId] = useState<string | null>(null);
  const [tagInputValue, setTagInputValue] = useState('');
  const [confirmRemoveCvId, setConfirmRemoveCvId] = useState<string | null>(null);
  const [uploadRoleTag, setUploadRoleTag] = useState('AML & Compliance');

  // Fact bank & skills states
  const [newSkill, setNewSkill] = useState('');
  const [editingFactId, setEditingFactId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState('');
  const [addingRoleId, setAddingRoleId] = useState<string | null>(null);
  const [newFactText, setNewFactText] = useState('');
  const [highlightUnquantifiedOnly, setHighlightUnquantifiedOnly] = useState(false);

  // Account state
  const [confirmDeleteAccount, setConfirmDeleteAccount] = useState(false);

  const factBankRef = useRef<HTMLDivElement | null>(null);

  const allFacts = useMemo(
    () =>
      baseResume.roles.flatMap((role) =>
        role.facts.map((fact) => ({
          ...fact,
          roleTitle: role.title,
          company: role.company.trim(),
        }))
      ),
    [baseResume.roles]
  );

  const quantifiedFactsCount = useMemo(
    () => allFacts.filter((f) => hasMetricInText(f.text)).length,
    [allFacts]
  );

  const unquantifiedFacts = useMemo(
    () => allFacts.filter((f) => !hasMetricInText(f.text)),
    [allFacts]
  );

  const activeCvsCount = useMemo(
    () => storedCvs.filter((c) => c.includeInAiMemory !== false).length,
    [storedCvs]
  );

  const activeJobsCount = useMemo(
    () => jobs.filter((j) => j.status === 'active').length,
    [jobs]
  );

  if (!isLoggedIn) {
    return (
      <div className="loker-card p-8 text-center space-y-3">
        <h1 className="text-lg font-bold text-[#0F172A]">
          Multi-CV Vault & Unified Fact Bank
        </h1>
        <p className="text-xs text-[#64748B] max-w-md mx-auto leading-relaxed">
          Store up to 5 role-specific CVs privately in your account. Loker deduplicates your
          verified achievements across CVs so AI never forgets past skills or invents fake claims.
        </p>
        <button
          type="button"
          onClick={() =>
            openAuthModal('Upload your CV once to unlock CV Insights and Unified Fact Bank.')
          }
          className="rounded-[10px] bg-[#4F46E5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#4338CA]"
        >
          Sign In & Load CV Vault
        </button>
      </div>
    );
  }

  const handleAddSkill = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = newSkill.trim();
    if (!cleaned) return;
    if (baseResume.skills.some((s) => s.toLowerCase() === cleaned.toLowerCase())) {
      showToast(`"${cleaned}" is already in your Unified Fact Bank.`);
      return;
    }
    updateBaseResumeSkills([...baseResume.skills, cleaned]);
    setNewSkill('');
  };

  const handleQuickAddSkill = (skill: string) => {
    if (baseResume.skills.some((s) => s.toLowerCase() === skill.toLowerCase())) {
      showToast(`"${skill}" is already active in your verified skills.`);
      return;
    }
    updateBaseResumeSkills([...baseResume.skills, skill]);
  };

  const handleRemoveSkill = (skill: string) => {
    updateBaseResumeSkills(baseResume.skills.filter((s) => s !== skill));
  };

  const handleReplaceFile = (cvId: string | undefined, e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const res = replaceStoredCv(f.name, f.size, cvId);
    if (!res.ok && res.error) {
      showToast(res.error);
    }
    e.target.value = '';
  };

  const handleAddAdditionalCvFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const res = addStoredCvToVault(f.name, uploadRoleTag, f.size);
    if (!res.ok && res.error) {
      showToast(res.error);
    }
    e.target.value = '';
  };

  const handleSimulateSampleFourthCv = () => {
    const sampleName = `Raka_Pratama_AML_Casework_${storedCvs.length + 1}.pdf`;
    const res = addStoredCvToVault(sampleName, uploadRoleTag, 182400);
    if (!res.ok && res.error) {
      showToast(res.error);
    }
  };

  const jumpToUnquantifiedFacts = () => {
    setActiveSubTab('vault');
    setHighlightUnquantifiedOnly(true);
    setTimeout(() => {
      factBankRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 80);
  };

  const toggleFunctionPref = (fn: string) => {
    const exists = jobPreferences.preferredFunctions.includes(fn);
    const next = exists
      ? jobPreferences.preferredFunctions.filter((item) => item !== fn)
      : [...jobPreferences.preferredFunctions, fn];
    updateJobPreferences({ preferredFunctions: next });
  };

  const toggleWorkSetupPref = (setup: WorkSetup) => {
    const exists = jobPreferences.workSetups.includes(setup);
    if (exists && jobPreferences.workSetups.length === 1) {
      showToast('Keep at least one preferred work setup selected.');
      return;
    }
    const next = exists
      ? jobPreferences.workSetups.filter((s) => s !== setup)
      : [...jobPreferences.workSetups, setup];
    updateJobPreferences({ workSetups: next });
  };

  return (
    <div className="space-y-5">
      {/* Top Profile Header + Clean 3 Sub-Tabs */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-[#E2E8F0] pb-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold tracking-tight text-[#0F172A]">
              {baseResume.fullName}
            </h1>
            <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2.5 py-0.5 text-[11px] font-semibold text-[#065F46]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
              {storedCvs.length}/5 CVs stored · {allFacts.length} verified facts
            </span>
          </div>
          <p className="text-xs text-[#64748B]">
            {baseResume.headline} · {baseResume.location} · {baseResume.portfolioUrl}
          </p>
        </div>

        {/* 3 Clean Sub-Tabs: Insights (default) · CV Vault & Facts · Preferences & Account */}
        <div
          role="tablist"
          aria-label="Resume sections"
          className="inline-flex rounded-[12px] border border-[#E2E8F0] bg-[#F1F5F9] p-1 text-xs font-medium self-start sm:self-auto"
        >
          {(
            [
              { id: 'insights' as ProfileTab, label: 'Insights' },
              { id: 'vault' as ProfileTab, label: 'CV Vault & Facts' },
              { id: 'preferences' as ProfileTab, label: 'Preferences & Account' },
            ] as const
          ).map((tab) => {
            const active = activeSubTab === tab.id;
            return (
              <button
                key={tab.id}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => {
                  setActiveSubTab(tab.id);
                  if (tab.id !== 'vault') setHighlightUnquantifiedOnly(false);
                }}
                className={`rounded-[9px] px-3 py-1.5 transition ${
                  active
                    ? 'bg-white font-semibold text-[#3730A3] shadow-2xs'
                    : 'text-[#475569] hover:text-[#0F172A]'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* =========================================================
          SUB-TAB 1: INSIGHTS (Default) — 2-Column Desktop Layout
      ========================================================= */}
      {activeSubTab === 'insights' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* LEFT MAIN COLUMN: 4 Real-Action Insight Cards (No Radar / Fake %) */}
          <div className="lg:col-span-8 space-y-4 min-w-0">
            {/* Legend / Header Note */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-[#E2E8F0] bg-white px-4 py-2.5 text-xs">
              <span className="font-medium text-[#475569]">
                Cross-checked across <strong className="text-[#0F172A]">{storedCvs.length} stored CVs</strong> &{' '}
                <strong className="text-[#0F172A]">{activeJobsCount} active openings</strong>
              </span>
              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 font-semibold text-[#065F46]">
                  <CheckCircle2 className="h-3 w-3 text-[#059669]" />
                  Verified from your CVs
                </span>
                <span className="inline-flex items-center gap-1 rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 font-semibold text-[#3730A3]">
                  <Sparkles className="h-3 w-3 text-[#4F46E5]" />
                  AI Strategy Suggestion
                </span>
              </div>
            </div>

            {/* Card 1: Best-track fit & positioning */}
            <article className="loker-card p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2.5 py-0.5 text-[11px] font-semibold text-[#065F46]">
                  <CheckCircle2 className="h-3 w-3 text-[#059669]" />
                  Verified from your CVs
                </span>
                <span className="text-[11px] text-[#64748B]">Risk CV + BI CV + Academic CV</span>
              </div>

              <div className="space-y-1">
                <h2 className="text-base font-bold text-[#0F172A]">
                  Best-track fit & positioning: Payment Fraud & Risk Analytics
                </h2>
                <p className="text-xs leading-relaxed text-[#475569]">
                  Your strongest factual proof sits in <strong>Fraud / Risk Analytics</strong> (4
                  work bullets + 1 credit thesis with concrete volume & false-positive metrics),
                  followed by <strong>BI Data Pipelines</strong> (3 bullets across Airflow, SQL, and
                  experimentation).
                </p>
              </div>

              <div className="grid sm:grid-cols-2 gap-2.5 pt-1 text-xs">
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-3">
                  <p className="font-semibold text-[#0F172A]">Fraud & Risk Analytics track</p>
                  <p className="mt-0.5 text-[11px] text-[#64748B]">
                    1.2M+ daily transactions · -18% false positives · 0.81 ROC-AUC credit default
                    thesis
                  </p>
                </div>
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-3">
                  <p className="font-semibold text-[#0F172A]">Product & BI Analytics track</p>
                  <p className="mt-0.5 text-[11px] text-[#64748B]">
                    5 scheduled Airflow DAGs · 240k-session Python A/B readout · Looker/Tableau
                  </p>
                </div>
              </div>

              <div className="pt-1">
                <Link
                  to="/jobs"
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#4F46E5] hover:text-[#4338CA]"
                >
                  Browse Strong Fit Risk & Data openings
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
            </article>

            {/* Card 2: Hidden gems across CVs */}
            <article className="loker-card p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2.5 py-0.5 text-[11px] font-semibold text-[#065F46]">
                  <CheckCircle2 className="h-3 w-3 text-[#059669]" />
                  Verified from your CVs
                </span>
                <span className="text-[11px] font-medium text-[#065F46]">
                  Found in older CVs · Missing in Risk_2026.pdf
                </span>
              </div>

              <div className="space-y-1">
                <h2 className="text-base font-bold text-[#0F172A]">
                  Hidden gems across CVs worth resurfacing
                </h2>
                <p className="text-xs leading-relaxed text-[#475569]">
                  Your latest <code className="text-[#0F172A]">Raka_Pratama_Risk_2026.pdf</code>{' '}
                  dropped three verified proofs from your older BI and Academic CVs that directly
                  match active openings at Traveloka, Mekari, and Kredivo:
                </p>
              </div>

              <ul className="space-y-2 text-xs">
                <li className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2">
                  <span className="text-[#0F172A]">
                    <strong>Airflow (5 scheduled DAGs)</strong> &{' '}
                    <strong>A/B Testing (240k sessions)</strong>
                  </span>
                  <span className="rounded-md border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 text-[10px] font-semibold text-[#3730A3]">
                    from BI CV
                  </span>
                </li>
                <li className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2">
                  <span className="text-[#0F172A]">
                    <strong>Imbalanced Credit Default XGBoost (185k loans, 0.81 ROC-AUC)</strong>
                  </span>
                  <span className="rounded-md border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 text-[10px] font-semibold text-[#3730A3]">
                    from Academic CV
                  </span>
                </li>
              </ul>

              <div className="pt-1">
                <Link
                  to="/tailor/job-da-3"
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#4F46E5] hover:text-[#4338CA]"
                >
                  Plan a mixed Risk + BI draft in Resume Studio
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
            </article>

            {/* Card 3: Highest-ROI skill gap */}
            <article className="loker-card p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1 rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-0.5 text-[11px] font-semibold text-[#3730A3]">
                  <Sparkles className="h-3 w-3 text-[#4F46E5]" />
                  AI Strategy Suggestion
                </span>
                <span className="text-[11px] text-[#64748B]">Based on live JD requirements</span>
              </div>

              <div className="space-y-1">
                <h2 className="text-base font-bold text-[#0F172A]">
                  Highest-ROI skill gap: dbt or AML / PPATK reporting
                </h2>
                <p className="text-xs leading-relaxed text-[#475569]">
                  Adding genuine project or work proof for <strong>dbt</strong> or{' '}
                  <strong>AML Transaction Monitoring / PPATK STR</strong> unlocks{' '}
                  <strong>4 more Strong Fit roles</strong> currently sitting in Good Fit (Bank Jago,
                  Mekari, Pluang, OVO).
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                {(['dbt', 'AML Transaction Monitoring'] as const).map((sk) => {
                  const alreadyAdded = baseResume.skills.some(
                    (s) => s.toLowerCase() === sk.toLowerCase()
                  );
                  return (
                    <button
                      key={sk}
                      type="button"
                      disabled={alreadyAdded}
                      onClick={() => handleQuickAddSkill(sk)}
                      className={`inline-flex items-center gap-1 rounded-[9px] border px-3 py-1.5 text-xs font-semibold transition ${
                        alreadyAdded
                          ? 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]'
                          : 'border-[#C7D2FE] bg-[#EEF2FF] text-[#3730A3] hover:bg-[#E0E7FF]'
                      }`}
                    >
                      {alreadyAdded ? (
                        <>
                          <Check className="h-3.5 w-3.5 text-[#059669]" />
                          {sk} in your skills
                        </>
                      ) : (
                        <>
                          <Plus className="h-3.5 w-3.5" />I have real {sk} proof — add skill
                        </>
                      )}
                    </button>
                  );
                })}
              </div>
            </article>

            {/* Card 4: Proof strength audit */}
            <article className="loker-card p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2.5 py-0.5 text-[11px] font-semibold text-[#065F46]">
                    <CheckCircle2 className="h-3 w-3 text-[#059669]" />
                    Verified from your CVs
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-0.5 text-[11px] font-semibold text-[#3730A3]">
                    <Sparkles className="h-3 w-3 text-[#4F46E5]" />
                    AI Strategy Suggestion
                  </span>
                </div>
                <span className="text-[11px] font-semibold text-[#0F172A]">
                  {quantifiedFactsCount} of {allFacts.length} quantified
                </span>
              </div>

              <div className="space-y-1">
                <h2 className="text-base font-bold text-[#0F172A]">
                  Proof strength audit: {quantifiedFactsCount} of {allFacts.length} facts include
                  concrete metrics
                </h2>
                <p className="text-xs leading-relaxed text-[#475569]">
                  {unquantifiedFacts.length > 0 ? (
                    <>
                      <strong>
                        {unquantifiedFacts.length} bullet
                        {unquantifiedFacts.length > 1 ? 's' : ''} still lack measurable outcomes
                      </strong>{' '}
                      (e.g. dispute SLA volume or number of standardized KPI views). Adding real
                      counts makes tailored bullets noticeably stronger in recruiter screens.
                    </>
                  ) : (
                    <>
                      Every fact in your Unified Fact Bank now carries concrete numbers or scale
                      indicators.
                    </>
                  )}
                </p>
              </div>

              {unquantifiedFacts.length > 0 && (
                <ul className="space-y-1.5 text-xs">
                  {unquantifiedFacts.slice(0, 2).map((uf) => (
                    <li
                      key={uf.id}
                      className="rounded-[9px] border border-[#FDE68A] bg-[#FFFBEB]/70 px-3 py-2 text-[#92400E]"
                    >
                      <span className="font-mono text-[10px] font-semibold mr-1.5">[{uf.id}]</span>
                      "{uf.text}"
                    </li>
                  ))}
                </ul>
              )}

              <div className="pt-1">
                <button
                  type="button"
                  onClick={jumpToUnquantifiedFacts}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#4F46E5] hover:text-[#4338CA]"
                >
                  Fix {unquantifiedFacts.length > 0 ? 'these bullets' : 'bullets'} in Unified Fact
                  Bank
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              </div>
            </article>
          </div>

          {/* RIGHT PANEL: Summary & Actions Rail */}
          <aside className="lg:col-span-4 lg:sticky lg:top-20 space-y-4">
            <div className="loker-card p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-[#0F172A]">AI Memory Snapshot</h3>
                <span className="rounded-full bg-[#EEF2FF] px-2.5 py-0.5 text-[11px] font-semibold text-[#3730A3]">
                  {activeCvsCount}/{storedCvs.length} CVs active
                </span>
              </div>

              <div className="space-y-2 text-xs">
                {storedCvs.map((cv) => (
                  <div
                    key={cv.id || cv.fileName}
                    className="flex items-center justify-between gap-2 rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-semibold text-[#0F172A]">
                        {cv.roleTag || 'General'}
                      </p>
                      <p className="truncate text-[11px] text-[#64748B]">{cv.fileName}</p>
                    </div>
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                        cv.includeInAiMemory !== false
                          ? 'bg-[#ECFDF5] text-[#065F46]'
                          : 'bg-[#F1F5F9] text-[#64748B]'
                      }`}
                    >
                      {cv.includeInAiMemory !== false ? 'Included' : 'Muted'}
                    </span>
                  </div>
                ))}
              </div>

              <div className="space-y-2 pt-1">
                <button
                  type="button"
                  onClick={() => setActiveSubTab('vault')}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-3.5 py-2.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#4338CA]"
                >
                  <Layers className="h-3.5 w-3.5" />
                  Open CV Vault & Fact Bank
                </button>
                <Link
                  to="/tailor/custom"
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#CBD5E1] bg-white px-3.5 py-2 text-xs font-medium text-[#0F172A] hover:bg-[#F8FAFC]"
                >
                  <FilePlus2 className="h-3.5 w-3.5 text-[#4F46E5]" />
                  Plan Resume for External JD
                </Link>
              </div>

              <p className="flex items-start gap-1.5 border-t border-[#F1F5F9] pt-3 text-[11px] leading-relaxed text-[#64748B]">
                <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[#059669] mt-0.5" />
                <span>
                  Insights strictly separate facts verified in your uploaded files from AI
                  positioning suggestions—no invented scores.
                </span>
              </p>
            </div>
          </aside>
        </div>
      )}

      {/* =========================================================
          SUB-TAB 2: CV VAULT & FACTS — 2-Column Desktop Layout
      ========================================================= */}
      {activeSubTab === 'vault' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* LEFT MAIN COLUMN: Stored CV Cards (max 5) + Unified Fact & Project Bank */}
          <div className="lg:col-span-8 space-y-6 min-w-0">
            {/* Multi-CV Vault List */}
            <section className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-[#0F172A]">
                    Stored CV Vault ({storedCvs.length} of 5 files)
                  </h2>
                  <p className="text-xs text-[#64748B]">
                    Upload role-specific CVs. Toggle which files feed AI memory or edit role tags
                    anytime.
                  </p>
                </div>
              </div>

              <div className="space-y-3">
                {storedCvs.map((cv) => {
                  const cvId = cv.id || cv.fileName;
                  const isEditingTag = editingTagCvId === cvId;
                  const isConfirmingRemove = confirmRemoveCvId === cvId;
                  const cvFactCount =
                    allFacts.filter((f) => f.sourceCvId === cv.id).length || cv.factCount;
                  const inMemory = cv.includeInAiMemory !== false;

                  return (
                    <div key={cvId} className="loker-card p-4 sm:p-5 space-y-3">
                      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                        <div className="flex items-start gap-3 min-w-0">
                          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[#C7D2FE] bg-[#EEF2FF] text-[#4F46E5]">
                            <FileText className="h-5 w-5" />
                          </div>
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <p className="truncate text-sm font-bold text-[#0F172A]">
                                {cv.fileName}
                              </p>
                              <span className="text-xs text-[#64748B]">({cv.sizeLabel})</span>
                              <span className="inline-flex items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-[10px] font-semibold text-[#065F46]">
                                <CheckCircle2 className="h-2.5 w-2.5 text-[#059669]" />
                                Parsed
                              </span>
                            </div>

                            {/* Editable Role Tag + Unique Facts Count */}
                            <div className="flex flex-wrap items-center gap-2 text-xs">
                              {isEditingTag ? (
                                <span className="inline-flex items-center gap-1">
                                  <input
                                    type="text"
                                    value={tagInputValue}
                                    onChange={(e) => setTagInputValue(e.target.value)}
                                    className="w-40 rounded-md border border-[#818CF8] bg-white px-2 py-0.5 text-xs text-[#0F172A] focus:outline-none"
                                    placeholder="Role tag..."
                                  />
                                  <button
                                    type="button"
                                    onClick={() => {
                                      updateStoredCvRoleTag(cvId, tagInputValue);
                                      setEditingTagCvId(null);
                                    }}
                                    className="rounded bg-[#4F46E5] px-2 py-0.5 text-[11px] font-semibold text-white"
                                  >
                                    Save
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setEditingTagCvId(null)}
                                    className="rounded border border-[#E2E8F0] px-1.5 py-0.5 text-[11px] text-[#64748B]"
                                  >
                                    Cancel
                                  </button>
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEditingTagCvId(cvId);
                                    setTagInputValue(cv.roleTag || 'General');
                                  }}
                                  className="inline-flex items-center gap-1 rounded-md border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 text-[11px] font-semibold text-[#3730A3] hover:bg-[#E0E7FF]"
                                  title="Click to edit role tag"
                                >
                                  <span>{cv.roleTag || 'General'}</span>
                                  <Pencil className="h-2.5 w-2.5" />
                                </button>
                              )}

                              <span className="text-[#CBD5E1]">·</span>
                              <span className="font-medium text-[#334155]">
                                {cvFactCount} unique facts extracted
                              </span>
                              <span className="text-[#CBD5E1]">·</span>
                              <span className="text-[11px] text-[#64748B]">
                                {cv.uploadedAtLabel}
                              </span>
                            </div>
                          </div>
                        </div>

                        {/* Include in AI Memory Toggle */}
                        <label className="inline-flex cursor-pointer items-center gap-2 self-start rounded-full border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1 text-[11px] font-medium text-[#0F172A] shrink-0">
                          <input
                            type="checkbox"
                            checked={inMemory}
                            onChange={() => toggleStoredCvMemory(cvId)}
                            className="h-3.5 w-3.5 rounded accent-[#4F46E5]"
                          />
                          <span>Include in AI memory</span>
                        </label>
                      </div>

                      {/* Card Footer Actions: Download / Replace / Remove */}
                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#F1F5F9] pt-2.5">
                        <span className="text-[11px] text-[#64748B]">
                          Badge in Fact Bank:{' '}
                          <strong className="font-medium text-[#334155]">
                            from {cv.shortSourceLabel || 'Stored CV'}
                          </strong>
                        </span>

                        <div className="flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => downloadStoredCv(cv.id)}
                            className="inline-flex items-center gap-1 rounded-[8px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] hover:bg-[#F8FAFC]"
                          >
                            <Download className="h-3 w-3 text-[#475569]" />
                            Download
                          </button>

                          {parseQuotaRemaining > 0 ? (
                            <label className="inline-flex cursor-pointer items-center gap-1 rounded-[8px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] hover:border-[#C7D2FE] hover:bg-[#F8FAFC]">
                              <RefreshCw className="h-3 w-3 text-[#4F46E5]" />
                              Replace
                              <input
                                type="file"
                                accept=".pdf,.docx"
                                className="hidden"
                                onChange={(e) => handleReplaceFile(cv.id, e)}
                              />
                            </label>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded-[8px] border border-[#E2E8F0] bg-[#F1F5F9] px-2.5 py-1 text-[11px] text-[#64748B]">
                              <Lock className="h-3 w-3" />
                              Parse 0/1
                            </span>
                          )}

                          {!isConfirmingRemove && (
                            <button
                              type="button"
                              onClick={() => setConfirmRemoveCvId(cvId)}
                              className="inline-flex items-center gap-1 rounded-[8px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#64748B] hover:border-[#FECACA] hover:bg-[#FEF2F2] hover:text-[#991B1B]"
                            >
                              <Trash2 className="h-3 w-3" />
                              Remove
                            </button>
                          )}
                        </div>
                      </div>

                      {/* Short inline confirmation for Remove */}
                      {isConfirmingRemove && (
                        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-[10px] border border-[#FDE68A] bg-[#FFFBEB] px-3 py-2 text-xs text-[#92400E]">
                          <span>
                            Remove <strong>{cv.fileName}</strong>? Merged facts stay in your Fact
                            Bank unless deleted below.
                          </span>
                          <div className="flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                removeStoredCv(cv.id);
                                setConfirmRemoveCvId(null);
                              }}
                              className="rounded-[7px] bg-[#991B1B] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#7F1D1D]"
                            >
                              Confirm
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmRemoveCvId(null)}
                              className="rounded-[7px] border border-[#FDE68A] bg-white px-2.5 py-1 text-[11px] font-medium text-[#92400E]"
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>

            {/* Verified Skills Editor */}
            <section className="loker-card p-5 space-y-3">
              <div>
                <h2 className="text-sm font-bold text-[#0F172A]">
                  Unified Verified Skills ({baseResume.skills.length})
                </h2>
                <p className="text-xs text-[#64748B]">
                  Merged across your stored CVs. Adding a skill immediately updates fit tiers on{' '}
                  <code className="text-[#3730A3]">/jobs</code>.
                </p>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {baseResume.skills.map((skill) => (
                  <span
                    key={skill}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-1 text-xs font-medium text-[#0F172A]"
                  >
                    {skill}
                    <button
                      type="button"
                      onClick={() => handleRemoveSkill(skill)}
                      className="text-[#64748B] hover:text-[#DC2626]"
                      aria-label={`Remove ${skill}`}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>

              <form onSubmit={handleAddSkill} className="flex items-center gap-2 pt-1">
                <input
                  type="text"
                  value={newSkill}
                  onChange={(e) => setNewSkill(e.target.value)}
                  placeholder="Add a verified skill (e.g. dbt, AML Transaction Monitoring)..."
                  className="flex-1 rounded-[10px] border border-[#E2E8F0] bg-white px-3 py-2 text-xs text-[#0F172A] focus:border-[#4F46E5] focus:outline-none focus:ring-2 focus:ring-[#4F46E5]/12"
                />
                <button
                  type="submit"
                  className="inline-flex items-center gap-1 rounded-[10px] bg-[#4F46E5] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#4338CA] transition"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Skill
                </button>
              </form>
            </section>

            {/* Unified Fact & Project Bank */}
            <section ref={factBankRef} className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 px-0.5">
                <div>
                  <h2 className="text-base font-bold text-[#0F172A]">
                    Unified Fact & Project Bank ({allFacts.length} facts)
                  </h2>
                  <p className="text-xs text-[#64748B]">
                    Deduplicated across all uploaded CVs. Edit wording or toggle approval for AI
                    resume planning.
                  </p>
                </div>
                {highlightUnquantifiedOnly && (
                  <button
                    type="button"
                    onClick={() => setHighlightUnquantifiedOnly(false)}
                    className="rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-2.5 py-1 text-[11px] font-semibold text-[#92400E]"
                  >
                    Showing bullets needing metrics · Show all
                  </button>
                )}
              </div>

              {baseResume.roles.map((role) => {
                const visibleFacts = highlightUnquantifiedOnly
                  ? role.facts.filter((f) => !hasMetricInText(f.text))
                  : role.facts;

                if (highlightUnquantifiedOnly && visibleFacts.length === 0) return null;

                return (
                  <div key={role.id} className="loker-card p-5 space-y-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[#F1F5F9] pb-2.5">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-sm font-bold text-[#0F172A]">{role.title}</h3>
                          {role.kind === 'academic' && (
                            <span className="rounded bg-[#F1F5F9] px-1.5 py-0.5 text-[10px] font-semibold text-[#475569]">
                              Academic / Capstone
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-[#475569]">
                          {role.company.trim()} · {role.location}
                        </p>
                      </div>
                      <span className="text-xs text-[#64748B]">{role.period}</span>
                    </div>

                    <ul className="space-y-2.5">
                      {visibleFacts.map((fact) => {
                        const isEditing = editingFactId === fact.id;
                        const isApproved = fact.approved !== false;
                        const lacksMetric = !hasMetricInText(fact.text);

                        return (
                          <li
                            key={fact.id}
                            className={`rounded-[12px] border p-3 space-y-2 transition ${
                              !isApproved
                                ? 'border-[#E2E8F0] bg-[#F8FAFC] opacity-65'
                                : lacksMetric && highlightUnquantifiedOnly
                                ? 'border-[#FDE68A] bg-[#FFFBEB]/60'
                                : 'border-[#E2E8F0] bg-[#F8FAFC]'
                            }`}
                          >
                            {isEditing ? (
                              <div className="space-y-2">
                                <textarea
                                  rows={2}
                                  value={editingText}
                                  onChange={(e) => setEditingText(e.target.value)}
                                  className="w-full rounded-[10px] border border-[#CBD5E1] bg-white p-2 text-xs text-[#0F172A] focus:border-[#4F46E5] focus:outline-none"
                                />
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => {
                                      if (editingText.trim()) {
                                        updateFactText(role.id, fact.id, editingText.trim());
                                        setEditingFactId(null);
                                      }
                                    }}
                                    className="rounded-[10px] bg-[#4F46E5] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#4338CA]"
                                  >
                                    Save Fact
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setEditingFactId(null)}
                                    className="rounded-[10px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-[11px] text-[#475569]"
                                  >
                                    Cancel
                                  </button>
                                </div>
                              </div>
                            ) : (
                              <div className="flex items-start justify-between gap-3">
                                <div className="space-y-1.5 min-w-0">
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <span className="inline-block rounded bg-white border border-[#E2E8F0] px-1.5 py-0.5 text-[10px] font-mono font-medium text-[#475569]">
                                      {fact.id}
                                    </span>
                                    <span className="inline-block rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 text-[10px] font-semibold text-[#3730A3]">
                                      {fact.sourceBadge || 'from Risk CV'}
                                    </span>
                                    {lacksMetric && (
                                      <span className="inline-block rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-2 py-0.5 text-[10px] font-medium text-[#92400E]">
                                        Tip: add metric
                                      </span>
                                    )}
                                  </div>
                                  <p className="text-xs leading-relaxed text-[#0F172A]">
                                    {fact.text}
                                  </p>
                                </div>

                                <div className="flex items-center gap-1 shrink-0">
                                  <button
                                    type="button"
                                    onClick={() => toggleFactApproved(role.id, fact.id)}
                                    title={
                                      isApproved
                                        ? 'Approved for AI memory (click to mute)'
                                        : 'Muted (click to approve)'
                                    }
                                    className={`inline-flex items-center gap-1 rounded-[8px] border px-2 py-1 text-[10px] font-semibold transition ${
                                      isApproved
                                        ? 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]'
                                        : 'border-[#E2E8F0] bg-white text-[#64748B]'
                                    }`}
                                  >
                                    <Check className="h-2.5 w-2.5" />
                                    {isApproved ? 'Approved' : 'Muted'}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setEditingFactId(fact.id);
                                      setEditingText(fact.text);
                                    }}
                                    className="rounded-[8px] p-1.5 text-[#64748B] hover:bg-white hover:text-[#0F172A]"
                                    aria-label="Edit bullet"
                                  >
                                    <Pencil className="h-3.5 w-3.5" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => deleteFactFromRole(role.id, fact.id)}
                                    className="rounded-[8px] p-1.5 text-[#64748B] hover:bg-white hover:text-[#DC2626]"
                                    aria-label="Delete bullet"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </div>
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>

                    {addingRoleId === role.id ? (
                      <div className="space-y-2 pt-1">
                        <textarea
                          rows={2}
                          value={newFactText}
                          onChange={(e) => setNewFactText(e.target.value)}
                          placeholder="Write a verified achievement with concrete metrics or tools..."
                          className="w-full rounded-[10px] border border-[#CBD5E1] bg-white p-2.5 text-xs text-[#0F172A] focus:border-[#4F46E5] focus:outline-none"
                        />
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              if (newFactText.trim()) {
                                addFactToRole(role.id, newFactText.trim());
                                setNewFactText('');
                                setAddingRoleId(null);
                              }
                            }}
                            className="rounded-[10px] bg-[#4F46E5] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#4338CA]"
                          >
                            Add Fact
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setAddingRoleId(null);
                              setNewFactText('');
                            }}
                            className="rounded-[10px] border border-[#E2E8F0] px-3 py-1.5 text-xs text-[#475569]"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setAddingRoleId(role.id)}
                        className="inline-flex items-center gap-1 text-xs font-semibold text-[#4F46E5] hover:text-[#4338CA]"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Add manual fact to {role.company.trim()}
                      </button>
                    )}
                  </div>
                );
              })}
            </section>
          </div>

          {/* RIGHT PANEL: Add Additional CV (Merge + Dedupe) & Privacy Info */}
          <aside className="lg:col-span-4 lg:sticky lg:top-20 space-y-4">
            <div className="loker-card p-5 space-y-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <FolderSync className="h-4 w-4 text-[#4F46E5]" />
                  <h3 className="text-sm font-bold text-[#0F172A]">Upload Additional CV</h3>
                </div>
                <span className="rounded-full bg-[#F1F5F9] px-2 py-0.5 text-[11px] font-semibold text-[#475569]">
                  {storedCvs.length}/5 used
                </span>
              </div>

              <p className="text-xs leading-relaxed text-[#475569]">
                Have an older internship, academic, or specialized CV? Upload it to merge net-new
                achievements into your Unified Fact Bank—near-duplicate bullets are skipped
                automatically.
              </p>

              <div className="space-y-2">
                <label className="block text-[11px] font-semibold text-[#475569]">
                  Role tag for new CV
                </label>
                <input
                  type="text"
                  value={uploadRoleTag}
                  onChange={(e) => setUploadRoleTag(e.target.value)}
                  placeholder="e.g. AML & Compliance"
                  className="w-full rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-1.5 text-xs text-[#0F172A] focus:border-[#4F46E5] focus:bg-white focus:outline-none"
                />
              </div>

              {storedCvs.length >= 5 ? (
                <div className="rounded-[10px] border border-[#FDE68A] bg-[#FFFBEB] p-3 text-xs text-[#92400E]">
                  Maximum 5 stored CVs reached. Remove or replace one of your files on the left to
                  upload another.
                </div>
              ) : parseQuotaRemaining <= 0 ? (
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F1F5F9] p-3 text-xs text-[#64748B] flex items-center gap-2">
                  <Lock className="h-4 w-4 shrink-0" />
                  <span>Daily CV parse limit reached (0/1 left). Manual fact edits stay open.</span>
                </div>
              ) : (
                <div className="space-y-2">
                  <label className="inline-flex w-full cursor-pointer items-center justify-center gap-2 rounded-[10px] bg-[#4F46E5] px-4 py-2.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#4338CA]">
                    <Upload className="h-3.5 w-3.5" />
                    Choose PDF / DOCX to Merge
                    <input
                      type="file"
                      accept=".pdf,.docx"
                      className="hidden"
                      onChange={handleAddAdditionalCvFile}
                    />
                  </label>
                  <button
                    type="button"
                    onClick={handleSimulateSampleFourthCv}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#C7D2FE] bg-[#EEF2FF] px-3 py-2 text-xs font-semibold text-[#3730A3] hover:bg-[#E0E7FF] transition"
                  >
                    <Sparkles className="h-3.5 w-3.5 text-[#4F46E5]" />
                    Demo: Merge sample AML CV (dedupe test)
                  </button>
                </div>
              )}

              <div className="border-t border-[#F1F5F9] pt-3 space-y-1.5 text-[11px] text-[#64748B]">
                <p className="flex items-start gap-1.5">
                  <Shield className="h-3.5 w-3.5 shrink-0 text-[#4F46E5] mt-0.5" />
                  <span>
                    Raw PDFs stay private to your account. Removing a file deletes the stored PDF
                    while preserving approved facts you want to keep.
                  </span>
                </p>
              </div>
            </div>
          </aside>
        </div>
      )}

      {/* =========================================================
          SUB-TAB 3: PREFERENCES & ACCOUNT — 2-Column Desktop Layout
      ========================================================= */}
      {activeSubTab === 'preferences' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* LEFT MAIN COLUMN: Job Preferences + Daily Picks Digest Slot */}
          <div className="lg:col-span-8 space-y-5 min-w-0">
            <section className="loker-card p-5 space-y-4">
              <div className="flex items-center gap-2">
                <SlidersHorizontal className="h-4 w-4 text-[#4F46E5]" />
                <div>
                  <h2 className="text-sm font-bold text-[#0F172A]">Job Preferences</h2>
                  <p className="text-xs text-[#64748B]">
                    Lightweight signals combined with your Unified Fact Bank to rank openings.
                  </p>
                </div>
              </div>

              <div className="space-y-4 pt-1">
                <div>
                  <span className="block text-[11px] font-semibold text-[#475569] mb-1.5">
                    Target functions / roles
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {FUNCTION_OPTIONS.map((fn) => {
                      const active = jobPreferences.preferredFunctions.includes(fn);
                      return (
                        <button
                          key={fn}
                          type="button"
                          onClick={() => toggleFunctionPref(fn)}
                          className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                            active
                              ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                              : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1]'
                          }`}
                        >
                          {fn}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="grid sm:grid-cols-3 gap-3 pt-1">
                  <div>
                    <label className="block text-[11px] font-semibold text-[#475569] mb-1">
                      Work setup
                    </label>
                    <div className="flex flex-wrap gap-1.5">
                      {WORK_SETUP_OPTIONS.map((setup) => {
                        const active = jobPreferences.workSetups.includes(setup);
                        return (
                          <button
                            key={setup}
                            type="button"
                            onClick={() => toggleWorkSetupPref(setup)}
                            className={`rounded-full border px-2.5 py-1 text-xs font-medium transition ${
                              active
                                ? 'border-[#818CF8] bg-[#EEF2FF] font-semibold text-[#3730A3]'
                                : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1]'
                            }`}
                          >
                            {setup}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div>
                    <label
                      htmlFor="pref-location"
                      className="block text-[11px] font-semibold text-[#475569] mb-1"
                    >
                      Preferred location
                    </label>
                    <select
                      id="pref-location"
                      value={jobPreferences.preferredLocation}
                      onChange={(e) => updateJobPreferences({ preferredLocation: e.target.value })}
                      className="w-full rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 text-xs font-medium text-[#0F172A] focus:border-[#4F46E5] focus:bg-white focus:outline-none"
                    >
                      {LOCATION_OPTIONS.map((loc) => (
                        <option key={loc} value={loc}>
                          {loc}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label
                      htmlFor="pref-level"
                      className="block text-[11px] font-semibold text-[#475569] mb-1"
                    >
                      Target level
                    </label>
                    <select
                      id="pref-level"
                      value={jobPreferences.preferredLevel}
                      onChange={(e) =>
                        updateJobPreferences({ preferredLevel: e.target.value as JobLevel })
                      }
                      className="w-full rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 text-xs font-medium text-[#0F172A] focus:border-[#4F46E5] focus:bg-white focus:outline-none"
                    >
                      {LEVEL_OPTIONS.map((lvl) => (
                        <option key={lvl} value={lvl}>
                          {lvl}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>
            </section>

            {/* Email me my Daily Picks Slot (Daily / Weekly / Off) */}
            <section className="loker-card p-5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-start gap-3">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] border border-[#C7D2FE] bg-[#EEF2FF] text-[#4F46E5]">
                    <Mail className="h-4 w-4" />
                  </div>
                  <div>
                    <h2 className="text-sm font-bold text-[#0F172A]">
                      Email me my Daily Picks
                    </h2>
                    <p className="text-xs text-[#64748B]">
                      Receive newly verified Strong Fit roles matched against your CV Vault at{' '}
                      <strong className="font-medium text-[#334155]">{accountEmail}</strong>.
                    </p>
                  </div>
                </div>

                <div
                  role="group"
                  aria-label="Email me my Daily Picks cadence"
                  className="inline-flex rounded-[10px] border border-[#E2E8F0] bg-[#F1F5F9] p-1 text-xs font-medium shrink-0 self-start sm:self-center"
                >
                  {DAILY_PICKS_OPTIONS.map((opt) => {
                    const selected = (jobPreferences.dailyPicksEmail || 'Daily') === opt;
                    return (
                      <button
                        key={opt}
                        type="button"
                        onClick={() => updateJobPreferences({ dailyPicksEmail: opt })}
                        className={`rounded-[7px] px-3 py-1 transition ${
                          selected
                            ? 'bg-white font-semibold text-[#3730A3] shadow-2xs'
                            : 'text-[#64748B] hover:text-[#0F172A]'
                        }`}
                      >
                        {opt}
                      </button>
                    );
                  })}
                </div>
              </div>
            </section>
          </div>

          {/* RIGHT PANEL: Account & Quota Summary + Danger Zone */}
          <aside className="lg:col-span-4 lg:sticky lg:top-20 space-y-4">
            <section className="loker-card p-5 space-y-4">
              <div className="flex items-center gap-2.5">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] bg-[#F1F5F9] text-[#475569]">
                  <User className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <h2 className="text-sm font-bold text-[#0F172A]">Account</h2>
                  <p className="truncate text-xs text-[#64748B]">{accountEmail}</p>
                </div>
              </div>

              <dl className="space-y-2 border-y border-[#F1F5F9] py-3 text-xs">
                <div className="flex items-center justify-between">
                  <dt className="text-[#64748B]">Daily resume adapts</dt>
                  <dd className="font-semibold text-[#0F172A]">{tailorQuotaRemaining} / 5 left</dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-[#64748B]">Daily CV parses</dt>
                  <dd className="font-semibold text-[#0F172A]">{parseQuotaRemaining} / 1 left</dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-[#64748B]">CV Vault storage</dt>
                  <dd className="font-semibold text-[#0F172A]">{storedCvs.length} / 5 files</dd>
                </div>
              </dl>

              <div className="space-y-2">
                <button
                  type="button"
                  onClick={signOut}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#E2E8F0] bg-white px-3 py-2 text-xs font-medium text-[#0F172A] hover:bg-[#F8FAFC] transition"
                >
                  <LogOut className="h-3.5 w-3.5 text-[#64748B]" />
                  Sign out
                </button>

                {!confirmDeleteAccount ? (
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteAccount(true)}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#FECACA] bg-white px-3 py-2 text-xs font-medium text-[#991B1B] hover:bg-[#FEF2F2] transition"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Delete account & data
                  </button>
                ) : (
                  <div className="rounded-[12px] border border-[#FECACA] bg-[#FEF2F2] p-3 space-y-2 text-xs text-[#991B1B]">
                    <p>
                      Delete all stored CVs, Unified Fact Bank, and tracked applications from this
                      demo browser?
                    </p>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setConfirmDeleteAccount(false);
                          deleteAccountDemo();
                        }}
                        className="rounded-[8px] bg-[#DC2626] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#B91C1C]"
                      >
                        Confirm Delete
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteAccount(false)}
                        className="rounded-[8px] border border-[#FECACA] bg-white px-2.5 py-1 text-[11px] font-medium text-[#991B1B]"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </section>
          </aside>
        </div>
      )}
    </div>
  );
};
