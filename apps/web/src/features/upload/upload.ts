import type { components } from "../../../../../packages/api-client/src/generated";
import { putBlob } from "./putBlob";

type Schemas = components["schemas"];
export type CreateUploadRequest = Schemas["CreateUploadRequest"];
export type CreateUploadResponse = Schemas["CreateUploadResponse"];
export type UploadSessionResponse = Schemas["UploadSessionResponse"];
export type PartUrlRequestItem = Schemas["PartUrlRequestItem"];
export type PartUrlsResponse = Schemas["PartUrlsResponse"];
export type CompleteUploadRequest = Schemas["CompleteUploadRequest"];
export type CompleteUploadResponse = Schemas["CompleteUploadResponse"];

export interface UploadApi {
  createUpload(body: CreateUploadRequest, idempotencyKey: string): Promise<CreateUploadResponse>;
  getUpload(uploadId: string): Promise<UploadSessionResponse>;
  getPartUrls(uploadId: string, parts: PartUrlRequestItem[]): Promise<PartUrlsResponse>;
  completeUpload(
    uploadId: string,
    body: CompleteUploadRequest,
    idempotencyKey: string,
  ): Promise<CompleteUploadResponse>;
  abortUpload(uploadId: string): Promise<void>;
}

export interface UploadSessionRef {
  upload_id: string;
  analysis_id: string;
}

export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface UploadProgress {
  bytesUploaded: number;
  totalBytes: number;
  completedParts: number;
  totalParts: number;
  waitingPart?: number;
  retryingPart?: number;
}

export interface UploadVideoOptions {
  file: File;
  api: UploadApi;
  storage: KeyValueStorage;
  resume?: UploadSessionRef;
  fetcher?: typeof fetch;
  hashBlob?: (blob: Blob) => Promise<string>;
  sleep?: (milliseconds: number) => Promise<void>;
  random?: () => number;
  signal?: AbortSignal;
  onSession?: (reference: UploadSessionRef) => void;
  onProgress?: (progress: UploadProgress) => void;
}

const UPLOAD_STORAGE_KEY = "crowdguard:active-upload";
const ANALYSIS_STORAGE_KEY = "crowdguard:active-analysis";
const MAX_PART_ATTEMPTS = 4;
const BASE_RETRY_DELAY_MS = 250;

export function readUploadRef(storage: KeyValueStorage): UploadSessionRef | null {
  const value = storage.getItem(UPLOAD_STORAGE_KEY);
  if (!value) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    if (
      typeof parsed === "object" && parsed !== null &&
      "upload_id" in parsed && typeof parsed.upload_id === "string" &&
      "analysis_id" in parsed && typeof parsed.analysis_id === "string"
    ) {
      return { upload_id: parsed.upload_id, analysis_id: parsed.analysis_id };
    }
  } catch {
    // A stale or malformed application session is safe to discard.
  }
  storage.removeItem(UPLOAD_STORAGE_KEY);
  return null;
}

export async function uploadVideo(options: UploadVideoOptions): Promise<CompleteUploadResponse> {
  const {
    file,
    api,
    storage,
    resume,
    fetcher,
    hashBlob = sha256Base64,
    sleep = defaultSleep,
    random = Math.random,
    signal,
    onProgress,
  } = options;

  assertVideoType(file);
  throwIfAborted(signal);

  let reference = resume;
  let session: UploadSessionResponse | undefined;
  let maxConcurrency = 3;
  if (reference) {
    const savedSession = await api.getUpload(reference.upload_id);
    if (savedSession.analysis_id !== reference.analysis_id) {
      throw new Error("This upload session no longer matches the selected analysis.");
    }
    if (["aborted", "expired", "failed"].includes(savedSession.state)) {
      // A terminal session can never accept another part. Drop the stale local
      // reference so this attempt creates a new session for the selected file.
      storage.removeItem(UPLOAD_STORAGE_KEY);
      reference = undefined;
    } else {
      session = savedSession;
    }
  }
  if (!reference) {
    const created = await api.createUpload(
      {
        display_name: file.name,
        size_bytes: file.size,
        content_type: contentTypeFor(file),
        authorization_attested: true,
      },
      createIdempotencyKey(),
    );
    maxConcurrency = created.max_concurrency;
    reference = { upload_id: created.upload_id, analysis_id: created.analysis_id };
    session = {
      upload_id: created.upload_id,
      analysis_id: created.analysis_id,
      state: "created",
      strategy: created.strategy,
      part_size: created.part_size,
      part_count: created.part_count,
      expires_at: created.expires_at,
      parts: [],
    };
  }
  if (!session) throw new Error("Could not prepare an upload session.");

  storage.setItem(UPLOAD_STORAGE_KEY, JSON.stringify(reference));
  storage.setItem(ANALYSIS_STORAGE_KEY, reference.analysis_id);
  options.onSession?.(reference);
  if (session.state === "uploaded") {
    const result = await api.completeUpload(session.upload_id, {}, createIdempotencyKey());
    storage.removeItem(UPLOAD_STORAGE_KEY);
    storage.setItem(ANALYSIS_STORAGE_KEY, result.analysis_id);
    return result;
  }
  validateFileAgainstSession(file, session);

  const savedParts = new Map<number, Schemas["CompletedPart"]>();
  let savedBytes = 0;
  // Hash every server-reported part before starting any new PUT. A different
  // file must not add bytes to an existing multipart session.
  for (const part of session.parts ?? []) {
    throwIfAborted(signal);
    const expectedSize = getPartSize(file, session.part_size, part.part_number);
    if (part.part_number > session.part_count || part.size_bytes !== expectedSize || !part.checksum_sha256) {
      throw new Error("This session cannot be resumed safely with the selected file. Start a new upload.");
    }
    const checksum = await hashBlob(file.slice((part.part_number - 1) * session.part_size, part.part_number * session.part_size));
    if (checksum !== part.checksum_sha256) {
      throw new Error("The selected file is different from the file already in this upload session.");
    }
    savedParts.set(part.part_number, {
      part_number: part.part_number,
      etag: part.etag,
      checksum_sha256: checksum,
    });
    savedBytes += part.size_bytes;
  }

  const partsToUpload = Array.from({ length: session.part_count }, (_, index) => index + 1)
    .filter((partNumber) => !savedParts.has(partNumber));
  const internalController = new AbortController();
  const forwardAbort = () => internalController.abort();
  if (signal?.aborted) internalController.abort();
  else signal?.addEventListener("abort", forwardAbort, { once: true });

  const completed = new Map(savedParts);
  // Each attempt reports cumulative bytes for its own part. Only an ETag
  // moves bytes into the confirmed total. Retrying replaces the old attempt.
  const inFlight = new Map<number, number>();
  const waiting = new Set<number>();
  const retrying = new Set<number>();
  const report = () => {
    if (internalController.signal.aborted) return;
    let bytesUploaded = savedBytes;
    for (const bytes of inFlight.values()) bytesUploaded += bytes;
    onProgress?.({
      bytesUploaded, totalBytes: file.size, completedParts: completed.size,
      totalParts: session.part_count, waitingPart: waiting.values().next().value,
      retryingPart: retrying.values().next().value,
    });
  };
  report();
  let nextIndex = 0;
  const concurrency = session.strategy === "single" ? 1 : Math.max(1, Math.min(50, maxConcurrency));
  const uploadWorker = async () => {
    while (true) {
      throwIfAborted(internalController.signal);
      const index = nextIndex;
      nextIndex += 1;
      if (index >= partsToUpload.length) return;
      const partNumber = partsToUpload[index];
      const sizeBytes = getPartSize(file, session.part_size, partNumber);
      const blob = file.slice((partNumber - 1) * session.part_size, partNumber * session.part_size);
      const part = await putPartWithRetry({
        api,
        uploadId: session.upload_id,
        partNumber,
        blob,
        sizeBytes,
        fetcher,
        hashBlob,
        sleep,
        random,
        signal: internalController.signal,
        onBytes: (bytes) => {
          waiting.delete(partNumber);
          retrying.delete(partNumber);
          inFlight.set(partNumber, bytes);
          report();
        },
        onWaiting: () => {
          waiting.add(partNumber);
          report();
        },
        onRetry: () => {
          waiting.delete(partNumber);
          retrying.add(partNumber);
          inFlight.delete(partNumber);
          report();
        },
      });
      inFlight.delete(partNumber);
      waiting.delete(partNumber);
      retrying.delete(partNumber);
      completed.set(partNumber, part);
      savedBytes += sizeBytes;
      report();
    }
  };

  try {
    await Promise.all(Array.from({ length: Math.min(concurrency, partsToUpload.length) }, uploadWorker));
    throwIfAborted(signal);
  } catch (error) {
    internalController.abort();
    throw error;
  } finally {
    signal?.removeEventListener("abort", forwardAbort);
  }

  const sortedParts = Array.from(completed.values()).sort((left, right) => left.part_number - right.part_number);
  const completeRequest: CompleteUploadRequest = session.strategy === "single"
    ? { checksum_sha256: sortedParts[0]?.checksum_sha256 }
    : { parts: sortedParts };
  const result = await api.completeUpload(session.upload_id, completeRequest, createIdempotencyKey());
  storage.removeItem(UPLOAD_STORAGE_KEY);
  storage.setItem(ANALYSIS_STORAGE_KEY, result.analysis_id);
  return result;
}

export async function cancelUpload(
  api: UploadApi,
  reference: UploadSessionRef,
  controller: AbortController,
  storage: KeyValueStorage,
): Promise<void> {
  controller.abort();
  await api.abortUpload(reference.upload_id);
  const saved = readUploadRef(storage);
  if (!saved || saved.upload_id === reference.upload_id) storage.removeItem(UPLOAD_STORAGE_KEY);
}

async function putPartWithRetry(options: {
  api: UploadApi;
  uploadId: string;
  partNumber: number;
  blob: Blob;
  sizeBytes: number;
  fetcher?: typeof fetch;
  onBytes: (bytes: number) => void;
  onWaiting: () => void;
  onRetry: () => void;
  hashBlob: (blob: Blob) => Promise<string>;
  sleep: (milliseconds: number) => Promise<void>;
  random: () => number;
  signal: AbortSignal;
}): Promise<Schemas["CompletedPart"]> {
  let retriedChecksumFailure = false;
  for (let attempt = 0; attempt < MAX_PART_ATTEMPTS; attempt += 1) {
    throwIfAborted(options.signal);
    if (attempt > 0) options.onRetry();
    const checksum = await options.hashBlob(options.blob);
    throwIfAborted(options.signal);
    const signedResponse = await options.api.getPartUrls(options.uploadId, [{
      part_number: options.partNumber,
      size_bytes: options.sizeBytes,
      checksum_sha256: checksum,
    }]);
    const signed = signedResponse.parts.find((part) => part.part_number === options.partNumber);
    if (!signed) throw new Error(`Could not prepare upload part ${options.partNumber}.`);

    throwIfAborted(options.signal);
    let response;
    try {
      response = await putBlob({
        url: signed.url,
        headers: signed.required_headers ?? {},
        body: options.blob,
        signal: options.signal,
        fetcher: options.fetcher,
        onBytes: options.onBytes,
        onWaiting: options.onWaiting,
      });
    } catch (error) {
      if (options.signal.aborted) throw error;
      if (attempt + 1 >= MAX_PART_ATTEMPTS) {
        throw new Error(`Part ${options.partNumber} could not upload after retries. Check the connection and resume.`);
      }
      await retryDelay(attempt, options.sleep, options.random);
      continue;
    }

    if (response.status >= 200 && response.status < 300) {
      const etag = response.etag;
      if (!etag) throw new Error("S3 did not expose the uploaded part ETag. Check the bucket CORS configuration.");
      return { part_number: options.partNumber, etag, checksum_sha256: checksum };
    }
    if (response.status === 403) {
      if (attempt + 1 >= MAX_PART_ATTEMPTS) throw new Error(`Upload URL for part ${options.partNumber} expired repeatedly.`);
      continue; // Request a new URL for this part only.
    }
    if (response.status === 400 && !retriedChecksumFailure) {
      retriedChecksumFailure = true;
      continue; // Re-read and re-hash the immutable file slice on the next attempt.
    }
    if ((response.status >= 500 || response.status === 429) && attempt + 1 < MAX_PART_ATTEMPTS) {
      await retryDelay(attempt, options.sleep, options.random);
      continue;
    }
    throw new Error(`Upload part ${options.partNumber} was rejected (HTTP ${response.status}).`);
  }
  throw new Error(`Part ${options.partNumber} could not upload. Resume the session and try again.`);
}

function validateFileAgainstSession(file: File, session: UploadSessionResponse): void {
  if (session.state === "aborted" || session.state === "expired" || session.state === "failed") {
    throw new Error("This upload session is no longer active. Start a new upload.");
  }
  if (session.strategy === "single") {
    if (session.part_count !== 1 || session.part_size !== file.size) {
      throw new Error("The selected file does not match this upload session.");
    }
    return;
  }
  const expectedCount = Math.ceil(file.size / session.part_size);
  if (expectedCount !== session.part_count) {
    throw new Error("The selected file does not match this upload session.");
  }
}

function getPartSize(file: File, partSize: number, partNumber: number): number {
  const start = (partNumber - 1) * partSize;
  return Math.max(0, Math.min(partSize, file.size - start));
}

function assertVideoType(file: File): void {
  if (!file.size) throw new Error("Choose a video file that is not empty.");
  contentTypeFor(file);
}

function contentTypeFor(file: File): string {
  const extensionType = file.name.toLowerCase().endsWith(".mp4")
    ? "video/mp4"
    : file.name.toLowerCase().endsWith(".mov")
      ? "video/quicktime"
      : file.name.toLowerCase().endsWith(".avi")
        ? "video/x-msvideo"
        : undefined;
  const type = extensionType ?? file.type;
  if (!["video/mp4", "video/quicktime", "video/x-msvideo"].includes(type)) {
    throw new Error("Choose an MP4, MOV or AVI video.");
  }
  return type;
}

async function sha256Base64(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer()));
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function createIdempotencyKey(): string {
  return crypto.randomUUID();
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException("Upload cancelled", "AbortError");
}

function retryDelay(attempt: number, sleep: (milliseconds: number) => Promise<void>, random: () => number): Promise<void> {
  const backoff = BASE_RETRY_DELAY_MS * 2 ** attempt;
  return sleep(backoff + random() * BASE_RETRY_DELAY_MS);
}

function defaultSleep(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}
