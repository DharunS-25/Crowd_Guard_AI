# CrowdGuard web app

React and Vite operator UI for the single-video MVP. The browser sends video bytes directly to private S3 through the API-issued, short-lived part links. API base URLs, upload IDs and analysis IDs may be retained in the current browser session; presigned URLs are only held in memory.

## Local development

1. Copy `.env.example` to `.env.local` and set `VITE_API_BASE_URL` to the FastAPI origin. `VITE_OWNER_ID` is optional and is only checked against the configured trusted-network operator.
2. Start the API, storage-compatible endpoint and worker using the repository's local setup.
3. Run `npm ci --prefix apps/web`, then `npm run dev --prefix apps/web`.
4. Configure API and S3 CORS for the exact app origin. S3 must expose the `ETag` response header and allow the signed checksum/content-type headers.

The UI covers MP4, MOV and AVI uploads, resumable multipart transfer, frame-based polygon zones, analysis state polling, the annotated result player, time-synchronized zone rows, model evidence and the six registered downloads.

## Zone creation

For a ready video, choose **Draw manually** to place polygon corners, name the
zone and save it. For newly validated fixed-camera recordings, choose
**Automatic layout → Preview suggestions** to see up to six polygons based on
recurring person detections and long, stationary edges. Uncheck unwanted regions
and accept the remaining drafts. Each region can cover people appearing later in
the recording, even if the first frame shows empty floor.

Use **Edit** to rename a zone, select a corner and click its new position, or
choose **Move corner** and use the canvas arrow keys and Enter. Verify boundaries
and provide the measured area and source for that exact polygon before relying on
density estimates. The tool cannot identify exits or determine floor areas.
Draw manually for older videos, changing viewpoints, missed crowds or empty areas.

## Checks

- `npm test --prefix apps/web`
- `npm run build --prefix apps/web`

Use the generated API client in `packages/api-client`; keep request and response field names in sync with its OpenAPI source.
