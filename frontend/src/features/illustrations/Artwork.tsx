import { boardMotif, boardProfileMotif, motif, type BoardIdentity, type Motif } from "./catalog";
import "./illustrations.css";

export function Artwork({ item, large = false, detail = false }: { item: Motif; large?: boolean; detail?: boolean }) {
  const width = large ? 768 : 192;
  // The P5 node wrapper shrink-wraps its artwork. Match the intrinsic
  // width and viewBox ratio of its SVG so a board illustration cannot displace the name or status.
  const boardAnchor = detail && item.id.startsWith("board.");
  return (
    <img
      className="ngds-art ng-illustration"
      style={boardAnchor ? { aspectRatio: "220 / 195" } : undefined}
      alt=""
      width={width}
      height={width}
      src={`/illustrations/${width}/${item.id}.webp`}
      srcSet={detail ? `/illustrations/192/${item.id}.webp 192w, /illustrations/768/${item.id}.webp 768w` : undefined}
      sizes={detail ? `(max-width: 849.98px) 96px, ${boardAnchor ? 300 : 360}px` : undefined}
      loading={large ? "eager" : "lazy"}
      draggable={false}
    />
  );
}

export function Illustration({ kind, imageId, large }: {
  kind: "garden" | "system";
  imageId?: string | null;
  large?: boolean;
}) {
  return <Artwork item={motif(kind, imageId)} large={large} />;
}

export function BoardIllustration({ node, large }: { node?: BoardIdentity; large?: boolean }) {
  return <Artwork item={boardMotif(node)} large={large} detail={large} />;
}

export function BoardProfileIllustration({ profileId }: { profileId: string }) {
  return <Artwork item={boardProfileMotif(profileId)} />;
}
