// Safe text helpers for untrusted JD/CV/user content. Svelte escapes
// interpolation by default; never use {@html} with untrusted values.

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
		.replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/g, '');
	return raw.length > maxLength ? `${raw.slice(0, maxLength)}…` : raw;
}

export function renderSafeMarkdown(value: unknown, maxLength = 10000): string {
	const escaped = escapeHtml(sanitizeText(value, maxLength));
	return escaped
		.replace(/`([^`\n]+)`/g, '<code>$1</code>')
		.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
		.replace(/\n/g, '<br>');
}
