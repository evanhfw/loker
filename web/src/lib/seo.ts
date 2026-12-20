import { type EmploymentType, type PublicJob } from './jobs';

export const SITE_NAME = 'Loker';
export const DEFAULT_DESCRIPTION =
  'Loker — verified active jobs across Indonesia with safe summaries, structured details, and direct links to source applications.';

export function serializeJsonLd(value: unknown): string {
  return JSON.stringify(value)
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/&/g, '\\u0026')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

export function absoluteUrl(origin: string, path: string): string {
  const base = origin.replace(/\/+$/, '');
  return path.startsWith('/') ? `${base}${path}` : `${base}/${path}`;
}

export function jobCanonicalUrl(origin: string, slug: string): string {
  return absoluteUrl(origin, `/jobs/${encodeURIComponent(slug)}`);
}

export function truncateMeta(text: string, max = 160): string {
  const normalized = text.replace(/\s+/g, ' ').trim();
  if (normalized.length <= max) return normalized;
  return `${normalized.slice(0, Math.max(0, max - 1)).trimEnd()}…`;
}

function isoDate(value: string): string | null {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toISOString().slice(0, 10);
}

function employmentTypeSchema(value: EmploymentType): string | null {
  switch (value) {
    case 'full_time':
      return 'FULL_TIME';
    case 'part_time':
      return 'PART_TIME';
    case 'contract':
      return 'CONTRACTOR';
    case 'temporary':
      return 'TEMPORARY';
    case 'internship':
      return 'INTERN';
    default:
      return null;
  }
}

/**
 * Build JobPosting JSON-LD only from safe public fields. The description is
 * always the safe 2-3 sentence `summary`, never raw JD text.
 */
export function jobPostingJsonLd(job: PublicJob, url: string): Record<string, unknown> | null {
  if (!job.verified) return null;
  const datePosted = isoDate(job.posted_at);
  if (!datePosted || !job.title || !job.company || !job.summary) return null;

  const address: Record<string, unknown> = {
    '@type': 'PostalAddress',
    addressLocality: job.location,
    addressCountry: 'ID',
  };

  const payload: Record<string, unknown> = {
    '@context': 'https://schema.org',
    '@type': 'JobPosting',
    title: job.title,
    description: job.summary,
    datePosted,
    hiringOrganization: {
      '@type': 'Organization',
      name: job.company,
      ...(job.company_verified && job.company_domain ? { sameAs: `https://${job.company_domain}` } : {}),
    },
    jobLocation: {
      '@type': 'Place',
      address,
    },
    url,
    identifier: {
      '@type': 'PropertyValue',
      name: 'slug',
      value: job.slug,
    },
    directApply: false,
  };

  if (job.work_arrangement === 'remote') {
    payload.jobLocationType = 'TELECOMMUTE';
    payload.applicantLocationRequirements = {
      '@type': 'Country',
      name: 'Indonesia',
    };
  }

  const employmentType = employmentTypeSchema(job.employment_type);
  if (employmentType) payload.employmentType = employmentType;

  if (job.skill_tags.length > 0) payload.skills = job.skill_tags.join(', ');

  return payload;
}

export function breadcrumbJsonLd(
  origin: string,
  slugUrl: string,
  title: string,
): Record<string, unknown> {
  return {
    '@context': 'https://schema.org',
    '@type': 'BreadcrumbList',
    itemListElement: [
      {
        '@type': 'ListItem',
        position: 1,
        name: 'Loker',
        item: absoluteUrl(origin, '/'),
      },
      {
        '@type': 'ListItem',
        position: 2,
        name: 'Jobs',
        item: absoluteUrl(origin, '/jobs'),
      },
      {
        '@type': 'ListItem',
        position: 3,
        name: title,
        item: slugUrl,
      },
    ],
  };
}

export function websiteJsonLd(origin: string): Record<string, unknown> {
  return {
    '@context': 'https://schema.org',
    '@type': 'WebSite',
    name: SITE_NAME,
    url: absoluteUrl(origin, '/'),
    potentialAction: {
      '@type': 'SearchAction',
      target: {
        '@type': 'EntryPoint',
        urlTemplate: `${absoluteUrl(origin, '/jobs')}?q={search_term_string}`,
      },
      'query-input': 'required name=search_term_string',
    },
  };
}

export function itemListJsonLd(
  origin: string,
  jobs: PublicJob[],
): Record<string, unknown> {
  return {
    '@context': 'https://schema.org',
    '@type': 'ItemList',
    itemListElement: jobs.map((job, index) => ({
      '@type': 'ListItem',
      position: index + 1,
      name: `${job.title} at ${job.company}`,
      url: jobCanonicalUrl(origin, job.slug),
    })),
  };
}

export function escapeXml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

export function buildSitemapXml(jobs: PublicJob[], origin: string): string {
  const urls: Array<{ loc: string; lastmod?: string; changefreq?: string; priority?: string }> = [
    { loc: absoluteUrl(origin, '/'), changefreq: 'daily', priority: '1.0' },
    { loc: absoluteUrl(origin, '/jobs'), changefreq: 'daily', priority: '0.9' },
  ];
  for (const job of jobs) {
    if (!job.verified) continue;
    const lastmodDate = isoDate(job.last_verified_at) ?? isoDate(job.posted_at);
    urls.push({
      loc: jobCanonicalUrl(origin, job.slug),
      ...(lastmodDate ? { lastmod: lastmodDate } : {}),
      changefreq: 'daily',
      priority: '0.7',
    });
  }
  const entries = urls
    .map((entry) => {
      const lines = [`    <loc>${escapeXml(entry.loc)}</loc>`];
      if (entry.lastmod) lines.push(`    <lastmod>${escapeXml(entry.lastmod)}</lastmod>`);
      if (entry.changefreq) lines.push(`    <changefreq>${entry.changefreq}</changefreq>`);
      if (entry.priority) lines.push(`    <priority>${entry.priority}</priority>`);
      return `  <url>\n${lines.join('\n')}\n  </url>`;
    })
    .join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${entries}\n</urlset>\n`;
}

export function buildRobotsTxt(origin: string): string {
  return [
    'User-agent: *',
    'Allow: /',
    'Disallow: /api/',
    'Disallow: /metrics',
    '',
    `Sitemap: ${absoluteUrl(origin, '/sitemap.xml')}`,
    '',
  ].join('\n');
}

export function metaDescriptionForJob(job: PublicJob): string {
  return truncateMeta(
    `${job.title} at ${job.company} in ${job.location}. ${job.salary_display}. ${job.summary}`,
    160,
  );
}

