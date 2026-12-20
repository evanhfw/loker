import type { RequestHandler } from './$types';
import { clientFromEvent, userFacingError } from '#lib/server/go';
import { validCoverLetterId } from '#lib/server/forward';
import { jsonResponse } from '#lib/server/respond';

export const GET: RequestHandler = async (event) => {
	const id = event.params.id ?? '';
	if (!validCoverLetterId(id)) return jsonResponse({ error: 'Invalid cover letter id.' }, 400);
	const client = clientFromEvent(event);
	let upstream: Response;
	try {
		upstream = await client.request(
			'GET',
			`/v1/me/cover-letters/${encodeURIComponent(id)}/export`,
		);
	} catch {
		return jsonResponse({ error: 'Could not export the cover letter. Try again.' }, 503);
	}
	if (!upstream.ok) {
		let payload: unknown = null;
		const text = await upstream.text().catch(() => '');
		if (text) {
			try {
				payload = JSON.parse(text);
			} catch {
				payload = null;
			}
		}
		return jsonResponse(
			{ error: userFacingError(upstream.status, payload) },
			upstream.status,
		);
	}
	const pdf = await upstream.arrayBuffer();
	return new Response(pdf, {
		status: 200,
		headers: {
			'content-type': 'application/pdf',
			'content-disposition': `attachment; filename="cover-letter-${id}.pdf"`,
			'cache-control': 'no-store',
		},
	});
};
