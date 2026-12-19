import React, { createContext, useContext, useEffect, useState } from 'react';
import {
  ApplicationItem,
  ApplicationStage,
  BaseResume,
  DailyPicksState,
  ExperienceRole,
  Job,
  JobMatchResult,
  JobPreferences,
  ResumeFact,
  StoredCv,
  TailoredBullet,
  TailoredDraft,
} from '../types';
import {
  computeJobMatch,
  INITIAL_APPLICATIONS,
  INITIAL_BASE_RESUME,
  INITIAL_STORED_CVS,
  INITIAL_TAILORED_DRAFTS,
  MOCK_JOBS,
} from '../data/mockData';

const STORAGE_KEY = 'loker_prototype_state_v2';
const MAX_STORED_CVS = 5;

export type DemoPreset =
  | 'logged_out'
  | 'returning_stored'
  | 'matched'
  | 'parse_failed'
  | 'quota_exhausted';

interface StoredState {
  isLoggedIn: boolean;
  hasResume: boolean;
  accountEmail: string;
  storedCv: StoredCv | null;
  storedCvs: StoredCv[];
  jobPreferences: JobPreferences;
  dailyPicks: DailyPicksState;
  baseResume: BaseResume;
  jobs: Job[];
  applications: ApplicationItem[];
  drafts: Record<string, TailoredDraft>;
  parseQuotaRemaining: number; // max 1/day (or demo-friendly)
  tailorQuotaRemaining: number; // max 5/day
}

interface AuthModalState {
  open: boolean;
  reason?: string;
  forceSimulateError?: boolean;
  onSuccessCallback?: () => void;
}

export interface PlanApplyPayload {
  selectedFactIds: string[];
  forcedUnverifiedClaims?: string[];
  emphasisAngle?: string;
  keepOnePage?: boolean;
  planSummaryNote?: string;
}

interface DemoContextValue extends StoredState {
  toastMessage: string | null;
  showToast: (msg: string) => void;
  clearToast: () => void;
  authModal: AuthModalState;
  openAuthModal: (reason?: string, onSuccess?: () => void, forceError?: boolean) => void;
  closeAuthModal: () => void;
  completeAuthAndUpload: (fileName?: string, email?: string, sizeBytes?: number) => void;
  signOut: () => void;
  deleteAccountDemo: () => void;
  downloadStoredCv: (cvId?: string) => void;
  replaceStoredCv: (
    fileName: string,
    sizeBytes?: number,
    cvId?: string
  ) => { ok: boolean; error?: string };
  removeStoredCv: (cvId?: string) => void;
  addStoredCvToVault: (
    fileName: string,
    roleTag?: string,
    sizeBytes?: number
  ) => { ok: boolean; error?: string; addedFacts?: number; dedupedFacts?: number };
  updateStoredCvRoleTag: (cvId: string, roleTag: string) => void;
  toggleStoredCvMemory: (cvId: string) => void;
  markPickReviewed: (jobId: string) => void;
  dismissPick: (jobId: string, reason?: string) => void;
  toggleFactApproved: (roleId: string, factId: string) => void;
  updateJobPreferences: (patch: Partial<JobPreferences>) => void;
  getMatchForJob: (job: Job) => JobMatchResult | null;
  toggleSaveJob: (jobId: string) => void;
  upsertApplicationStage: (jobId: string, stage: ApplicationStage, note?: string) => void;
  getApplication: (jobId: string) => ApplicationItem | undefined;
  reportJobClosed: (jobId: string) => void;
  ensureTailoredDraft: (
    jobId: string,
    customJd?: { title: string; company: string; jd: string }
  ) => {
    ok: boolean;
    error?: string;
  };
  applyPlanToDraft: (draftKey: string, payload: PlanApplyPayload) => void;
  updateDraftBullet: (
    draftKey: string,
    bulletId: string,
    newText: string,
    markVerified?: boolean
  ) => void;
  deleteDraftBullet: (draftKey: string, bulletId: string) => void;
  approveYellowBullet: (draftKey: string, bulletId: string) => void;
  updateDraftSummary: (draftKey: string, summary: string) => void;
  updateBaseResumeSkills: (skills: string[]) => void;
  updateFactText: (roleId: string, factId: string, text: string) => void;
  addFactToRole: (roleId: string, text: string, sourceBadge?: string) => void;
  deleteFactFromRole: (roleId: string, factId: string) => void;
  reuploadBaseResume: (fileName: string, sizeBytes?: number) => { ok: boolean; error?: string };
  applyDemoPreset: (preset: DemoPreset) => void;
  activePreset: DemoPreset;
  resetDemo: () => void;
}

const countResumeFacts = (resume: BaseResume): number =>
  resume.roles.reduce((acc, role) => acc + role.facts.length, 0);

const formatFileSize = (sizeBytes?: number): string => {
  if (!sizeBytes || sizeBytes <= 0) return '148 KB';
  if (sizeBytes >= 1024 * 1024) return `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(12, Math.round(sizeBytes / 1024))} KB`;
};

const inferShortSourceLabel = (roleTag: string, fileName: string): string => {
  const tag = roleTag.toLowerCase();
  const fn = fileName.toLowerCase();
  if (tag.includes('risk') || tag.includes('fraud') || fn.includes('risk')) return 'Risk CV';
  if (tag.includes('bi') || tag.includes('data') || fn.includes('bi')) return 'BI CV';
  if (tag.includes('academic') || tag.includes('project') || fn.includes('academic'))
    return 'Academic CV';
  if (tag.includes('aml') || tag.includes('compliance') || fn.includes('aml')) return 'AML CV';
  if (tag.includes('product') || fn.includes('product')) return 'Product CV';
  const firstWord = roleTag.trim().split(/\s+/)[0] || 'Custom';
  return `${firstWord} CV`;
};

const normalizeTextForDedupe = (txt: string): string =>
  txt
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, '')
    .replace(/\s+/g, ' ')
    .trim();

const areFactsSimilar = (a: string, b: string): boolean => {
  const na = normalizeTextForDedupe(a);
  const nb = normalizeTextForDedupe(b);
  if (na === nb) return true;
  const wordsA = new Set(na.split(' ').filter((w) => w.length > 3));
  const wordsB = new Set(nb.split(' ').filter((w) => w.length > 3));
  if (wordsA.size === 0 || wordsB.size === 0) return false;
  let overlap = 0;
  wordsA.forEach((w) => {
    if (wordsB.has(w)) overlap += 1;
  });
  return overlap / Math.min(wordsA.size, wordsB.size) >= 0.65;
};

const createStoredCv = (resume: BaseResume, overrides?: Partial<StoredCv>): StoredCv => {
  const fileName =
    overrides?.fileName || resume.lastUploadedFileName || 'Raka_Pratama_Risk_2026.pdf';
  const roleTag = overrides?.roleTag || 'Risk & Fraud';
  return {
    id: overrides?.id || `cv-${Date.now()}`,
    fileName,
    sizeLabel: overrides?.sizeLabel || '148 KB',
    roleTag,
    shortSourceLabel:
      overrides?.shortSourceLabel || inferShortSourceLabel(roleTag, fileName),
    uploadedAtLabel: overrides?.uploadedAtLabel || '14 Dec 2026',
    parsedAtLabel: overrides?.parsedAtLabel || 'Parsed · 14 Dec 2026',
    status: 'parsed_ready',
    factCount: overrides?.factCount ?? countResumeFacts(resume),
    includeInAiMemory: overrides?.includeInAiMemory ?? true,
    storageKey: `private://user-raka/${fileName.replace(/\s+/g, '_')}`,
    ...overrides,
  };
};

const INITIAL_JOB_PREFERENCES: JobPreferences = {
  preferredFunctions: ['Data & Analytics', 'Risk, Fraud & Compliance'],
  preferredLocation: 'Jakarta / Remote Indonesia',
  workSetups: ['Remote', 'Hybrid'],
  preferredLevel: 'Junior (1–3 yrs)',
  dailyPicksEmail: 'Daily',
};

const DEFAULT_DAILY_PICK_IDS = ['job-fr-3', 'job-fr-4', 'job-fr-5', 'job-da-2', 'job-da-4'];

const getDefaultDailyPicks = (): DailyPicksState => ({
  jobIds: [...DEFAULT_DAILY_PICK_IDS],
  reviewedIds: [],
  dismissedIds: [],
  dismissReasons: {},
  newJobsCount: 142,
  updatedAtLabel: 'Today · 08:00 WIB',
});

const mergeResumeWithDefaults = (incoming?: BaseResume): BaseResume => {
  if (!incoming) return INITIAL_BASE_RESUME;
  const defaultRoleMap = new Map(INITIAL_BASE_RESUME.roles.map((r) => [r.id, r]));
  const defaultFactMap = new Map<string, ResumeFact>();
  INITIAL_BASE_RESUME.roles.forEach((r) => {
    r.facts.forEach((f) => defaultFactMap.set(f.id, f));
  });

  // Merge existing roles with new metadata (sourceCvId, sourceBadge, approved) + append any new default roles (like role-4)
  const existingRoleIds = new Set(incoming.roles.map((r) => r.id));
  const upgradedRoles: ExperienceRole[] = incoming.roles.map((role) => {
    const defRole = defaultRoleMap.get(role.id);
    const mergedFacts: ResumeFact[] = role.facts.map((f) => {
      const defFact = defaultFactMap.get(f.id);
      const fallbackSourceCvId =
        role.id === 'role-1' ? 'cv-risk' : role.id === 'role-2' ? 'cv-bi' : 'cv-academic';
      const fallbackBadge =
        role.id === 'role-1'
          ? 'from Risk CV'
          : role.id === 'role-2'
          ? 'from BI CV'
          : 'from Academic CV';
      return {
        ...f,
        sourceCvId: f.sourceCvId || defFact?.sourceCvId || fallbackSourceCvId,
        sourceBadge: f.sourceBadge || defFact?.sourceBadge || fallbackBadge,
        approved: f.approved !== undefined ? f.approved : true,
      };
    });

    // Also merge default facts from INITIAL_BASE_RESUME that weren't in v1 state yet (e.g. fact-104, fact-203)
    if (defRole) {
      defRole.facts.forEach((df) => {
        const alreadyExists = mergedFacts.some(
          (ef) => ef.id === df.id || areFactsSimilar(ef.text, df.text)
        );
        if (!alreadyExists) {
          mergedFacts.push(df);
        }
      });
    }

    return {
      ...role,
      kind: role.kind || defRole?.kind || 'work',
      facts: mergedFacts,
    };
  });

  INITIAL_BASE_RESUME.roles.forEach((defRole) => {
    if (!existingRoleIds.has(defRole.id)) {
      upgradedRoles.push(defRole);
    }
  });

  return {
    ...INITIAL_BASE_RESUME,
    ...incoming,
    roles: upgradedRoles,
  };
};

const getDefaultState = (): StoredState => ({
  isLoggedIn: false,
  hasResume: false,
  accountEmail: INITIAL_BASE_RESUME.email,
  storedCv: null,
  storedCvs: [],
  jobPreferences: INITIAL_JOB_PREFERENCES,
  dailyPicks: getDefaultDailyPicks(),
  baseResume: INITIAL_BASE_RESUME,
  jobs: MOCK_JOBS,
  applications: INITIAL_APPLICATIONS,
  drafts: INITIAL_TAILORED_DRAFTS,
  parseQuotaRemaining: 1,
  tailorQuotaRemaining: 3, // 3 of 5 left for realism
});

const hydrateStoredState = (raw: Partial<StoredState>): StoredState => {
  const defaults = getDefaultState();
  const logoByJobId = new Map(MOCK_JOBS.map((j) => [j.id, j.logoUrl]));
  const mergedJobs = (raw.jobs && raw.jobs.length > 0 ? raw.jobs : defaults.jobs).map((j) => ({
    ...j,
    logoUrl: j.logoUrl || logoByJobId.get(j.id),
  }));
  const mergedResume = mergeResumeWithDefaults(raw.baseResume);
  const isLoggedIn = Boolean(raw.isLoggedIn);
  const hasResume = Boolean(raw.hasResume);

  let hydratedCvs: StoredCv[] = [];
  if (Array.isArray(raw.storedCvs) && raw.storedCvs.length > 0) {
    hydratedCvs = raw.storedCvs.slice(0, MAX_STORED_CVS).map((cv, idx) => ({
      ...cv,
      id: cv.id || `cv-hydrated-${idx}`,
      roleTag: cv.roleTag || 'General',
      shortSourceLabel:
        cv.shortSourceLabel || inferShortSourceLabel(cv.roleTag || 'General', cv.fileName),
      includeInAiMemory: cv.includeInAiMemory !== undefined ? cv.includeInAiMemory : true,
    }));
  } else if (isLoggedIn && hasResume) {
    hydratedCvs = INITIAL_STORED_CVS;
  }

  const primaryCv =
    hydratedCvs[0] ||
    (raw.storedCv !== undefined
      ? raw.storedCv
      : isLoggedIn && hasResume
      ? INITIAL_STORED_CVS[0]
      : null);

  return {
    ...defaults,
    ...raw,
    accountEmail: raw.accountEmail || mergedResume.email || defaults.accountEmail,
    baseResume: mergedResume,
    jobs: mergedJobs,
    jobPreferences: {
      ...INITIAL_JOB_PREFERENCES,
      ...(raw.jobPreferences || {}),
    },
    dailyPicks: {
      ...defaults.dailyPicks,
      ...(raw.dailyPicks || {}),
      jobIds:
        raw.dailyPicks && Array.isArray(raw.dailyPicks.jobIds) && raw.dailyPicks.jobIds.length > 0
          ? raw.dailyPicks.jobIds
          : defaults.dailyPicks.jobIds,
      reviewedIds: raw.dailyPicks?.reviewedIds || [],
      dismissedIds: raw.dailyPicks?.dismissedIds || [],
      dismissReasons: raw.dailyPicks?.dismissReasons || {},
    },
    storedCvs: hydratedCvs,
    storedCv: primaryCv,
  };
};

const DemoContext = createContext<DemoContextValue | null>(null);

export const DemoProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [state, setState] = useState<StoredState>(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        return hydrateStoredState(JSON.parse(raw) as Partial<StoredState>);
      }
    } catch {
      // ignore storage errors
    }
    return getDefaultState();
  });

  const [activePreset, setActivePreset] = useState<DemoPreset>(() =>
    state.isLoggedIn
      ? state.tailorQuotaRemaining === 0
        ? 'quota_exhausted'
        : state.storedCv?.uploadedAtLabel.includes('Dec')
        ? 'returning_stored'
        : 'matched'
      : 'logged_out'
  );
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [authModal, setAuthModal] = useState<AuthModalState>({ open: false });

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch {
      // ignore
    }
  }, [state]);

  const showToast = (msg: string) => {
    setToastMessage(msg);
  };

  const clearToast = () => setToastMessage(null);

  useEffect(() => {
    if (!toastMessage) return;
    const t = setTimeout(() => setToastMessage(null), 4500);
    return () => clearTimeout(t);
  }, [toastMessage]);

  const openAuthModal = (reason?: string, onSuccess?: () => void, forceError?: boolean) => {
    if (state.isLoggedIn && state.hasResume && !forceError) {
      if (onSuccess) onSuccess();
      return;
    }
    setAuthModal({
      open: true,
      reason,
      forceSimulateError: forceError,
      onSuccessCallback: onSuccess,
    });
  };

  const closeAuthModal = () => {
    setAuthModal({ open: false });
  };

  const completeAuthAndUpload = (fileName?: string, email?: string, sizeBytes?: number) => {
    const callback = authModal.onSuccessCallback;
    setState((prev) => {
      const resolvedFile = fileName || 'Raka_Pratama_Risk_2026.pdf';
      const resolvedEmail = email?.trim() || prev.accountEmail;
      const updatedResume: BaseResume = {
        ...prev.baseResume,
        email: resolvedEmail,
        lastUploadedFileName: resolvedFile,
        lastUpdatedLabel: 'Parsed just now',
      };
      const firstCv: StoredCv = {
        ...INITIAL_STORED_CVS[0],
        fileName: resolvedFile,
        sizeLabel: sizeBytes ? formatFileSize(sizeBytes) : INITIAL_STORED_CVS[0].sizeLabel,
        uploadedAtLabel: 'Just now',
        parsedAtLabel: 'Parsed just now',
      };
      const vault = [firstCv, ...INITIAL_STORED_CVS.slice(1)];
      return {
        ...prev,
        isLoggedIn: true,
        hasResume: true,
        accountEmail: resolvedEmail,
        parseQuotaRemaining: 1,
        baseResume: updatedResume,
        storedCv: firstCv,
        storedCvs: vault,
      };
    });
    setActivePreset('matched');
    setAuthModal({ open: false });
    showToast(
      'CV Vault ready (3 CVs · 9 verified facts, 12 skills). You will not need to upload again.'
    );
    if (callback) {
      callback();
    }
  };

  const signOut = () => {
    setState((prev) => ({ ...prev, isLoggedIn: false, hasResume: false }));
    setActivePreset('logged_out');
    showToast('Signed out. Your stored CVs stay safe for your next sign-in.');
  };

  const deleteAccountDemo = () => {
    localStorage.removeItem(STORAGE_KEY);
    const fresh = getDefaultState();
    setState(fresh);
    setActivePreset('logged_out');
    showToast('Deleted stored CV vault, Unified Fact Bank, and account data (demo reset).');
  };

  const downloadStoredCv = (cvId?: string) => {
    const targetCv =
      (cvId ? state.storedCvs.find((c) => c.id === cvId) : state.storedCvs[0]) || state.storedCv;
    if (!targetCv) {
      showToast('No stored CV file available to download.');
      return;
    }
    try {
      const lines = [
        `LOKER PRIVATE CV VAULT (DEMO EXPORT)`,
        `File: ${targetCv.fileName} (${targetCv.sizeLabel})`,
        `Role Tag: ${targetCv.roleTag || 'General'}`,
        `Storage Key: ${targetCv.storageKey}`,
        `Uploaded: ${targetCv.uploadedAtLabel} | ${targetCv.parsedAtLabel}`,
        `----------------------------------------`,
        `${state.baseResume.fullName} — ${state.baseResume.headline}`,
        `${state.baseResume.location} | ${state.baseResume.email} | ${state.baseResume.phone}`,
        ``,
        `SKILLS: ${state.baseResume.skills.join(', ')}`,
        ``,
        ...state.baseResume.roles.flatMap((r) => [
          `${r.title} @ ${r.company.trim()} (${r.period})`,
          ...r.facts
            .filter((f) => !cvId || !f.sourceCvId || f.sourceCvId === cvId)
            .map((f) => `  - [${f.id}] (${f.sourceBadge || 'verified'}) ${f.text}`),
          ``,
        ]),
      ];
      const blob = new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = targetCv.fileName.replace(/\.(pdf|docx)$/i, '') + '_stored_copy.txt';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch {
      // fallback toast only
    }
    showToast(`Downloading private stored copy of "${targetCv.fileName}".`);
  };

  const replaceStoredCv = (
    fileName: string,
    sizeBytes?: number,
    cvId?: string
  ): { ok: boolean; error?: string } => {
    if (state.parseQuotaRemaining <= 0) {
      return {
        ok: false,
        error:
          'Daily CV parse limit reached (0 remaining today). Resets at 00:00 WIB. You can still edit facts and tags manually.',
      };
    }
    setState((prev) => {
      const targetId = cvId || prev.storedCvs[0]?.id;
      const updatedResume: BaseResume = {
        ...prev.baseResume,
        lastUploadedFileName: fileName,
        lastUpdatedLabel: 'Replaced & parsed just now',
      };
      let nextCvs: StoredCv[];
      if (targetId && prev.storedCvs.some((c) => c.id === targetId)) {
        nextCvs = prev.storedCvs.map((c) =>
          c.id === targetId
            ? {
                ...c,
                fileName,
                sizeLabel: formatFileSize(sizeBytes),
                uploadedAtLabel: 'Replaced just now',
                parsedAtLabel: 'Parsed just now',
                storageKey: `private://user-raka/${fileName.replace(/\s+/g, '_')}`,
              }
            : c
        );
      } else {
        const freshCv = createStoredCv(updatedResume, {
          fileName,
          sizeLabel: formatFileSize(sizeBytes),
          uploadedAtLabel: 'Uploaded just now',
          parsedAtLabel: 'Parsed just now',
        });
        nextCvs = [freshCv, ...prev.storedCvs].slice(0, MAX_STORED_CVS);
      }

      return {
        ...prev,
        hasResume: true,
        baseResume: updatedResume,
        storedCvs: nextCvs,
        storedCv: nextCvs[0] || null,
      };
    });
    showToast(`Replaced stored CV with "${fileName}" and refreshed AI memory.`);
    return { ok: true };
  };

  const removeStoredCv = (cvId?: string) => {
    setState((prev) => {
      const nextCvs = cvId ? prev.storedCvs.filter((c) => c.id !== cvId) : [];
      return {
        ...prev,
        storedCvs: nextCvs,
        storedCv: nextCvs[0] || null,
      };
    });
    showToast(
      'Removed CV file from private vault. Extracted facts in your Unified Fact Bank remain active.'
    );
  };

  const addStoredCvToVault = (
    fileName: string,
    roleTag = 'AML & Compliance',
    sizeBytes?: number
  ): { ok: boolean; error?: string; addedFacts?: number; dedupedFacts?: number } => {
    if (state.storedCvs.length >= MAX_STORED_CVS) {
      return {
        ok: false,
        error: `CV Vault limit reached (${MAX_STORED_CVS}/${MAX_STORED_CVS} files). Remove or replace an existing CV first.`,
      };
    }
    if (state.parseQuotaRemaining <= 0) {
      return {
        ok: false,
        error:
          'Daily CV parse limit reached today. Resets at 00:00 WIB. You can still add or edit facts manually below.',
      };
    }

    const newCvId = `cv-${Date.now()}`;
    const shortLabel = inferShortSourceLabel(roleTag, fileName);
    const badge = `from ${shortLabel}`;

    // Mock extracted facts from newly uploaded CV: 1 duplicate of existing GoTo SQL fact (to demonstrate dedupe!) + 2 net-new facts
    const candidateIncomingFacts: { roleId: string; text: string }[] = [
      {
        roleId: 'role-1',
        // Near-duplicate of fact-101 -> should be deduped!
        text: 'Built daily SQL and BigQuery queries monitoring 1.2M+ e-wallet transactions to flag velocity anomalies and promo abuse.',
      },
      {
        roleId: 'role-1',
        text: `Drafted 12 internal suspicious activity escalation memos with SQL multi-hop fund flow traces across high-risk wallet clusters.`,
      },
      {
        roleId: 'role-2',
        text: `Automated dbt-style modular SQL staging views and data freshness checks reducing BI dashboard load latency by 34%.`,
      },
    ];

    const allExistingTexts = state.baseResume.roles.flatMap((r) => r.facts.map((f) => f.text));
    const netNewFacts: { roleId: string; fact: ResumeFact }[] = [];
    let dedupedCount = 0;

    candidateIncomingFacts.forEach((cand, idx) => {
      const isDup = allExistingTexts.some((existing) => areFactsSimilar(existing, cand.text));
      if (isDup) {
        dedupedCount += 1;
      } else {
        netNewFacts.push({
          roleId: cand.roleId,
          fact: {
            id: `fact-u${Date.now().toString().slice(-3)}${idx}`,
            roleId: cand.roleId,
            text: cand.text,
            sourceCvId: newCvId,
            sourceBadge: badge,
            approved: true,
          },
        });
      }
    });

    const newCv: StoredCv = {
      id: newCvId,
      fileName,
      sizeLabel: formatFileSize(sizeBytes || 176128),
      roleTag,
      shortSourceLabel: shortLabel,
      uploadedAtLabel: 'Just now',
      parsedAtLabel: 'Parsed · just now',
      status: 'parsed_ready',
      factCount: Math.max(1, netNewFacts.length),
      includeInAiMemory: true,
      storageKey: `private://user-raka/${fileName.replace(/\s+/g, '_')}`,
    };

    setState((prev) => {
      const updatedRoles = prev.baseResume.roles.map((r) => {
        const additions = netNewFacts.filter((nf) => nf.roleId === r.id).map((nf) => nf.fact);
        return additions.length > 0 ? { ...r, facts: [...r.facts, ...additions] } : r;
      });
      const nextResume: BaseResume = {
        ...prev.baseResume,
        lastUploadedFileName: fileName,
        lastUpdatedLabel: 'Merged new CV just now',
        roles: updatedRoles,
      };
      const nextCvs = [newCv, ...prev.storedCvs].slice(0, MAX_STORED_CVS);
      return {
        ...prev,
        hasResume: true,
        baseResume: nextResume,
        storedCvs: nextCvs,
        storedCv: nextCvs[0] || prev.storedCv,
      };
    });

    showToast(
      `Parsed "${fileName}": merged ${netNewFacts.length} new facts into Unified Fact Bank (${dedupedCount} duplicate skipped).`
    );
    return {
      ok: true,
      addedFacts: netNewFacts.length,
      dedupedFacts: dedupedCount,
    };
  };

  const updateStoredCvRoleTag = (cvId: string, roleTag: string) => {
    const cleaned = roleTag.trim() || 'General';
    setState((prev) => {
      const shortLabel = inferShortSourceLabel(cleaned, '');
      const nextCvs = prev.storedCvs.map((c) =>
        c.id === cvId ? { ...c, roleTag: cleaned, shortSourceLabel: shortLabel } : c
      );
      const nextRoles = prev.baseResume.roles.map((r) => ({
        ...r,
        facts: r.facts.map((f) =>
          f.sourceCvId === cvId ? { ...f, sourceBadge: `from ${shortLabel}` } : f
        ),
      }));
      return {
        ...prev,
        storedCvs: nextCvs,
        storedCv: nextCvs[0] || prev.storedCv,
        baseResume: {
          ...prev.baseResume,
          roles: nextRoles,
        },
      };
    });
    showToast(`Updated CV role tag to "${cleaned}".`);
  };

  const toggleStoredCvMemory = (cvId: string) => {
    setState((prev) => {
      const nextCvs = prev.storedCvs.map((c) =>
        c.id === cvId ? { ...c, includeInAiMemory: !c.includeInAiMemory } : c
      );
      return {
        ...prev,
        storedCvs: nextCvs,
        storedCv: nextCvs[0] || prev.storedCv,
      };
    });
  };

  const toggleFactApproved = (roleId: string, factId: string) => {
    setState((prev) => ({
      ...prev,
      baseResume: {
        ...prev.baseResume,
        lastUpdatedLabel: 'Updated just now',
        roles: prev.baseResume.roles.map((r) =>
          r.id === roleId
            ? {
                ...r,
                facts: r.facts.map((f) =>
                  f.id === factId ? { ...f, approved: f.approved === false ? true : false } : f
                ),
              }
            : r
        ),
      },
    }));
  };

  const updateJobPreferences = (patch: Partial<JobPreferences>) => {
    setState((prev) => ({
      ...prev,
      jobPreferences: {
        ...prev.jobPreferences,
        ...patch,
      },
    }));
    showToast('Saved preferences.');
  };

  const getMatchForJob = (job: Job): JobMatchResult | null => {
    if (!state.isLoggedIn || !state.hasResume) return null;
    return computeJobMatch(job, state.baseResume.skills);
  };

  const getApplication = (jobId: string) =>
    state.applications.find((item) => item.jobId === jobId);

  const toggleSaveJob = (jobId: string) => {
    const existing = getApplication(jobId);
    if (existing) {
      if (existing.stage === 'Saved' && !existing.hasTailoredDraft) {
        setState((prev) => ({
          ...prev,
          applications: prev.applications.filter((a) => a.jobId !== jobId),
        }));
        showToast('Removed from Saved jobs.');
      } else {
        showToast(`Already in Tracker (${existing.stage}).`);
      }
      return;
    }

    setState((prev) => ({
      ...prev,
      applications: [
        {
          jobId,
          stage: 'Saved',
          updatedAtLabel: 'Just now',
          hasTailoredDraft: Boolean(prev.drafts[jobId]),
        },
        ...prev.applications,
      ],
    }));
    showToast('Saved to Tracker.');
  };

  const upsertApplicationStage = (jobId: string, stage: ApplicationStage, note?: string) => {
    setState((prev) => {
      const exists = prev.applications.some((a) => a.jobId === jobId);
      const nextList: ApplicationItem[] = exists
        ? prev.applications.map((a) =>
            a.jobId === jobId
              ? {
                  ...a,
                  stage,
                  updatedAtLabel: 'Just now',
                  note: note !== undefined ? note : a.note,
                }
              : a
          )
        : [
            {
              jobId,
              stage,
              updatedAtLabel: 'Just now',
              hasTailoredDraft: Boolean(prev.drafts[jobId]),
              note,
            },
            ...prev.applications,
          ];
      return { ...prev, applications: nextList };
    });
    showToast(`Application moved to "${stage}".`);
  };

  const reportJobClosed = (jobId: string) => {
    setState((prev) => ({
      ...prev,
      jobs: prev.jobs.map((j) =>
        j.id === jobId
          ? {
              ...j,
              status: 'closed',
              closedCheckedDate: '19 Dec 2026',
              verifiedAtLabel: 'Closed · reported today',
            }
          : j
      ),
    }));
    showToast('Marked as closed. Removed from public listing—showing active alternatives.');
  };

  const ensureTailoredDraft = (
    jobId: string,
    customJd?: { title: string; company: string; jd: string }
  ): { ok: boolean; error?: string } => {
    if (jobId !== 'custom' && state.drafts[jobId]) {
      return { ok: true };
    }

    if (state.tailorQuotaRemaining <= 0) {
      return {
        ok: false,
        error:
          'Daily limit reached (5/5 tailored resumes used). Resets at 00:00 WIB. Existing drafts remain available.',
      };
    }

    const job = state.jobs.find((j) => j.id === jobId);
    const targetTitle = customJd?.title || job?.title || 'Target Role';
    const targetCompany = customJd?.company || job?.company || 'Target Company';
    const missingSkill =
      job && computeJobMatch(job, state.baseResume.skills).missingMustHave[0];

    const activeCvIds = new Set(
      state.storedCvs.filter((c) => c.includeInAiMemory !== false).map((c) => c.id)
    );

    const generatedBullets: TailoredBullet[] = [];
    state.baseResume.roles.forEach((role) => {
      role.facts.forEach((fact, idx) => {
        if (fact.approved === false) return;
        if (activeCvIds.size > 0 && fact.sourceCvId && !activeCvIds.has(fact.sourceCvId)) return;
        const isFirst = role.id === 'role-1' && idx === 0;
        generatedBullets.push({
          id: `gen-${jobId}-${fact.id}`,
          roleId: role.id,
          text: isFirst
            ? `${fact.text.replace(/\.$/, '')} aligned with ${targetCompany.trim()}'s ${targetTitle} requirements.`
            : fact.text,
          sourceFactId: fact.id,
          status: isFirst ? 'warning' : 'verified',
          statusNote: isFirst
            ? `Check wording — Rephrased to highlight alignment with ${targetCompany.trim()}. Confirm accuracy.`
            : undefined,
        });
      });
    });

    if (missingSkill) {
      generatedBullets.splice(2, 0, {
        id: `gen-red-${jobId}`,
        roleId: 'role-1',
        text: `Led production ${missingSkill} workflows and owned end-to-end team standards.`,
        sourceFactId: null,
        status: 'unverified',
        statusNote: `Needs proof — '${missingSkill}' isn't in your Unified Fact Bank. Edit this bullet to reflect your real exposure or delete it before downloading.`,
      });
    }

    const newDraft: TailoredDraft = {
      jobId,
      targetTitle,
      targetCompany,
      customJdText: customJd?.jd,
      updatedAtLabel: 'Generated just now',
      tailoredSummary: `${state.baseResume.headline} skilled in ${state.baseResume.skills
        .slice(0, 5)
        .join(', ')}, adapting proven transaction analytics and BI automation experience for ${targetCompany.trim()}.`,
      bullets: generatedBullets,
      planSummaryNote: 'Pulled 3 bullets from Risk CV + 2 from BI CV + 1 project from Academic CV',
    };

    setState((prev) => {
      const existingApp = prev.applications.find((a) => a.jobId === jobId);
      const nextApps =
        jobId === 'custom'
          ? prev.applications
          : existingApp
          ? prev.applications.map((a) =>
              a.jobId === jobId
                ? {
                    ...a,
                    hasTailoredDraft: true,
                    stage: a.stage === 'Saved' ? ('Resume Ready' as ApplicationStage) : a.stage,
                    updatedAtLabel: 'Just now',
                  }
                : a
            )
          : [
              {
                jobId,
                stage: 'Resume Ready' as ApplicationStage,
                updatedAtLabel: 'Just now',
                hasTailoredDraft: true,
              },
              ...prev.applications,
            ];

      return {
        ...prev,
        tailorQuotaRemaining: Math.max(0, prev.tailorQuotaRemaining - 1),
        drafts: {
          ...prev.drafts,
          [jobId]: newDraft,
        },
        applications: nextApps,
      };
    });

    return { ok: true };
  };

  const applyPlanToDraft = (draftKey: string, payload: PlanApplyPayload) => {
    setState((prev) => {
      const draft = prev.drafts[draftKey];
      if (!draft) return prev;

      const selectedSet = new Set(payload.selectedFactIds);
      const allFactsById = new Map<string, { fact: ResumeFact; roleTitle: string }>();
      prev.baseResume.roles.forEach((r) => {
        r.facts.forEach((f) => {
          allFactsById.set(f.id, { fact: f, roleTitle: r.title });
        });
      });

      const nextBullets: TailoredBullet[] = [];
      let firstAdaptedMarked = false;

      prev.baseResume.roles.forEach((role) => {
        role.facts.forEach((fact) => {
          if (!selectedSet.has(fact.id)) return;
          if (payload.keepOnePage && nextBullets.length >= 5) return;

          const emphasizeRisk = payload.emphasisAngle === 'risk_sql';
          const shouldSlightAdapt = !firstAdaptedMarked && emphasizeRisk && role.id === 'role-1';
          if (shouldSlightAdapt) {
            firstAdaptedMarked = true;
          }

          nextBullets.push({
            id: `plan-${draftKey}-${fact.id}`,
            roleId: role.id,
            text: shouldSlightAdapt
              ? `${fact.text.replace(/\.$/, '')} — prioritized for ${draft.targetCompany.trim()} risk & SQL evaluation.`
              : fact.text,
            sourceFactId: fact.id,
            status: shouldSlightAdapt ? 'warning' : 'verified',
            statusNote: shouldSlightAdapt
              ? `Check wording — Added target emphasis for ${draft.targetCompany.trim()}. Confirm this phrasing feels natural.`
              : undefined,
          });
        });
      });

      // Forced unverified claims requested by user in chat -> marked RED ('unverified')
      (payload.forcedUnverifiedClaims || []).forEach((claim, idx) => {
        nextBullets.unshift({
          id: `forced-red-${Date.now()}-${idx}`,
          roleId: 'role-1',
          text: claim,
          sourceFactId: null,
          status: 'unverified',
          statusNote: `Needs proof — Forced claim not found across your ${prev.storedCvs.length || 3} stored CVs. Add real proof or remove before PDF export.`,
        });
      });

      const summaryPrefix =
        payload.emphasisAngle === 'risk_sql'
          ? 'Risk & SQL-focused Data Analyst'
          : prev.baseResume.headline;

      const updatedSummary = `${summaryPrefix} with verified fintech transaction monitoring (1.2M+ daily events), Airflow BI pipelines, and statistical credit modeling tailored for ${draft.targetTitle} at ${draft.targetCompany.trim()}.`;

      return {
        ...prev,
        drafts: {
          ...prev.drafts,
          [draftKey]: {
            ...draft,
            tailoredSummary: updatedSummary,
            bullets: nextBullets,
            updatedAtLabel: 'Plan applied just now',
            planSummaryNote: payload.planSummaryNote || draft.planSummaryNote,
          },
        },
      };
    });
    showToast('Applied AI Plan to Resume Draft. Switched to Fact Check review.');
  };

  const updateDraftBullet = (
    draftKey: string,
    bulletId: string,
    newText: string,
    markVerified = true
  ) => {
    setState((prev) => {
      const draft = prev.drafts[draftKey];
      if (!draft) return prev;
      return {
        ...prev,
        drafts: {
          ...prev.drafts,
          [draftKey]: {
            ...draft,
            updatedAtLabel: 'Edited just now',
            bullets: draft.bullets.map((b) =>
              b.id === bulletId
                ? {
                    ...b,
                    text: newText,
                    status: markVerified ? 'verified' : b.status,
                    statusNote: markVerified ? 'Edited and confirmed by you.' : b.statusNote,
                    userApproved: markVerified,
                  }
                : b
            ),
          },
        },
      };
    });
  };

  const deleteDraftBullet = (draftKey: string, bulletId: string) => {
    setState((prev) => {
      const draft = prev.drafts[draftKey];
      if (!draft) return prev;
      return {
        ...prev,
        drafts: {
          ...prev.drafts,
          [draftKey]: {
            ...draft,
            updatedAtLabel: 'Edited just now',
            bullets: draft.bullets.filter((b) => b.id !== bulletId),
          },
        },
      };
    });
    showToast('Removed unverified bullet.');
  };

  const approveYellowBullet = (draftKey: string, bulletId: string) => {
    setState((prev) => {
      const draft = prev.drafts[draftKey];
      if (!draft) return prev;
      return {
        ...prev,
        drafts: {
          ...prev.drafts,
          [draftKey]: {
            ...draft,
            bullets: draft.bullets.map((b) =>
              b.id === bulletId
                ? {
                    ...b,
                    status: 'verified',
                    userApproved: true,
                    statusNote: 'Wording confirmed against Unified Fact Bank.',
                  }
                : b
            ),
          },
        },
      };
    });
  };

  const updateDraftSummary = (draftKey: string, summary: string) => {
    setState((prev) => {
      const draft = prev.drafts[draftKey];
      if (!draft) return prev;
      return {
        ...prev,
        drafts: {
          ...prev.drafts,
          [draftKey]: {
            ...draft,
            tailoredSummary: summary,
            updatedAtLabel: 'Edited just now',
          },
        },
      };
    });
  };

  const updateBaseResumeSkills = (skills: string[]) => {
    setState((prev) => ({
      ...prev,
      baseResume: {
        ...prev.baseResume,
        skills,
        lastUpdatedLabel: 'Updated just now',
      },
    }));
    showToast('Skills updated. AI context & job fit scores recalculated.');
  };

  const updateFactText = (roleId: string, factId: string, text: string) => {
    setState((prev) => ({
      ...prev,
      baseResume: {
        ...prev.baseResume,
        lastUpdatedLabel: 'Updated just now',
        roles: prev.baseResume.roles.map((r) =>
          r.id === roleId
            ? {
                ...r,
                facts: r.facts.map((f) => (f.id === factId ? { ...f, text } : f)),
              }
            : r
        ),
      },
    }));
    showToast('Saved Unified Fact Bank bullet.');
  };

  const addFactToRole = (roleId: string, text: string, sourceBadge = 'Manual addition') => {
    const newId = `fact-${Date.now().toString().slice(-4)}`;
    setState((prev) => {
      const nextResume: BaseResume = {
        ...prev.baseResume,
        lastUpdatedLabel: 'Updated just now',
        roles: prev.baseResume.roles.map((r) =>
          r.id === roleId
            ? {
                ...r,
                facts: [
                  ...r.facts,
                  {
                    id: newId,
                    roleId,
                    text,
                    sourceBadge,
                    approved: true,
                  },
                ],
              }
            : r
        ),
      };
      return {
        ...prev,
        baseResume: nextResume,
      };
    });
    showToast('Added verified fact to Unified Fact Bank.');
  };

  const deleteFactFromRole = (roleId: string, factId: string) => {
    setState((prev) => {
      const nextResume: BaseResume = {
        ...prev.baseResume,
        lastUpdatedLabel: 'Updated just now',
        roles: prev.baseResume.roles.map((r) =>
          r.id === roleId
            ? {
                ...r,
                facts: r.facts.filter((f) => f.id !== factId),
              }
            : r
        ),
      };
      return {
        ...prev,
        baseResume: nextResume,
      };
    });
    showToast('Deleted bullet from Unified Fact Bank.');
  };

  const reuploadBaseResume = (
    fileName: string,
    sizeBytes?: number
  ): { ok: boolean; error?: string } => replaceStoredCv(fileName, sizeBytes);

  const markPickReviewed = (jobId: string) => {
    setState((prev) => {
      if (prev.dailyPicks.reviewedIds.includes(jobId)) return prev;
      return {
        ...prev,
        dailyPicks: {
          ...prev.dailyPicks,
          reviewedIds: [...prev.dailyPicks.reviewedIds, jobId],
        },
      };
    });
  };

  const dismissPick = (jobId: string, reason?: string) => {
    setState((prev) => {
      if (prev.dailyPicks.dismissedIds.includes(jobId)) return prev;
      const reviewedIds = prev.dailyPicks.reviewedIds.includes(jobId)
        ? prev.dailyPicks.reviewedIds
        : [...prev.dailyPicks.reviewedIds, jobId];
      return {
        ...prev,
        dailyPicks: {
          ...prev.dailyPicks,
          reviewedIds,
          dismissedIds: [...prev.dailyPicks.dismissedIds, jobId],
          dismissReasons: {
            ...(prev.dailyPicks.dismissReasons || {}),
            [jobId]: reason || 'Not for me',
          },
        },
      };
    });
    showToast(
      reason
        ? `Hidden from Daily Picks · ${reason}. It still appears in All Jobs.`
        : 'Hidden from Daily Picks. It still appears in All Jobs.'
    );
  };

  const applyDemoPreset = (preset: DemoPreset) => {
    setActivePreset(preset);
    if (preset === 'logged_out') {
      setAuthModal({ open: false });
      setState((prev) => ({
        ...prev,
        isLoggedIn: false,
        hasResume: false,
        storedCv: null,
        storedCvs: [],
        parseQuotaRemaining: 1,
        tailorQuotaRemaining: 5,
      }));
      showToast('Demo state: Public visitor (logged out, 1-step upload modal active).');
    } else if (preset === 'returning_stored') {
      setAuthModal({ open: false });
      setState((prev) => ({
        ...prev,
        isLoggedIn: true,
        hasResume: true,
        parseQuotaRemaining: 1,
        tailorQuotaRemaining: 4,
        storedCvs: INITIAL_STORED_CVS,
        storedCv: INITIAL_STORED_CVS[0],
        dailyPicks: getDefaultDailyPicks(),
      }));
      showToast('Demo state: Returning user — 3 stored CVs & Unified Fact Bank loaded.');
    } else if (preset === 'matched') {
      setAuthModal({ open: false });
      setState((prev) => ({
        ...prev,
        isLoggedIn: true,
        hasResume: true,
        parseQuotaRemaining: 1,
        tailorQuotaRemaining: 3,
        storedCvs: INITIAL_STORED_CVS,
        storedCv: INITIAL_STORED_CVS[0],
        dailyPicks: getDefaultDailyPicks(),
      }));
      showToast('Demo state: Signed in as Raka Pratama (3 CVs stored, 3/5 adapts left).');
    } else if (preset === 'parse_failed') {
      setState((prev) => ({
        ...prev,
        isLoggedIn: false,
        hasResume: false,
        storedCv: null,
        storedCvs: [],
        parseQuotaRemaining: 1,
      }));
      setAuthModal({
        open: true,
        reason: 'Simulating scanned image PDF parse failure',
        forceSimulateError: true,
      });
    } else if (preset === 'quota_exhausted') {
      setAuthModal({ open: false });
      setState((prev) => ({
        ...prev,
        isLoggedIn: true,
        hasResume: true,
        parseQuotaRemaining: 0,
        tailorQuotaRemaining: 0,
        storedCvs: prev.storedCvs.length > 0 ? prev.storedCvs : INITIAL_STORED_CVS,
        storedCv: prev.storedCv || INITIAL_STORED_CVS[0],
      }));
      showToast('Demo state: Daily quotas exhausted (0/1 parse, 0/5 tailor). CV Vault stays active.');
    }
  };

  const resetDemo = () => {
    localStorage.removeItem(STORAGE_KEY);
    const fresh = getDefaultState();
    setState({
      ...fresh,
      isLoggedIn: true,
      hasResume: true,
      parseQuotaRemaining: 1,
      tailorQuotaRemaining: 4,
      storedCvs: INITIAL_STORED_CVS,
      storedCv: INITIAL_STORED_CVS[0],
      dailyPicks: getDefaultDailyPicks(),
    });
    setActivePreset('returning_stored');
    setAuthModal({ open: false });
    showToast('Demo data reset to Returning User with 3 Stored CVs.');
  };

  return (
    <DemoContext.Provider
      value={{
        ...state,
        toastMessage,
        showToast,
        clearToast,
        authModal,
        openAuthModal,
        closeAuthModal,
        completeAuthAndUpload,
        signOut,
        deleteAccountDemo,
        downloadStoredCv,
        replaceStoredCv,
        removeStoredCv,
        addStoredCvToVault,
        updateStoredCvRoleTag,
        toggleStoredCvMemory,
        markPickReviewed,
        dismissPick,
        toggleFactApproved,
        updateJobPreferences,
        getMatchForJob,
        toggleSaveJob,
        upsertApplicationStage,
        getApplication,
        reportJobClosed,
        ensureTailoredDraft,
        applyPlanToDraft,
        updateDraftBullet,
        deleteDraftBullet,
        approveYellowBullet,
        updateDraftSummary,
        updateBaseResumeSkills,
        updateFactText,
        addFactToRole,
        deleteFactFromRole,
        reuploadBaseResume,
        applyDemoPreset,
        activePreset,
        resetDemo,
      }}
    >
      {children}
    </DemoContext.Provider>
  );
};

export const useDemo = (): DemoContextValue => {
  const ctx = useContext(DemoContext);
  if (!ctx) throw new Error('useDemo must be used inside DemoProvider');
  return ctx;
};
