"""Prepare auditable review/edition candidates without audio-feature lookups."""
import csv
import argparse
import hashlib
import json
import time
import unicodedata
from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field

from .contracts import Contract, Text
from .coverage import CoverageCandidate, CoverageInput
from .ingestion import GetJson, Json, ProviderFailure, ReviewInput, fetch_json

DATASET = "https://huggingface.co/datasets/mattismegevand/pitchfork/resolve/main/reviews.csv"


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def select_reviews(dataset: Path, output: Path, *, limit: int = 120) -> Json:
    """Pin a contemporary-review frame, balanced across genre and release decade."""
    if limit < 1:
        raise ValueError("Selection size must be positive")
    digest = hashlib.sha256(dataset.read_bytes()).hexdigest()
    settings = {"dataset_url": DATASET, "dataset_sha256": digest,
                "method": "contemporary-genre-decade-round-robin-v1", "limit": limit}
    if output.exists():
        previous: Json = json.loads(output.read_text(encoding="utf-8"))
        if previous["settings"] != settings:
            raise ValueError("Existing selection has different inputs")
        return previous
    groups: dict[tuple[str, int], deque[Json]] = defaultdict(deque)
    excluded: Counter[str] = Counter()
    with dataset.open(encoding="utf-8-sig", newline="") as source:
        for number, row in enumerate(csv.DictReader(source), 1):
            try:
                published = datetime.strptime(row["reviewed"], "%B %d, %Y").date()
                year = int(row["year_released"])
                if published.year > 2022:
                    excluded["after_cutoff"] += 1
                    continue
                if not published.year - 1 <= year <= published.year:
                    excluded["outside_contemporary_frame"] += 1
                    continue
                if not all(row.get(k, "").strip() for k in ("artist", "album", "genre", "small_text")):
                    excluded["incomplete_metadata"] += 1
                    continue
                if row["artist"] == "Daft Punk" and row["album"] == "Random Access Memories":
                    excluded["prior_development_album"] += 1
                    continue
                entry: Json = {"row_number": number, "row_id": _hash(row), "row": row,
                         "published": published.isoformat()}
                groups[(row["genre"].split(" / ")[0], year // 10 * 10)].append(entry)
            except (KeyError, TypeError, ValueError):
                excluded["invalid_metadata"] += 1
    for key, entries in groups.items():
        groups[key] = deque(sorted(entries, key=lambda e: e["row_id"]))
    selected: list[Json] = []
    artists: set[str] = set()
    while any(groups.values()) and len(selected) < limit:
        for key in sorted(groups):
            while groups[key] and groups[key][0]["row"]["artist"].casefold() in artists:
                groups[key].popleft()
            if groups[key] and len(selected) < limit:
                entry = groups[key].popleft()
                selected.append(entry)
                artists.add(entry["row"]["artist"].casefold())
    result: Json = {"schema_version": 1, "settings": settings, "excluded": dict(excluded), "reviews": selected}
    result["selection_id"] = _hash(result)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as target:
        json.dump(result, target, indent=2, ensure_ascii=False)
    return result


def _normal(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value).casefold() if c.isalnum())


def _artist(release: Json) -> str:
    return "".join(c.get("name", "") + (c.get("joinphrase") or "") for c in release.get("artist-credit", []))


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _validate_selection(selection: Json) -> None:
    if selection.get("selection_id") != _hash({k: v for k, v in selection.items() if k != "selection_id"}):
        raise ValueError("Selection content hash mismatch")


def _validate_response(url: str, response: Json | None) -> None:
    if response is None:
        return
    try:
        search = "query=" in url
        releases = response["releases"] if search else [response]
        if not isinstance(releases, list):
            raise ValueError()
        if search and not isinstance(response.get("count"), int):
            raise ValueError()
        for release in releases:
            UUID(release["id"])
            if not isinstance(release["title"], str) or not isinstance(release["artist-credit"], list):
                raise ValueError()
            if not all(isinstance(c["name"], str) for c in release["artist-credit"]):
                raise ValueError()
            for credit in release["artist-credit"]:
                if credit.get("joinphrase") is not None and not isinstance(credit["joinphrase"], str):
                    raise ValueError()
            for field in ("disambiguation", "date", "country", "status"):
                if release.get(field) is not None and not isinstance(release[field], str):
                    raise ValueError()
            if release.get("media") is not None:
                if not isinstance(release["media"], list) or not all(isinstance(m, dict) for m in release["media"]):
                    raise ValueError()
            if not search:
                if release["id"] != url.split("/release/")[1].split("?")[0]:
                    raise ValueError()
                if not all(isinstance(release[k], str) for k in ("date", "country", "status")):
                    raise ValueError()
                if not isinstance(release["media"], list) or not release["media"]:
                    raise ValueError()
                for medium in release["media"]:
                    if not isinstance(medium["tracks"], list) or not medium["tracks"]:
                        raise ValueError()
                    for track in medium["tracks"]:
                        UUID(track["recording"]["id"])
                        if not isinstance(track["title"], str) or not isinstance(track["recording"]["title"], str):
                            raise ValueError()
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ProviderFailure("invalid_response") from None


def discover_editions(selection: Json, output: Path, *, get_json: GetJson | None = None) -> Json:
    """Cache MusicBrainz candidates; never turn a search ranking into approval."""
    _validate_selection(selection)
    if not selection["reviews"]:
        raise ValueError("No eligible reviews in the fixed selection")
    cache = output / "responses"
    cache.mkdir(parents=True, exist_ok=True)
    attempt = output / f"discovery-{uuid4()}.json"
    next_request = 0.0

    def request(url: str) -> Json | None:
        nonlocal next_request
        if not url.startswith("https://musicbrainz.org/ws/2/release/"):
            raise ValueError("Preparation permits only MusicBrainz release requests")
        path = cache / f"{_hash(url)}.json"
        if path.exists():
            entry = json.loads(path.read_text(encoding="utf-8"))
            if entry["url"] != url or entry["sha256"] != _hash(entry["response"]):
                raise ValueError("Cached response hash mismatch")
            response: Json | None = entry["response"]
            try:
                _validate_response(url, response)
                return response
            except ProviderFailure:
                (output / f"invalid-{uuid4()}.json").write_text(json.dumps(entry), encoding="utf-8")
        if get_json is None:
            time.sleep(max(0, next_request - time.monotonic()))
            next_request = time.monotonic() + 3.0
        response = (get_json or fetch_json)(url)
        entry = {"url": url, "sha256": _hash(response), "response": response}
        try:
            _validate_response(url, response)
        except ProviderFailure:
            (output / f"invalid-{uuid4()}.json").write_text(json.dumps(entry), encoding="utf-8")
            raise
        path.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        return response

    results: list[Json] = []
    for selected in selection["reviews"]:
        row = selected["row"]
        # Quoted Lucene values must not introduce new search clauses.
        query = f'release:"{_escape(row["album"])}" AND artist:"{_escape(row["artist"])}"'
        url = "https://musicbrainz.org/ws/2/release/?" + urlencode({"query": query, "fmt": "json", "limit": 100})
        result: Json = {"row_id": selected["row_id"], "search_url": url,
                        "state": "missing", "candidates": [], "proposal": None}
        try:
            search = request(url)
            if search is not None:
                if not isinstance(search.get("releases"), list):
                    raise ProviderFailure("invalid_search_response")
                result["search_truncated"] = search["count"] > len(search["releases"])
                matches = [r for r in search["releases"]
                           if _normal(r["title"]) == _normal(row["album"])
                           and _normal(_artist(r)) == _normal(row["artist"])
                           and r.get("status") == "Official"
                           and str(r.get("date", ""))[:4] == row["year_released"]
                           and r.get("country")
                           and not any(word in (r.get("disambiguation") or "").casefold()
                                       for word in ("bonus", "deluxe", "expanded", "remaster", "anniversary"))]
                matches.sort(key=lambda r: (r.get("country") != "US", r.get("country") != "GB",
                                            not any(m.get("format") == "CD" for m in (r.get("media") or [])),
                                            r.get("date", ""), r["id"]))
                result["candidates"] = matches
                if matches:
                    release_url = f'https://musicbrainz.org/ws/2/release/{matches[0]["id"]}?inc=recordings+artist-credits&fmt=json'
                    result["proposal_url"] = release_url
                    result["proposal"] = request(release_url)
                    result["state"] = "needs_review" if result["proposal"] else "missing"
                elif search["releases"]:
                    result["state"] = "ambiguous"
        except (ProviderFailure, KeyError, TypeError, AttributeError) as exc:
            result["state"] = "operational_failure"
            result["reason"] = str(exc) if isinstance(exc, ProviderFailure) else "invalid_response"
        results.append(result)
        # Partial ledgers survive interruption; response cache permits an offline resume.
        report: Json = {"schema_version": 1, "selection_id": selection["selection_id"], "reviews": results}
        attempt.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (output / "discovery.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


class EditionDecision(Contract):
    row_id: Text
    release_id: UUID
    rationale: Text
    passage: Text
    version: Literal["studio", "live", "remix"]
    version_evidence: str | None = None


class Decisions(Contract):
    selection_id: Text
    decisions: list[EditionDecision] = Field(min_length=1)
    deferred: dict[str, Text] = Field(default_factory=dict)


def export_candidates(selection: Json, discovery: Json, decisions: Json, output: Path) -> Json:
    """Export explicitly reviewed editions and retain every unapproved outcome."""
    _validate_selection(selection)
    approved = Decisions.model_validate(decisions)
    if approved.selection_id != selection["selection_id"] or discovery["selection_id"] != approved.selection_id:
        raise ValueError("Selection identity mismatch")
    by_decision = {d.row_id: d for d in approved.decisions}
    if len(by_decision) != len(approved.decisions):
        raise ValueError("Duplicate edition decisions")
    selected_ids = {r["row_id"] for r in selection["reviews"]}
    if not by_decision.keys() <= selected_ids:
        raise ValueError("Decision outside fixed selection")
    if not approved.deferred.keys() <= selected_ids or approved.deferred.keys() & by_decision.keys():
        raise ValueError("Deferred decisions must be distinct selected reviews")
    discovered = {r["row_id"]: r for r in discovery["reviews"]}
    candidates: list[CoverageCandidate] = []
    ledger = []
    for selected in selection["reviews"]:
        row_id, row = selected["row_id"], selected["row"]
        result = discovered.get(row_id, {"state": "not_attempted", "proposal": None})
        entry = {"row_id": row_id, "row_number": selected["row_number"], "artist": row["artist"],
                 "album": row["album"], "state": result["state"], "reason": result.get("reason")}
        if row_id in approved.deferred:
            entry.update(state="ambiguous", reason=approved.deferred[row_id], discovery_state=result["state"])
        if row_id in by_decision:
            decision = by_decision[row_id]
            if not decision.passage.strip() or not decision.rationale.strip():
                raise ValueError("Passage and rationale must contain text")
            release = result["proposal"]
            if (result["state"] != "needs_review" or not release or release.get("id") != str(decision.release_id)
                    or _normal(release.get("title", "")) != _normal(row["album"])
                    or _normal(_artist(release)) != _normal(row["artist"])
                    or release.get("date", "")[:4] != row["year_released"]
                    or release.get("status") != "Official"):
                raise ValueError("Decision must match a discovered original-year official edition")
            if not any(decision.passage in row.get(field, "") for field in ("small_text", "review")):
                raise ValueError("Passage must be verbatim review evidence")
            if decision.version != "studio" and not any(
                    (decision.version_evidence or "\0") in row.get(field, "") for field in ("small_text", "review")):
                raise ValueError("Live/remix version evidence must be verbatim")
            tracks = [t for m in release["media"] for t in m["tracks"]]
            if decision.version == "studio" and any(
                    any(word in (t["title"] + " " + t["recording"].get("disambiguation", "")).casefold()
                        for word in ("(live", "[live", "remix", "bonus track")) for t in tracks):
                raise ValueError("Version-specific tracks require an explicit live/remix decision")
            provenance = f'{DATASET}#sha256={selection["settings"]["dataset_sha256"]}&row={selected["row_number"]}'
            review = ReviewInput.model_validate({
                "source": provenance, "dataset_source": provenance,
                "artist": _artist(release), "album": release["title"], "published": selected["published"],
                "edition_id": release["id"], "edition_date": release["date"], "country": release["country"],
                "track_titles": [t["title"] for t in tracks], "resolution_note": decision.rationale,
                "passages": [{"text": decision.passage, "scope": "album"}],
            })
            unique: dict[UUID, str] = {}
            for track in tracks:
                rid = UUID(track["recording"]["id"])
                if rid in unique:
                    if unique[rid] != track["title"]:
                        raise ValueError("Conflicting titles for shared recording ID")
                    continue
                unique[rid] = track["title"]
                candidates.append(CoverageCandidate(recording_id=rid, track_title=track["title"],
                    genre=row["genre"], review=review, version=decision.version, version_evidence=decision.version_evidence))
            entry.update(state="approved", release_id=str(decision.release_id), recordings=len(unique),
                         rationale=decision.rationale, passage=decision.passage)
        ledger.append(entry)
    pool = CoverageInput(candidates=candidates)
    report = {"schema_version": 1, "selection_id": selection["selection_id"],
              "decisions_sha256": _hash(decisions), "candidate_pool_sha256": _hash(pool.model_dump(mode="json")),
              "unique_recordings": len({c.recording_id for c in candidates}),
              "relationships": len(candidates), "states": dict(Counter(r["state"] for r in ledger)), "reviews": ledger}
    output.mkdir(parents=True, exist_ok=True)
    (output / "candidates.json").write_text(pool.model_dump_json(indent=2), encoding="utf-8")
    (output / "preparation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["select", "discover", "export"])
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--discovery", type=Path)
    parser.add_argument("--decisions", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "select":
            result = select_reviews(args.input, args.output / "selection.json", limit=args.limit)
        else:
            selection = json.loads(args.input.read_text(encoding="utf-8-sig"))
            if args.command == "discover":
                result = discover_editions(selection, args.output)
            else:
                if not args.discovery or not args.decisions:
                    parser.error("export requires --discovery and --decisions")
                result = export_candidates(selection,
                    json.loads(args.discovery.read_text(encoding="utf-8-sig")),
                    json.loads(args.decisions.read_text(encoding="utf-8-sig")), args.output)
        print(json.dumps({k: v for k, v in result.items() if k != "reviews"}, indent=2))
        return 1 if any(r.get("state") == "operational_failure" for r in result["reviews"]) else 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(1, f"Preparation failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
