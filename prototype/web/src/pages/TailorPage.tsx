import React, { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Download,
  ExternalLink,
  Link2,
  Lock,
  MessageSquare,
  Monitor,
  Pencil,
  Send,
  ShieldCheck,
  SkipForward,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { useDemo } from '../context/DemoContext';
import { TailoredBullet } from '../types';

export const TailorPage: React.FC = () => {
  const { jobId = 'custom' } = useParams<{ jobId: string }>();
  const {
    isLoggedIn,
    storedCv,
    storedCvs,
    baseResume,
    jobs,
    drafts,
    tailorQuotaRemaining,
    getMatchForJob,
    ensureTailoredDraft,
    applyPlanToDraft,
    updateDraftBullet,
    deleteDraftBullet,
    approveYellowBullet,
    updateDraftSummary,
    upsertApplicationStage,
    openAuthModal,
    showToast,
  } = useDemo();

  const totalFacts = baseResume.roles.reduce((sum, r) => sum + r.facts.length, 0);

  const isCustomRoute = jobId === 'custom';
  const targetJob = !isCustomRoute ? jobs.find((j) => j.id === jobId) : undefined;
  const draft = drafts[jobId];
  const match = targetJob ? getMatchForJob(targetJob) : null;

  // Mobile tab switch: 'draft' | 'check' (default to Plan with AI first)
  const [mobileTab, setMobileTab] = useState<'draft' | 'check'>('check');
  const [leftMode, setLeftMode] = useState<'plan' | 'fact'>('plan');
  const [editingBulletId, setEditingBulletId] = useState<string | null>(null);
  const [editText, setEditText] = useState('');
  const [selectedFactId, setSelectedFactId] = useState<string | null>(null);

  // Plan with AI (deterministic demo state, reset per target job)
  type PlanChatMessage = { id: string; role: 'ai' | 'user'; text: string };
  const [planMessages, setPlanMessages] = useState<PlanChatMessage[]>([]);
  const [planInput, setPlanInput] = useState('');
  const [selectedPlanFactIds, setSelectedPlanFactIds] = useState<string[]>([]);
  const [keepOnePage, setKeepOnePage] = useState(true);
  const [planEmphasis, setPlanEmphasis] = useState<'default' | 'risk_sql'>('default');
  const [forcedClaims, setForcedClaims] = useState<string[]>([]);

  // Custom JD state
  const [customTitle, setCustomTitle] = useState('Risk Data Analyst');
  const [customCompany, setCustomCompany] = useState('Dana Indonesia');
  const [customJdText, setCustomJdText] = useState(
    'Looking for a Data / Risk Analyst with 1-3 years experience in SQL, BigQuery, Python, transaction fraud monitoring, and Looker Studio dashboards.'
  );

  useEffect(() => {
    const allFactIds = baseResume.roles.flatMap((r) => r.facts).map((f) => f.id);
    const preferred = ['fact-101', 'fact-102', 'fact-103', 'fact-201', 'fact-202'].filter((id) =>
      allFactIds.includes(id)
    );
    setSelectedPlanFactIds(preferred.length > 0 ? preferred : allFactIds.slice(0, 5));
    setKeepOnePage(true);
    setPlanEmphasis('default');
    setForcedClaims([]);
    setPlanInput('');
    setLeftMode('plan');
    setMobileTab('check');
    setSelectedFactId(null);
    setEditingBulletId(null);
    const title = draft?.targetTitle || targetJob?.title || 'this role';
    const company = (draft?.targetCompany || targetJob?.company || '').trim();
    const cvCount = storedCvs.length || 3;
    setPlanMessages([
      {
        id: 'plan-welcome',
        role: 'ai',
        text: `I pulled ${baseResume.roles.length} projects from your ${cvCount} stored CVs for ${title}${
          company ? ` at ${company}` : ''
        }. Pick the proof you want to lead with, or ask me to focus the angle before we touch your draft.`,
      },
    ]);
    // Reset only when the target job changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  if (!isLoggedIn) {
    return (
      <div className="mx-auto max-w-lg loker-card p-8 text-center space-y-3">
        <h1 className="text-lg font-bold text-[#0F172A]">
          Upload your Base Resume to open Resume Studio
        </h1>
        <p className="text-xs text-[#64748B] leading-relaxed">
          Every adapted bullet is strictly grounded in your uploaded resume so you never face
          interview questions on claims you can't back up.
        </p>
        <button
          type="button"
          onClick={() => openAuthModal('Sign in and upload your resume to adapt bullets.')}
          className="inline-flex items-center justify-center rounded-[10px] bg-[#4F46E5] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#4338CA]"
        >
          Sign In & Upload Resume
        </button>
      </div>
    );
  }

  // Lookup map of all facts in Base Resume
  const factLookup = new Map<string, { text: string; roleTitle: string; company: string }>();
  baseResume.roles.forEach((r) => {
    r.facts.forEach((f) => {
      factLookup.set(f.id, { text: f.text, roleTitle: r.title, company: r.company.trim() });
    });
  });

  const handleGenerateCustom = (e: React.FormEvent) => {
    e.preventDefault();
    const res = ensureTailoredDraft('custom', {
      title: customTitle.trim() || 'Target Role',
      company: customCompany.trim() || 'Target Company',
      jd: customJdText,
    });
    if (!res.ok && res.error) {
      showToast(res.error);
    } else {
      showToast('Adapted Base Resume to your pasted job description.');
    }
  };

  // If visiting a jobId that doesn't have a draft yet
  if (!draft && !isCustomRoute) {
    return (
      <div className="mx-auto max-w-lg loker-card p-8 text-center space-y-4">
        <h1 className="text-lg font-bold text-[#0F172A]">
          Generate adapted draft for {targetJob?.title || 'this role'}?
        </h1>
        <p className="text-xs text-[#475569] leading-relaxed">
          Uses 1 daily adapt credit ({tailorQuotaRemaining}/5 left today). Bullets will only draw
          from your Base Resume facts.
        </p>
        <div className="flex items-center justify-center gap-2">
          <button
            type="button"
            disabled={tailorQuotaRemaining <= 0}
            onClick={() => {
              const res = ensureTailoredDraft(jobId);
              if (!res.ok && res.error) showToast(res.error);
            }}
            className="rounded-[10px] bg-[#4F46E5] px-4 py-2 text-xs font-semibold text-white hover:bg-[#4338CA] disabled:bg-[#E2E8F0] disabled:text-[#64748B]"
          >
            {tailorQuotaRemaining <= 0 ? 'Daily Limit Reached (0/5)' : 'Generate Tailored Draft'}
          </button>
          <Link
            to="/jobs"
            className="rounded-[10px] border border-[#E2E8F0] px-3.5 py-2 text-xs font-medium text-[#475569] hover:bg-[#F8FAFC]"
          >
            Cancel
          </Link>
        </div>
      </div>
    );
  }

  const redBullets = draft ? draft.bullets.filter((b) => b.status === 'unverified') : [];
  const yellowBullets = draft ? draft.bullets.filter((b) => b.status === 'warning') : [];
  const verifiedBullets = draft ? draft.bullets.filter((b) => b.status === 'verified') : [];
  const isDownloadLocked = redBullets.length > 0;

  const startEdit = (b: TailoredBullet) => {
    setEditingBulletId(b.id);
    setEditText(b.text);
  };

  const saveEdit = (bulletId: string) => {
    if (!editText.trim()) return;
    updateDraftBullet(jobId, bulletId, editText.trim(), true);
    setEditingBulletId(null);
    showToast('Bullet updated and marked verified.');
  };

  const handlePrintPdf = () => {
    if (isDownloadLocked) {
      showToast('Resolve red Fact Check items before downloading PDF.');
      return;
    }
    window.print();
  };

  // --- Plan with AI (deterministic local assistant, grounded in Unified Fact Bank) ---
  const allPlanFacts = baseResume.roles.flatMap((r) => r.facts);
  const selectedPlanFacts = allPlanFacts.filter((f) => selectedPlanFactIds.includes(f.id));

  const selectPlanFactIds = (ids: string[]) => {
    setSelectedPlanFactIds((prev) => {
      const next = [...prev];
      ids.forEach((id) => {
        if (!allPlanFacts.some((f) => f.id === id) || next.includes(id)) return;
        if (keepOnePage && next.length >= 5) return;
        next.push(id);
      });
      return next;
    });
  };

  const togglePlanFact = (factId: string) => {
    setSelectedPlanFactIds((prev) => {
      if (prev.includes(factId)) return prev.filter((id) => id !== factId);
      if (keepOnePage && prev.length >= 5) {
        showToast('1-page plan keeps max 5 bullets. Untick "Keep to 1 page" to add more.');
        return prev;
      }
      return [...prev, factId];
    });
  };

  const togglePlanRole = (roleId: string) => {
    const role = baseResume.roles.find((r) => r.id === roleId);
    if (!role) return;
    const roleFactIds = role.facts.map((f) => f.id);
    const allSelected = roleFactIds.every((id) => selectedPlanFactIds.includes(id));
    if (allSelected) {
      setSelectedPlanFactIds((prev) => prev.filter((id) => !roleFactIds.includes(id)));
      return;
    }
    setSelectedPlanFactIds((prev) => {
      const next = [...prev];
      roleFactIds.forEach((id) => {
        if (!next.includes(id) && (!keepOnePage || next.length < 5)) next.push(id);
      });
      return next;
    });
  };

  const handleToggleKeepOnePage = () => {
    if (!keepOnePage && selectedPlanFactIds.length > 5) {
      const orderedIds = baseResume.roles
        .flatMap((r) => r.facts)
        .map((f) => f.id)
        .filter((id) => selectedPlanFactIds.includes(id));
      setSelectedPlanFactIds(orderedIds.slice(0, 5));
      showToast('Trimmed plan to 5 bullets for the 1-page version.');
    }
    setKeepOnePage((prev) => !prev);
  };

  const sendPlanMessage = (rawText: string) => {
    const text = rawText.trim();
    if (!text) return;
    const lower = text.toLowerCase();
    const now = Date.now();
    const outgoing: PlanChatMessage = { id: `u-${now}`, role: 'user', text };
    let reply = '';

    if (lower.includes('ppatk') || lower.includes('str') || lower.includes('ltkm')) {
      const wantsToForce =
        /\b(force|paksa|tambah|tambahin|add|tulis|tuliskan|claim|masukin|masukkan)\b/.test(lower);
      if (wantsToForce) {
        const claim =
          'Filed weekly PPATK STR/LTKM suspicious transaction reports and supported AML Transaction Monitoring audits.';
        setForcedClaims((prev) => (prev.includes(claim) ? prev : [...prev, claim]));
        reply =
          'I cannot mark PPATK STR/LTKM as verified because it is not in any stored CV. I queued it as a red "Needs proof" bullet for you to edit or confirm; PDF export stays locked until you resolve it.';
      } else {
        reply =
          'None of your stored CVs mention PPATK STR/LTKM, so I will not invent it. Lead with your verified transaction monitoring proof (1.2M+ daily transactions, rule thresholds) and address AML reporting as a learning gap in interviews.';
      }
    } else if (lower.includes('risk') || lower.includes('sql')) {
      setPlanEmphasis('risk_sql');
      selectPlanFactIds(['fact-101', 'fact-102', 'fact-103']);
      reply =
        'Got it. I will lead with the Risk & SQL angle: 1.2M+ daily transactions, threshold calibration, and Looker automation. I slightly adapt the lead GoTo bullet and flag it yellow so you confirm the wording.';
    } else if (lower.includes('page') || lower.includes('halaman') || lower.includes('short') || lower.includes('singkat')) {
      setKeepOnePage(true);
      reply =
        'Kept to one page: max 5 bullets, highest-relevance proof first. Untick "Keep to 1 page" if you want the full list.';
    } else if (lower.includes('airflow') || lower.includes('pipeline') || lower.includes('bi ')) {
      selectPlanFactIds(['fact-201', 'fact-202', 'fact-203']);
      reply =
        'I added the Tokopedia BI proof (Airflow pipelines and the 240k-session A/B test). It shows production data ownership alongside your risk work.';
    } else if (lower.includes('thesis') || lower.includes('credit') || lower.includes('model')) {
      selectPlanFactIds(['fact-401']);
      reply =
        'I added the credit default modeling thesis (185k loan records, 0.81 ROC-AUC) as a quantified modeling proof.';
    } else if (lower.includes('teaching') || lower.includes('assistant')) {
      selectPlanFactIds(['fact-301']);
      reply =
        'I added the Teaching Assistant proof (65 students, SQL and statistics). Useful if the role values communication or mentoring.';
    } else if (lower.includes('why') || lower.includes('fit') || lower.includes('cocok')) {
      reply = `For ${draft?.targetTitle || 'this role'}${draft ? ` at ${draft.targetCompany.trim()}` : ''}, lead with the Risk & SQL facts (fact-101 to fact-103) and back them with the Tokopedia pipeline proof (fact-201 to fact-203). I never add claims outside your Unified Fact Bank without marking them red.`;
    } else {
      reply =
        'I can only recommend facts stored in your Unified Fact Bank. Ask me to emphasize Risk & SQL, add the Airflow pipeline or credit model thesis, or keep the resume to one page.';
    }

    setPlanMessages((prev) => [...prev, outgoing, { id: `a-${Date.now()}`, role: 'ai', text: reply }]);
    setPlanInput('');
  };

  const handleApplyPlan = () => {
    if (!draft) return;
    const orderedSelected = baseResume.roles
      .flatMap((r) => r.facts)
      .filter((f) => selectedPlanFactIds.includes(f.id))
      .map((f) => f.id);
    if (orderedSelected.length === 0) {
      showToast('Select at least one verified fact before applying the plan.');
      return;
    }
    const badgeCounts = new Map<string, number>();
    selectedPlanFacts.forEach((f) => {
      const badge = f.sourceBadge || 'Verified CV';
      badgeCounts.set(badge, (badgeCounts.get(badge) || 0) + 1);
    });
    const parts = Array.from(badgeCounts.entries()).map(
      ([badge, count]) => `${count} from ${badge.replace(/^from\s+/i, '')}`
    );
    applyPlanToDraft(jobId, {
      selectedFactIds: orderedSelected,
      forcedUnverifiedClaims: forcedClaims,
      keepOnePage,
      emphasisAngle: planEmphasis === 'risk_sql' ? 'risk_sql' : undefined,
      planSummaryNote: `Pulled ${orderedSelected.length} verified bullet${
        orderedSelected.length === 1 ? '' : 's'
      }: ${parts.join(' + ')}`,
    });
    setLeftMode('fact');
    setMobileTab('check');
  };

  const handleSkipPlan = () => {
    setLeftMode('fact');
    setMobileTab('check');
    showToast('Skipped AI plan. Showing Fact Check for your current quick draft.');
  };

  return (
    <div className="space-y-4">
      {/* Top Studio Bar — Calm & neutral; Indigo strictly only on Download ATS PDF CTA */}
      <div className="flex flex-wrap items-center justify-between gap-3 no-print">
        <div className="flex items-center gap-3">
          <Link
            to={targetJob ? `/jobs/${targetJob.id}` : '/jobs'}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-[#475569] hover:text-[#0F172A]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            {targetJob ? 'Back to job' : 'Back to jobs'}
          </Link>
          <span className="text-[#CBD5E1]">|</span>
          <span className="text-xs text-[#64748B]">
            Resume Studio ·{' '}
            <strong className="font-semibold text-[#0F172A]">
              {draft ? `${draft.targetTitle} @ ${draft.targetCompany.trim()}` : 'Paste Custom JD'}
            </strong>
          </span>
        </div>

        <div className="flex items-center gap-2">
          <span
            title="Daily tailored resume credits (resets 00:00 WIB)"
            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
              tailorQuotaRemaining === 0
                ? 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]'
                : 'border-[#E2E8F0] bg-white text-[#475569]'
            }`}
          >
            <span>✦ {tailorQuotaRemaining}/5 adapts left</span>
          </span>
          {draft && (
            <>
              {targetJob && (
                <a
                  href={targetJob.applyUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={() =>
                    upsertApplicationStage(targetJob.id, 'Applied', 'Applied with tailored PDF')
                  }
                  className="hidden sm:inline-flex items-center gap-1.5 rounded-[10px] border border-[#CBD5E1] bg-white px-3 py-2 text-xs font-medium text-[#0F172A] hover:bg-[#F8FAFC]"
                >
                  Apply on {targetJob.sourceName}
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}
              <button
                type="button"
                disabled={isDownloadLocked}
                onClick={handlePrintPdf}
                title={
                  isDownloadLocked
                    ? 'Edit or remove red Needs Proof bullets before downloading PDF'
                    : 'Export clean ATS A4 PDF'
                }
                className="inline-flex items-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-4 py-2 text-xs font-semibold text-white shadow-2xs transition hover:bg-[#4338CA] disabled:cursor-not-allowed disabled:bg-[#FEF2F2] disabled:text-[#991B1B] disabled:border disabled:border-[#FECACA] disabled:shadow-none"
              >
                {isDownloadLocked ? (
                  <>
                    <Lock className="h-3.5 w-3.5 text-[#DC2626]" />
                    Resolve {redBullets.length} Red Claim{redBullets.length > 1 ? 's' : ''} to Download
                  </>
                ) : (
                  <>
                    <Download className="h-3.5 w-3.5" />
                    Download ATS PDF
                  </>
                )}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Stored CV Context Banner (Calm neutral bar, hidden on print) */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs text-[#475569] no-print">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-[11px] font-semibold text-[#065F46]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
            {storedCv
              ? `Using stored CV context · ${storedCv.parsedAtLabel}`
              : 'Using parsed Base Resume context'}
          </span>
          <span className="text-[#64748B]">
            Loker AI uses your stored CV (parsed Base Resume · {totalFacts} facts,{' '}
            {baseResume.skills.length} skills) as context; the raw file stays private.
          </span>
        </div>
        <Link
          to="/profile"
          className="text-[11px] font-semibold text-[#475569] underline underline-offset-2 hover:text-[#0F172A] shrink-0"
        >
          Manage Stored CV
        </Link>
      </div>

      {/* Mobile Hint Banner + Mobile 2-Tab Switcher */}
      <div className="md:hidden space-y-2 no-print">
        <div className="flex items-center gap-2 rounded-[10px] border border-[#E2E8F0] bg-white px-3 py-2 text-[11px] text-[#475569]">
          <Monitor className="h-3.5 w-3.5 shrink-0 text-[#64748B]" />
          <span>Full side-by-side editor works best on desktop—use tabs below on mobile.</span>
        </div>
        {draft && (
          <div className="grid grid-cols-2 rounded-[10px] border border-[#E2E8F0] bg-[#F1F5F9] p-1 text-xs font-medium">
            <button
              type="button"
              onClick={() => setMobileTab('draft')}
              className={`rounded-[8px] py-1.5 transition ${
                mobileTab === 'draft' ? 'bg-white text-[#0F172A] shadow-2xs' : 'text-[#64748B]'
              }`}
            >
              Resume Draft {redBullets.length > 0 ? `(${redBullets.length} red)` : ''}
            </button>
            <button
              type="button"
              onClick={() => setMobileTab('check')}
              className={`rounded-[8px] py-1.5 transition ${
                mobileTab === 'check' ? 'bg-white text-[#0F172A] shadow-2xs' : 'text-[#64748B]'
              }`}
            >
              Plan & Fact Check
            </button>
          </div>
        )}
      </div>

      {/* Custom JD Input Form (when on /tailor/custom) */}
      {isCustomRoute && (
        <form
          onSubmit={handleGenerateCustom}
          className="loker-card p-4 sm:p-5 space-y-3 no-print"
        >
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-bold text-[#0F172A]">
                Adapt Base Resume to an External Job Description
              </h2>
              <p className="text-xs text-[#64748B]">
                Paste any JD from WhatsApp, company portal, or LinkedIn ({tailorQuotaRemaining}/5
                adapts left today).
              </p>
            </div>
          </div>
          <div className="grid sm:grid-cols-2 gap-3">
            <input
              type="text"
              value={customTitle}
              onChange={(e) => setCustomTitle(e.target.value)}
              placeholder="Role title (e.g. Risk Data Analyst)"
              className="rounded-[10px] border border-[#E2E8F0] bg-white px-3 py-2 text-xs text-[#0F172A] focus:border-[#0F172A] focus:outline-none"
            />
            <input
              type="text"
              value={customCompany}
              onChange={(e) => setCustomCompany(e.target.value)}
              placeholder="Company name"
              className="rounded-[10px] border border-[#E2E8F0] bg-white px-3 py-2 text-xs text-[#0F172A] focus:border-[#0F172A] focus:outline-none"
            />
          </div>
          <textarea
            rows={3}
            value={customJdText}
            onChange={(e) => setCustomJdText(e.target.value)}
            placeholder="Paste job requirements and responsibilities..."
            className="w-full rounded-[10px] border border-[#E2E8F0] bg-white p-3 text-xs text-[#0F172A] focus:border-[#0F172A] focus:outline-none"
          />
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-[#64748B]">
              Only facts from your Base Resume will be used.
            </span>
            <button
              type="submit"
              disabled={tailorQuotaRemaining <= 0 || !customJdText.trim()}
              className="inline-flex items-center gap-1.5 rounded-[10px] bg-[#0F172A] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1E293B] disabled:bg-[#E2E8F0] disabled:text-[#64748B]"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {tailorQuotaRemaining <= 0
                ? 'Daily Limit Reached (0/5)'
                : draft
                ? 'Re-adapt Draft (1 credit)'
                : 'Generate Adapted Resume'}
            </button>
          </div>
        </form>
      )}

      {/* Split Studio Workspace — Calm neutral surroundings so Amber/Red Fact Check stands out */}
      {draft && (
        <div className="grid md:grid-cols-12 gap-5 items-start">
          {/* LEFT PANEL: Plan with AI ↔ Interview-Safe Fact Check + Target Requirements */}
          <aside
            className={`md:col-span-5 space-y-4 no-print ${
              mobileTab === 'draft' ? 'hidden md:block' : 'block'
            }`}
          >
            {/* Panel mode switch */}
            <div className="grid grid-cols-2 rounded-[10px] border border-[#E2E8F0] bg-[#F1F5F9] p-1 text-xs font-medium">
              <button
                type="button"
                onClick={() => setLeftMode('plan')}
                className={`inline-flex items-center justify-center gap-1.5 rounded-[8px] py-2 transition ${
                  leftMode === 'plan'
                    ? 'bg-white text-[#0F172A] shadow-2xs'
                    : 'text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <Sparkles className="h-3.5 w-3.5 text-[#4F46E5]" />
                Plan with AI
              </button>
              <button
                type="button"
                onClick={() => setLeftMode('fact')}
                className={`inline-flex items-center justify-center gap-1.5 rounded-[8px] py-2 transition ${
                  leftMode === 'fact'
                    ? 'bg-white text-[#0F172A] shadow-2xs'
                    : 'text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5" />
                Fact Check
                {redBullets.length > 0 && (
                  <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-[#FEE2E2] px-1 text-[10px] font-bold text-[#991B1B]">
                    {redBullets.length}
                  </span>
                )}
              </button>
            </div>

            {leftMode === 'plan' && (
              <div className="loker-card p-4 sm:p-5 space-y-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-[#4F46E5]" />
                    <h2 className="text-sm font-bold text-[#0F172A]">Plan with AI</h2>
                  </div>
                  <span className="rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2 py-0.5 text-[10px] font-semibold text-[#4338CA]">
                    Grounded in CV Vault
                  </span>
                </div>

                <p className="text-xs leading-relaxed text-[#475569]">
                  Pick your strongest proof and set the angle before touching the draft. AI only
                  selects from your Unified Fact Bank, never invents claims.
                </p>

                {/* Guided chat */}
                <div className="max-h-56 space-y-2 overflow-y-auto rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-3">
                  {planMessages.map((msg) => (
                    <div
                      key={msg.id}
                      className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
                    >
                      <div
                        className={`max-w-[92%] rounded-[10px] px-2.5 py-2 text-[11px] leading-relaxed ${
                          msg.role === 'user'
                            ? 'bg-[#4F46E5] text-white'
                            : 'border border-[#E2E8F0] bg-white text-[#334155]'
                        }`}
                      >
                        {msg.text}
                      </div>
                    </div>
                  ))}
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {[
                    'Emphasize Risk & SQL',
                    'Add Airflow pipeline',
                    'Add credit model thesis',
                    'How do I address missing PPATK?',
                  ].map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      onClick={() => sendPlanMessage(chip)}
                      className="rounded-full border border-[#C7D2FE] bg-[#EEF2FF] px-2.5 py-1 text-[10px] font-medium text-[#4338CA] transition hover:border-[#A5B4FC] hover:bg-[#E0E7FF]"
                    >
                      {chip}
                    </button>
                  ))}
                </div>

                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    sendPlanMessage(planInput);
                  }}
                  className="flex items-center gap-2"
                >
                  <div className="relative flex-1">
                    <MessageSquare className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#94A3B8]" />
                    <input
                      type="text"
                      value={planInput}
                      onChange={(e) => setPlanInput(e.target.value)}
                      placeholder="Ask about angle, missing skills, page limit..."
                      className="w-full rounded-[10px] border border-[#E2E8F0] bg-white py-2 pl-8 pr-2.5 text-[11px] text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#4F46E5] focus:outline-none"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={!planInput.trim()}
                    aria-label="Send plan message"
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] bg-[#4F46E5] text-white transition hover:bg-[#4338CA] disabled:bg-[#E2E8F0] disabled:text-[#94A3B8]"
                  >
                    <Send className="h-3.5 w-3.5" />
                  </button>
                </form>

                {/* Unified Fact Bank proof picker */}
                <div className="space-y-2 border-t border-[#F1F5F9] pt-3">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[11px] font-bold uppercase tracking-wider text-[#64748B]">
                      Proof from Unified Fact Bank
                    </h3>
                    <span className="text-[10px] font-semibold text-[#4338CA]">
                      {selectedPlanFacts.length} selected
                    </span>
                  </div>

                  <div className="max-h-64 space-y-2 overflow-y-auto pr-0.5">
                    {baseResume.roles.map((role) => {
                      const roleSelectedCount = role.facts.filter((f) =>
                        selectedPlanFactIds.includes(f.id)
                      ).length;
                      const allRoleSelected =
                        role.facts.length > 0 && roleSelectedCount === role.facts.length;
                      return (
                        <div
                          key={role.id}
                          className="rounded-[10px] border border-[#E2E8F0] bg-white p-2"
                        >
                          <button
                            type="button"
                            onClick={() => togglePlanRole(role.id)}
                            className="flex w-full items-start gap-2 text-left"
                          >
                            <span
                              className={`mt-0.5 inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[4px] border ${
                                allRoleSelected
                                  ? 'border-[#4F46E5] bg-[#4F46E5] text-white'
                                  : roleSelectedCount > 0
                                  ? 'border-[#4F46E5] bg-[#EEF2FF] text-[#4F46E5]'
                                  : 'border-[#CBD5E1] bg-white'
                              }`}
                            >
                              {allRoleSelected ? (
                                <Check className="h-2.5 w-2.5" />
                              ) : roleSelectedCount > 0 ? (
                                <span className="h-1.5 w-1.5 rounded-[2px] bg-[#4F46E5]" />
                              ) : null}
                            </span>
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-[11px] font-semibold text-[#0F172A]">
                                {role.title}
                              </span>
                              <span className="mt-0.5 flex flex-wrap items-center gap-1 text-[10px] text-[#64748B]">
                                <span className="truncate">{role.company.trim()}</span>
                                <span>·</span>
                                <span>
                                  {roleSelectedCount}/{role.facts.length} facts
                                </span>
                                <span className="rounded border border-[#E2E8F0] bg-[#F8FAFC] px-1 py-px text-[9px] text-[#64748B]">
                                  {role.facts[0]?.sourceBadge?.replace(/^from\s+/i, '') || 'Verified CV'}
                                </span>
                              </span>
                            </span>
                          </button>

                          <ul className="mt-1.5 space-y-1 border-t border-[#F1F5F9] pt-1.5">
                            {role.facts.map((fact) => {
                              const checked = selectedPlanFactIds.includes(fact.id);
                              return (
                                <li key={fact.id}>
                                  <button
                                    type="button"
                                    onClick={() => togglePlanFact(fact.id)}
                                    className="flex w-full items-start gap-1.5 rounded-[6px] px-1 py-0.5 text-left hover:bg-[#F8FAFC]"
                                  >
                                    <span
                                      className={`mt-0.5 inline-flex h-3 w-3 shrink-0 items-center justify-center rounded-[3px] border ${
                                        checked
                                          ? 'border-[#4F46E5] bg-[#4F46E5] text-white'
                                          : 'border-[#CBD5E1] bg-white'
                                      }`}
                                    >
                                      {checked && <Check className="h-2 w-2" />}
                                    </span>
                                    <span className="text-[10px] leading-snug text-[#475569]">
                                      {fact.text}
                                    </span>
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        </div>
                      );
                    })}
                  </div>

                  <div className="flex items-center justify-between gap-2 rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-2">
                    <button
                      type="button"
                      onClick={handleToggleKeepOnePage}
                      className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[#334155]"
                    >
                      <span
                        className={`inline-flex h-3.5 w-3.5 items-center justify-center rounded-[4px] border ${
                          keepOnePage
                            ? 'border-[#4F46E5] bg-[#4F46E5] text-white'
                            : 'border-[#CBD5E1] bg-white'
                        }`}
                      >
                        {keepOnePage && <Check className="h-2.5 w-2.5" />}
                      </span>
                      Keep to 1 page (max 5 bullets)
                    </button>
                    <span className="text-[10px] text-[#64748B]">Updated live</span>
                  </div>
                </div>

                {forcedClaims.length > 0 && (
                  <div className="flex items-start gap-2 rounded-[10px] border border-[#FECACA] bg-[#FEF2F2] p-2.5 text-[11px] text-[#991B1B]">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#DC2626]" />
                    <div className="flex-1">
                      Queued {forcedClaims.length} claim outside your Fact Bank - it will be marked
                      red &ldquo;Needs proof&rdquo; after applying.
                      <button
                        type="button"
                        onClick={() => setForcedClaims([])}
                        className="ml-1.5 font-semibold underline underline-offset-2"
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                )}

                <div className="space-y-2 border-t border-[#F1F5F9] pt-3">
                  <button
                    type="button"
                    onClick={handleApplyPlan}
                    disabled={selectedPlanFacts.length === 0}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] bg-[#4F46E5] px-3.5 py-2.5 text-xs font-semibold text-white transition hover:bg-[#4338CA] disabled:cursor-not-allowed disabled:bg-[#E2E8F0] disabled:text-[#64748B]"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Apply Plan to Resume Draft
                  </button>
                  <button
                    type="button"
                    onClick={handleSkipPlan}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-[10px] border border-[#E2E8F0] bg-white px-3.5 py-2 text-[11px] font-medium text-[#475569] transition hover:bg-[#F8FAFC] hover:text-[#0F172A]"
                  >
                    <SkipForward className="h-3.5 w-3.5" />
                    Skip to Quick Draft
                  </button>
                  <p className="text-center text-[10px] text-[#94A3B8]">
                    Applying replaces the draft bullets with your selected proof, then opens Fact
                    Check.
                  </p>
                </div>
              </div>
            )}

            {leftMode === 'fact' && (
              <>
            {/* Fact Check Status Card */}
            <div className="loker-card p-4 sm:p-5 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-[#0F172A]" />
                  <h2 className="text-sm font-bold text-[#0F172A]">Interview-Safe Fact Check</h2>
                </div>
                <span className="text-[11px] text-[#64748B]">{draft.updatedAtLabel}</span>
              </div>

              <p className="text-xs leading-relaxed text-[#475569]">
                Every bullet links to your Base Resume so you're never caught off guard in an
                interview.
              </p>

              <div className="grid grid-cols-3 gap-2 pt-1 text-center">
                <div className="rounded-[10px] border border-[#A7F3D0] bg-[#ECFDF5] p-2">
                  <div className="text-base font-bold text-[#065F46]">
                    {verifiedBullets.length}
                  </div>
                  <div className="text-[11px] font-medium text-[#065F46]">Verified</div>
                </div>
                <div className="rounded-[10px] border border-[#FDE68A] bg-[#FFFBEB] p-2">
                  <div className="text-base font-bold text-[#92400E]">{yellowBullets.length}</div>
                  <div className="text-[11px] font-medium text-[#92400E]">Check wording</div>
                </div>
                <div className="rounded-[10px] border border-[#FECACA] bg-[#FEF2F2] p-2">
                  <div className="text-base font-bold text-[#991B1B]">{redBullets.length}</div>
                  <div className="text-[11px] font-medium text-[#991B1B]">Needs proof</div>
                </div>
              </div>

              {isDownloadLocked ? (
                <div className="rounded-[10px] border border-[#FECACA] bg-[#FEF2F2] p-3 text-xs text-[#991B1B] flex items-start gap-2">
                  <AlertCircle className="h-4 w-4 shrink-0 text-[#DC2626] mt-0.5" />
                  <div>
                    <p className="font-semibold">PDF export locked ({redBullets.length} red item)</p>
                    <p className="mt-0.5 text-[#991B1B]/90 leading-relaxed">
                      Edit or remove the red bullet on the right so your resume contains zero
                      unverified claims.
                    </p>
                  </div>
                </div>
              ) : (
                <div className="rounded-[10px] border border-[#A7F3D0] bg-[#ECFDF5] p-3 text-xs text-[#065F46] flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-[#059669]" />
                  <span>All bullets backed by your Base Resume. Ready to export ATS PDF.</span>
                </div>
              )}

              {/* Quick Demo Switch between Clean Draft vs Red/Yellow Draft */}
              <div className="flex items-center justify-between border-t border-[#F1F5F9] pt-2.5 text-[11px] text-[#64748B]">
                <span>Switch sample draft:</span>
                <div className="flex gap-2">
                  <Link
                    to="/tailor/job-fr-2"
                    className={`underline ${
                      jobId === 'job-fr-2' ? 'font-semibold text-[#0F172A]' : 'hover:text-[#0F172A]'
                    }`}
                  >
                    Bank Jago (Red/Yellow)
                  </Link>
                  <span>·</span>
                  <Link
                    to="/tailor/job-da-1"
                    className={`underline ${
                      jobId === 'job-da-1' ? 'font-semibold text-[#0F172A]' : 'hover:text-[#0F172A]'
                    }`}
                  >
                    Flip (All Clean)
                  </Link>
                </div>
              </div>
            </div>

            {/* Source Fact Inspector */}
            <div className="loker-card p-4 sm:p-5 space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#64748B]">
                  Source Fact in Base Resume
                </h3>
                <Link
                  to="/profile"
                  className="text-[11px] font-medium text-[#475569] underline underline-offset-2 hover:text-[#0F172A]"
                >
                  Edit Base Resume
                </Link>
              </div>
              {selectedFactId && factLookup.get(selectedFactId) ? (
                <div className="rounded-[10px] border border-[#E2E8F0] bg-[#F8FAFC] p-3 space-y-1">
                  <div className="text-[11px] font-semibold text-[#475569]">
                    {factLookup.get(selectedFactId)!.roleTitle} ·{' '}
                    {factLookup.get(selectedFactId)!.company} ({selectedFactId})
                  </div>
                  <p className="text-xs text-[#0F172A] leading-relaxed">
                    "{factLookup.get(selectedFactId)!.text}"
                  </p>
                </div>
              ) : (
                <p className="text-xs text-[#64748B]">
                  Click any <span className="font-medium text-[#0F172A]">Source fact</span> pill on
                  a resume bullet to compare against your original wording.
                </p>
              )}
            </div>
              </>
            )}

            {/* Target Job Requirements Reference */}
            {targetJob && match && (
              <div className="loker-card p-4 sm:p-5 space-y-3">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#64748B]">
                  Target Requirements ({targetJob.company.trim()})
                </h3>
                <div className="space-y-2">
                  <p className="text-xs font-medium text-[#475569]">Matched in your CV:</p>
                  <div className="flex flex-wrap gap-1.5">
                    {match.matchedMustHave.map((s) => (
                      <span
                        key={s}
                        className="inline-flex items-center gap-1 rounded-md border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-[11px] font-medium text-[#065F46]"
                      >
                        <Check className="h-3 w-3 text-[#059669]" />
                        {s}
                      </span>
                    ))}
                  </div>
                </div>
                {match.missingMustHave.length > 0 && (
                  <div className="space-y-1.5 pt-1">
                    <p className="text-xs font-medium text-[#475569]">
                      Missing from Base Resume (never fabricated):
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {match.missingMustHave.map((s) => (
                        <span
                          key={s}
                          className="rounded-md border border-[#E2E8F0] bg-[#F1F5F9] px-2 py-0.5 text-[11px] text-[#475569]"
                        >
                          {s}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </aside>

          {/* RIGHT PANEL: Crisp White Editable ATS Resume Sheet */}
          <section
            className={`md:col-span-7 ${
              mobileTab === 'check' ? 'hidden md:block' : 'block'
            }`}
          >
            <div className="ats-resume-sheet rounded-[16px] border border-[#E2E8F0] bg-white p-6 sm:p-8 shadow-xs space-y-5">
              {/* Resume Header */}
              <header className="border-b border-[#E2E8F0] pb-4">
                <h1 className="text-xl font-bold tracking-tight text-black">
                  {baseResume.fullName}
                </h1>
                <p className="text-xs font-medium text-[#475569] mt-0.5">
                  {baseResume.location} · {baseResume.email} · {baseResume.phone} ·{' '}
                  {baseResume.portfolioUrl}
                </p>
              </header>

              {/* Tailored Summary */}
              <section className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <h2 className="text-[11px] font-bold uppercase tracking-wider text-[#0F172A]">
                    Summary
                  </h2>
                  <span className="text-[10px] text-[#64748B] no-print">Click text to edit</span>
                </div>
                <textarea
                  rows={2}
                  value={draft.tailoredSummary}
                  onChange={(e) => updateDraftSummary(jobId, e.target.value)}
                  className="w-full resize-none rounded-[8px] border border-transparent bg-transparent p-1 -m-1 text-xs leading-relaxed text-[#0F172A] hover:border-[#E2E8F0] focus:border-[#0F172A] focus:bg-[#F8FAFC] focus:outline-none"
                />
              </section>

              {/* Core Skills */}
              <section className="space-y-1">
                <h2 className="text-[11px] font-bold uppercase tracking-wider text-[#0F172A]">
                  Technical Skills
                </h2>
                <p className="text-xs leading-relaxed text-[#0F172A]">
                  {baseResume.skills.join(' · ')}
                </p>
              </section>

              {/* Experience Roles with Fact-Checked Bullets */}
              <section className="space-y-4">
                <h2 className="text-[11px] font-bold uppercase tracking-wider text-[#0F172A] border-b border-[#F1F5F9] pb-1">
                  Experience
                </h2>

                {baseResume.roles.map((role) => {
                  const roleBullets = draft.bullets.filter((b) => b.roleId === role.id);
                  const fallbackFacts = roleBullets.length === 0 ? role.facts : [];

                  return (
                    <div key={role.id} className="space-y-2">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <div>
                          <span className="text-xs font-bold text-[#0F172A]">{role.title}</span>
                          <span className="text-xs text-[#475569]"> · {role.company.trim()}</span>
                        </div>
                        <span className="text-[11px] text-[#64748B]">
                          {role.period} · {role.location}
                        </span>
                      </div>

                      <ul className="space-y-2">
                        {roleBullets.map((b) => {
                          const isEditing = editingBulletId === b.id;
                          const borderStyle =
                            b.status === 'unverified'
                              ? 'border-[#FECACA] bg-[#FEF2F2]'
                              : b.status === 'warning'
                              ? 'border-[#FDE68A] bg-[#FFFBEB]'
                              : 'border-transparent hover:border-[#E2E8F0]';

                          return (
                            <li
                              key={b.id}
                              className={`rounded-[10px] border p-2.5 -mx-2.5 transition ${borderStyle}`}
                            >
                              {isEditing ? (
                                <div className="space-y-2 no-print">
                                  <textarea
                                    rows={3}
                                    value={editText}
                                    onChange={(e) => setEditText(e.target.value)}
                                    className="w-full rounded-[8px] border border-[#CBD5E1] bg-white p-2 text-xs text-[#0F172A] focus:border-[#0F172A] focus:outline-none"
                                  />
                                  <div className="flex items-center gap-2">
                                    <button
                                      type="button"
                                      onClick={() => saveEdit(b.id)}
                                      className="rounded-[8px] bg-[#0F172A] px-2.5 py-1 text-[11px] font-medium text-white"
                                    >
                                      Save & Confirm Fact
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => setEditingBulletId(null)}
                                      className="rounded-[8px] border border-[#E2E8F0] bg-white px-2.5 py-1 text-[11px] text-[#475569]"
                                    >
                                      Cancel
                                    </button>
                                  </div>
                                </div>
                              ) : (
                                <>
                                  <div className="flex items-start gap-2">
                                    <span className="text-xs text-[#94A3B8] select-none">•</span>
                                    <p className="flex-1 text-xs leading-relaxed text-[#0F172A]">
                                      {b.text}
                                    </p>
                                  </div>

                                  {/* Fact-Check Controls & Source Pill (Hidden on print) */}
                                  <div className="mt-1.5 pl-3.5 space-y-1.5 no-print">
                                    {b.status === 'warning' && b.statusNote && (
                                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#92400E]">
                                        <span className="inline-flex items-start gap-1">
                                          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[#D97706] mt-0.5" />
                                          <span>{b.statusNote}</span>
                                        </span>
                                      </div>
                                    )}

                                    {b.status === 'unverified' && b.statusNote && (
                                      <div className="text-[11px] text-[#991B1B] flex items-start gap-1">
                                        <AlertCircle className="h-3.5 w-3.5 shrink-0 text-[#DC2626] mt-0.5" />
                                        <span>{b.statusNote}</span>
                                      </div>
                                    )}

                                    <div className="flex flex-wrap items-center gap-2 pt-0.5">
                                      {b.sourceFactId ? (
                                        <button
                                          type="button"
                                          onClick={() => {
                                            setSelectedFactId(b.sourceFactId);
                                            setMobileTab('check');
                                          }}
                                          className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2 py-0.5 text-[10px] font-medium text-[#475569] hover:border-[#94A3B8] hover:text-[#0F172A]"
                                        >
                                          <Link2 className="h-2.5 w-2.5" />
                                          Source: {b.sourceFactId}
                                        </button>
                                      ) : (
                                        <span className="inline-flex items-center rounded-md border border-[#FECACA] bg-white px-2 py-0.5 text-[10px] font-semibold text-[#991B1B]">
                                          No matching Base Resume fact
                                        </span>
                                      )}

                                      <button
                                        type="button"
                                        onClick={() => startEdit(b)}
                                        className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2 py-0.5 text-[10px] font-medium text-[#475569] hover:bg-[#F8FAFC]"
                                      >
                                        <Pencil className="h-2.5 w-2.5" />
                                        Edit wording
                                      </button>

                                      {b.status === 'warning' && (
                                        <button
                                          type="button"
                                          onClick={() => approveYellowBullet(jobId, b.id)}
                                          className="inline-flex items-center gap-1 rounded-md border border-[#FDE68A] bg-white px-2 py-0.5 text-[10px] font-semibold text-[#92400E] hover:bg-amber-100/70"
                                        >
                                          <Check className="h-2.5 w-2.5" />
                                          Confirm accurate
                                        </button>
                                      )}

                                      {b.status === 'unverified' && (
                                        <button
                                          type="button"
                                          onClick={() => deleteDraftBullet(jobId, b.id)}
                                          className="inline-flex items-center gap-1 rounded-md border border-[#FECACA] bg-white px-2 py-0.5 text-[10px] font-semibold text-[#991B1B] hover:bg-red-100/70"
                                        >
                                          <Trash2 className="h-2.5 w-2.5" />
                                          Remove claim
                                        </button>
                                      )}
                                    </div>
                                  </div>
                                </>
                              )}
                            </li>
                          );
                        })}

                        {fallbackFacts.map((f) => (
                          <li key={f.id} className="flex items-start gap-2 text-xs text-[#0F172A]">
                            <span className="text-[#94A3B8]">•</span>
                            <span>{f.text}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  );
                })}
              </section>

              {/* Education */}
              <section className="space-y-2 border-t border-[#F1F5F9] pt-3">
                <h2 className="text-[11px] font-bold uppercase tracking-wider text-[#0F172A]">
                  Education
                </h2>
                {baseResume.education.map((edu) => (
                  <div key={edu.id} className="space-y-0.5">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span className="text-xs font-bold text-[#0F172A]">
                        {edu.degree} · {edu.institution}
                      </span>
                      <span className="text-[11px] text-[#64748B]">{edu.period}</span>
                    </div>
                    <p className="text-xs text-[#475569]">{edu.note}</p>
                  </div>
                ))}
              </section>
            </div>
          </section>
        </div>
      )}
    </div>
  );
};
