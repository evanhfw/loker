// Shared log/trace redaction helper (mirrors Go telemetry and Python AI).
const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const AUTH_RE = /\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}/gi;
const TOKEN_RE =
  /\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9_-]{10,}|xox[baprs]-[A-Za-z0-9-]{10,})\b/g;
const JWT_RE = /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g;
const KV_RE = /\b(password|passwd|secret|token|api[_-]?key|authorization|cookie)=([^&\s]+)/gi;

export function redactText(value: string): string {
  if (!value) return value;
  return value
    .replace(EMAIL_RE, '[email]')
    .replace(AUTH_RE, (_match, scheme: string) => `${scheme} [redacted]`)
    .replace(TOKEN_RE, '[redacted]')
    .replace(JWT_RE, '[redacted]')
    .replace(KV_RE, (_match, key: string) => `${key}=[redacted]`);
}

export function redactField(value: unknown): unknown {
  return typeof value === 'string' ? redactText(value) : value;
}
