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
zone and save it. Choose **Automatic layout** to preview 2–6 vertical grid regions,
then accept or discard the drafts. This is geometric layout generation; it does
not detect walkways, doors or exits from video pixels. Accepted regions are editable:
use **Edit** to change the ID or clear/undo corners and redraw the boundary.
Review floor boundaries and remove overlapping saved zones before starting analysis.
Suggestions do not assign capacity or risk levels. The original source aspect ratio
is retained in the preview so drawn coordinates align with the saved polygons.

## Checks

- `npm test --prefix apps/web`
- `npm run build --prefix apps/web`

Use the generated API client in `packages/api-client`; keep request and response field names in sync with its OpenAPI source.
