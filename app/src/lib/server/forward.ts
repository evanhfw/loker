import type { Cookies } from '@sveltejs/kit';
import { clientFromEvent, userFacingError } from './go';
import { jsonResponse } from './respond';

type ForwardEvent = {
	request: Request;
	cookies: Cookies;
};

export async function forwardJson(
	event: ForwardEvent,
	method: string,
	path: string,
	options: { body?: unknown; csrf?: boolean } = {},
): Promise<Response> {
	let response: Response;
	try {
		response = await clientFromEvent(event).request(method, path, {
			body: options.body,
			csrf: options.csrf ?? method !== 'GET',
		});
	} catch {
		return jsonResponse(
			{ error: 'Service unavailable. Check your connection and try again.' },
			503,
		);
	}
	const text = await response.text().catch(() => '');
	let payload: unknown = null;
	if (text) {
		try {
			payload = JSON.parse(text);
		} catch {
			payload = null;
		}
	}
	if (!response.ok) {
		const apiError =
			payload &&
			typeof payload === 'object' &&
			'error' in payload &&
			typeof payload.error === 'string'
				? payload.error
				: '';
		const error =
			response.status === 400 || response.status === 409 || response.status === 422
				? apiError || userFacingError(response.status, payload)
				: userFacingError(response.status, payload);
		const out: Record<string, unknown> = { error };
		if (payload && typeof payload === 'object' && 'fact_check' in payload) {
			out.fact_check = (payload as Record<string, unknown>).fact_check;
		}
		return jsonResponse(out, response.status);
	}
	return jsonResponse(payload, response.status);
}

export function validCoverLetterId(id: string): boolean {
	return /^[0-9a-fA-F-]{36}$/.test(id);
}
