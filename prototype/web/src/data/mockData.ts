import {
  ApplicationItem,
  BaseResume,
  FitTier,
  Job,
  JobMatchResult,
  StoredCv,
  TailoredDraft,
} from '../types';

export const INITIAL_STORED_CVS: StoredCv[] = [
  {
    id: 'cv-risk',
    fileName: 'Raka_Pratama_Risk_2026.pdf',
    sizeLabel: '148 KB',
    roleTag: 'Risk & Fraud',
    shortSourceLabel: 'Risk CV',
    uploadedAtLabel: '14 Dec 2026',
    parsedAtLabel: 'Parsed · 14 Dec 2026',
    status: 'parsed_ready',
    factCount: 4,
    includeInAiMemory: true,
    storageKey: 'private://user-raka/Raka_Pratama_Risk_2026.pdf',
  },
  {
    id: 'cv-bi',
    fileName: 'Raka_Pratama_DataBI_2025.pdf',
    sizeLabel: '162 KB',
    roleTag: 'Data & BI',
    shortSourceLabel: 'BI CV',
    uploadedAtLabel: '09 Nov 2026',
    parsedAtLabel: 'Parsed · 09 Nov 2026',
    status: 'parsed_ready',
    factCount: 3,
    includeInAiMemory: true,
    storageKey: 'private://user-raka/Raka_Pratama_DataBI_2025.pdf',
  },
  {
    id: 'cv-academic',
    fileName: 'Raka_Pratama_Academic_Projects.pdf',
    sizeLabel: '215 KB',
    roleTag: 'Academic & Projects',
    shortSourceLabel: 'Academic CV',
    uploadedAtLabel: '21 Oct 2026',
    parsedAtLabel: 'Parsed · 21 Oct 2026',
    status: 'parsed_ready',
    factCount: 2,
    includeInAiMemory: true,
    storageKey: 'private://user-raka/Raka_Pratama_Academic_Projects.pdf',
  },
];

export const INITIAL_BASE_RESUME: BaseResume = {
  fullName: 'Raka Pratama',
  headline: 'Data & Risk Operations Analyst',
  email: 'raka.pratama@email.id',
  phone: '+62 812-8840-1923',
  location: 'Jakarta, Indonesia',
  portfolioUrl: 'resume.ehw.my.id/raka',
  lastUploadedFileName: 'Raka_Pratama_Risk_2026.pdf',
  lastUpdatedLabel: 'Updated today, 10:15 WIB',
  skills: [
    'SQL',
    'Python',
    'BigQuery',
    'Looker Studio',
    'Tableau',
    'Fraud Analytics',
    'Rule-based Risk Scoring',
    'Excel / Pivot Modeling',
    'A/B Testing',
    'Git',
    'Airflow',
    'Cohort Analysis',
  ],
  roles: [
    {
      id: 'role-1',
      title: 'Junior Risk & Data Analyst',
      company: ' Gopay / GoTo Financial (Demo)',
      period: 'Jul 2025 – Present',
      location: 'Jakarta (Hybrid)',
      kind: 'work',
      facts: [
        {
          id: 'fact-101',
          roleId: 'role-1',
          sourceCvId: 'cv-risk',
          sourceBadge: 'from Risk CV',
          approved: true,
          text: 'Built daily SQL & BigQuery queries monitoring 1.2M+ e-wallet transactions to flag velocity anomalies and promo abuse.',
        },
        {
          id: 'fact-102',
          roleId: 'role-1',
          sourceCvId: 'cv-risk',
          sourceBadge: 'from Risk CV',
          approved: true,
          text: 'Tuned 14 rule-based risk scoring thresholds with senior risk managers, cutting false-positive account freezes by 18%.',
        },
        {
          id: 'fact-103',
          roleId: 'role-1',
          sourceCvId: 'cv-risk',
          sourceBadge: 'from Risk CV',
          approved: true,
          text: 'Automated weekly chargeback and fraud loss reporting in Looker Studio, saving 6 hours of manual CSV merges per week.',
        },
        {
          id: 'fact-104',
          roleId: 'role-1',
          sourceCvId: 'cv-risk',
          sourceBadge: 'from Risk CV',
          approved: true,
          text: 'Coordinated merchant dispute escalation workflows and documented transaction anomaly playbooks for risk operations.',
        },
      ],
    },
    {
      id: 'role-2',
      title: 'Business Intelligence Intern',
      company: 'Tokopedia',
      period: 'Jan 2025 – Jun 2025',
      location: 'Jakarta (Hybrid)',
      kind: 'work',
      facts: [
        {
          id: 'fact-201',
          roleId: 'role-2',
          sourceCvId: 'cv-bi',
          sourceBadge: 'from BI CV',
          approved: true,
          text: 'Maintained 5 scheduled Airflow + SQL pipelines feeding merchant retention and GMV cohort dashboards in Tableau.',
        },
        {
          id: 'fact-202',
          roleId: 'role-2',
          sourceCvId: 'cv-bi',
          sourceBadge: 'from BI CV',
          approved: true,
          text: 'Analyzed checkout funnel A/B testing results using Python (pandas, scipy) across 240k mobile sessions.',
        },
        {
          id: 'fact-203',
          roleId: 'role-2',
          sourceCvId: 'cv-bi',
          sourceBadge: 'from BI CV',
          approved: true,
          text: 'Standardized SQL KPI view definitions in Git for regional promo campaign reviews across commercial squads.',
        },
      ],
    },
    {
      id: 'role-3',
      title: 'Teaching Assistant — Applied Statistics & SQL',
      company: 'Universitas Indonesia',
      period: 'Aug 2024 – Dec 2024',
      location: 'Depok',
      kind: 'academic',
      facts: [
        {
          id: 'fact-301',
          roleId: 'role-3',
          sourceCvId: 'cv-academic',
          sourceBadge: 'from Academic CV',
          approved: true,
          text: 'Guided 65 undergraduate students through relational SQL joins, hypothesis testing, and Python data cleaning labs.',
        },
      ],
    },
    {
      id: 'role-4',
      title: 'Undergraduate Thesis — Credit Default Modeling',
      company: 'Universitas Indonesia (Statistics Capstone)',
      period: 'Jan 2025 – May 2025',
      location: 'Depok',
      kind: 'academic',
      facts: [
        {
          id: 'fact-401',
          roleId: 'role-4',
          sourceCvId: 'cv-academic',
          sourceBadge: 'from Academic CV',
          approved: true,
          text: 'Benchmarked logistic regression and XGBoost models on 185k imbalanced consumer loan records (0.81 ROC-AUC, KS 0.46) with Python.',
        },
      ],
    },
  ],
  education: [
    {
      id: 'edu-1',
      degree: 'B.Sc. in Statistics (GPA 3.74 / 4.00)',
      institution: 'Universitas Indonesia',
      period: '2021 – 2025',
      note: 'Thesis on imbalanced credit default classification using logistic regression & tree ensembles.',
    },
  ],
};

// 15 jobs: 7 Data & AI (active), 6 Finance, Risk & AML (active), 2 Closed (1 Data, 1 AML - accessed via Tracker/Direct)
export const MOCK_JOBS: Job[] = [
  // --- DATA & AI (7 active) ---
  {
    id: 'job-da-1',
    title: 'Data Analyst — Payment & Risk Insights',
    company: 'Flip',
    logoUrl: '/company-logos/flip.svg',
    category: 'Data & AI',
    location: 'Jakarta / Remote Indonesia',
    workSetup: 'Remote',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 11M – 15M / mo',
    sourceName: 'LinkedIn',
    applyUrl: 'https://www.linkedin.com/jobs',
    sourcePostUrl: 'https://www.linkedin.com/jobs',
    verifiedAtLabel: 'Verified 2h ago',
    status: 'active',
    summarySentences: [
      'Own transaction funnel and payment anomaly dashboards for domestic interbank transfers.',
      'Partner with product managers and risk operations to investigate spike alerts using BigQuery and Python.',
      'Full remote setup anywhere in Indonesia with quarterly Jakarta team syncs.',
    ],
    mustHaveSkills: ['SQL', 'BigQuery', 'Python', 'Looker Studio', 'Fraud Analytics'],
    niceToHaveSkills: ['dbt', 'Airflow', 'Cohort Analysis'],
    keyRequirements: [
      '1–3 years in data analytics, BI, or fintech risk analytics',
      'Strong SQL window functions and BigQuery cost-aware querying',
      'Experience translating anomaly findings into clear product or risk actions',
    ],
    rawDescription: [
      'About the Role\nFlip helps millions of Indonesians and businesses move money fairly across 100+ domestic banks and international corridors. As a Data Analyst on our Payment & Risk Insights squad, you will sit at the intersection of payment reliability, user conversion, and transaction anomaly detection.',
      'What You Will Do\n• Own end-to-end Looker Studio dashboards tracking domestic interbank transfer success rates, disbursement latency, and promo abuse patterns.\n• Write modular, cost-efficient BigQuery SQL and Python notebooks to investigate sudden transaction spikes, velocity anomalies, or partner bank degradations.\n• Partner weekly with Product Managers and Risk Operations to quantify false-positive friction vs. fraud loss basis points.',
      'What We Look For\n• 1–3 years of hands-on experience in data analytics, business intelligence, or fintech risk analytics.\n• Advanced SQL fluency (CTEs, window functions, partitioned BigQuery tables) and working Python (pandas) skills.\n• Bonus: exposure to dbt, Airflow scheduled pipelines, and payment cohort retention modeling.\n• Remote-first anywhere in Indonesia with quarterly team gatherings in Jakarta.',
    ],
  },
  {
    id: 'job-da-2',
    title: 'Junior Analytics Engineer',
    company: 'Mekari',
    logoUrl: '/company-logos/mekari.svg',
    category: 'Data & AI',
    location: 'Jakarta Selatan',
    workSetup: 'Hybrid',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 10M – 14M / mo',
    sourceName: 'Glints',
    applyUrl: 'https://glints.com/id',
    sourcePostUrl: 'https://glints.com/id',
    verifiedAtLabel: 'Verified 4h ago',
    status: 'active',
    summarySentences: [
      'Transform raw SaaS billing and HRIS product telemetry into clean mart tables for self-serve BI.',
      'Maintain scheduled DAGs and data quality tests alongside two senior analytics engineers.',
      'Hybrid 2 days/week at MidPlaza Jakarta.',
    ],
    mustHaveSkills: ['SQL', 'BigQuery', 'Airflow', 'Git', 'dbt'],
    niceToHaveSkills: ['Python', 'Looker Studio'],
    keyRequirements: [
      '1+ year building scheduled SQL pipelines in BigQuery, Snowflake, or Postgres',
      'Comfortable with Git pull requests and modular data modeling (dbt preferred)',
      'Clear written English documentation for metric definitions',
    ],
    rawDescription: [
      'About Mekari Data Platform\nMekari powers HR, payroll, accounting, and tax workflows for thousands of Indonesian SMEs and enterprises. Our central data team turns raw SaaS billing, attendance, and product telemetry into reliable self-serve data marts.',
      'Responsibilities\n• Build and maintain modular SQL transformation models in BigQuery and dbt across Talenta, Jurnal, and Qontak product lines.\n• Monitor daily Apache Airflow DAGs, resolve schema-drift alerts, and write automated uniqueness/freshness data tests.\n• Document canonical SaaS KPI definitions (ARR, net retention, active seat utilization) in Git so BI and finance teams query a single source of truth.',
      'Requirements\n• At least 1 year of experience in Analytics Engineering, Data Engineering, or technical BI.\n• Strong SQL modeling habits, Git pull-request workflow familiarity, and basic Python scripting.\n• Hybrid work setup: 2 days per week at MidPlaza, Jakarta Selatan.',
    ],
  },
  {
    id: 'job-da-3',
    title: 'Product Data Analyst (Experimentation)',
    company: 'Traveloka',
    logoUrl: '/company-logos/traveloka.svg',
    category: 'Data & AI',
    location: 'Tangerang (BSD)',
    workSetup: 'Hybrid',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 12M – 16.5M / mo',
    sourceName: 'Company Careers',
    applyUrl: 'https://www.traveloka.com/en-id/careers',
    sourcePostUrl: 'https://www.traveloka.com/en-id/careers',
    verifiedAtLabel: 'Verified 5h ago',
    status: 'active',
    summarySentences: [
      'Design and evaluate checkout and flight search A/B experiments across Southeast Asia markets.',
      'Build cohort retention and conversion dashboards to guide quarterly squad roadmaps.',
      'Hybrid work model from Traveloka Campus BSD.',
    ],
    mustHaveSkills: ['SQL', 'Python', 'A/B Testing', 'Tableau', 'Cohort Analysis'],
    niceToHaveSkills: ['BigQuery', 'Causal Inference'],
    keyRequirements: [
      '1–3 years analyzing consumer app funnels and statistical hypothesis tests',
      'Proficiency in SQL and Python (pandas/scipy) for experiment sizing and readout',
      'Hands-on dashboarding with Tableau or Looker',
    ],
    rawDescription: [
      'Role Overview\nJoin Traveloka’s Transport & Checkout Product Analytics team in BSD. Every search ranking tweak, payment method nudge, and ancillaries bundle goes through rigorous A/B experimentation before shipping across Southeast Asia.',
      'Key Responsibilities\n• Partner with Product Managers and Engineers to formulate testable hypotheses, calculate sample sizes/MDE, and define guardrail metrics.\n• Analyze mobile and web funnel experiments using SQL and Python (pandas, scipy, statsmodels), checking for novelty effects and sample ratio mismatch.\n• Maintain executive Tableau dashboards tracking repeat booking cohorts and checkout drop-off drivers.',
      'Qualifications\n• 1–3 years of consumer tech analytics experience with hands-on ownership of statistical hypothesis testing.\n• Strong SQL and Python data analysis skills; familiarity with BigQuery and causal inference methods is a plus.\n• Hybrid arrangement based out of Traveloka Campus, BSD City.',
    ],
  },
  {
    id: 'job-da-4',
    title: 'Business Intelligence Associate',
    company: 'Kopi Kenangan',
    logoUrl: '/company-logos/kopi-kenangan.svg',
    category: 'Data & AI',
    location: 'Jakarta Selatan',
    workSetup: 'On-site',
    level: 'Entry / Fresh Grad',
    minYears: 0,
    salaryRange: 'IDR 8.5M – 11M / mo',
    sourceName: 'Kalibrr',
    applyUrl: 'https://www.kalibrr.id',
    sourcePostUrl: 'https://www.kalibrr.id',
    verifiedAtLabel: 'Verified 6h ago',
    status: 'active',
    summarySentences: [
      'Support store expansion and promo pricing teams with automated daily sales and basket-size dashboards.',
      'Clean POS and loyalty app datasets and standardize weekly executive KPI trackers.',
      'Open to statistics, math, or information systems fresh graduates with strong SQL internship proof.',
    ],
    mustHaveSkills: ['SQL', 'Excel / Pivot Modeling', 'Looker Studio', 'Cohort Analysis'],
    niceToHaveSkills: ['Python', 'BigQuery'],
    keyRequirements: [
      'Fresh graduate or up to 1.5 years in BI / commercial analytics',
      'Fast and accurate with SQL joins, aggregations, and spreadsheet modeling',
      'Able to work on-site in Kebayoran Baru (Mon–Fri)',
    ],
    rawDescription: [
      'About Kopi Kenangan Commercial BI\nWith hundreds of grab-and-go outlets and millions of loyalty app members across Indonesia, our Commercial BI team guides store expansion, bundle pricing, and seasonal menu launches.',
      'What You Will Do\n• Automate daily outlet sales, cup volume, and average basket-size trackers in Looker Studio backed by clean SQL views.\n• Reconcile POS transactions with mobile app voucher redemptions to measure net promo uplift and member cohort repeat rates.\n• Prepare structured Excel / Pivot commercial review packs for weekly leadership meetings.',
      'Who Should Apply\n• Fresh graduates (Statistics, Mathematics, Information Systems, Industrial Engineering) with strong SQL internship experience, or up to 1.5 years in BI.\n• High accuracy with SQL joins, aggregations, and spreadsheet modeling.\n• Full on-site collaboration at our Kebayoran Baru HQ (Monday–Friday).',
    ],
  },
  {
    id: 'job-da-5',
    title: 'AI Evaluation & Data Quality Specialist',
    company: ' Kata.ai',
    logoUrl: '/company-logos/kata-ai.svg',
    category: 'Data & AI',
    location: 'Remote (Indonesia)',
    workSetup: 'Remote',
    level: 'Entry / Fresh Grad',
    minYears: 0,
    salaryRange: 'IDR 9M – 12.5M / mo',
    sourceName: 'Tech in Asia',
    applyUrl: 'https://www.techinasia.com/jobs',
    sourcePostUrl: 'https://www.techinasia.com/jobs',
    verifiedAtLabel: 'Verified 8h ago',
    status: 'active',
    summarySentences: [
      'Build golden evaluation datasets and automated scoring scripts for Bahasa Indonesia enterprise LLM agents.',
      'Analyze hallucination and intent failure clusters using Python notebooks and SQL logs.',
      'Remote-first engineering culture with async daily check-ins.',
    ],
    mustHaveSkills: ['Python', 'SQL', 'Git', 'LLM Evaluation'],
    niceToHaveSkills: ['Prompt Engineering', 'A/B Testing'],
    keyRequirements: [
      'Strong Python scripting for text processing and metrics evaluation',
      'Bilingual fluency in Bahasa Indonesia and English nuances',
      'Familiarity with LLM benchmarking or classification precision/recall analysis',
    ],
    rawDescription: [
      'About Kata.ai\nKata.ai builds conversational AI and enterprise LLM agents tailored for Indonesian banking, telco, and FMCG brands. Reliable deployment requires rigorous domain evaluation beyond generic benchmarks.',
      'Your Mission\n• Curate golden Bahasa Indonesia evaluation datasets covering multi-turn customer service, regional slang, and policy edge cases.\n• Write automated Python evaluation scripts and SQL log pipelines to measure groundedness, hallucination rate, and tool-call accuracy across prompt/model releases.\n• Cluster production failure conversations and deliver concrete failure-mode reports to AI Engineers.',
      'Minimum Qualifications\n• Bachelor’s degree or equivalent practical portfolio in Computer Science, Statistics, Computational Linguistics, or Data Science.\n• Clean Python scripting, Git workflow habits, and SQL fluency for querying production conversation logs.\n• 100% remote anywhere in Indonesia.',
    ],
  },
  {
    id: 'job-da-6',
    title: 'Junior Machine Learning Engineer — Credit Scoring',
    company: 'Kredivo Group',
    logoUrl: '/company-logos/kredivo.svg',
    category: 'Data & AI',
    location: 'Jakarta Pusat',
    workSetup: 'Hybrid',
    level: 'Junior (1–3 yrs)',
    minYears: 2,
    salaryRange: 'IDR 15M – 21M / mo',
    sourceName: 'LinkedIn',
    applyUrl: 'https://www.linkedin.com/jobs',
    sourcePostUrl: 'https://www.linkedin.com/jobs',
    verifiedAtLabel: 'Verified 11h ago',
    status: 'active',
    summarySentences: [
      'Deploy and monitor gradient-boosted underwriting models serving real-time BNPL credit decisions.',
      'Build feature pipelines and drift alerts on Airflow, Docker, and cloud model registries.',
      'Work closely with credit risk scientists to ship low-latency Python inference services.',
    ],
    mustHaveSkills: ['Python', 'SQL', 'Airflow', 'Scikit-learn / XGBoost', 'Docker', 'MLOps'],
    niceToHaveSkills: ['BigQuery', 'FastAPI'],
    keyRequirements: [
      '2+ years shipping Python ML models or production feature pipelines',
      'Solid grasp of ROC-AUC, KS statistic, and class imbalance in credit/fraud domains',
      'Experience containerizing services with Docker and CI/CD',
    ],
    rawDescription: [
      'Team Context\nKredivo’s Risk Engineering & ML Platform team serves sub-second credit underwriting and fraud scoring predictions for millions of Buy Now, Pay Later transactions across Indonesia and regional markets.',
      'What You Will Build\n• Package, containerize (Docker), and deploy gradient-boosted (XGBoost / LightGBM) and scikit-learn credit scoring models into low-latency Python inference microservices.\n• Author scheduled Airflow feature engineering pipelines and automated PSI / feature-drift alerts on SQL data warehouses.\n• Collaborate with Credit Risk Scientists to cut training-to-serving skew and shorten model iteration cycles.',
      'Requirements\n• 2+ years of hands-on experience in Machine Learning Engineering, MLOps, or backend-heavy Data Science.\n• Solid understanding of imbalanced classification metrics (ROC-AUC, PR-AUC, KS statistic) in lending or fraud.\n• Proficiency in Python, SQL, Airflow, Docker, and Git CI/CD.',
    ],
  },
  {
    id: 'job-da-7',
    title: 'Senior Data Scientist — LLM & RAG Platform',
    company: ' Tiket.com',
    logoUrl: '/company-logos/tiket.svg',
    category: 'Data & AI',
    location: 'Jakarta Barat',
    workSetup: 'Hybrid',
    level: 'Mid-Senior (3–6 yrs)',
    minYears: 4,
    salaryRange: 'IDR 26M – 35M / mo',
    sourceName: 'Company Careers',
    applyUrl: 'https://careers.tiket.com',
    sourcePostUrl: 'https://careers.tiket.com',
    verifiedAtLabel: 'Verified 14h ago',
    status: 'active',
    summarySentences: [
      'Lead retrieval-augmented generation (RAG) architecture and ranking models for customer support automation.',
      'Own offline/online evaluation pipelines, vector search tuning, and latency SLAs.',
      'Senior individual contributor mentoring two junior data scientists.',
    ],
    mustHaveSkills: [
      'Python',
      'PyTorch',
      'RAG / Vector Search',
      'LLM Evaluation',
      'Docker',
      'A/B Testing',
    ],
    niceToHaveSkills: ['BigQuery', 'Kubernetes'],
    keyRequirements: [
      '4+ years in applied data science or NLP/recsys in high-traffic consumer tech',
      'Production track record with embedding models, vector databases, and guardrails',
      'Strong experimentation rigor',
    ],
    rawDescription: [
      'About the Role\ntiket.com is scaling our GenAI & Search Platform to automate complex flight/hotel itinerary changes, refund policy lookups, and multilingual travel assistance.',
      'Responsibilities\n• Architect hybrid lexical + vector retrieval (RAG) pipelines, rerankers, and citation guardrails serving live customer care traffic.\n• Design offline golden-set LLM evaluations alongside online A/B experiments measuring containment rate, CSAT, and p95 latency.\n• Mentor two junior data scientists on PyTorch fine-tuning, embedding selection, and containerized model serving.',
      'Qualifications\n• 4+ years of applied Data Science / NLP experience in high-traffic consumer internet products.\n• Proven production deployments involving PyTorch, embedding/reranking models, vector databases, and Docker.\n• Strong experimentation and stakeholder communication skills.',
    ],
  },

  // --- FINANCE, RISK & AML (6 active) ---
  {
    id: 'job-fr-1',
    title: 'Fraud & Risk Strategy Analyst',
    company: 'SeaBank Indonesia',
    logoUrl: '/company-logos/seabank.svg',
    category: 'Finance, Risk & AML',
    location: 'Jakarta Selatan',
    workSetup: 'Hybrid',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 12M – 16M / mo',
    sourceName: 'LinkedIn',
    applyUrl: 'https://www.linkedin.com/jobs',
    sourcePostUrl: 'https://www.linkedin.com/jobs',
    verifiedAtLabel: 'Verified 1h ago',
    status: 'active',
    summarySentences: [
      'Design and calibrate real-time transaction fraud rules across QRIS, BI-FAST, and digital savings accounts.',
      'Balance fraud loss bps against customer friction by analyzing false-positive cohorts in SQL and Python.',
      'Collaborate directly with AML compliance and payment engineering teams.',
    ],
    mustHaveSkills: [
      'SQL',
      'Fraud Analytics',
      'Rule-based Risk Scoring',
      'Python',
      'Excel / Pivot Modeling',
    ],
    niceToHaveSkills: ['Tableau', 'AML Typologies'],
    keyRequirements: [
      '1–3 years in digital banking, e-wallet, or payment gateway fraud/risk analytics',
      'Proven experience writing SQL to backtest rule thresholds and false-positive rates',
      'Familiarity with Indonesian payment rails (QRIS, BI-FAST)',
    ],
    rawDescription: [
      'Overview\nSeaBank Indonesia processes millions of daily retail banking transfers across BI-FAST, QRIS, and virtual account rails. Our Fraud & Risk Strategy team protects customer deposits in real time without slowing down legitimate payments.',
      'Key Responsibilities\n• Design, backtest, and calibrate real-time rule-based risk scoring thresholds targeting account takeover (ATO), social engineering scams, and QRIS merchant abuse.\n• Query large transaction tables using SQL and Python to measure rule hit rates, false-positive ratios, and net fraud loss in basis points.\n• Partner with Payment Operations and AML Compliance during emerging fraud ring attacks to deploy rapid mitigation rules.',
      'Requirements\n• 1–3 years in fraud strategy, transaction risk analytics, or trust & safety at a digital bank, e-wallet, or payment gateway.\n• Strong SQL and Excel/Python analytical skills; Tableau experience is an advantage.\n• Hybrid schedule in Jakarta Selatan.',
    ],
  },
  {
    id: 'job-fr-2',
    title: 'AML Transaction Monitoring Analyst',
    company: 'Bank Jago',
    logoUrl: '/company-logos/bank-jago.svg',
    category: 'Finance, Risk & AML',
    location: 'Jakarta Selatan',
    workSetup: 'Hybrid',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 11M – 15M / mo',
    sourceName: 'Company Careers',
    applyUrl: 'https://www.jago.com/career',
    sourcePostUrl: 'https://www.jago.com/career',
    verifiedAtLabel: 'Verified 3h ago',
    status: 'active',
    summarySentences: [
      'Investigate flagged suspicious transaction alerts, prepare STR/LTKM narratives for PPATK, and tune alert scenarios.',
      'Use SQL and BI dashboards to identify structuring, mule networks, and high-risk merchant typologies.',
      'Hybrid schedule (3 days office at Menara BTPN Mega Kuningan).',
    ],
    mustHaveSkills: [
      'SQL',
      'Fraud Analytics',
      'Rule-based Risk Scoring',
      'AML Transaction Monitoring',
      'PPATK / STR Reporting',
    ],
    niceToHaveSkills: ['Python', 'Looker Studio'],
    keyRequirements: [
      '1–3 years in AML/CFT compliance, fraud investigation, or financial crime analytics',
      'Working knowledge of OJK & PPATK APU-PPT regulations or eagerness to certify',
      'Strong SQL querying to trace multi-hop account transfers',
    ],
    rawDescription: [
      'About Financial Crime Compliance at Bank Jago\nBank Jago combines tech-driven digital banking ecosystems with strict regulatory governance. Our AML Transaction Monitoring unit safeguards retail and merchant accounts against money laundering, mule networks, and illicit financial flows.',
      'Job Responsibilities\n• Review and investigate automated AML transaction monitoring alerts, tracing multi-hop fund movements across internal and interbank accounts using SQL.\n• Draft clear, evidence-backed Suspicious Transaction Reports (STR / LTKM) for timely submission to PPATK under OJK APU-PPT guidelines.\n• Partner with risk data analysts to tune scenario thresholds (structuring, rapid pass-through, dormant-to-active spikes) and reduce false-positive alert backlogs.',
      'Qualifications\n• 1–3 years of experience in banking/fintech AML transaction monitoring, financial crime investigation, or fraud risk analytics.\n• Working familiarity with Indonesian APU-PPT / PPATK reporting standards and strong SQL query skills.\n• Hybrid schedule (3 days/week at Menara BTPN, Mega Kuningan, Jakarta Selatan).',
    ],
  },
  {
    id: 'job-fr-3',
    title: 'Credit Risk Portfolio Analyst',
    company: ' Amartha',
    logoUrl: '/company-logos/amartha.svg',
    category: 'Finance, Risk & AML',
    location: 'Jakarta Selatan / Hybrid',
    workSetup: 'Hybrid',
    level: 'Entry / Fresh Grad',
    minYears: 0,
    salaryRange: 'IDR 9.5M – 13M / mo',
    sourceName: 'Glints',
    applyUrl: 'https://glints.com/id',
    sourcePostUrl: 'https://glints.com/id',
    verifiedAtLabel: 'Verified 5h ago',
    status: 'active',
    summarySentences: [
      'Track vintage delinquency (DPD 30/60/90) and roll-rate matrices across grassroot MSME microfinance cohorts.',
      'Automate monthly portfolio stress-test packs using SQL, Python, and Looker Studio.',
      'Welcomes quantitative fresh graduates or 1-year analysts with strong cohort modeling skills.',
    ],
    mustHaveSkills: [
      'SQL',
      'Python',
      'Cohort Analysis',
      'Excel / Pivot Modeling',
      'Looker Studio',
    ],
    niceToHaveSkills: ['Credit Vintage / Roll-rate', 'BigQuery'],
    keyRequirements: [
      'Degree in Statistics, Economics, Actuarial Science, or Engineering',
      'Strong SQL and spreadsheet modeling for cohort delinquency tracking',
      'Structured communication when presenting portfolio shifts to risk committee',
    ],
    rawDescription: [
      'About Amartha Credit Risk\nAmartha connects grassroot MSME women entrepreneurs across rural Indonesia with productive working capital. Accurate portfolio monitoring keeps repayment rates healthy across hundreds of regional field branches.',
      'What You Will Do\n• Build and maintain vintage delinquency curves (DPD 30/60/90), flow-rate / roll-rate matrices, and regional loss forecasts using SQL, Python, and Excel.\n• Automate monthly Risk Committee packs and early-warning branch dashboards in Looker Studio.\n• Evaluate credit policy pilots across borrower tenors, ticket sizes, and business sectors.',
      'Requirements\n• Bachelor’s degree in Statistics, Mathematics, Economics, Actuarial Science, or Engineering (fresh graduates with quantitative internships welcome).\n• Strong SQL, cohort analysis intuition, and structured Excel pivot/financial modeling.\n• Hybrid work arrangement in Jakarta Selatan.',
    ],
  },
  {
    id: 'job-fr-4',
    title: 'Payment Risk Operations Specialist (Remote)',
    company: 'Xendit',
    logoUrl: '/company-logos/xendit.svg',
    category: 'Finance, Risk & AML',
    location: 'Remote (Indonesia)',
    workSetup: 'Remote',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 12.5M – 17M / mo',
    sourceName: 'Company Careers',
    applyUrl: 'https://www.xendit.co/en/careers',
    sourcePostUrl: 'https://www.xendit.co/en/careers',
    verifiedAtLabel: 'Verified 7h ago',
    status: 'active',
    summarySentences: [
      'Monitor merchant chargeback spikes, card-testing attacks, and payout anomalies across Indonesia and Philippines.',
      'Configure velocity rules and build self-serve risk Ops dashboards in Tableau and SQL.',
      '100% remote within Indonesia with flexible shift rotation.',
    ],
    mustHaveSkills: [
      'SQL',
      'Fraud Analytics',
      'Rule-based Risk Scoring',
      'Tableau',
      'Chargeback / Dispute Ops',
    ],
    niceToHaveSkills: ['Python', 'Merchant KYB'],
    keyRequirements: [
      '1–3 years in payment gateway, fintech wallet, or e-commerce trust & safety',
      'Hands-on SQL fluency to pull merchant exposure within minutes during live incidents',
      'Clear English communication across regional risk teams',
    ],
    rawDescription: [
      'About Xendit Payment Risk Ops\nXendit processes millions of card, e-wallet, QR, and payout transactions for startups and enterprises across Southeast Asia. Our Payment Risk Operations team acts as first responders against card-testing attacks, merchant collusion, and chargeback surges.',
      'Responsibilities\n• Monitor real-time merchant risk alerts, card-testing velocity spikes, and abnormal disbursement patterns across Indonesia and the Philippines.\n• Write rapid SQL queries and maintain self-serve Tableau risk dashboards to quantify merchant exposure during live incidents.\n• Calibrate rule-based risk scoring parameters and coordinate chargeback/dispute evidence workflows with acquiring bank partners.',
      'Requirements\n• 1–3 years in payment gateway risk, fintech fraud operations, or e-commerce trust & safety.\n• Confident SQL querying under time pressure and clear written/spoken English.\n• 100% remote within Indonesia (includes periodic weekend/evening rotation with allowance).',
    ],
  },
  {
    id: 'job-fr-5',
    title: 'KYC / CDD & Sanctions Screening Associate',
    company: 'Pluang',
    logoUrl: '/company-logos/pluang.svg',
    category: 'Finance, Risk & AML',
    location: 'Jakarta Selatan',
    workSetup: 'Hybrid',
    level: 'Entry / Fresh Grad',
    minYears: 0,
    salaryRange: 'IDR 8M – 10.5M / mo',
    sourceName: 'Kalibrr',
    applyUrl: 'https://www.kalibrr.id',
    sourcePostUrl: 'https://www.kalibrr.id',
    verifiedAtLabel: 'Verified 9h ago',
    status: 'active',
    summarySentences: [
      'Perform Enhanced Due Diligence (EDD), PEP/sanctions screening hits resolution, and high-value onboarding reviews.',
      'Compile weekly compliance SLA metrics and audit samples in Excel and SQL.',
      'Great entry ramp into multi-asset wealth fintech compliance.',
    ],
    mustHaveSkills: ['Excel / Pivot Modeling', 'SQL', 'KYC / EDD Screening', 'PPATK / STR Reporting'],
    niceToHaveSkills: ['Fraud Analytics', 'Looker Studio'],
    keyRequirements: [
      '0–2 years in banking/fintech KYC, operations audit, or risk ops',
      'High attention to detail and structured investigative writing in English & Indonesian',
      'Basic SQL and intermediate Excel pivot/lookup proficiency',
    ],
    rawDescription: [
      'Role Summary\nPluang empowers Indonesian retail investors to access multi-asset wealth products safely under Bappebti and OJK supervision. Our KYC & Sanctions Screening team ensures every high-value customer onboarding meets strict regulatory due diligence.',
      'Day-to-Day Responsibilities\n• Conduct Enhanced Due Diligence (EDD) reviews on high-net-worth onboardings, source-of-wealth documentation, and Politically Exposed Person (PEP) / global sanctions screening hits.\n• Escalate confirmed suspicious profiles to the Senior AML Officer with concise investigative memos supporting PPATK reporting.\n• Track daily KYC verification SLAs and audit quality samples using Excel Pivot modeling and basic SQL.',
      'Qualifications\n• Fresh graduates or up to 2 years of experience in banking/fintech KYC, CDD, compliance operations, or internal audit.\n• Sharp eye for document inconsistencies and bilingual writing clarity (Bahasa Indonesia & English).\n• Hybrid setup in Jakarta Selatan.',
    ],
  },
  {
    id: 'job-fr-6',
    title: 'AML Compliance & Regulatory Reporting Manager',
    company: 'OVO (PT Visionet Internasional)',
    logoUrl: '/company-logos/ovo.svg',
    category: 'Finance, Risk & AML',
    location: 'Jakarta Selatan',
    workSetup: 'Hybrid',
    level: 'Mid-Senior (3–6 yrs)',
    minYears: 4,
    salaryRange: 'IDR 24M – 32M / mo',
    sourceName: 'LinkedIn',
    applyUrl: 'https://www.linkedin.com/jobs',
    sourcePostUrl: 'https://www.linkedin.com/jobs',
    verifiedAtLabel: 'Verified 12h ago',
    status: 'active',
    summarySentences: [
      'Oversee end-to-end APU-PPT regulatory exams, Bank Indonesia & PPATK submissions, and enterprise AML risk assessments.',
      'Lead a 4-person transaction monitoring and sanctions screening team.',
      'Requires certified compliance leadership experience in regulated Indonesian payments or banking.',
    ],
    mustHaveSkills: [
      'AML Transaction Monitoring',
      'PPATK / STR Reporting',
      'KYC / EDD Screening',
      'BI / OJK Regulatory Audit',
      'Rule-based Risk Scoring',
    ],
    niceToHaveSkills: ['SQL', 'CAMS Certification'],
    keyRequirements: [
      '4–6 years in regulated Indonesian bank or e-money APU-PPT / AML compliance',
      'Direct liaison track record with Bank Indonesia or PPATK examiners',
      'People management and policy drafting expertise',
    ],
    rawDescription: [
      'About the Role\nOVO (PT Visionet Internasional) is seeking an experienced AML Compliance & Regulatory Reporting Manager to lead our financial crime governance across e-money, merchant acquiring, and lending partnerships.',
      'Key Accountabilities\n• Lead a 4-person AML transaction monitoring, KYC escalation, and sanctions screening team, ensuring 100% on-time STR/LTKM and regulatory filings to PPATK and Bank Indonesia.\n• Serve as primary compliance liaison during annual Bank Indonesia / OJK APU-PPT regulatory audits and independent external reviews.\n• Review and approve enterprise-wide AML risk assessments for new payment features and cross-border partnerships.',
      'Minimum Qualifications\n• 4–6 years of progressive APU-PPT / AML compliance experience within a regulated Indonesian bank or licensed e-money issuer.\n• Proven regulatory exam leadership and people management experience; CAMS or domestic APU-PPT certification preferred.',
    ],
  },

  // --- CLOSED JOBS (2 — hidden from public browse, accessible from Tracker / direct link) ---
  {
    id: 'job-closed-1',
    title: 'Risk Data Analyst — Digital Lending',
    company: ' Julo',
    logoUrl: '/company-logos/julo.svg',
    category: 'Finance, Risk & AML',
    location: 'Jakarta Selatan (Hybrid)',
    workSetup: 'Hybrid',
    level: 'Junior (1–3 yrs)',
    minYears: 1,
    salaryRange: 'IDR 11M – 14.5M / mo',
    sourceName: 'LinkedIn',
    applyUrl: 'https://www.linkedin.com/jobs',
    sourcePostUrl: 'https://www.linkedin.com/jobs',
    verifiedAtLabel: 'Closed · checked 18 Dec 2026',
    closedCheckedDate: '18 Dec 2026',
    status: 'closed',
    summarySentences: [
      'Analyze credit underwriting funnels, first-payment default triggers, and fraud ring device overlaps.',
      'Build automated SQL + Looker dashboards for weekly risk committee reviews.',
      'This posting is no longer accepting applications on LinkedIn.',
    ],
    mustHaveSkills: ['SQL', 'Python', 'Fraud Analytics', 'Looker Studio', 'Cohort Analysis'],
    niceToHaveSkills: ['Rule-based Risk Scoring', 'BigQuery'],
    keyRequirements: [
      '1–2 years in consumer lending or fintech analytics',
      'Strong SQL and Python data manipulation',
    ],
    rawDescription: [
      '[Archived Snapshot — Posting Closed on LinkedIn]\nJulo is looking for a Risk Data Analyst to join our Digital Lending Risk team in Jakarta Selatan. You will analyze application-to-disbursement underwriting funnels, first-payment default (FPD) cohorts, and device/network fraud rings.',
      'Responsibilities\n• Query loan application and repayment tables in SQL and Python to surface early delinquency signals across acquisition channels.\n• Maintain automated Looker Studio dashboards for weekly Risk Committee credit reviews.',
      'Requirements\n• 1–2 years in fintech lending, banking credit risk, or fraud analytics.\n• Strong SQL, Python, and cohort analysis fundamentals.',
    ],
  },
  {
    id: 'job-closed-2',
    title: 'BI & Analytics Associate — Financial Services',
    company: 'ShopeePay Indonesia',
    logoUrl: '/company-logos/shopeepay.svg',
    category: 'Data & AI',
    location: 'Jakarta Selatan',
    workSetup: 'On-site',
    level: 'Entry / Fresh Grad',
    minYears: 0,
    salaryRange: 'IDR 10.5M – 13.5M / mo',
    sourceName: 'Company Careers',
    applyUrl: 'https://careers.shopee.co.id',
    sourcePostUrl: 'https://careers.shopee.co.id',
    verifiedAtLabel: 'Closed · checked 17 Dec 2026',
    closedCheckedDate: '17 Dec 2026',
    status: 'closed',
    summarySentences: [
      'Monitor QRIS merchant adoption, wallet top-up funnels, and promo ROI across tier-2 Indonesian cities.',
      'Deliver automated SQL reports and executive deck trackers.',
      'This posting was closed by the employer on Shopee Careers.',
    ],
    mustHaveSkills: ['SQL', 'Excel / Pivot Modeling', 'Python', 'Cohort Analysis'],
    niceToHaveSkills: ['Tableau', 'A/B Testing'],
    keyRequirements: [
      '0–2 years in BI or data analytics',
      'Strong SQL query writing and stakeholder presentation skills',
    ],
    rawDescription: [
      '[Archived Snapshot — Posting Closed on Shopee Careers]\nShopeePay Indonesia’s Business Intelligence team drives data-informed growth across QRIS offline merchants, digital wallet top-ups, and financial services.',
      'Responsibilities\n• Build automated SQL queries and spreadsheet trackers monitoring tier-2 city merchant adoption, wallet retention cohorts, and cashback promo ROI.\n• Partner with city operations leads to diagnose regional funnel drop-offs using Python and BI tools.',
      'Requirements\n• 0–2 years of experience in Business Intelligence, commercial data analytics, or management consulting.\n• Strong SQL, Excel modeling, and stakeholder presentation skills.',
    ],
  },
];

// 2 pre-built Tailored Drafts:
// 1) job-fr-2 (Bank Jago AML Analyst) -> has 2 YELLOW warnings + 1 RED unverified claim (locks Download PDF until resolved!)
// 2) job-da-1 (Flip Data Analyst) -> clean all-verified draft ready for instant PDF export
export const INITIAL_TAILORED_DRAFTS: Record<string, TailoredDraft> = {
  'job-fr-2': {
    jobId: 'job-fr-2',
    targetTitle: 'AML Transaction Monitoring Analyst',
    targetCompany: 'Bank Jago',
    updatedAtLabel: 'Saved 25m ago',
    tailoredSummary:
      'Data & Risk Analyst with 1.5 years of fintech experience monitoring 1.2M+ daily wallet transactions, tuning rule-based risk thresholds in SQL/BigQuery, and automating financial crime KPI dashboards.',
    bullets: [
      {
        id: 'tb-1',
        roleId: 'role-1',
        text: 'Monitored 1.2M+ daily e-wallet transactions using SQL and BigQuery to detect velocity anomalies and suspicious account behavior.',
        sourceFactId: 'fact-101',
        status: 'verified',
      },
      {
        id: 'tb-2',
        roleId: 'role-1',
        text: 'Calibrated 14 rule-based transaction monitoring thresholds with senior risk managers, reducing false-positive account freezes by 18%.',
        sourceFactId: 'fact-102',
        status: 'warning',
        statusNote:
          'Check wording — Rephrased "risk scoring thresholds" to "transaction monitoring thresholds" to match Bank Jago terminology. Confirm this reflects your work.',
      },
      {
        id: 'tb-3',
        roleId: 'role-1',
        text: 'Filed weekly PPATK STR/LTKM suspicious transaction reports and led AML Transaction Monitoring regulatory audits.',
        sourceFactId: null,
        status: 'unverified',
        statusNote:
          "Needs proof — 'PPATK STR/LTKM' and 'AML Transaction Monitoring' aren't in your Base Resume. Edit this bullet to match your real work or remove the unverified claim before downloading.",
      },
      {
        id: 'tb-4',
        roleId: 'role-1',
        text: 'Automated weekly fraud loss and alert backlog dashboards in Looker Studio, saving 6 hours of manual reporting per week.',
        sourceFactId: 'fact-103',
        status: 'warning',
        statusNote:
          'Check wording — Added "alert backlog" alongside fraud loss reporting. Verify accuracy.',
      },
      {
        id: 'tb-5',
        roleId: 'role-2',
        text: 'Maintained 5 scheduled Airflow and SQL pipelines powering cohort and retention tracking in Tableau.',
        sourceFactId: 'fact-201',
        status: 'verified',
      },
      {
        id: 'tb-6',
        roleId: 'role-2',
        text: 'Evaluated behavioral funnel shifts across 240k mobile sessions using Python (pandas, scipy).',
        sourceFactId: 'fact-202',
        status: 'verified',
      },
    ],
  },
  'job-da-1': {
    jobId: 'job-da-1',
    targetTitle: 'Data Analyst — Payment & Risk Insights',
    targetCompany: 'Flip',
    updatedAtLabel: 'Saved 2h ago',
    tailoredSummary:
      'Data & Risk Operations Analyst experienced in SQL, BigQuery, Python, and Looker Studio across high-volume Indonesian payment and marketplace ecosystems.',
    bullets: [
      {
        id: 'tb-101',
        roleId: 'role-1',
        text: 'Built daily SQL and BigQuery queries monitoring 1.2M+ payment transactions to flag velocity anomalies and promo abuse.',
        sourceFactId: 'fact-101',
        status: 'verified',
      },
      {
        id: 'tb-102',
        roleId: 'role-1',
        text: 'Partnered with risk managers to tune 14 rule-based scoring thresholds, cutting false-positive customer blocks by 18%.',
        sourceFactId: 'fact-102',
        status: 'verified',
      },
      {
        id: 'tb-103',
        roleId: 'role-1',
        text: 'Automated weekly chargeback and fraud loss dashboards in Looker Studio, saving 6 hours of manual CSV merges weekly.',
        sourceFactId: 'fact-103',
        status: 'verified',
      },
      {
        id: 'tb-104',
        roleId: 'role-2',
        text: 'Maintained 5 scheduled Airflow + SQL pipelines feeding cohort retention dashboards in Tableau.',
        sourceFactId: 'fact-201',
        status: 'verified',
      },
      {
        id: 'tb-105',
        roleId: 'role-2',
        text: 'Analyzed checkout funnel A/B experiments in Python (pandas, scipy) across 240k mobile sessions.',
        sourceFactId: 'fact-202',
        status: 'verified',
      },
    ],
  },
};

// 6 Tracker items across stages (including 1 closed job in Saved!)
export const INITIAL_APPLICATIONS: ApplicationItem[] = [
  {
    jobId: 'job-fr-2',
    stage: 'Resume Ready',
    updatedAtLabel: '25m ago',
    hasTailoredDraft: true,
    note: '1 Fact Check item needs review before PDF export',
  },
  {
    jobId: 'job-da-1',
    stage: 'Applied',
    updatedAtLabel: 'Yesterday',
    hasTailoredDraft: true,
    note: 'Applied via LinkedIn with tailored PDF',
  },
  {
    jobId: 'job-fr-1',
    stage: 'Interview',
    updatedAtLabel: '2 days ago',
    hasTailoredDraft: false,
    note: 'SQL & Fraud case live screen scheduled Thu 14:00 WIB',
  },
  {
    jobId: 'job-closed-1',
    stage: 'Saved',
    updatedAtLabel: '4 days ago',
    hasTailoredDraft: false,
    note: 'Check similar active lending/risk roles',
  },
  {
    jobId: 'job-da-3',
    stage: 'Saved',
    updatedAtLabel: '3 days ago',
    hasTailoredDraft: false,
  },
  {
    jobId: 'job-da-6',
    stage: 'Rejected',
    updatedAtLabel: '1 week ago',
    hasTailoredDraft: false,
    note: 'Needed stronger Docker/MLOps production experience',
  },
];

export function computeJobMatch(job: Job, userSkills: string[]): JobMatchResult {
  const normalizedUser = new Set(userSkills.map((s) => s.toLowerCase().trim()));

  const hasSkill = (skill: string) => {
    const target = skill.toLowerCase().trim();
    if (normalizedUser.has(target)) return true;
    for (const us of normalizedUser) {
      if (us.includes(target) || target.includes(us)) return true;
    }
    return false;
  };

  const matchedMustHave = job.mustHaveSkills.filter(hasSkill);
  const missingMustHave = job.mustHaveSkills.filter((s) => !hasSkill(s));
  const matchedNiceToHave = job.niceToHaveSkills.filter(hasSkill);

  const totalMust = Math.max(job.mustHaveSkills.length, 1);
  const ratio = matchedMustHave.length / totalMust;

  // Factor experience gap into tier so Senior roles become Partial Fit
  const yearsGap = Math.max(0, job.minYears - 1.5);
  const adjustedRatio = Math.max(0, ratio - yearsGap * 0.18);

  let tier: FitTier = 'Partial Fit';
  if (adjustedRatio >= 0.78) {
    tier = 'Strong Fit';
  } else if (adjustedRatio >= 0.5) {
    tier = 'Good Fit';
  }

  return {
    tier,
    matchedMustHave,
    missingMustHave,
    matchedNiceToHave,
    scoreRatio: adjustedRatio,
  };
}

export function getSimilarJobs(targetJob: Job, allJobs: Job[], limit = 3): Job[] {
  const targetSkills = new Set(
    [...targetJob.mustHaveSkills, ...targetJob.niceToHaveSkills].map((s) => s.toLowerCase())
  );

  return allJobs
    .filter((j) => j.id !== targetJob.id && j.status === 'active')
    .map((j) => {
      const overlap = [...j.mustHaveSkills, ...j.niceToHaveSkills].filter((s) =>
        targetSkills.has(s.toLowerCase())
      ).length;
      const sameCategoryBonus = j.category === targetJob.category ? 2.5 : 0;
      const sameLevelBonus = j.level === targetJob.level ? 1 : 0;
      return { job: j, score: overlap + sameCategoryBonus + sameLevelBonus };
    })
    .sort((a, b) => b.score - a.score)
    .slice(0, limit)
    .map((item) => item.job);
}
