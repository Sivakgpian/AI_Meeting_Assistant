import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { ArrowLeft, History, MoreHorizontal, Pencil, RefreshCw, Search, Trash2, ArrowDownToLine } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { usePlayer } from "@/lib/player";
import { useQueryClient } from "@tanstack/react-query";
import {
  actionItemKeys,
  meetingKeys,
  useAudioUrl,
  useDeleteMeeting,
  useEditSegment,
  useIntelligence,
  useJob,
  useMeeting,
  usePeaks,
  useRegenerateIntelligence,
  useReprocess,
  useRestoreVersion,
  useRetryJob,
  useCancelJob,
  useTeams,
  useTranscript,
  useUpdateMeeting,
  useVersions,
  useUsers,
  useUpdateSpeaker,
  useMergeSpeaker,
  useUnmergeSpeaker,
} from "@/lib/queries";
import { useMeetingProgress } from "@/lib/ws";
import { useDeepLinkSeek } from "@/lib/deeplink";
import { indexSpeakers } from "@/lib/speakers";
import type { TranscriptVersion, Visibility } from "@/lib/types";
import { cn, formatDate, formatDuration } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import type { SpeakerActions } from "@/components/meetings/SpeakerChip";
import { IntelligencePanel, type SpeakersTabProps } from "@/components/meetings/IntelligencePanel";
import { ExportMenu } from "@/components/meetings/ExportMenu";
import { StageTimeline } from "@/components/meetings/StageTimeline";
import { MeetingStatusBadge, PLATFORM_LABEL } from "@/components/meetings/StatusBadge";
import { TranscriptView } from "@/components/meetings/Transcript";
import { WaveformPlayer } from "@/components/meetings/WaveformPlayer";
import { ShareButton } from "@/components/enterprise/ShareDialog"; // Phase 7
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const VERSION_LABEL: Record<TranscriptVersion["kind"], string> = {
  asr_raw: "Verbatim (ASR)",
  glossary_corrected: "Glossary corrected",
  llm_corrected: "AI corrected",
  user_edited: "Edited",
};

/** Job or meeting states after which there is nothing more to wait for. */
const isTerminalSignal = (s: string | undefined) => s === "succeeded" || s === "ready" || s === "failed" || s === "cancelled";

export function MeetingDetailPage() {
  const { meetingId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const toast = useToast();
  const qc = useQueryClient();
  const user = useAuth((s) => s.user)!;
  const meeting = useMeeting(meetingId);
  const live = useMeetingProgress(meetingId, meeting.data?.status === "processing" || meeting.data?.status === "uploaded");
  const isProcessing = meeting.data?.status === "processing" || meeting.data?.status === "uploaded";
  const job = useJob(meeting.data?.latest_job?.id, isProcessing);
  const ready = meeting.data?.status === "ready";
  const versionParam = params.get("version");
  const transcript = useTranscript(meetingId, versionParam, !!meeting.data?.current_version_id);
  const versions = useVersions(meetingId, !!meeting.data?.current_version_id);
  const peaks = usePeaks(meetingId, ready || !!meeting.data?.recordings.some((r) => r.kind === "peaks"));
  const audio = useAudioUrl(meetingId, !!meeting.data?.recordings.length);
  const intel = useIntelligence(meetingId, !!meeting.data);
  const regenerate = useRegenerateIntelligence(meetingId);
  const editSegment = useEditSegment(meetingId);
  const restore = useRestoreVersion(meetingId);
  const reprocess = useReprocess(meetingId);
  const retry = useRetryJob();
  const cancel = useCancelJob();
  const del = useDeleteMeeting();
  const update = useUpdateMeeting(meetingId);
  const teams = useTeams();
  const users = useUsers();
  const updateSpeaker = useUpdateSpeaker(meetingId);
  const mergeSpeaker = useMergeSpeaker(meetingId);
  const unmergeSpeaker = useUnmergeSpeaker(meetingId);
  const [speakerFilter, setSpeakerFilter] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const [editOpen, setEditOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [editForm, setEditForm] = useState({ title: "", team_id: "", visibility: "team" as Visibility });
  const resetPlayer = usePlayer((s) => s.reset);
  const seek = usePlayer((s) => s.seek);
  const autoFollow = usePlayer((s) => s.autoFollow);
  const toggleAutoFollow = usePlayer((s) => s.toggleAutoFollow);

  useEffect(() => () => resetPlayer(), [meetingId, resetPlayer]);

  // Deep link ?t=123 (Phase 4): scroll the transcript when it renders, seek once audio is ready.
  const segmentStarts = useMemo(() => transcript.data?.segments.map((s) => s.start_s) ?? null, [transcript.data]);
  useDeepLinkSeek(meetingId, params.get("t"), { segmentStarts, hasAudio: !!audio.data?.url });

  // When processing finishes (seen via WebSocket or via polling), refresh everything. Only a
  // transition from an in-flight state to a terminal one counts: the initial load of a ready
  // meeting is already fetching everything, and refetching there would cancel those requests.
  // A status event left over from an earlier job (the store keeps the last event) must not mask
  // the next job's transition, so it only counts when it belongs to the latest job.
  const latestJobId = meeting.data?.latest_job?.id;
  const liveIsCurrent = !!live && (!latestJobId || live.job_id === latestJobId);
  const liveStatus = liveIsCurrent && live.type === "status" && live.status !== "running" ? live.status : undefined;
  const finishedSignal = liveStatus ?? meeting.data?.status;
  const prevSignal = useRef<{ meetingId: string; signal: string | undefined } | null>(null);
  const { refetch: refetchMeeting } = meeting;
  const { refetch: refetchJob } = job;
  const { refetch: refetchTranscript } = transcript;
  const { refetch: refetchVersions } = versions;
  const { refetch: refetchPeaks } = peaks;
  const { refetch: refetchAudio } = audio;
  const { refetch: refetchIntel } = intel;
  useEffect(() => {
    const prev = prevSignal.current?.meetingId === meetingId ? prevSignal.current.signal : undefined;
    prevSignal.current = { meetingId, signal: finishedSignal };
    if (prev === undefined || prev === finishedSignal) return;
    if (isTerminalSignal(prev) || !isTerminalSignal(finishedSignal)) return;
    void refetchMeeting();
    if (latestJobId) void refetchJob();
    void refetchTranscript();
    void refetchVersions();
    void refetchPeaks();
    void refetchAudio();
    // New notes mean new action items, on this page and in the cross-meeting lists.
    void refetchIntel();
    void qc.invalidateQueries({ queryKey: meetingKeys.actionItems(meetingId) });
    void qc.invalidateQueries({ queryKey: actionItemKeys.all });
  }, [meetingId, finishedSignal, latestJobId, refetchMeeting, refetchJob, refetchTranscript, refetchVersions, refetchPeaks, refetchAudio, refetchIntel, qc]);

  const canEdit = useMemo(() => {
    if (!meeting.data) return false;
    if (user.is_org_admin || meeting.data.owner_user_id === user.id) return true;
    return user.teams.some((tm) => tm.team_id === meeting.data!.team_id && tm.role === "team_admin");
  }, [meeting.data, user]);

  const allSpeakers = transcript.data?.speakers;
  const speakerIndex = useMemo(() => indexSpeakers(allSpeakers ?? []), [allSpeakers]);
  const activeUsers = useMemo(() => (users.data ?? []).filter((u) => u.is_active), [users.data]);
  // Depend on the stable mutateAsync handles, not the mutation result objects (which change on
  // every state transition), so memo(SegmentRow) keeps its bail-out.
  const { mutateAsync: updateSpeakerAsync } = updateSpeaker;
  const { mutateAsync: mergeSpeakerAsync } = mergeSpeaker;
  const { mutateAsync: unmergeSpeakerAsync } = unmergeSpeaker;
  const speakerActions = useMemo<SpeakerActions>(
    () => ({
      rename: async (speakerId, name) => {
        try {
          await updateSpeakerAsync({ speakerId, display_name: name });
        } catch (err) {
          toast("error", err instanceof ApiError ? err.message : "Could not rename speaker");
          throw err;
        }
      },
      assign: async (speakerId, userId) => {
        try {
          await updateSpeakerAsync(userId ? { speakerId, user_id: userId } : { speakerId, clear_user: true });
          toast("success", userId ? "Speaker assigned" : "Assignment cleared");
        } catch (err) {
          toast("error", err instanceof ApiError ? err.message : "Could not assign speaker");
          throw err;
        }
      },
      merge: async (speakerId, intoId) => {
        try {
          await mergeSpeakerAsync({ speakerId, intoId });
          setSpeakerFilter(null);
          toast("success", "Speakers merged");
        } catch (err) {
          toast("error", err instanceof ApiError ? err.message : "Could not merge speakers");
          throw err;
        }
      },
      unmerge: async (speakerId) => {
        try {
          await unmergeSpeakerAsync(speakerId);
          toast("success", "Merge undone");
        } catch (err) {
          toast("error", err instanceof ApiError ? err.message : "Could not undo merge");
          throw err;
        }
      },
    }),
    [updateSpeakerAsync, mergeSpeakerAsync, unmergeSpeakerAsync, toast],
  );

  const { mutateAsync: editSegmentAsync } = editSegment;
  const onEdit = useCallback(
    async (segmentId: string, text: string) => {
      try {
        await editSegmentAsync({ segmentId, text });
        setParams((p) => { p.delete("version"); return p; });
        toast("success", "Saved as a new edited version");
      } catch (err) {
        toast("error", err instanceof ApiError ? err.message : "Could not save edit");
        throw err;
      }
    },
    [editSegmentAsync, setParams, toast],
  );

  if (meeting.isLoading) return <PageLoader />;
  if (meeting.isError || !meeting.data) {
    return <EmptyState title="Meeting not found" description="It may have been deleted or you do not have access." action={<Button asChild variant="outline"><Link to="/meetings">All meetings</Link></Button>} />;
  }
  const m = meeting.data;
  // Prefer the meeting's embedded job once it reports a terminal state: the separate job query
  // stops polling when processing ends and may hold the last in-flight snapshot.
  const terminal = (s?: string) => s === "succeeded" || s === "failed" || s === "cancelled";
  const currentJob =
    m.latest_job && terminal(m.latest_job.status) && (!job.data || job.data.id === m.latest_job.id)
      ? m.latest_job
      : (job.data ?? m.latest_job);
  const liveForJob = isProcessing ? live : undefined;
  const wordCount = transcript.data?.version.stats.words as number | undefined;

  const doReprocess = async (from: string) => {
    try {
      await reprocess.mutateAsync(from);
      toast("info", "Reprocessing queued");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not queue reprocessing");
    }
  };

  const doRestore = async (versionId: string) => {
    try {
      await restore.mutateAsync(versionId);
      setParams((p) => { p.delete("version"); return p; });
      toast("success", "Version restored as current");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not restore version");
    }
  };

  const openEdit = () => {
    setEditForm({ title: m.title, team_id: m.team_id ?? "", visibility: m.visibility });
    setEditOpen(true);
  };

  const saveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await update.mutateAsync({ title: editForm.title, team_id: editForm.team_id || null, visibility: editForm.team_id ? editForm.visibility : "private" });
      setEditOpen(false);
      toast("success", "Meeting updated");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not update meeting");
    }
  };

  const doDelete = async () => {
    try {
      await del.mutateAsync(m.id);
      toast("success", "Meeting deleted");
      navigate("/meetings");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not delete meeting");
    }
  };

  const doRegenerate = async () => {
    try {
      await regenerate.mutateAsync();
      toast("info", "Writing meeting notes", "The notes refresh here when the job finishes.");
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) toast("error", "Meeting notes are not available", err.message);
      else toast("error", err instanceof ApiError ? err.message : "Could not queue the notes");
    }
  };

  const applySuggestedTitle = async (title: string) => {
    try {
      await update.mutateAsync({ title });
      toast("success", "Title updated");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not update the title");
    }
  };

  const viewingOld = !!versionParam && versionParam !== m.current_version_id;
  const speakersTab: SpeakersTabProps | null = transcript.data
    ? {
        visible: speakerIndex.visible,
        all: transcript.data.speakers,
        users: activeUsers,
        editable: canEdit,
        actions: speakerActions,
        filter: speakerFilter,
        onToggleFilter: (id) => setSpeakerFilter((cur) => (cur === id ? null : id)),
      }
    : null;

  return (
    <>
      <Link to="/meetings" className="mb-3 inline-flex items-center gap-1 text-sm text-fg-muted hover:text-fg">
        <ArrowLeft className="size-4" /> All meetings
      </Link>
      <PageHeader
        title={m.title}
        description={`${formatDate(m.starts_at)}${m.duration_s ? ` · ${formatDuration(m.duration_s)}` : ""} · ${PLATFORM_LABEL[m.platform]}${m.team_name ? ` · ${m.team_name}` : " · Private"}${m.owner_name ? ` · uploaded by ${m.owner_name}` : ""}`}
        actions={
          <>
            <MeetingStatusBadge status={m.status} progress={live?.overall_pct ?? currentJob?.progress} />
            <ExportMenu
              meetingId={m.id}
              versionId={viewingOld ? versionParam : null}
              hasNotes={!!intel.data}
              disabled={!m.current_version_id && !intel.data}
            />
            {canEdit ? <ShareButton meetingId={m.id} /> : null}
            {canEdit ? (
              <Dropdown>
                <DropdownTrigger asChild>
                  <Button variant="outline" size="icon" aria-label="More actions"><MoreHorizontal /></Button>
                </DropdownTrigger>
                <DropdownContent>
                  <DropdownItem onSelect={openEdit}><Pencil /> Edit details</DropdownItem>
                  <DropdownSeparator />
                  <DropdownLabel>Reprocess</DropdownLabel>
                  <DropdownItem disabled={isProcessing} onSelect={() => void doReprocess("correct")}><RefreshCw /> Apply glossary again</DropdownItem>
                  <DropdownItem disabled={isProcessing} onSelect={() => void doReprocess("identify_speakers")}><RefreshCw /> Identify speakers again</DropdownItem>
                  <DropdownItem disabled={isProcessing} onSelect={() => void doReprocess("asr")}><RefreshCw /> Transcribe again</DropdownItem>
                  <DropdownItem disabled={isProcessing} onSelect={() => void doReprocess("preprocess")}><RefreshCw /> Everything from scratch</DropdownItem>
                  <DropdownSeparator />
                  <DropdownItem destructive onSelect={() => setConfirmDelete(true)}><Trash2 /> Delete meeting</DropdownItem>
                </DropdownContent>
              </Dropdown>
            ) : null}
          </>
        }
      />

      {m.status === "failed" ? (
        <Card className="mb-4 border-danger/40">
          <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
            <div>
              <div className="text-sm font-medium text-danger">Processing failed</div>
              <div className="mt-0.5 font-mono text-xs text-fg-muted">{m.error}</div>
            </div>
            {canEdit && currentJob ? (
              <Button variant="outline" size="sm" onClick={() => void retry.mutateAsync(currentJob.id).then(() => toast("info", "Retry queued"))} loading={retry.isPending}>
                <RefreshCw /> Retry
              </Button>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {currentJob && (isProcessing || currentJob.status === "failed" || currentJob.status === "running" || currentJob.status === "queued") ? (
        <div className="mb-4 flex flex-col gap-2">
          <StageTimeline job={currentJob} live={liveForJob} />
          {isProcessing && canEdit && currentJob.status === "running" ? (
            <div className="flex justify-end">
              <Button variant="ghost" size="sm" onClick={() => void cancel.mutateAsync(currentJob.id).then(() => toast("info", "Cancellation requested"))}>Cancel processing</Button>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="sticky top-0 z-10 -mx-4 bg-bg px-4 pb-3 pt-1 md:-mx-8 md:px-8">
        <WaveformPlayer src={audio.data?.url} peaks={peaks.data} onError={() => void audio.refetch()} />
      </div>

      <div className="mt-2 flex flex-col gap-4 lg:flex-row lg:items-start">
        <div className="min-w-0 flex-1">
          {transcript.data ? (
            <>
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-fg-subtle" />
                  <Input placeholder="Find in transcript" className="w-60 pl-8" value={find} onChange={(e) => setFind(e.target.value)} />
                </div>
                <Button variant={autoFollow ? "secondary" : "ghost"} size="sm" onClick={toggleAutoFollow} title="Keep the current sentence in view while playing">
                  <ArrowDownToLine /> Follow playback
                </Button>
                {speakerFilter ? (
                  <Button variant="ghost" size="sm" onClick={() => setSpeakerFilter(null)}>Show everyone</Button>
                ) : null}
                <div className="ml-auto flex items-center gap-2">
                  {viewingOld ? <Badge variant="warning">Viewing an older version</Badge> : null}
                  <Dropdown>
                    <DropdownTrigger asChild>
                      <Button variant="outline" size="sm"><History /> {VERSION_LABEL[transcript.data.version.kind]}{wordCount ? ` · ${wordCount} words` : ""}</Button>
                    </DropdownTrigger>
                    <DropdownContent className="w-80">
                      <DropdownLabel>Transcript versions</DropdownLabel>
                      {(versions.data ?? []).map((v) => (
                        <DropdownItem key={v.id} onSelect={() => setParams((p) => { if (v.is_current) p.delete("version"); else p.set("version", v.id); return p; })} className={cn("flex-col items-start gap-0", v.id === transcript.data?.version.id && "bg-bg-subtle")}>
                          <span className="flex w-full items-center gap-2">
                            <span className="font-medium">{VERSION_LABEL[v.kind]}</span>
                            {v.is_current ? <Badge variant="primary">current</Badge> : null}
                            <span className="ml-auto text-xs text-fg-subtle">{formatDate(v.created_at)}</span>
                          </span>
                          <span className="text-xs text-fg-muted">{v.note ?? (v.asr_model ? `${v.asr_model}` : "")}</span>
                        </DropdownItem>
                      ))}
                      {viewingOld && canEdit ? (
                        <>
                          <DropdownSeparator />
                          <DropdownItem onSelect={() => void doRestore(transcript.data!.version.id)}><History /> Make this version current</DropdownItem>
                        </>
                      ) : null}
                    </DropdownContent>
                  </Dropdown>
                </div>
              </div>
              <Card>
                <CardContent className="p-3">
                  <TranscriptView
                    transcript={transcript.data}
                    editable={canEdit && !viewingOld}
                    highlight={find.trim()}
                    onEdit={onEdit}
                    resolveSpeaker={speakerIndex.resolve}
                    visibleSpeakers={speakerIndex.visible}
                    allSpeakers={transcript.data.speakers}
                    users={activeUsers}
                    speakerActions={speakerActions}
                    filterSpeakerId={speakerFilter}
                  />
                </CardContent>
              </Card>
              <p className="mt-3 text-center text-xs text-fg-subtle">
                Transcribed with {transcript.data.version.asr_model ?? "the configured model"}. Dotted words had low confidence. Click any word to jump there; Space plays/pauses, J/L skip 10 s.
              </p>
            </>
          ) : isProcessing ? (
            <p className="mt-6 text-center text-sm text-fg-muted">The transcript will appear here as soon as transcription finishes.</p>
          ) : null}
        </div>
        <IntelligencePanel
          className="w-full lg:sticky lg:top-44 lg:max-h-[calc(100dvh-12rem)] lg:w-[26rem] lg:shrink-0 lg:overflow-y-auto scrollbar-thin"
          meetingId={meetingId}
          meetingTitle={m.title}
          intel={intel.data}
          intelLoading={intel.isLoading}
          job={currentJob}
          live={liveForJob}
          isProcessing={isProcessing}
          canEdit={canEdit}
          users={activeUsers}
          hasTranscript={!!transcript.data && transcript.data.segments.length > 0}
          speakers={speakersTab}
          onSeek={seek}
          onUseTitle={applySuggestedTitle}
          onRegenerate={doRegenerate}
          regenerating={regenerate.isPending}
        />
      </div>

      <Dialog open={editOpen} onOpenChange={setEditOpen}>
        <DialogContent title="Edit meeting details">
          <form onSubmit={saveEdit} className="space-y-4">
            <Field label="Title" htmlFor="m-title">
              <Input id="m-title" required value={editForm.title} onChange={(e) => setEditForm((f) => ({ ...f, title: e.target.value }))} />
            </Field>
            <Field label="Team" htmlFor="m-team">
              <Select id="m-team" value={editForm.team_id} onChange={(e) => setEditForm((f) => ({ ...f, team_id: e.target.value }))}>
                <option value="">No team (private)</option>
                {(teams.data ?? []).map((tm) => <option key={tm.id} value={tm.id}>{tm.name}</option>)}
              </Select>
            </Field>
            {editForm.team_id ? (
              <Field label="Visibility" htmlFor="m-vis">
                <Select id="m-vis" value={editForm.visibility} onChange={(e) => setEditForm((f) => ({ ...f, visibility: e.target.value as Visibility }))}>
                  <option value="team">Team members</option>
                  <option value="private">Only me and org admins</option>
                </Select>
              </Field>
            ) : null}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setEditOpen(false)}>Cancel</Button>
              <Button type="submit" loading={update.isPending}>Save</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent title="Delete this meeting?" description="The recording, every transcript version, and all derived data are removed permanently.">
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button variant="danger" loading={del.isPending} onClick={() => void doDelete()}>Delete permanently</Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
