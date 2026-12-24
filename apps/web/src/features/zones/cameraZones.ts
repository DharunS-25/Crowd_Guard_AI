import type { PreviewFrameLink, ZoneConfigCreate, ZoneConfigResponse } from "../../api";

type CameraReference = NonNullable<ZoneConfigCreate["camera_reference"]>;
type CameraQuality = PreviewFrameLink["camera_quality"];

export function currentCameraReference(quality: CameraQuality): CameraReference | null {
  if (!quality || !quality.sampled_frames || quality.flags.length || !quality.fingerprint ||
      !/^[0-9a-f]{64}$/.test(quality.fingerprint) || quality.width < 1 || quality.height < 1) return null;
  return { fingerprint: quality.fingerprint, width: quality.width, height: quality.height };
}

export function sameCameraView(saved: CameraReference, current: CameraReference) {
  if (saved.width !== current.width || saved.height !== current.height ||
      !/^[0-9a-f]{64}$/.test(saved.fingerprint)) return false;
  let difference = 0;
  const bitsPerNibble = [0, 1, 1, 2, 1, 2, 2, 3, 1, 2, 2, 3, 2, 3, 3, 4];
  for (let index = 0; index < current.fingerprint.length; index += 1) {
    difference += bitsPerNibble[parseInt(saved.fingerprint[index], 16) ^ parseInt(current.fingerprint[index], 16)];
  }
  return difference <= 64;
}

export function latestCameraMaps(configs: ZoneConfigResponse[]) {
  const cameras = new Map<string, ZoneConfigResponse>();
  for (const config of configs) {
    if (!config.camera_reference || !config.camera_id) continue;
    const previous = cameras.get(config.camera_id);
    if (!previous || Date.parse(config.created_at) >= Date.parse(previous.created_at)) {
      cameras.set(config.camera_id, config);
    }
  }
  return cameras;
}

export function cameraMapIssue(quality: CameraQuality, saved?: ZoneConfigResponse) {
  const current = currentCameraReference(quality);
  if (!current) return "A clear, stable camera check is required to save or reuse a camera map.";
  if (saved?.camera_reference && !sameCameraView(saved.camera_reference, current)) {
    return "Possible camera view change since this map was saved. Draw zones for this recording. Use a new camera ID to save a map for this view.";
  }
  return "";
}
