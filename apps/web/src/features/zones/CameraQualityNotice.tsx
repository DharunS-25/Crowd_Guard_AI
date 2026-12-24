import type { PreviewFrameLink } from "../../api";

const qualityMessages = {
  dark: "Low light. Check exposure or lighting.",
  blurred: "Blur. Check focus and camera movement.",
  obstructed: "Possible obstruction. Check that the floor areas are visible.",
  view_changed: "Possible viewpoint change within this recording. Check alignment across the video.",
  unavailable: "The view could not be assessed. Check the preview manually.",
};

export function CameraQualityNotice({ quality }: { quality: PreviewFrameLink["camera_quality"] }) {
  return <section className="camera-setup" aria-label="Camera quality">
    <h2>Camera quality</h2>
    {!quality || !quality.sampled_frames && !quality.flags.length
      ? <p>Camera quality check unavailable for this recording. Review the view manually.</p>
      : <>
        <p>{quality.flags.length ? "Review the flagged conditions" : "No issues flagged"} · {quality.sampled_frames} sampled {quality.sampled_frames === 1 ? "frame" : "frames"}</p>
        {!!quality.flags.length && <ul>{quality.flags.map(flag => <li key={flag}>{qualityMessages[flag]}</li>)}</ul>}
      </>}
  </section>;
}
