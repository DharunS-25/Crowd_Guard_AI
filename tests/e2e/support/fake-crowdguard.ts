import { createHash } from "node:crypto";
import { existsSync, readdirSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { basename, join } from "node:path";

import type { Page, Route } from "@playwright/test";

const APP_ORIGIN = process.env.CROWDGUARD_E2E_APP_ORIGIN ?? "http://127.0.0.1:4183";
const API_ORIGIN = "http://api.crowdguard.test";
const S3_ORIGIN = "https://s3.crowdguard.test";
const PART_SIZE = 5 * 1024 * 1024;

export interface FakeHarnessOptions {
  failFirstPutPart?: number;
  failAllPutsPart?: number;
  checksumMismatchFirstPutPart?: number;
  expireFirstUrlPart?: number;
  blockPart?: number;
  failAnalysis?: boolean;
  failureCode?: string;
  maxUploadSessions?: number;
  unknownRisk?: boolean;
  incidentClipCount?: number;
  capacityExample?: boolean;
  holdAt?: "validating" | "queued" | "processing";
  worker?: "offline" | "validation-only" | "analysis-only" | "unavailable";
  analysisUnavailable?: boolean;
  updateAgeMs?: number;
  firstArtifactExpires?: string;
  noCrowd?: boolean;
}

type FixtureCameraQuality = {
  sampled_frames: number;
  flags: Array<"dark" | "blurred" | "obstructed" | "view_changed" | "unavailable">;
  fingerprint: string | null;
  width: number;
  height: number;
};

interface UploadedPart {
  part_number: number;
  size_bytes: number;
  etag: string;
  checksum_sha256: string;
  body: Buffer;
}

interface UploadSession {
  upload_id: string;
  analysis_id: string;
  display_name: string;
  size_bytes: number;
  content_type: string;
  strategy: "single" | "multipart";
  part_size: number;
  part_count: number;
  state: string;
  parts: Map<number, UploadedPart>;
  signingCounts: Map<number, number>;
  putCounts: Map<number, number>;
  analysisCalls: number;
  status: string;
  errorCode?: string;
  configId?: string;
  zoneIds: string[];
  run_id?: string;
  activeMultipart: boolean;
}

function sha256(data: Buffer): string {
  return createHash("sha256").update(data).digest("base64");
}

function etag(partNumber: number): string {
  return `"etag-${partNumber}"`;
}

export class FakeCrowdGuardHarness {
  readonly options: FakeHarnessOptions;
  readonly sessions = new Map<string, UploadSession>();
  readonly uploadCalls = new Map<string, number>();
  readonly partUrlRequests: number[] = [];
  readonly putAttempts = new Map<number, number>();
  readonly signedUrls: string[] = [];
  readonly objectKeys = new Set<string>();
  readonly auditRows: Array<{ event: string; analysis_id: string; owner_id: string; url?: string }> = [];
  readonly zoneConfigs = new Map<string, Array<{ zone_id: string }>>();
  readonly savedCameraConfigs = new Map<string, Record<string, unknown>>();
  cameraQuality?: FixtureCameraQuality;
  readonly statusObservations: Array<{ analysis_id: string; status: string }> = [];
  readonly successfulPartPuts = new Map<number, number>();
  previewCalls = 0;
  activeMultipart = new Set<string>();
  activePuts = 0;
  peakPuts = 0;
  blockedPartStarted?: () => void;
  blockedPartWaiter = new Promise<void>((resolve) => { this.blockedPartStarted = resolve; });
  releaseBlockedPart?: () => void;
  private discardBlockedPut = false;
  private nextId = 0;
  private artifactRequests = new Map<string, number>();
  private reviews = new Map<string, Record<string, unknown>>();
  private readonly fixtureDir = process.env.CROWDGUARD_E2E_FIXTURES ?? "";
  private readonly tempRoot: string;

  constructor(options: FakeHarnessOptions = {}) {
    this.options = options;
    this.tempRoot = join(this.fixtureDir, "worker-temp");
  }

  async install(page: Page): Promise<void> {
    await page.addInitScript(() => {
      const original = window.setTimeout.bind(window);
      // Speed up dashboard polling only. Network watchdogs must still allow
      // time to transfer multipart bodies and to interact with paused PUTs.
      window.setTimeout = ((callback: TimerHandler, delay = 0, ...args: unknown[]) =>
        original(callback, [1500, 1800, 5000].includes(delay) ? 20 : delay, ...args)) as typeof window.setTimeout;
    });
    await page.route(`${API_ORIGIN}/api/v1/**`, (route) => this.apiRoute(route));
    await page.route(`${S3_ORIGIN}/**`, (route) => this.storageRoute(route));
  }

  async waitForBlockedPart(timeoutMs = 8_000): Promise<void> {
    await Promise.race([
      this.blockedPartWaiter,
      new Promise<never>((_, reject) => {
        setTimeout(() => reject(new Error("Timed out waiting for the browser's signed PUT request to reach the fake storage endpoint.")), timeoutMs);
      }),
    ]);
  }

  releasePart(): void {
    this.releaseBlockedPart?.();
  }

  interruptBlockedPart(): void {
    this.discardBlockedPut = true;
    this.releasePart();
  }

  advanceStatus(analysisId: string, status: string): void {
    const session = this.sessionByAnalysis(analysisId);
    if (!session) throw new Error(`Unknown fake analysis ${analysisId}`);
    session.status = status;
    session.analysisCalls = 0;
  }

  assertClean(): void {
    if (this.activeMultipart.size !== 0) {
      throw new Error(`E2E teardown found orphan multipart sessions: ${[...this.activeMultipart].join(", ")}`);
    }
    if (this.activePuts !== 0) throw new Error(`E2E teardown found ${this.activePuts} in-flight part PUTs`);
    if (this.tempRoot !== join(this.fixtureDir, "worker-temp")) throw new Error("Worker temp root escaped its per-run fixture directory.");
    if (existsSync(this.tempRoot) && readdirSync(this.tempRoot).length) {
      throw new Error("E2E teardown found files in the worker temp root.");
    }
  }

  async cleanupUnfinished(page: Page): Promise<void> {
    this.discardBlockedPut = true;
    this.releasePart();
    for (const session of this.sessions.values()) {
      if (!session.activeMultipart) continue;
      await page.evaluate(async ({ apiOrigin, uploadId }) => {
        await fetch(`${apiOrigin}/api/v1/uploads/${encodeURIComponent(uploadId)}`, {
          method: "DELETE",
          headers: { "X-Owner-ID": "owner-a" },
        });
      }, { apiOrigin: API_ORIGIN, uploadId: session.upload_id });
    }
    for (let attempt = 0; attempt < 40 && this.activePuts !== 0; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    this.assertClean();
  }

  get latestAnalysisId(): string | undefined {
    return [...this.sessions.values()].at(-1)?.analysis_id;
  }

  artifactRequestCount(analysisId: string, name: string): number {
    return this.artifactRequests.get(`${analysisId}:${name}`) ?? 0;
  }

  private async apiRoute(route: Route): Promise<void> {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    if (method === "OPTIONS") return this.respond(route, 204, undefined, this.apiCors());

    const path = url.pathname.replace(/^\/api\/v1/, "");
    const pieces = path.split("/").filter(Boolean).map(decodeURIComponent);
    const ownerId = request.headers()["x-owner-id"] ?? "owner-a";
    if (ownerId !== "owner-a") {
      const analysisId = pieces[0] === "analyses" ? pieces[1] : this.sessions.get(pieces[1])?.analysis_id ?? "unknown";
      this.auditRows.push({ event: "access.denied", analysis_id: analysisId, owner_id: ownerId });
      return this.notFound(route);
    }
    if (path === "/uploads" && method === "POST") return this.createUpload(route);
    if (path === "/runtime" && method === "GET") {
      const mode = this.options.worker;
      if (mode === "unavailable") return this.respond(route, 503, { code: "UNAVAILABLE" });
      const online = mode !== "offline";
      return this.respond(route, 200, {
        online, validation_ready: online && mode !== "analysis-only", analysis_ready: online && mode !== "validation-only",
      });
    }
    if (pieces[0] === "uploads" && pieces.length === 2 && method === "GET") return this.getUpload(route, pieces[1]);
    if (pieces[0] === "uploads" && pieces.length === 2 && method === "DELETE") return this.abortUpload(route, pieces[1]);
    if (pieces[0] === "uploads" && pieces[2] === "part-urls" && method === "POST") return this.partUrls(route, pieces[1]);
    if (pieces[0] === "uploads" && pieces[2] === "complete" && method === "POST") return this.completeUpload(route, pieces[1]);
    if (path === "/zone-configs" && method === "POST") return this.createZoneConfig(route);
    if (path === "/zone-configs" && method === "GET") {
      const limit = Number(url.searchParams.get("limit") ?? 50);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      return this.respond(route, 200, [...this.savedCameraConfigs.values()].slice(offset, offset + limit));
    }
    if (path === "/analyses" && method === "GET") {
      const status = url.searchParams.get("status");
      const limit = Number(url.searchParams.get("limit") ?? 50);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const sessions = [...this.sessions.values()].reverse()
        .filter(session => !status || session.status === status).slice(offset, offset + limit);
      return this.respond(route, 200, sessions.map(session => this.analysisPayload(session, session.status, null, session.status === "completed" ? 1 : 0)));
    }
    if (pieces[0] === "analyses" && pieces.length === 2 && method === "GET") return this.getAnalysis(route, pieces[1]);
    if (pieces[0] === "analyses" && pieces[2] === "start" && method === "POST") return this.startAnalysis(route, pieces[1]);
    if (pieces[0] === "analyses" && pieces[2] === "cancel" && method === "POST") return this.cancelAnalysis(route, pieces[1]);
    if (pieces[0] === "analyses" && pieces[2] === "preview-frame" && method === "GET") {
      this.previewCalls += 1;
      return this.respond(route, 200, { analysis_id: pieces[1], url: `${S3_ORIGIN}/preview/${pieces[1]}`,
        expires_at: new Date(Date.now() + 300_000).toISOString(),
        camera_quality: this.cameraQuality,
        zone_suggestions: { sampled_frames: 7, zones: this.options.noCrowd ? [] : [
          { zone_id: "auto-1", points: [[.1,.2],[.36,.15],[.44,.4],[.28,.44],[.08,.36]] },
          { zone_id: "auto-2", points: [[.56,.13],[.75,.17],[.86,.48],[.64,.43]] },
          { zone_id: "auto-3", points: [[.33,.58],[.57,.53],[.75,.88],[.25,.92]] },
        ] },
      });
    }
    if (pieces[0] === "analyses" && pieces[2] === "results" && method === "GET") return this.results(route, pieces[1]);
    if (pieces[0] === "analyses" && pieces[2] === "incident-reviews") {
      const session = this.sessionByAnalysis(pieces[1]);
      if (!session || session.status !== "completed") return this.notFound(route);
      const rows = this.makeWindows(session).filter(row =>
        (row.window as { index: number }).index === 0 &&
        ["MEDIUM", "HIGH", "CRITICAL"].includes((row.assessment as { level: string }).level));
      const key = (zone: unknown) => JSON.stringify([session.run_id, session.analysis_id, zone]);
      if (method === "GET") return this.respond(route, 200, rows.map(row =>
        this.reviews.get(key(row.zone_id)) ?? {
          run_id: session.run_id, zone_id: row.zone_id, window_index: 0,
          revision: 0, status: "open", note: "", updated_at: null,
        }));
      const body = request.postDataJSON();
      const id = key(body.zone_id);
      if (body.revision !== (this.reviews.get(id)?.revision ?? 0)) {
        return this.respond(route, 409, { message: "Review changed" });
      }
      const saved = { ...body, updated_at: new Date().toISOString(), revision: body.revision + 1 };
      this.reviews.set(id, saved);
      return this.respond(route, 200, saved);
    }
    if (pieces[0] === "analyses" && pieces[2] === "artifacts" && method === "GET") return this.artifactUrl(route, pieces[1], pieces[3]);
    if (pieces[0] === "analyses" && pieces.length === 2 && method === "DELETE") return this.deleteAnalysis(route, pieces[1]);

    return this.respond(route, 404, { code: "NOT_FOUND", message: "Resource not found." });
  }

  private async createUpload(route: Route): Promise<void> {
    const body = route.request().postDataJSON() as { display_name: string; size_bytes: number; content_type: string; authorization_attested: boolean };
    if (this.options.maxUploadSessions !== undefined && this.sessions.size >= this.options.maxUploadSessions) {
      return this.respond(route, 429, { code: "QUOTA_EXCEEDED", message: "Too many active upload sessions." });
    }
    if (!body.authorization_attested || body.size_bytes > 2 * 1024 * 1024 * 1024) {
      return this.respond(route, 413, { code: "UPLOAD_TOO_LARGE", message: "Video exceeds the configured upload size limit." });
    }
    this.nextId += 1;
    const upload_id = `up_app_${this.nextId}`;
    const analysis_id = `an_${this.nextId}`;
    const strategy = body.size_bytes >= PART_SIZE ? "multipart" : "single";
    const part_size = strategy === "single" ? body.size_bytes : PART_SIZE;
    const part_count = Math.ceil(body.size_bytes / part_size);
    const session: UploadSession = {
      upload_id,
      analysis_id,
      display_name: body.display_name,
      size_bytes: body.size_bytes,
      content_type: body.content_type,
      strategy,
      part_size,
      part_count,
      state: "created",
      parts: new Map(),
      signingCounts: new Map(),
      putCounts: new Map(),
      analysisCalls: 0,
      status: "awaiting_upload",
      zoneIds: [],
      activeMultipart: strategy === "multipart",
    };
    this.sessions.set(upload_id, session);
    if (session.activeMultipart) this.activeMultipart.add(upload_id);
    this.objectKeys.add(`uploads/${analysis_id}/source`);
    this.auditRows.push({ event: "upload.created", analysis_id, owner_id: "owner-a" });
    this.uploadCalls.set(body.display_name, (this.uploadCalls.get(body.display_name) ?? 0) + 1);
    return this.respond(route, 201, {
      upload_id,
      analysis_id,
      strategy,
      part_size,
      part_count,
      max_concurrency: 3,
      checksum_algorithm: "SHA256",
      expires_at: new Date(Date.now() + 86_400_000).toISOString(),
    });
  }

  private async getUpload(route: Route, uploadId: string): Promise<void> {
    const session = this.sessions.get(uploadId);
    if (!session) return this.notFound(route);
    return this.respond(route, 200, {
      upload_id: session.upload_id,
      analysis_id: session.analysis_id,
      state: session.state,
      strategy: session.strategy,
      part_size: session.part_size,
      part_count: session.part_count,
      expires_at: new Date(Date.now() + 86_400_000).toISOString(),
      parts: [...session.parts.values()].map(({ part_number, size_bytes, etag: partEtag, checksum_sha256 }) => ({
        part_number,
        size_bytes,
        etag: partEtag,
        checksum_sha256,
      })),
    });
  }

  private async partUrls(route: Route, uploadId: string): Promise<void> {
    const session = this.sessions.get(uploadId);
    if (!session || !["created", "uploading"].includes(session.state)) return this.notFound(route);
    const body = route.request().postDataJSON() as { parts: Array<{ part_number: number; size_bytes: number; checksum_sha256: string }> };
    const invalidPart = body.parts.find((part) => {
      if (!Number.isInteger(part.part_number) || part.part_number < 1 || part.part_number > session.part_count) return true;
      const expectedSize = session.strategy === "single"
        ? session.size_bytes
        : part.part_number === session.part_count
          ? session.size_bytes - session.part_size * (session.part_count - 1)
          : session.part_size;
      return part.size_bytes !== expectedSize;
    });
    if (invalidPart) return this.respond(route, 400, { code: "UPLOAD_PART_INVALID", message: "Part number or size is invalid for this upload." });
    const urls = body.parts.map((part) => {
      const count = (session.signingCounts.get(part.part_number) ?? 0) + 1;
      session.signingCounts.set(part.part_number, count);
      this.partUrlRequests.push(part.part_number);
      const expired = this.options.expireFirstUrlPart === part.part_number && count === 1;
      const signedUrl = `${S3_ORIGIN}/put/${uploadId}/${part.part_number}?lease=${count}${expired ? "&expired=1" : ""}`;
      this.signedUrls.push(signedUrl);
      return {
        part_number: part.part_number,
        url: signedUrl,
        expires_at: new Date(Date.now() + (expired ? 0 : 300_000)).toISOString(),
        required_headers: { "x-amz-checksum-sha256": part.checksum_sha256, ...(session.strategy === "single" ? { "content-type": session.content_type } : {}) },
      };
    });
    session.state = "uploading";
    return this.respond(route, 200, { parts: urls });
  }

  private async completeUpload(route: Route, uploadId: string): Promise<void> {
    const session = this.sessions.get(uploadId);
    if (!session) return this.notFound(route);
    if (session.state === "uploaded") {
      return this.respond(route, 200, { upload_id: uploadId, analysis_id: session.analysis_id, state: "uploaded", analysis_status: "validating" });
    }
    const body = route.request().postDataJSON() as { parts?: Array<{ part_number: number; etag: string; checksum_sha256: string }>; checksum_sha256?: string };
    const sortedParts = [...session.parts.values()].sort((a, b) => a.part_number - b.part_number);
    if (sortedParts.length !== session.part_count) return this.respond(route, 400, { code: "UPLOAD_PART_MISMATCH", message: "Uploaded parts do not match this session." });
    if (session.strategy === "single" && body.checksum_sha256 !== sortedParts[0]?.checksum_sha256) {
      return this.respond(route, 400, { code: "UPLOAD_PART_MISMATCH", message: "Uploaded file checksum does not match." });
    }
    if (session.strategy === "multipart") {
      const submitted = body.parts ?? [];
      const matches = submitted.length === sortedParts.length && submitted.every((part, index) =>
        part.part_number === sortedParts[index].part_number && part.etag === sortedParts[index].etag && part.checksum_sha256 === sortedParts[index].checksum_sha256
      );
      if (!matches) return this.respond(route, 400, { code: "UPLOAD_PART_MISMATCH", message: "Uploaded parts do not match this session." });
    }
    const sourceObject = Buffer.concat(sortedParts.map((part) => part.body));
    if (sourceObject.byteLength !== session.size_bytes) return this.respond(route, 400, { code: "UPLOAD_SIZE_MISMATCH", message: "Uploaded file size does not match." });
    session.state = "uploaded";
    session.status = "validating";
    session.analysisCalls = 0;
    session.activeMultipart = false;
    this.activeMultipart.delete(uploadId);
    this.objectKeys.add(`uploads/${session.analysis_id}/source`);
    this.auditRows.push({ event: "upload.completed", analysis_id: session.analysis_id, owner_id: "owner-a" });
    return this.respond(route, 200, { upload_id: uploadId, analysis_id: session.analysis_id, state: "uploaded", analysis_status: "validating" });
  }

  private async abortUpload(route: Route, uploadId: string): Promise<void> {
    const session = this.sessions.get(uploadId);
    if (!session) return this.notFound(route);
    session.state = "aborted";
    session.status = "cancelled";
    session.parts.clear();
    session.activeMultipart = false;
    this.activeMultipart.delete(uploadId);
    this.objectKeys.delete(`uploads/${session.analysis_id}/source`);
    this.auditRows.push({ event: "upload.aborted", analysis_id: session.analysis_id, owner_id: "owner-a" });
    return this.respond(route, 204);
  }

  private async createZoneConfig(route: Route): Promise<void> {
    const body = route.request().postDataJSON() as { zones: Array<{ zone_id: string }> };
    if (!body.zones?.length || new Set(body.zones.map((zone) => zone.zone_id)).size !== body.zones.length) {
      return this.respond(route, 422, { code: "ZONE_CONFIG_INVALID", message: "Zone configuration is invalid." });
    }
    const configId = `zc_${++this.nextId}`;
    this.zoneConfigs.set(configId, body.zones);
    const config = {
      ...body,
      id: configId,
      version: 1,
      sha256: "config-sha256",
      created_at: new Date().toISOString(),
    };
    this.savedCameraConfigs.set(configId, config);
    return this.respond(route, 201, config);
  }

  private async getAnalysis(route: Route, analysisId: string): Promise<void> {
    if (this.options.analysisUnavailable) return this.respond(route, 503, { code: "UNAVAILABLE" });
    const session = this.sessionByAnalysis(analysisId);
    if (!session) return this.notFound(route);
    session.analysisCalls += 1;
    let status = session.status;
    let stage: string | null = null;
    let progress = 0;
    const validationError = this.validationErrorFor(session);
    if (session.status === "validating" && session.analysisCalls >= 2 && validationError) {
      status = "failed";
      session.status = "failed";
      session.errorCode = validationError;
      this.objectKeys.delete(`uploads/${session.analysis_id}/source`);
      this.auditRows.push({ event: "upload.rejected", analysis_id: session.analysis_id, owner_id: "owner-a" });
    } else if (session.status === "validating" && this.options.holdAt === "validating") {
      stage = "probe";
    } else if (session.status === "validating" && session.analysisCalls >= 2) {
      status = "ready";
      session.status = "ready";
    } else if (session.status === "queued") {
      if (this.options.holdAt === "queued" || session.analysisCalls <= 1) {
        status = "queued";
        stage = "download";
        progress = 0.1;
      } else if (session.analysisCalls === 2) {
        status = "processing";
        session.status = "processing";
        stage = "render";
        progress = 0.64;
      } else {
        status = this.options.failAnalysis ? "failed" : "completed";
        session.status = status;
        stage = status === "completed" ? "register" : null;
        progress = status === "completed" ? 1 : 0;
      }
    } else if (session.status === "processing") {
      if (this.options.holdAt === "processing") {
        status = "processing";
        stage = "render";
        progress = 0.64;
      } else {
        status = this.options.failAnalysis ? "failed" : "completed";
        session.status = status;
        stage = status === "completed" ? "register" : null;
        progress = status === "completed" ? 1 : 0;
      }
    }
    this.statusObservations.push({ analysis_id: analysisId, status });
    const payload = this.analysisPayload(session, status, stage, progress);
    if (this.options.updateAgeMs) payload.updated_at = new Date(Date.now() - this.options.updateAgeMs).toISOString();
    return this.respond(route, 200, payload);
  }

  private analysisPayload(session: UploadSession, status: string, stage: string | null, progress: number) {
    return {
      schema_version: "analysis_status.v1",
      analysis_id: session.analysis_id,
      status,
      stage,
      progress,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      source: { display_name: session.display_name, size_bytes: session.size_bytes, duration_s: this.durationFor(session), fps: 10, width: 320, height: 240, codec: "h264", frame_count: this.frameCountFor(session) },
      zone_config: session.configId ? { id: session.configId, version: 1, sha256: "config-sha256" } : null,
      error: status === "failed" ? { code: session.errorCode ?? this.options.failureCode ?? "PROCESSING_FAILED", message: "The fixture analysis failed safely." } : null,
    };
  }

  private async startAnalysis(route: Route, analysisId: string): Promise<void> {
    const session = this.sessionByAnalysis(analysisId);
    if (!session) return this.notFound(route);
    if (session.status !== "ready") return this.respond(route, 409, { code: "INVALID_STATE", message: "Analysis is not ready." });
    const body = route.request().postDataJSON() as { zone_config_id: string };
    const zones = this.zoneConfigs.get(body.zone_config_id);
    if (!zones) return this.respond(route, 404, { code: "NOT_FOUND", message: "Zone config not found." });
    session.configId = body.zone_config_id;
    session.zoneIds = zones.map((zone) => zone.zone_id);
    session.status = "queued";
    session.analysisCalls = 0;
    session.run_id = `${analysisId}-run-1`;
    this.auditRows.push({ event: "analysis.started", analysis_id: analysisId, owner_id: "owner-a" });
    return this.respond(route, 200, {
      schema_version: "analysis_status.v1",
      analysis_id: analysisId,
      status: "queued",
      stage: "download",
      progress: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      source: { display_name: session.display_name, size_bytes: session.size_bytes },
      zone_config: { id: session.configId, version: 1, sha256: "config-sha256" },
      error: null,
    });
  }

  private async cancelAnalysis(route: Route, analysisId: string): Promise<void> {
    const session = this.sessionByAnalysis(analysisId);
    if (!session) return this.notFound(route);
    session.status = "cancelled";
    this.auditRows.push({ event: "analysis.cancelled", analysis_id: analysisId, owner_id: "owner-a" });
    return this.respond(route, 200, { analysis_id: analysisId, status: "cancelled", stage: null, progress: 0, created_at: new Date().toISOString(), updated_at: new Date().toISOString(), source: null, zone_config: null, error: null });
  }

  private async results(route: Route, analysisId: string): Promise<void> {
    const session = this.sessionByAnalysis(analysisId);
    if (!session || session.status !== "completed") return this.notFound(route);
    const windows = this.makeWindows(session);
    const result = {
      schema_version: "results.v1",
      incident_clip_count: this.options.incidentClipCount,
      analysis_id: analysisId,
      run_id: session.run_id,
      source: { display_name: session.display_name, size_bytes: session.size_bytes, duration_s: this.durationFor(session), fps: 10, width: 320, height: 240, codec: "h264", frame_count: 30 },
      zone_config: { id: session.configId, version: 1, sha256: "config-sha256" },
      feature_schema: { id: "zone_window_features", version: "1.0.0", columns: ["people_count_avg", "image_density_proxy_per_10000_px", "mean_speed_px_per_s"], units: {} },
      models: this.options.unknownRisk ? [] : [
        { model_id: "fake-venue-risk", model_version: "1.0.0", task: "venue_risk", label_space: "venue_risk_v1", class_labels: ["LOW", "MEDIUM", "HIGH"], feature_schema: { id: "zone_window_features", version: "1.0.0", columns: ["people_count_avg"], units: {} }, sequence_length: 1, sampling: { unit: "window", step: 1 }, scope: "zone", eligible_for_severity: true, validation_status: "DEMONSTRATION" },
        { model_id: "fake-binary-anomaly", model_version: "1.0.0", task: "anomaly_detection", label_space: "ucsd_binary_anomaly", class_labels: ["Normal", "Anomalous"], feature_schema: { id: "ucsd_flow_features", version: "1.0.0", columns: ["flow"], units: {} }, sequence_length: 20, sampling: { unit: "frame", step: 5 }, scope: "zone", eligible_for_severity: false, validation_status: "EXPERIMENTAL" },
      ],
      policy: { id: this.options.unknownRisk ? "crowdguard-default" : "fixture-demo", version: "1.0.0", assessment_status: this.options.unknownRisk ? "EXPERIMENTAL" : "DEMONSTRATION", sha256: "policy-sha256" },
      windows,
      next_cursor: null,
    };
    return this.respond(route, 200, result);
  }

  private makeWindows(session: UploadSession): Array<Record<string, unknown>> {
    const zoneIds = session.zoneIds.length ? session.zoneIds : ["ZoneA"];
    const shortClip = session.display_name.toLowerCase().includes("short");
    const emptyScene = session.display_name.toLowerCase().includes("empty_scene");
    const levels: Record<string, string> = { ZoneA: "HIGH", ZoneB: "LOW", ZoneC: "MEDIUM", entry: "HIGH", stage: "LOW" };
    return zoneIds.flatMap((zoneId) => (shortClip ? [0] : [0, 1, 2]).map((index) => {
      const level = this.options.unknownRisk || shortClip ? "INSUFFICIENT_DATA" : levels[zoneId] ?? "MEDIUM";
      const capacity = this.options.capacityExample ? 7 : undefined;
      const warnings = shortClip ? ["WARMUP_INCOMPLETE"] : emptyScene ? ["NO_DETECTIONS"] : [];
      return {
        analysis_id: session.analysis_id,
        run_id: session.run_id,
        camera_id: "cam-1",
        zone_id: zoneId,
        window: { index, start_s: index, end_s: index + 1 },
        capacity_outlook: !capacity ? undefined : { version: "capacity.v1", ...(index === 1 && zoneId === "ZoneA"
          ? { state: "approaching", eta_s: 1, rising_pairs: 6, rate_per_s: 1, horizon_s: 3 }
          : { state: index === 2 ? "at_limit" : "warming_up" }) },
        features: { schema_id: "zone_window_features", schema_version: "1.0.0", values: { configured_capacity: capacity, people_count_avg: emptyScene ? 0 : index + 4, people_count_end: emptyScene ? 0 : index + 5, image_density_proxy_per_10000_px: emptyScene ? 0 : 1.25, mean_speed_px_per_s: emptyScene ? 0 : 12.5 }, units: {} },
        data_quality: { state: shortClip ? "INSUFFICIENT" : "OK", warnings, frames_expected: shortClip ? 10 : 10, frames_decoded: shortClip ? 8 : 10 },
        rule_signals: [],
        model_evidence: this.options.unknownRisk || shortClip ? [] : [
          { evidence_id: `ev-${zoneId}-${index}`, model_id: "fake-venue-risk", model_version: "1.0.0", label_space: "venue_risk_v1", class_labels: ["LOW", "MEDIUM", "HIGH"], camera_id: "cam-1", zone_id: zoneId, window: { index, start_s: index, end_s: index + 1 }, inference_status: "OK", probabilities: { [level]: 0.91 }, data_quality: { state: "OK" }, calibration_status: "DEMONSTRATION", validation_status: "DEMONSTRATION", reason: null },
          { evidence_id: `exp-${zoneId}-${index}`, model_id: "fake-binary-anomaly", model_version: "1.0.0", label_space: "ucsd_binary_anomaly", class_labels: ["Normal", "Anomalous"], camera_id: "cam-1", zone_id: zoneId, window: { index, start_s: index, end_s: index + 1 }, inference_status: "OK", probabilities: { Normal: 0.72, Anomalous: 0.28 }, data_quality: { state: "OK" }, calibration_status: "EXPERIMENTAL", validation_status: "EXPERIMENTAL", reason: "Experimental anomaly only" },
        ],
        assessment: {
          level,
          assessment_status: this.options.unknownRisk ? "EXPERIMENTAL" : "DEMONSTRATION",
          reason_codes: shortClip ? ["WARMUP_INCOMPLETE"] : this.options.unknownRisk ? ["NO_ELIGIBLE_SEVERITY_EVIDENCE", "POLICY_THRESHOLDS_UNCONFIGURED"] : ["POLICY_RULE_MATCHED"],
          policy: { id: this.options.unknownRisk ? "crowdguard-default" : "fixture-demo", version: "1.0.0" },
          evidence_refs: [],
        },
      };
    }));
  }

  private async artifactUrl(route: Route, analysisId: string, artifactName: string): Promise<void> {
    const names = new Set(["results.json", "features.csv", "zone_risk.csv", "overlay_manifest.json", "annotated.mp4", "manifest.json"]);
    if (this.options.incidentClipCount) names.add("incident_clips.zip");
    const session = this.sessionByAnalysis(analysisId);
    if (!session || !names.has(artifactName)) return this.notFound(route);
    const key = `${analysisId}:${artifactName}`;
    const count = (this.artifactRequests.get(key) ?? 0) + 1;
    this.artifactRequests.set(key, count);
    const expired = this.options.firstArtifactExpires === artifactName && count === 1;
    const url = `${S3_ORIGIN}/artifact/${analysisId}/${encodeURIComponent(artifactName)}?lease=${count}${expired ? "&expired=1" : ""}`;
    this.signedUrls.push(url);
    this.auditRows.push({ event: "artifact.link_issued", analysis_id: analysisId, owner_id: "owner-a" });
    return this.respond(route, 200, { name: artifactName, url, expires_at: new Date(Date.now() + (expired ? 0 : 300_000)).toISOString() });
  }

  private async storageRoute(route: Route): Promise<void> {
    const request = route.request();
    const url = new URL(request.url());
    const parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
    if (request.method() === "OPTIONS") return route.fulfill({ status: 204, headers: this.s3Cors() });
    if (parts[0] === "put" && request.method() === "PUT") return this.putPart(route, parts[1], Number(parts[2]), url);
    if (parts[0] === "preview" && request.method() === "GET") {
      const preview = await readFile(`${this.fixtureDir}/preview.png`);
      return route.fulfill({ status: 200, body: preview, headers: { ...this.s3Cors(), "content-type": "image/png", "cache-control": "no-store" } });
    }
    if (parts[0] === "artifact" && request.method() === "GET") return this.getArtifact(route, parts[1], decodeURIComponent(parts[2] ?? ""), url);
    return route.fulfill({ status: 404, body: "Not found", headers: this.s3Cors() });
  }

  private async putPart(route: Route, uploadId: string, partNumber: number, url: URL): Promise<void> {
    const session = this.sessions.get(uploadId);
    if (!session) return route.fulfill({ status: 404, body: "Not found", headers: this.s3Cors() });
    if (url.searchParams.get("expired") === "1") return route.fulfill({ status: 403, body: "Expired", headers: this.s3Cors() });
    const attempts = (session.putCounts.get(partNumber) ?? 0) + 1;
    session.putCounts.set(partNumber, attempts);
    this.putAttempts.set(partNumber, (this.putAttempts.get(partNumber) ?? 0) + 1);
    if (this.options.failAllPutsPart === partNumber || (this.options.failFirstPutPart === partNumber && attempts === 1)) {
      return route.fulfill({ status: 503, body: "Temporary storage failure", headers: this.s3Cors() });
    }
    if (this.options.checksumMismatchFirstPutPart === partNumber && attempts === 1) {
      return route.fulfill({ status: 400, body: "Checksum mismatch", headers: this.s3Cors() });
    }
    this.activePuts += 1;
    this.peakPuts = Math.max(this.peakPuts, this.activePuts);
    try {
      if (this.options.blockPart === partNumber && attempts === 1) {
        this.blockedPartStarted?.();
        await new Promise<void>((resolve) => { this.releaseBlockedPart = resolve; });
        if (this.discardBlockedPut || session.state === "aborted") {
          this.discardBlockedPut = false;
          await route.abort("aborted");
          return;
        }
      } else {
        await new Promise((resolve) => setTimeout(resolve, 18));
      }
      if (session.state === "aborted") {
        await route.abort("aborted");
        return;
      }
      const body = route.request().postDataBuffer() ?? Buffer.alloc(0);
      const checksum = route.request().headers()["x-amz-checksum-sha256"];
      const actual = sha256(body);
      if (checksum !== actual) {
        return route.fulfill({ status: 400, body: "Checksum mismatch", headers: this.s3Cors() });
      }
      const part: UploadedPart = { part_number: partNumber, size_bytes: body.byteLength, etag: etag(partNumber), checksum_sha256: checksum, body };
      session.parts.set(partNumber, part);
      this.successfulPartPuts.set(partNumber, (this.successfulPartPuts.get(partNumber) ?? 0) + 1);
      return route.fulfill({ status: 200, body: "", headers: { ...this.s3Cors(), ETag: part.etag } });
    } catch {
      return;
    } finally {
      this.activePuts = Math.max(0, this.activePuts - 1);
    }
  }

  private async getArtifact(route: Route, analysisId: string, name: string, url: URL): Promise<void> {
    if (url.searchParams.get("expired") === "1") return route.fulfill({ status: 403, body: "Expired", headers: this.s3Cors() });
    if (name === "annotated.mp4") {
      const video = await readFile(`${this.fixtureDir}/tiny.mp4`);
      const rangeHeader = route.request().headers().range;
      if (rangeHeader) {
        const match = /^bytes=(\d+)-(\d*)$/.exec(rangeHeader);
        if (match) {
          const start = Number(match[1]);
          const end = Math.min(match[2] ? Number(match[2]) : video.length - 1, video.length - 1);
          return route.fulfill({ status: 206, body: video.subarray(start, end + 1), headers: { ...this.s3Cors(), "content-type": "video/mp4", "content-range": `bytes ${start}-${end}/${video.length}`, "accept-ranges": "bytes", "content-length": String(end - start + 1), "content-disposition": dispositionFor(route, analysisId, name) } });
        }
      }
      return route.fulfill({ status: 200, body: video, headers: { ...this.s3Cors(), "content-type": "video/mp4", "content-length": String(video.length), "accept-ranges": "bytes", "content-disposition": dispositionFor(route, analysisId, name) } });
    }
    const body = Buffer.from(`${name}\nanalysis=${analysisId}\n`);
    return route.fulfill({ status: 200, body, headers: { ...this.s3Cors(), "content-type": contentType(name), "content-disposition": `attachment; filename="crowdguard-${basename(analysisId)}-${name}"` } });
  }

  private sessionByAnalysis(analysisId: string): UploadSession | undefined {
    return [...this.sessions.values()].find((session) => session.analysis_id === analysisId);
  }

  private durationFor(session: UploadSession): number {
    if (session.display_name.toLowerCase().includes("long")) return 12;
    if (session.display_name.toLowerCase().includes("short")) return 0.8;
    return 3;
  }

  private frameCountFor(session: UploadSession): number {
    return session.display_name.toLowerCase().includes("short") ? 8 : 30;
  }

  private validationErrorFor(session: UploadSession): string | undefined {
    const name = session.display_name.toLowerCase();
    if (name.includes("corrupt")) return "UPLOAD_REJECTED_CORRUPT";
    if (name.includes("text_as")) return "UPLOAD_REJECTED_FORMAT";
    if (name.includes("long")) return "UPLOAD_REJECTED_DURATION";
    return undefined;
  }

  private async deleteAnalysis(route: Route, analysisId: string): Promise<void> {
    const session = this.sessionByAnalysis(analysisId);
    if (!session) return this.notFound(route);
    session.status = "deleted";
    for (const key of [...this.objectKeys]) {
      if (key.startsWith(`uploads/${analysisId}/`) || key.startsWith(`analyses/${analysisId}/`)) this.objectKeys.delete(key);
    }
    this.auditRows.push({ event: "analysis.deleted", analysis_id: analysisId, owner_id: "owner-a" });
    return this.respond(route, 204);
  }

  private async respond(route: Route, status: number, payload?: unknown, extraHeaders: Record<string, string> = {}): Promise<void> {
    const headers = { ...this.apiCors(), ...extraHeaders };
    if (status === 204) return route.fulfill({ status, headers });
    return route.fulfill({ status, headers: { ...headers, "content-type": "application/json" }, body: JSON.stringify(payload) });
  }

  private async notFound(route: Route): Promise<void> {
    return this.respond(route, 404, { code: "NOT_FOUND", message: "Resource not found." });
  }

  private apiCors(): Record<string, string> {
    return {
      "access-control-allow-origin": APP_ORIGIN,
      "access-control-allow-methods": "GET,POST,DELETE,OPTIONS",
      "access-control-allow-headers": "content-type,idempotency-key,x-owner-id",
      "access-control-expose-headers": "etag",
    };
  }

  private s3Cors(): Record<string, string> {
    return {
      "access-control-allow-origin": APP_ORIGIN,
      "access-control-allow-methods": "GET,PUT,HEAD,OPTIONS",
      "access-control-allow-headers": "content-type,x-amz-checksum-sha256",
      "access-control-expose-headers": "ETag",
      "access-control-max-age": "60",
    };
  }
}

function dispositionFor(route: Route, analysisId: string, name: string): string {
  const mode = route.request().resourceType() === "media" ? "inline" : "attachment";
  return `${mode}; filename="crowdguard-${basename(analysisId)}-${name}"`;
}

function contentType(name: string): string {
  if (name.endsWith(".csv")) return "text/csv";
  if (name.endsWith(".mp4")) return "video/mp4";
  return "application/json";
}
