import type { ApiPath, components } from "./generated";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ClientOptions {
  baseUrl: string;
  fetcher?: typeof fetch;
  headers?: HeadersInit;
}

/** Small fetch wrapper; request and response contracts come from generated OpenAPI types. */
export class CrowdGuardApiClient {
  private readonly fetcher: typeof fetch;

  constructor(private readonly options: ClientOptions) {
    this.fetcher = options.fetcher ?? fetch;
  }

  async request<T>(path: ApiPath, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(this.options.headers);
    new Headers(init.headers).forEach((value, key) => headers.set(key, value));
    const response = await this.fetcher(new URL(path, this.options.baseUrl), { ...init, headers });
    if (!response.ok) {
      let message = `CrowdGuard API request failed (${response.status})`;
      let code: string | undefined;
      try {
        const error = (await response.json()) as { message?: string; code?: string };
        message = error.message ?? message;
        code = error.code;
      } catch {
        // Retain the safe status-based message for non-JSON gateway errors.
      }
      throw new ApiError(message, response.status, code);
    }
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async startAnalysis(
    analysisId: string,
    zoneConfigId: string,
  ): Promise<components["schemas"]["AnalysisStatusResponse"]> {
    return this.request(`/api/v1/analyses/${encodeURIComponent(analysisId)}/start` as ApiPath, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ zone_config_id: zoneConfigId }),
    });
  }
}
