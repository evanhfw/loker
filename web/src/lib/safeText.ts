// Safe text helpers for untrusted JD/CV/user content. Never pass raw HTML
// through to set:html/@html; Svelte/Astro escape interpolation by default.

const HTML_ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

export function escapeHtml(value: unknown): string {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => HTML_ESCAPES[ch] ?? ch);
}

export function sanitizeText(value: unknown, maxLength = 10000): string {
  const raw = String(value ?? '')
    .replace(/\r\n?/g, '\n')
    // Strip C0/C1 control characters except tab/newline.
    .replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/g, '');
  return raw.length > maxLength ? `${raw.slice(0, maxLength)}…` : raw;
}

/**
 * Escape untrusted text and apply only a tiny safe markdown subset (bold,
 * inline code, line breaks). All HTML is escaped first, so input tags stay text.
 */
export function renderSafeMarkdown(value: unknown, maxLength = 10000): string {
  const escaped = escapeHtml(sanitizeText(value, maxLength));
  return escaped
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\n/g, '<br>');
}

export function isSafeHttpUrl(value: unknown): boolean {
  if (typeof value !== 'string' || !value.trim()) return false;
  try {
    const url = new URL(value);
    return (url.protocol === 'http:' || url.protocol === 'https:') && Boolean(url.host) && !url.username && !url.password;
  } catch {
    return false;
  }
}
