"""Shared driver location decoding for room switches and light functions."""

import re
import unicodedata
from collections import Counter


def match_existing_area(name, areas):
    """Return a unique existing area ID by name or alias; never create an area."""

    def normalized(value):
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())

    wanted = normalized(name or "")
    if not wanted:
        return None
    matches = {
        area.id
        for area in areas
        if wanted in {normalized(label) for label in (area.name, *getattr(area, "aliases", ()))}
    }
    return next(iter(matches)) if len(matches) == 1 else None


def decode_name(text: str) -> str:
    # SxTool uses XmlConvert.EncodeName, including escaped spaces/punctuation.
    return re.sub(r"_x([0-9a-fA-F]{4})_", lambda m: chr(int(m[1], 16)), text)


def location_labels(root) -> dict[str, tuple[str, str | None]]:
    """Keep full paths, qualifying repeated room names by their parent locations."""
    locations = {
        node.findtext("unique_id"): (
            decode_name(node.findtext("name", "")).strip(),
            node.findtext("parent_id"),
            node.findtext("family"),
        )
        for node in root.findall("locations/location")
        if node.findtext("unique_id")
    }
    containers = {
        "Location__InstallationRoot",
        "Location__House",
        "Location__Floor",
        "Location__Cabinet",
    }
    counts = Counter(name for name, _, family in locations.values() if family not in containers)
    result = {}
    for uid, (name, _, family) in locations.items():
        current, seen, path, physical_path = uid, set(), [], []
        while current in locations and current not in seen:
            seen.add(current)
            label, parent, kind = locations[current]
            if label:
                path.append(label)
                if kind not in {"Location__InstallationRoot", "Location__House"}:
                    physical_path.append(label)
            current = parent
        if current in seen:
            continue  # Malformed cyclic paths must not produce an area assignment.
        area = None
        if name and family not in containers:
            area = name if counts[name] == 1 else " / ".join(reversed(physical_path))
        result[uid] = (" / ".join(reversed(path)), area)
    return result
