import { ApiError, CrowdGuardApiClient } from "../../../packages/api-client/src/client";
import type { ApiPath, components } from "../../../packages/api-client/src/generated";

import type { UploadApi } from "./features/upload/upload";

type Schemas = components["schemas"];
export type LiveMonitor = Schemas["LiveMonitor"];
export type CapacityOutlook = Schemas["CapacityOutlook"];
export type AnalysisStatus = Schemas["AnalysisStatus"];
export type AnalysisStatusResponse = Schemas["AnalysisStatusResponse"];
export type ZoneConfigCreate = Schemas["ZoneConfigCreate"];
export type ZoneConfigResponse = Schemas["ZoneConfigResponse"];
export type PreviewFrameLink = Schemas["PreviewFrameLink"];
export type VideoWindow = Schemas["Window"];
export type ModelEvidenceView = {
  evidence_id: string;
  model_id: string;
  label_space: string;
  inference_status: string;
  reason?: string | null;
  probabilities?: Record<string, number> | null;
};
type GeneratedZoneWindowResult = Schemas["ZoneWindowResult"];
export type ZoneWindowResult = Omit<GeneratedZoneWindowResult, "window" | "model_evidence"> & {
  window: VideoWindow;
  model_evidence?: ModelEvidenceView[];
};
type GeneratedResultsResponse = Schemas["ResultsResponse"];
export type ResultsResponse = Omit<GeneratedResultsResponse, "windows"> & {
  windows: ZoneWindowResult[];
  next_cursor?: string | null;
};
export type ArtifactName = Schemas["ArtifactName"];
export type ArtifactLink = Schemas["ArtifactLink"];
export type IncidentReview = Schemas["IncidentReview"];
export type IncidentReviewUpdate = Schemas["IncidentReviewUpdate"];

export interface CrowdGuardApi extends UploadApi {
  getMonitor(signal?: AbortSignal): Promise<LiveMonitor>;
  getRuntime(): Promise<Schemas['WorkerRuntimeStatus']>;
  listAnalyses(options?: { status?: AnalysisStatus; limit?: number; offset?: number }): Promise<AnalysisStatusResponse[]>;
  getAnalysis(analysisId: string): Promise<AnalysisStatusResponse>;
  listZoneConfigs(options?: { limit?: number; offset?: number }): Promise<ZoneConfigResponse[]>;
  createZoneConfig(body: ZoneConfigCreate): Promise<ZoneConfigResponse>;
  startAnalysis(analysisId: string, zoneConfigId: string): Promise<AnalysisStatusResponse>;
  cancelAnalysis(analysisId: string): Promise<AnalysisStatusResponse>;
  getPreviewFrame(analysisId: string): Promise<PreviewFrameLink>;
  getResults(analysisId: string, cursor?: string): Promise<ResultsResponse>;
  getIncidentReviews(analysisId: string): Promise<IncidentReview[]>;
  saveIncidentReview(analysisId: string, update: IncidentReviewUpdate): Promise<IncidentReview>;
  getArtifact(analysisId: string, name: ArtifactName): Promise<ArtifactLink>;
}

export function createApi(baseUrl = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"): CrowdGuardApi {
  const ownerId = import.meta.env.VITE_OWNER_ID?.trim();
  const client = new CrowdGuardApiClient({
    baseUrl,
    fetcher: globalThis.fetch.bind(globalThis),
    headers: ownerId ? { "X-Owner-ID": ownerId } : undefined,
  });
  const request = <T>(path: string, init?: RequestInit) => client.request<T>(path as ApiPath, init);
  const json = (body: unknown): RequestInit => ({
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });

  return {
    getMonitor: signal => request("/api/v1/monitor", { signal, cache: "no-store" }),
    getRuntime: () => request('/api/v1/runtime'),
    listAnalyses: (options = {}) => {
      const query = new URLSearchParams();
      if (options.status) query.set("status", options.status);
      if (options.limit !== undefined) query.set("limit", String(options.limit));
      if (options.offset !== undefined) query.set("offset", String(options.offset));
      return request(`/api/v1/analyses${query.size ? `?${query}` : ""}`);
    },
    createUpload: (body, idempotencyKey) => request("/api/v1/uploads", {
      ...json(body),
      headers: { "content-type": "application/json", "Idempotency-Key": idempotencyKey },
    }),
    getUpload: (uploadId) => request(`/api/v1/uploads/${encodeURIComponent(uploadId)}`),
    getPartUrls: (uploadId, parts) => request(`/api/v1/uploads/${encodeURIComponent(uploadId)}/part-urls`, json({ parts })),
    completeUpload: (uploadId, body, idempotencyKey) => request(
      `/api/v1/uploads/${encodeURIComponent(uploadId)}/complete`,
      { ...json(body), headers: { "content-type": "application/json", "Idempotency-Key": idempotencyKey } },
    ),
    abortUpload: async (uploadId) => {
      await request<void>(`/api/v1/uploads/${encodeURIComponent(uploadId)}`, { method: "DELETE" });
    },
    getAnalysis: (analysisId) => request(`/api/v1/analyses/${encodeURIComponent(analysisId)}`),
    listZoneConfigs: ({ limit = 200, offset = 0 } = {}) => request(`/api/v1/zone-configs?limit=${limit}&offset=${offset}`),
    createZoneConfig: (body) => request("/api/v1/zone-configs", json(body)),
    startAnalysis: (analysisId, zoneConfigId) => client.startAnalysis(analysisId, zoneConfigId),
    cancelAnalysis: (analysisId) => request(`/api/v1/analyses/${encodeURIComponent(analysisId)}/cancel`, { method: "POST" }),
    getPreviewFrame: (analysisId) => request(`/api/v1/analyses/${encodeURIComponent(analysisId)}/preview-frame`),
    getResults: (analysisId, cursor) => {
      const query = new URLSearchParams({ limit: "500" });
      if (cursor) query.set("cursor", cursor);
      return request(`/api/v1/analyses/${encodeURIComponent(analysisId)}/results?${query}`);
    },
    getIncidentReviews: (id) => request(`/api/v1/analyses/${encodeURIComponent(id)}/incident-reviews`),
    saveIncidentReview: (id, update) => request(
      `/api/v1/analyses/${encodeURIComponent(id)}/incident-reviews`, json(update),
    ),
    getArtifact: (analysisId, name) => request(
      `/api/v1/analyses/${encodeURIComponent(analysisId)}/artifacts/${encodeURIComponent(name)}`,
    ),
  };
}

export { ApiError };
