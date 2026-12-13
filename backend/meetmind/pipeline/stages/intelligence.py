"""Stage 6: LLM meeting intelligence on the current transcript version. Skipped (never failed)
when the LLM is disabled, unreachable, or the transcript has no text."""

from __future__ import annotations

from typing import Any

from meetmind.core.settings import Settings
from meetmind.intelligence import service
from meetmind.intelligence.prompts import PROMPT_VERSION, meeting_header
from meetmind.intelligence.providers import LLMError, create_provider
from meetmind.intelligence.summarize import Summarizer
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.stage import StageSkipped


def intelligence_configured(settings: Settings) -> tuple[bool, str]:
    """Static configuration check (no network); the stage also probes the server."""
    if not settings.llm_enabled:
        return False, "LLM disabled (MM_LLM_ENABLED=false)"
    if settings.llm_provider == "anthropic" and not settings.llm_api_key:
        return False, "MM_LLM_API_KEY is not set for the Anthropic provider"
    return True, f"{settings.llm_provider} {settings.llm_model}"


class IntelligenceStage:
    name = "intelligence"
    weight = 2.0

    def config(self, ctx: StageContext) -> dict[str, Any]:
        s = ctx.settings
        return {
            "provider": s.llm_provider,
            "model": s.llm_model,
            "prompt_version": PROMPT_VERSION,
            "num_ctx": s.llm_num_ctx,
            "max_output_tokens": s.llm_max_output_tokens,
            "version": 1,
        }

    async def outputs_present(self, ctx: StageContext) -> bool:
        current = await service.current_version_id(ctx.session, ctx.meeting.id)
        row = await service.get_current(ctx.session, ctx.meeting.id)
        return bool(current and row and row.version_id == current and row.status == "ok")

    async def run(self, ctx: StageContext) -> dict[str, Any]:
        configured, reason = intelligence_configured(ctx.settings)
        if not configured:
            raise StageSkipped(reason)
        loaded = await service.load_lines(ctx.session, ctx.meeting)
        if loaded.version is None or not loaded.lines:
            raise StageSkipped("transcript has no text to summarize")

        provider = create_provider(ctx.settings)
        try:
            ok, reason = await provider.check()
            if not ok:
                raise StageSkipped(reason)
            await ctx.progress(0.02, f"Summarizing with {provider.name} {provider.model}")
            header = meeting_header(
                ctx.meeting.title,
                ctx.meeting.starts_at.isoformat(timespec="minutes"),
                ctx.meeting.duration_s,
                loaded.speaker_names,
            )

            async def progress(pct: float, message: str) -> None:
                await ctx.progress(0.02 + 0.9 * pct, message)

            summarizer = Summarizer(
                provider,
                num_ctx=ctx.settings.llm_num_ctx,
                max_output_tokens=ctx.settings.llm_max_output_tokens,
                progress=progress,
            )
            try:
                run = await summarizer.run(header, loaded.lines)
            except LLMError as exc:
                # A transcript already exists; notes are best-effort (module docstring), so a
                # generation failure (timeout, truncated output, invalid JSON even after retry)
                # skips this stage rather than failing the whole job, exactly like an
                # unreachable server above.
                raise StageSkipped(f"LLM summarization failed: {exc}") from exc
        finally:
            await provider.aclose()

        await ctx.progress(0.94, "Verifying evidence")
        payload = service.build_payload(run.result, loaded, ctx.meeting.duration_s)
        row = await service.persist(
            ctx.session,
            meeting=ctx.meeting,
            version=loaded.version,
            payload=payload,
            run=run,
            provider_name=provider.name,
            model=provider.model,
            loaded=loaded,
        )
        await ctx.progress(1.0, "Meeting notes ready")
        return {
            "provider": provider.name,
            "model": provider.model,
            "prompt_version": PROMPT_VERSION,
            "llm_calls": run.calls,
            "chunks": run.chunks,
            "tokens_in": run.tokens_in,
            "tokens_out": run.tokens_out,
            "llm_s": run.duration_s,
            "action_items": len(payload.action_items),
            "decisions": len(payload.decisions),
            "verified": payload.verification.verified,
            "unverified": payload.verification.unverified,
            "intelligence_id": row.id,
        }
