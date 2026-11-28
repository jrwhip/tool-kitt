/**
 * The one place the app builds its API client.
 *
 * `paths` comes from `src/generated/api.d.ts`, generated from the backend
 * member's committed `openapi.json` by `npm run generate:api`. Never edit the
 * generated file by hand; regenerate it.
 */

import createClient from "openapi-fetch";

import type { paths } from "./generated/api";

export type ApiClient = ReturnType<typeof createClient<paths>>;

export type FetchImpl = (input: Request) => Promise<Response>;

export function createApiClient(baseUrl: string, fetchImpl?: FetchImpl): ApiClient {
  return fetchImpl === undefined
    ? createClient<paths>({ baseUrl })
    : createClient<paths>({ baseUrl, fetch: fetchImpl });
}
