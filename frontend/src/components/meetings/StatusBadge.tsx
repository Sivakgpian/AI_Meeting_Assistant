import { CheckCircle2, CircleDashed, Loader2, UploadCloud, XCircle, Radio, CalendarClock } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import type { JobStatus, MeetingStatus, Platform } from "@/lib/types";

export function MeetingStatusBadge({ status, progress }: { status: MeetingStatus; progress?: number }) {
  switch (status) {
    case "ready":
      return (
        <Badge variant="success">
          <CheckCircle2 className="size-3" /> Ready
        </Badge>
      );
    case "processing":
      return (
        <Badge variant="info">
          <Loader2 className="size-3 animate-spin" /> Processing{progress !== undefined ? ` ${Math.round(progress)}%` : ""}
        </Badge>
      );
    case "uploaded":
      return (
        <Badge variant="info">
          <UploadCloud className="size-3" /> Queued
        </Badge>
      );
    case "failed":
      return (
        <Badge variant="danger">
          <XCircle className="size-3" /> Failed
        </Badge>
      );
    case "capturing":
      return (
        <Badge variant="warning">
          <Radio className="size-3" /> Recording
        </Badge>
      );
    case "scheduled":
      return (
        <Badge variant="outline">
          <CalendarClock className="size-3" /> Scheduled
        </Badge>
      );
    default:
      return (
        <Badge>
          <CircleDashed className="size-3" /> {status}
        </Badge>
      );
  }
}

export function JobStatusBadge({ status }: { status: JobStatus }) {
  const variant = status === "succeeded" ? "success" : status === "failed" ? "danger" : status === "running" ? "info" : "default";
  return <Badge variant={variant}>{status}</Badge>;
}

export const PLATFORM_LABEL: Record<Platform, string> = {
  meet: "Google Meet",
  teams: "Microsoft Teams",
  zoom: "Zoom",
  in_person: "In person",
  upload: "Upload",
  other: "Other",
};

export function PlatformLabel({ platform }: { platform: Platform }) {
  return <span className="text-fg-muted">{PLATFORM_LABEL[platform] ?? platform}</span>;
}
