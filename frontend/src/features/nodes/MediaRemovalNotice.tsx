import { useQuery } from "@tanstack/react-query";
import { getMediaRemovals, type MediaRemovals } from "../../api/nodes";
import type { NodeSnapshot } from "../../api/nodeDetail";

function mediaRemovalMessages(data: MediaRemovals | undefined, node?: NodeSnapshot) {
  if (!node) {
    const messages = [];
    if (data?.recovery_pending) messages.push({
      title: "Camera recovery pending",
      text: "Some camera files still need recovery. Keep the storage connected and contact support before removing a node again.",
    });
    if (data?.cleanup_pending) messages.push({
      title: "Camera cleanup pending",
      text: "The registration ended. Camera files may still occupy storage. The Hub retries cleanup automatically. Do not repeat removal.",
    });
    return messages;
  }
  const item = data?.items?.find(x => x.node_id === node.node_id && x.registration_id === node.registration_id);
  switch (item?.state) {
    case "media_removal_started":
      return [{ title: "Checking camera media", text: "Wait for removal to finish before making changes." }];
    case "media_restore_pending":
      return [{ title: "Camera recovery pending", text: "This registration is still active. Some files may be unavailable. Keep the storage connected and contact support. Do not retry removal." }];
    case "media_removal_cancelled":
      return [{ title: "Last removal stopped", text: "This registration is still active. That attempt permanently deleted no camera files. Check storage and save the media you need before trying again." }];
  }
  return [];
}

export function MediaRemovalNotice({ node }: { node?: NodeSnapshot }) {
  const status = useQuery({
    queryKey: ["media-removals"],
    queryFn: ({ signal }) => getMediaRemovals(signal),
    retry: false,
    staleTime: 0,
    refetchInterval: query => query.state.data?.items?.some(x => x.state === "media_removal_started") ? 5000 : false,
  });
  return mediaRemovalMessages(status.data, node).map(notice => (
    <p key={notice.title} className="ngds-helper" role="status"><strong>{notice.title}</strong>{" "}
      {status.isError ? "Last known status. Refresh before taking action." : notice.text}
    </p>
  ));
}
