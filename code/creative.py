"""Evidence-backed creative inspection and reusable asset observations."""

import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import Mapping, Optional, Protocol

from evidence import CaseEvidence

_INSPECTION_VERSION = "storyboard-v1"


@dataclass(frozen=True)
class ModelUsage:
    kind: str
    provider: str
    model: str
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    cost_usd: Optional[Decimal]
    status: str = "ok"
    cached_input_tokens: Optional[int] = None
    reasoning_output_tokens: Optional[int] = None


@dataclass(frozen=True)
class Frame:
    timestamp_ms: Optional[int]
    image: bytes


@dataclass(frozen=True)
class VisualDetail:
    description: str
    on_screen_text: str = ""
    timestamp_ms: Optional[int] = None
    vertical_bounds_pct: Optional[tuple[float, float]] = None


@dataclass(frozen=True)
class VisionRequest:
    source_id: str
    frames: tuple[Frame, ...]


@dataclass(frozen=True)
class VisionResult:
    details: tuple[VisualDetail, ...]
    usage: tuple[ModelUsage, ...] = ()
    error: Optional[str] = None


class VisionModel(Protocol):
    identity: str

    def inspect(self, request: VisionRequest) -> VisionResult:
        ...


@dataclass(frozen=True)
class CreativeQuery:
    ad_id: str
    cue: str
    delivery_id: Optional[str] = None
    segment_id: Optional[str] = None
    crop_top_pct: Optional[float] = None
    frame_index: Optional[int] = None


@dataclass(frozen=True)
class CreativeObservation:
    details: tuple[VisualDetail, ...]
    usage: tuple[ModelUsage, ...] = ()


@dataclass(frozen=True)
class AssetObservation:
    source_id: str
    details: tuple[VisualDetail, ...]
    cache_hit: bool
    cache_key: Optional[str] = None
    preparation_usage: tuple[ModelUsage, ...] = ()


@dataclass(frozen=True)
class CreativeInspection:
    ad_id: str
    copy: Optional[str]
    cta: Optional[str]
    observations: tuple[AssetObservation, ...] = ()
    served_window_ms: Optional[tuple[int, int]] = None
    segment_ids: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()
    usage: tuple[ModelUsage, ...] = ()
    cache_updates: tuple[tuple[str, CreativeObservation], ...] = ()


@dataclass(frozen=True)
class MediaPrimeResult:
    source_id: str
    cache_hit: bool
    usage: tuple[ModelUsage, ...]
    cache_update: Optional[tuple[str, CreativeObservation]] = None
    error: Optional[str] = None


class CreativeInspector:
    def __init__(self, dataset_dir: Path, *, vision: VisionModel, cache: Mapping[str, CreativeObservation]):
        self._dataset = Path(dataset_dir).resolve()
        self._vision = vision
        self._cache = cache
        self._observed: dict[str, CreativeObservation] = {}
        self._asset_keys: dict[Path, tuple[tuple[int, int], str]] = {}
        self._locks = tuple(Lock() for _ in range(32))

    def asset_ids(self):
        for path in sorted((self._dataset / "media").rglob("*")):
            if path.is_file() and path.suffix.lower() in (".jpg", ".jpeg", ".mp4"):
                yield path.relative_to(self._dataset).as_posix()

    def prime_assets(self):
        """Fill the same per-asset cache used by inspect."""
        yield from map(self.prime_asset, self.asset_ids())

    def prime_asset(self, source_id):
        try:
            observation, hit, usage, update, _ = self._observe(source_id)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return MediaPrimeResult(source_id, False, (), error=str(exc))
        error = "Vision inspection unavailable." if observation is None else None
        return MediaPrimeResult(source_id, hit, usage, update, error)

    def inspect(self, evidence: CaseEvidence, query: CreativeQuery) -> CreativeInspection:
        ad = next((ad for ad in evidence.ads if ad.ad_id == query.ad_id), None)
        if ad is None:
            return CreativeInspection(query.ad_id, None, None, unresolved=("Ad is outside the case evidence.",))
        result = CreativeInspection(ad.ad_id, ad.ad_copy, ad.cta)
        delivery = next((row for row in (*evidence.deliveries, *evidence.reference_deliveries)
                         if row.delivery_id == query.delivery_id and row.ad_id == ad.ad_id), None)
        if query.delivery_id and delivery is None:
            return replace(result, unresolved=("Delivery does not match this ad.",))
        segments = tuple(row for row in evidence.video_segments if row.delivery_id == query.delivery_id)
        if query.segment_id:
            segments = tuple(row for row in segments if row.source_id == query.segment_id)
            if not segments:
                return replace(result, unresolved=("Segment does not match the visible delivery.",))
        intervals = tuple((row.segment_start_ms, row.segment_end_ms) for row in segments)
        window = (min(start for start, _ in intervals), max(end for _, end in intervals)) if intervals else None
        paths = ad.media_paths
        if query.frame_index is not None:
            if not 1 <= query.frame_index <= len(paths):
                return replace(result, unresolved=("Carousel frame is outside this ad.",))
            paths = (paths[query.frame_index - 1],)
        if query.crop_top_pct is not None and not 0 < query.crop_top_pct <= 100:
            return replace(result, unresolved=("Crop must specify a percentage in (0, 100].",))
        observations, unresolved, usage, updates = [], [], [], []
        for source_id in paths:
            if delivery is not None and source_id.lower().endswith(".mp4") and not intervals:
                unresolved.append("No served window is recorded for this delivery.")
                continue
            try:
                observation, hit, calls, update, cache_key = self._observe(source_id)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                # A file or decoder failure is evidence of an unavailable inspection.
                unresolved.append(f"{source_id}: {exc}")
                continue
            usage.extend(calls)
            if update is not None:
                updates.append(update)
            if observation is None:
                unresolved.append(f"{source_id}: vision inspection unavailable.")
                continue
            details = tuple(
                detail for detail in observation.details
                if (not intervals or detail.timestamp_ms is None
                    or any(start <= detail.timestamp_ms <= end for start, end in intervals))
                and (query.crop_top_pct is None
                     or detail.vertical_bounds_pct is not None and detail.vertical_bounds_pct[1] <= query.crop_top_pct)
            )
            if not details:
                unresolved.append(f"{source_id}: no verified detail inside the requested window or crop.")
            observations.append(AssetObservation(source_id, details, hit, cache_key, observation.usage if hit else ()))
        return replace(result, observations=tuple(observations), served_window_ms=window,
                       segment_ids=tuple(row.source_id for row in segments), unresolved=tuple(unresolved),
                       usage=tuple(usage), cache_updates=tuple(updates))

    def _observe(self, source_id):
        media_root = (self._dataset / "media").resolve()
        path = (self._dataset / source_id).resolve()
        if not path.is_relative_to(media_root):
            raise ValueError("Asset is outside the dataset media directory.")
        stat = path.stat()
        fingerprint = (stat.st_mtime_ns, stat.st_size)
        previous = self._asset_keys.get(path)
        if previous is None or previous[0] != fingerprint:
            content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            key = f"{_INSPECTION_VERSION}/{self._vision.identity}/{content_hash}"
            self._asset_keys[path] = (fingerprint, key)
        else:
            key = previous[1]
        with self._locks[hash(key) % len(self._locks)]:
            cached = self._observed.get(key) or self._cache.get(key)
            if cached is not None:
                return cached, True, (), None, key
            frames = _frames(path)
            result = self._vision.inspect(VisionRequest(source_id, frames))
            if result.error or not result.details:
                return None, False, result.usage, None, key
            timestamps = {frame.timestamp_ms for frame in frames}
            details = tuple(detail for detail in result.details if detail.timestamp_ms in timestamps)
            if not details:
                return None, False, result.usage, None, key
            observation = CreativeObservation(details, result.usage)
            self._observed[key] = observation
            return observation, False, result.usage, (key, observation), key


def media_reference_parts(reference):
    parts = tuple(part.strip() for part in reference.split(";"))
    return parts if all(part.startswith("media/") for part in parts) else (reference,)


def matches_media_reference(reference, source_id, details):
    """Match an observed asset by its cited ID, exact detail, or original timestamp."""
    if not reference or not details:
        return False
    stamps = [int(minutes) * 60000 + int(seconds) * 1000 + int((fraction or "0").ljust(3, "0"))
              for minutes, seconds, fraction in re.findall(
                  r"\b(\d+):([0-5]\d)(?:\.(\d{1,3}))?", reference)]
    if stamps:
        if reference.startswith("media/") and reference.split(",", 1)[0] != source_id:
            return False
        return any(detail.timestamp_ms is not None and min(stamps) <= detail.timestamp_ms <= max(stamps)
                   for detail in details)
    return reference == source_id or any(
        reference.casefold() in f"{detail.description} {detail.on_screen_text}".casefold() for detail in details
    )


def clearance_view(evidence, source_id, window, crop):
    if source_id.lower().endswith(".mp4") and window is None:
        return False
    crop_rule = re.search(r"(?:show|display|use) only the top (\d+(?:\.\d+)?)\s*%", evidence.request.question, re.I)
    if crop_rule and crop != float(crop_rule[1]):
        return False
    if "must run in full" in evidence.request.question.casefold() and crop not in (None, 100):
        return False
    return True


def _frames(path: Path) -> tuple[Frame, ...]:
    if path.suffix.lower() in (".jpg", ".jpeg"):
        return (Frame(None, path.read_bytes()),)
    if path.suffix.lower() != ".mp4":
        raise ValueError("Unsupported creative format.")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ValueError("FFmpeg is required to decode video.")
    decoded = subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-i", str(path), "-an",
         "-vf", "fps=2,scale=768:-2,showinfo", "-frames:v", "120",
         "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1"],
        capture_output=True, timeout=90, check=False,
    )
    images = re.findall(rb"\xff\xd8.*?\xff\xd9", decoded.stdout, flags=re.S)
    timestamps = re.findall(rb"\bn:\s*\d+.*?\bpts_time:([-0-9.]+)", decoded.stderr)
    if decoded.returncode != 0 or not images or len(images) != len(timestamps):
        raise ValueError("Unable to decode timestamped video frames.")
    return tuple(Frame(int(Decimal(stamp.decode()) * 1000), image)
                 for stamp, image in zip(timestamps, images))
