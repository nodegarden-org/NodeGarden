/**
 * NodeGarden API Client
 *
 * Central fetch wrapper for JSON REST calls. All API access
 * goes through this module. Non-JSON use cases (firmware
 * upload, binary download, MJPEG stream) use separate helpers.
 *
 * Errors are normalized into ApiClientError instances with a
 * `kind` discriminator so components can switch on error type
 * without inspecting status codes.
 */

// ---------------------------------------------------------------------------
// Error types
// ---------------------------------------------------------------------------

export type ApiErrorKind =
  | "validation"
  | "conflict"
  | "not_found"
  | "bad_request"
  | "service_unavailable"
  | "server_error"
  | "gateway"
  | "network";

/**
 * Structured field-level validation error from 422 responses.
 * Matches the backend envelope: { errors: [{ field, code, message }] }
 */
export type FieldError = {
  field: string;
  code: string;
  message: string;
};

export class ApiClientError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  readonly code: string | undefined;
  readonly fieldErrors: FieldError[];
  /** Extra structured detail from FastAPI `detail` objects
   *  (e.g. age_seconds, sync_status on analog-scaling errors). */
  readonly detail: Record<string, unknown> | undefined;

  constructor(args: {
    kind: ApiErrorKind;
    status: number | null;
    message: string;
    code?: string;
    fieldErrors?: FieldError[];
    detail?: Record<string, unknown>;
  }) {
    super(args.message);
    this.name = "ApiClientError";
    this.kind = args.kind;
    this.status = args.status;
    this.code = args.code;
    this.fieldErrors = args.fieldErrors ?? [];
    this.detail = args.detail;
  }
}

// ---------------------------------------------------------------------------
// JSON request helper
// ---------------------------------------------------------------------------

const API_BASE = "/api";

/**
 * Make a JSON API request. Returns parsed response body.
 *
 * - Filters out `undefined` query params automatically.
 * - Returns `undefined` (cast to T) for 204 No Content.
 * - Throws ApiClientError for all error responses.
 * - Safely handles non-JSON error bodies (e.g. 502 from Nginx).
 */
export async function apiJsonRequest<T>(
  path: string,
  options?: {
    method?: string;
    body?: unknown;
    params?: Record<string, string | number | boolean | undefined | null>;
    signal?: AbortSignal;
    cache?: RequestCache;
  },
): Promise<T> {
  // Build URL with query parameters
  const url = new URL(API_BASE + path, window.location.origin);
  if (options?.params) {
    for (const [key, value] of Object.entries(options.params)) {
      if (value !== undefined && value !== null) {
        url.searchParams.set(key, String(value));
      }
    }
  }

  // Build headers — only set Content-Type for JSON bodies
  const headers: Record<string, string> = {};
  if (options?.body) {
    headers["Content-Type"] = "application/json";
  }

  // Execute request
  let response: Response;
  try {
    response = await fetch(url, {
      method: options?.method ?? "GET",
      headers,
      ...(options?.cache ? { cache: options.cache } : {}),
      body: options?.body ? JSON.stringify(options.body) : undefined,
      signal: options?.signal,
    });
  } catch (err) {
    // Network completely down, DNS failure, CORS, aborted, etc.
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err; // Let React Query handle abort natively
    }
    throw new ApiClientError({
      kind: "network",
      status: null,
      message: "Hub not reachable",
    });
  }

  // 204 No Content — successful, no body
  if (response.status === 204) {
    return undefined as T;
  }

  // Success — parse JSON
  if (response.ok) {
    return response.json() as Promise<T>;
  }

  // Error — try to parse JSON body (may fail for 502 from Nginx)
  let body: Record<string, unknown> | null = null;
  try {
    body = await response.json();
  } catch {
    // Non-JSON error response (Nginx 502, etc.)
  }

  throw errorFromResponse(response.status, body);
}

// ---------------------------------------------------------------------------
// Upload helper (multipart/form-data)
// ---------------------------------------------------------------------------

/**
 * Upload a file via multipart/form-data. Browser sets Content-Type
 * with boundary automatically — do NOT set it manually.
 */
export async function apiUploadRequest<T>(
  path: string,
  formData: FormData,
  options?: { signal?: AbortSignal },
): Promise<T> {
  const url = new URL(API_BASE + path, window.location.origin);

  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      body: formData,
      signal: options?.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError({
      kind: "network",
      status: null,
      message: "Hub not reachable",
    });
  }

  if (response.ok) {
    return response.json() as Promise<T>;
  }

  let body: Record<string, unknown> | null = null;
  try {
    body = await response.json();
  } catch {
    // Non-JSON error
  }

  throw errorFromResponse(response.status, body);
}

// ---------------------------------------------------------------------------
// Blob download helper
// ---------------------------------------------------------------------------

/**
 * Download a binary response (firmware, timelapse, snapshot).
 * Returns raw Response so caller can access blob, headers, etc.
 */
export async function apiBlobRequest(
  path: string,
  options?: {
    method?: string;
    body?: unknown;
    signal?: AbortSignal;
  },
): Promise<Response> {
  const url = new URL(API_BASE + path, window.location.origin);

  const headers: Record<string, string> = {};
  if (options?.body) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method: options?.method ?? "GET",
      headers,
      body: options?.body ? JSON.stringify(options.body) : undefined,
      signal: options?.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError({
      kind: "network",
      status: null,
      message: "Hub not reachable",
    });
  }

  if (response.ok) {
    return response;
  }

  let body: Record<string, unknown> | null = null;
  try {
    body = await response.json();
  } catch {
    // Binary endpoint returned non-JSON error
  }

  throw errorFromResponse(response.status, body);
}

// ---------------------------------------------------------------------------
// Stream URL builder
// ---------------------------------------------------------------------------

/**
 * Build a full URL for streaming endpoints (MJPEG camera).
 * These are used as src attributes, not fetched through the client.
 */
export function apiStreamUrl(path: string): string {
  return new URL(API_BASE + path, window.location.origin).toString();
}

// ---------------------------------------------------------------------------
// Error normalization
// ---------------------------------------------------------------------------

function errorFromResponse(
  status: number,
  body: Record<string, unknown> | null,
): ApiClientError {
  // The hub uses two error styles: top-level {error, message} (data
  // endpoints) and FastAPI {detail: {error, ...}} (e.g. analog-scaling).
  // Support both: prefer top-level, fall back to detail.error.
  const detailObj =
    body?.detail && typeof body.detail === "object"
      ? (body.detail as Record<string, unknown>)
      : undefined;

  const message =
    (body?.message as string) ??
    (detailObj?.message as string) ??
    `HTTP ${status}`;
  const code =
    (body?.error as string | undefined) ??
    (detailObj?.error as string | undefined);

  switch (status) {
    case 400:
      return new ApiClientError({
        kind: "bad_request",
        status: 400,
        message,
        code,
      });

    case 404:
      return new ApiClientError({
        kind: "not_found",
        status: 404,
        message,
        code,
      });

    case 409:
      return new ApiClientError({
        kind: "conflict",
        status: 409,
        message,
        code,
        detail: detailObj,
      });

    case 413:
      return new ApiClientError({ kind: "validation", status, message, code, detail: detailObj });

    case 422:
      return new ApiClientError({
        kind: "validation",
        status: 422,
        message: (detailObj?.error as string) ? message : "Validation failed",
        code,
        detail: detailObj,
        fieldErrors: (body?.errors as FieldError[]) ?? [],
      });

    case 500:
      return new ApiClientError({
        kind: "server_error",
        status: 500,
        detail: detailObj,
        message,
        code,
      });

    case 503:
      return new ApiClientError({
        kind: "service_unavailable",
        status: 503,
        detail: detailObj,
        message,
        code,
      });

    case 502:
    case 504:
      return new ApiClientError({
        kind: "gateway",
        status,
        message:
          status === 502
            ? "Hub is restarting"
            : "Hub is busy or slow",
      });

    default:
      return new ApiClientError({
        kind: "network",
        status,
        message,
      });
  }
}
