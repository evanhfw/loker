import type { RequestHandler } from './$types';
import { proxyApiRequest } from '../../../lib/server/loker-api';

export const GET: RequestHandler = (event) => proxyApiRequest(event);
export const POST: RequestHandler = (event) => proxyApiRequest(event);
export const PATCH: RequestHandler = (event) => proxyApiRequest(event);
export const DELETE: RequestHandler = (event) => proxyApiRequest(event);
export const PUT: RequestHandler = (event) => proxyApiRequest(event);
