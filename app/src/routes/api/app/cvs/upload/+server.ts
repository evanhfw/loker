import type { RequestHandler } from './$types';
import { clientFromEvent, userFacingError } from '#lib/server/go';
import { jsonResponse } from '#lib/server/respond';

export const POST: RequestHandler = async (event) => {
	const contentType = event.request.headers.get('content-type') ?? '';
	if (!contentType.toLowerCase().startsWith('multipart/form-data')) {
		return jsonResponse({ error: 'Upload a PDF or DOCX file.' }, 400);
	}
	let rawBody: ArrayBuffer;
	try {
		rawBody = await event.request.arrayBuffer();
	} catch {
		return jsonResponse({ error: 'Could not read the upload. Please try again.' }, 400);
	}
	const client = clientFromEvent(event);
	let response: Response;
	try {
		response = await client.request('POST', '/v1/me/cvs/upload', {
			rawBody,
			headers: { 'content-type': contentType },
			csrf: true,
		});
	} catch {
		return jsonResponse(
			{ error: 'Service unavailable. Check your connection and try again.' },
			503,
		);
	}
	let payload: unknown = null;
	const text = await response.text().catch(() => '');
	if (text) {
		try {
			payload = JSON.parse(text);
		} catch {
			payload = null;
		}
	}
	if (!response.ok) {
		return jsonResponse({ error: userFacingError(response.status, payload) }, response.status);
	}
	return jsonResponse(payload, 201);
};
