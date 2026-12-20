import type { RequestHandler } from './$types';
import { clientFromEvent } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_MESSAGE_CHARS = 4000;

function normalizeScope(raw: unknown): string | null {
	if (raw === undefined || raw === null || raw === '') return 'profile';
	if (typeof raw !== 'string') return null;
	const trimmed = raw.trim().toLowerCase();
	if (trimmed === 'profile' || UUID_RE.test(trimmed)) return trimmed;
	return null;
}

export const GET: RequestHandler = async (event) => {
	const scope = normalizeScope(event.url.searchParams.get('scope') ?? 'profile');
	if (!scope) return jsonResponse({ error: 'Choose a valid profile or CV scope.' }, 400);
	const client = clientFromEvent(event);
	const result = await client.json<unknown>(
		'GET',
		`/v1/me/bank-profile/chat?scope=${encodeURIComponent(scope)}`,
	);
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};

export const POST: RequestHandler = async (event) => {
	let body: unknown;
	try {
		body = await event.request.json();
	} catch {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	if (!body || typeof body !== 'object' || Array.isArray(body)) {
		return jsonResponse({ error: 'Invalid request body.' }, 400);
	}
	const record = body as Record<string, unknown>;
	const message = record.message;
	if (typeof message !== 'string' || !message.trim()) {
		return jsonResponse({ error: 'Write a message first.' }, 400);
	}
	if (message.length > MAX_MESSAGE_CHARS) {
		return jsonResponse({ error: `Messages must be ${MAX_MESSAGE_CHARS} characters or fewer.` }, 400);
	}
	const scope = normalizeScope(record.scope ?? 'profile');
	if (!scope) return jsonResponse({ error: 'Choose a valid profile or CV scope.' }, 400);
	const retry = record.retry === true;
	const client = clientFromEvent(event);
	const result = await client.json<unknown>('POST', '/v1/me/bank-profile/chat', {
		body: { message, scope, retry },
		csrf: true,
		timeoutMs: 50_000,
	});
	if (!result.ok) return jsonResponse({ error: result.error }, result.status);
	return jsonResponse(result.data);
};
