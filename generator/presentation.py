"""Vendor-neutral presentation capabilities for an imported replay bundle."""

from __future__ import annotations

from collections import Counter
from typing import Mapping, Sequence


FOCUS_BUCKET_MS = 15 * 60_000
FOCUS_SPAN_MS = 90 * 60_000


def build_presentation_contract(
    *,
    events: Sequence[Mapping],
    handling: Sequence[Mapping],
    layout: Mapping,
    window_start: int,
    window_end: int,
) -> dict:
    """Describe only UI concepts supported by compiled evidence.

    This belongs after adapter normalization: WMS-specific table names are gone, so every
    future adapter gets the same rules for waves, focus windows, views, and motion claims.
    """

    wave_releases = sum(event.get("type") == "WAVE_RELEASE" for event in events)
    buckets: Counter[int] = Counter()
    for task in handling:
        at = task.get("endTs")
        if isinstance(at, (int, float)) and window_start <= at < window_end:
            buckets[int((at - window_start) // FOCUS_BUCKET_MS)] += 1

    focus = None
    if buckets:
        peak_bucket, peak_count = min(buckets.items(), key=lambda item: (-item[1], item[0]))
        centre = window_start + peak_bucket * FOCUS_BUCKET_MS + FOCUS_BUCKET_MS // 2
        start = max(window_start, centre - FOCUS_SPAN_MS // 2)
        end = min(window_end, start + FOCUS_SPAN_MS)
        start = max(window_start, end - FOCUS_SPAN_MS)
        focus = {
            "supported": True,
            "label": "activity focus",
            "start": int(start),
            "end": int(end),
            "evidence": {"kind": "handling-completion-peak", "peakBucketTasks": peak_count},
        }

    inference = layout.get("inference", {}) if isinstance(layout, Mapping) else {}
    classification = inference.get("classification", {}) if isinstance(inference, Mapping) else {}
    views = layout.get("views", []) if isinstance(layout, Mapping) else []
    pick_events = [
        event for event in events
        if event.get("type") == "PICK_CONFIRM" and event.get("fromLoc")
    ]
    queued_picks = [
        event for event in pick_events
        if isinstance(event.get("payload"), Mapping)
        and isinstance(event["payload"].get("queueMs"), (int, float))
        and event["payload"]["queueMs"] > 0
    ]
    path_events = [
        event for event in events
        if isinstance(event.get("payload"), Mapping)
        and isinstance(event["payload"].get("path"), list)
        and len(event["payload"]["path"]) >= 2
    ]
    pick_tasks = [
        task for task in handling
        if task.get("type") == "PICK" and task.get("fromLoc")
        and isinstance(task.get("endTs"), (int, float))
    ]
    physical_motion = classification.get("travelDistance") == "observed"
    return {
        "schemaVersion": "1.0.0",
        "features": {
            "waveLifecycle": {
                "supported": wave_releases > 0,
                "evidence": {"waveReleaseEvents": wave_releases},
                "reason": None if wave_releases else "No wave-release lifecycle was compiled.",
            },
            "focusWindow": focus or {
                "supported": False,
                "reason": "No handling activity supports an operational focus window.",
            },
            # What an operator's appearance on the floor means. A task export knows a person
            # only while a task records them; a position feed knows them continuously. The app
            # keys its visibility rules on this, never on where the bundle came from.
            "operatorPresence": {
                "basis": "continuous" if physical_motion else "task-observed",
            },
            "physicalMotion": {
                "supported": physical_motion,
                "classification": classification.get("travelDistance", "unknown"),
                "reason": "Paths are schematic unless the adapter or site map provides physical travel evidence.",
            },
            "analysisOverlays": {
                "density": {
                    "supported": bool(pick_events),
                    "classification": "physical" if physical_motion else "logical-schematic",
                    "evidence": {"pickConfirmEvents": len(pick_events)},
                    "reason": None if pick_events else "No pick confirmations were compiled.",
                },
                "traffic": {
                    "supported": bool(path_events),
                    "classification": "physical" if physical_motion else "modeled-schematic",
                    "evidence": {
                        "pathEvents": len(path_events),
                        "displayWindowMinutes": 60,
                    },
                    "reason": (
                        "Traffic is derived from compiled routes and displayed over a rolling 60-minute window."
                        if physical_motion
                        else "Traffic is modeled from compiled routes on schematic geometry and displayed over a rolling 60-minute window."
                    ),
                },
                "congestion": {
                    "supported": bool(queued_picks or pick_tasks),
                    "classification": "observed-queue-time" if queued_picks else "modeled-schematic",
                    "evidence": {
                        "pickEventsWithPositiveQueueMs": len(queued_picks),
                        "pickTasksForContentionModel": len(pick_tasks),
                        "displayWindowMinutes": 60,
                    },
                    "reason": (
                        "Congestion uses observed queue time and is displayed over a rolling 60-minute window."
                        if queued_picks
                        else "Congestion is modeled from overlapping pick work in shared logical aisles and displayed over a rolling 60-minute window."
                    ),
                },
            },
        },
        "views": {
            "count": len(views) if isinstance(views, list) else 0,
            "source": "layout.views",
        },
    }


__all__ = ["build_presentation_contract"]
