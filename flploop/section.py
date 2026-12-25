"""Choose the eight-bar window of the existing arrangement that carries the most melody."""
from __future__ import annotations

from collections import Counter

from .models import ProjectInfo, Section
from .sample import resolve, sounding_spans


def activity(info: ProjectInfo, arrangement: int, channels: set[int]) -> dict[int, list[tuple[int, int]]]:
    """Sounding intervals (ticks) per channel, from audible clips only."""
    arr = next((a for a in info.arrangements if a.iid == arrangement), None)
    out: dict[int, list[tuple[int, int]]] = {c: [] for c in channels}
    if arr is None:
        return out
    for clip in arr.clips:
        if clip.muted or not clip.track_enabled:
            continue
        end = clip.position + clip.length
        if clip.kind == "channel":
            if clip.channel in out:
                channel = next((c for c in info.channels if c.iid == clip.channel), None)
                path = resolve(channel.sample_path, info.path) if channel else None
                spans = sounding_spans(path, clip.position, clip.length, clip.start_offset,
                                       60.0 / info.tempo / info.ppq, info.ppq) if path else None
                out[clip.channel].extend(spans if spans is not None else [(clip.position, end)])
            continue
        offset = max(int(clip.start_offset), 0)
        for note in info.notes.get(clip.pattern, []):
            if note.channel not in out:
                continue
            start = clip.position + note.position - offset
            if clip.position <= start < end:
                out[note.channel].append((start, min(start + max(note.length, 1), end)))
    return out


def present(intervals: list[tuple[int, int]], start: int, length: int) -> bool:
    return any(a < start + length and b > start for a, b in intervals)


def rank_sections(info: ProjectInfo, channels: set[int], bars: int = 8, limit: int = 12) -> list[Section]:
    arrangement = info.main_arrangement
    bar = info.ticks_per_bar
    length = bars * bar
    act = activity(info, arrangement, channels)
    end = max((b for spans in act.values() for _, b in spans), default=0)
    if end == 0:
        return []
    arr = next(a for a in info.arrangements if a.iid == arrangement)
    clip_starts = {c.position for c in arr.clips if not c.muted and c.track_enabled}
    last = max(end - length, 0)
    # Only whole phrases: windows sit on the grid most melodic pattern clips start on, so a short intro
    # shifts the grid but a window never splices the end of one phrase onto the start of the next.
    phases = Counter(c.position % length for c in arr.clips
                     if not c.muted and c.track_enabled and c.position % bar == 0
                     and (c.channel in channels
                          or any(n.channel in channels for n in info.notes.get(c.pattern, []))))
    phase = max(phases, key=lambda p: (phases[p], -p)) if phases else 0
    starts = list(range(phase, max(last, phase) + 1, length))
    act_in = lambda s: any(present(act[c], s, length) for c in channels)  # noqa: E731
    if not any(act_in(s) for s in starts):
        starts = list(range(0, last + 1, bar))  # the preferred grid holds nothing audible

    ranked: list[Section] = []
    for start in starts:
        inside = [c for c in channels if present(act[c], start, length)]
        if not inside:
            continue
        coverage = 0.0
        for c in inside:
            coverage += sum(present(act[c], start + i * bar, bar) for i in range(bars)) / bars
        coverage /= len(inside)
        crossing = sum(1 for c in channels for a, b in act[c] if a < start < b or a < start + length < b)
        on_clip = start in clip_starts
        score = (10.0 * len(inside) / len(channels) + 3.0 * coverage
                 + (0.5 if on_clip else 0.0) - min(crossing * 0.25, 2.0))
        reasons = [f"{len(inside)}/{len(channels)} melodic instruments", f"{coverage:.0%} bar coverage"]
        if crossing:
            reasons.append(f"{crossing} notes cross the edges")
        ranked.append(Section(arrangement, start, bars, round(score, 3), reasons))
    ranked.sort(key=lambda s: (-s.score, s.start_tick))
    return ranked[:limit]


def best_section_for(info: ProjectInfo, channel: int, like: Section) -> Section | None:
    """A window for an instrument absent from the chosen one, at the same phrase phase where possible."""
    length = like.bars * info.ticks_per_bar
    spans = activity(info, like.arrangement, {channel})[channel]
    if not spans:
        return None
    end = max(b for _, b in spans)
    starts = range(like.start_tick % length, end, length)
    best = max(starts, key=lambda s: (sum(min(b, s + length) - max(a, s) for a, b in spans if a < s + length and b > s),
                                      -abs(s - like.start_tick)), default=None)
    if best is None or not present(spans, best, length):
        return None
    return Section(like.arrangement, best, like.bars, 0.0, ["instrument is silent in the main section"])
