#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gemini-place-extractor.py
==========================

This is "Approach A" of the 3-step pipeline described in README.md:

  Step 1 (this script, --phase extract): call the Gemini API locally, once
          per candidate file, and write places_raw.csv.
  Step 2 (this script, --phase build-xml): de-duplicate places_raw.csv and
          emit authorities_places.xml. This step is IDENTICAL for Approach B
          (pasting files into the Gemini web app by hand) -- as long as your
          manually-assembled places_raw.csv has the same columns, this phase
          doesn't care where the CSV came from.
  Step 3 (separate script, enrich_places_geo.py, optional): add coordinates
          and Wikipedia links to authorities_places.xml.

What --phase extract does:
  1. Walk a local `data/` folder, keep only the XML files whose root element
     is TEI (`{http://www.tei-c.org/ns/1.0}TEI`) or a catalog `c:object`
     record (`{http://exist-db.org/ns/catalog}object`).
  2. Send each file to Gemini ONE AT A TIME (batching many files in a single
     prompt makes Gemini drop entries -- this mirrors the caution in the
     original workflow note), asking it to list every place name mentioned:
     Chinese form, pinyin, an English gloss, the place type, and the source
     filename. Per-character rubbing/engraving measurement blocks are
     stripped out first (see STRIP_LOCAL_NAMES) since they're pure noise for
     this purpose.

What --phase build-xml does:
  3. De-duplicate the collected rows and assign each unique place an ID
     derived from its pinyin (spaces -> underscores).
  4. Emit a final `authorities_places.xml` in the target schema.

Usage
-----
    pip install -r requirements.txt
    export GEMINI_API_KEY="your-key-here"          # or GOOGLE_API_KEY

    # do everything in one go
    python Gemini-place-extractor.py --data-dir ./data --out-dir ./output

    # or split into two phases (useful because phase 1 is the slow / paid one)
    python Gemini-place-extractor.py --phase extract   --data-dir ./data --out-dir ./output
    python Gemini-place-extractor.py --phase build-xml --out-dir ./output

    # if you went the manual/web-Gemini route instead (Approach B, see
    # README.md), skip --phase extract, hand-assemble output/places_raw.csv
    # yourself, then just run:
    python Gemini-place-extractor.py --phase build-xml --out-dir ./output

Outputs land in --out-dir:
    places_raw.csv                    -- one row per (place, source file), NOT deduplicated
    authorities_places_deduped.csv    -- one row per unique place, for manual proofreading
    authorities_places.xml            -- the final XML in the target schema (before geo enrichment)

The de-duplicated CSV is meant to be reviewed by a human before you commit to
the final XML -- Gemini's pinyin/gloss output will not always be perfect,
and a scholarly gazetteer is exactly the kind of thing worth a manual pass.

This script does NOT fill in coordinates / geo_source / Wikipedia_link.
That's step 3 -- run enrich_places_geo.py on authorities_places.xml
afterwards if you want those fields.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

# ---------------------------------------------------------------------------
# CONFIG — adjust these to match your actual file layout / schema
# ---------------------------------------------------------------------------

# gemini-3.5-flash: fast + cheap, generally available, good default.
# gemini-3.1-pro: higher accuracy on obscure/rare place names, costs more
# and is slower — worth switching to if you spot-check the output and find
# too many misses on unusual toponyms.
MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")

# Namespaces used to recognize the two file categories, based on an actual
# sample c:object file you shared. A "TEI" file has root element {TEI_NS}TEI.
# A "c:object" file has root element {CATALOG_NS}object (the "c:" prefix maps
# to CATALOG_NS; ElementTree resolves by URI, not by the literal prefix
# string, so this is robust even if a file uses a different prefix letter).
TEI_NS = "http://www.tei-c.org/ns/1.0"
CATALOG_NS = "http://exist-db.org/ns/catalog"
XLINK_NS = "http://www.w3.org/1999/xlink"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

# Keep the original-looking prefixes when we re-serialize cleaned XML, instead
# of ElementTree's default ns0/ns1/ns2 -- purely cosmetic/token-saving, makes
# no difference to what Gemini can read out of the content.
ET.register_namespace("", TEI_NS)
ET.register_namespace("c", CATALOG_NS)
ET.register_namespace("xlink", XLINK_NS)
ET.register_namespace("xsi", XSI_NS)

# Per-character rubbing/engraving measurements (column, row, height, width,
# engraving depth, condition grade ...) found inside c:object inscription
# records. This is pure paleographic measurement data with zero place-name
# content, but it can be the bulk of the file (hundreds of <c:character>
# entries) -- stripped out before the file is sent to Gemini, both to save
# tokens/cost and so it doesn't dilute the place-name signal.
STRIP_LOCAL_NAMES = {"character-dimensions"}

MAX_FILE_CHARS = 120_000  # truncate very large files before sending to Gemini
REQUEST_PAUSE_SECONDS = 1.0  # gentle pacing between API calls

RAW_CSV_COLUMNS = ["name_zh", "pinyin", "english_gloss", "type", "source_file"]

PLACE_SCHEMA = {
    "type": "object",
    "properties": {
        "places": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name_zh": {
                        "type": "string",
                        "description": "Chinese name of the place, exactly as it appears in the document",
                    },
                    "pinyin": {
                        "type": "string",
                        "description": (
                            "Hanyu Pinyin romanization of the Chinese name, "
                            "syllables separated by spaces, no hyphens, no tone numbers"
                        ),
                    },
                    "english_gloss": {
                        "type": "string",
                        "description": (
                            "A short idiomatic English translation of the name if one is "
                            "natural (e.g. 'Breast Mountain' for 乳山); empty string if none"
                        ),
                    },
                    "type": {
                        "type": "string",
                        "description": (
                            "Best short category label, e.g. Mountain, Village, Town, "
                            "County, Province, District, City, River, Lake, Monastery, "
                            "Cave, Cliff, Gate, Peak, Ridge, Valley, Pool, Reservoir, "
                            "Park, Institution, Site, Country, Continent, Stupa, Cloister"
                        ),
                    },
                },
                "required": ["name_zh", "pinyin", "type"],
            },
        }
    },
    "required": ["places"],
}

PROMPT_TEMPLATE = """You are helping build a gazetteer from a scholarly TEI/XML corpus about
historical sites in China.

Read the XML document below and list every distinct place name it mentions:
mountains, villages, towns, counties, provinces, districts, cities, rivers,
lakes, monasteries, caves, cliffs, gates, peaks, ridges, valleys, pools,
reservoirs, parks, institutions, generic archaeological sites, countries,
continents, and similar geographic or institutional place names.

For each place give:
- name_zh: the Chinese form exactly as written in the document
- pinyin: Hanyu Pinyin romanization (syllables separated by spaces, no hyphens)
- english_gloss: a short idiomatic English translation if one is natural,
  otherwise leave it as an empty string
- type: the best short category label

List each distinct place only once, even if it is mentioned many times.
Ignore person names, book/text titles, and dates. If you are not confident
something is actually a place, leave it out rather than guessing.

Document filename: {filename}

XML content:
{content}
"""


# ---------------------------------------------------------------------------
# Phase 1: find candidate files and call Gemini on each one
# ---------------------------------------------------------------------------

def classify_root(root_tag: str) -> tuple[bool, bool]:
    """Return (is_tei, is_cobject) from an ElementTree root tag like '{uri}localname'."""
    is_tei = root_tag == f"{{{TEI_NS}}}TEI"
    is_cobject = root_tag == f"{{{CATALOG_NS}}}object"
    return is_tei, is_cobject


def find_target_files(data_dir: Path) -> list[Path]:
    hits = []
    skipped = []
    for path in sorted(data_dir.rglob("*.xml")):
        try:
            root_tag = ET.parse(path).getroot().tag
        except ET.ParseError as exc:
            skipped.append((path, str(exc)))
            continue
        is_tei, is_cobject = classify_root(root_tag)
        if is_tei or is_cobject:
            hits.append(path)
    if skipped:
        print(f"  (skipped {len(skipped)} file(s) that failed to parse as XML, e.g. {skipped[0][0].name}: {skipped[0][1]})")
    return hits


def clean_content(path: Path) -> str:
    """Parse the file and strip noisy per-character epigraphic detail before
    handing the document to Gemini -- keeps the prompt shorter and cheaper
    and keeps the place-name signal from getting diluted by measurement data.
    Falls back to the raw file text if parsing fails for any reason."""
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return path.read_text(encoding="utf-8", errors="ignore")
    root = tree.getroot()
    for parent in root.iter():
        for child in list(parent):
            local = child.tag.split("}")[-1]
            if local in STRIP_LOCAL_NAMES:
                parent.remove(child)
    return ET.tostring(root, encoding="unicode")


def build_client():
    from google import genai  # pip install google-genai

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        sys.exit("Set GEMINI_API_KEY (or GOOGLE_API_KEY) in your environment before running this script.")
    return genai.Client(api_key=api_key)


def extract_places_from_file(client, model: str, path: Path) -> list[dict]:
    from google.genai import types

    content = clean_content(path)
    if len(content) > MAX_FILE_CHARS:
        content = content[:MAX_FILE_CHARS]
        print(f"  (warning: {path.name} truncated to {MAX_FILE_CHARS} chars)")

    prompt = PROMPT_TEMPLATE.format(filename=path.name, content=content)
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=PLACE_SCHEMA,
            temperature=0.1,
        ),
    )
    data = json.loads(response.text)

    rows = []
    for place in data.get("places", []):
        rows.append(
            {
                "name_zh": (place.get("name_zh") or "").strip(),
                "pinyin": (place.get("pinyin") or "").strip(),
                "english_gloss": (place.get("english_gloss") or "").strip(),
                "type": (place.get("type") or "").strip(),
                "source_file": path.stem,
            }
        )
    return rows


def phase_extract(data_dir: Path, out_csv: Path, model: str) -> None:
    client = build_client()
    files = find_target_files(data_dir)
    if not files:
        sys.exit(
            f"No TEI / c:object XML files found under {data_dir}. "
            f"Check classify_root() / TEI_NS / CATALOG_NS at the top of this script -- "
            f"they must match your files' actual root namespace + tag."
        )
    print(f"Found {len(files)} candidate files.")

    write_header = not out_csv.exists()
    with out_csv.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RAW_CSV_COLUMNS)
        if write_header:
            writer.writeheader()
        for i, path in enumerate(files, 1):
            print(f"[{i}/{len(files)}] {path.relative_to(data_dir)}")
            try:
                rows = extract_places_from_file(client, model, path)
            except Exception as exc:  # keep going even if one file fails
                print(f"  !! failed on {path.name}: {exc}")
                continue
            for row in rows:
                writer.writerow(row)
            f.flush()
            time.sleep(REQUEST_PAUSE_SECONDS)

    print(f"Done. Raw (non-deduplicated) rows written to {out_csv}")


# ---------------------------------------------------------------------------
# Phase 2: de-duplicate and build the final XML
# ---------------------------------------------------------------------------

def normalize_key(name_zh: str, pinyin: str) -> tuple[str, str]:
    return (name_zh.strip(), re.sub(r"\s+", " ", pinyin.strip().lower()))


def slug_id(pinyin: str, english_gloss: str = "") -> str:
    base = pinyin.strip() or english_gloss.strip() or "Unknown"
    base = re.sub(r"\s+", "_", base)
    # keep letters/digits/underscore plus the apostrophe/curly-quote/hyphen
    # characters that already show up in this kind of romanization
    base = re.sub(r"[^\w'\u2019\-]", "", base, flags=re.UNICODE)
    return base or "Unknown"


def dedupe_and_merge(rows: list[dict]) -> list[dict]:
    merged: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = normalize_key(row["name_zh"], row["pinyin"])
        if key not in merged:
            merged[key] = {
                "name_zh": row["name_zh"],
                "pinyin": row["pinyin"],
                "english_gloss": row["english_gloss"],
                "type": row["type"],
                "sources": set(),
            }
        entry = merged[key]
        entry["sources"].add(row["source_file"])
        if not entry["english_gloss"] and row["english_gloss"]:
            entry["english_gloss"] = row["english_gloss"]
        if not entry["type"] and row["type"]:
            entry["type"] = row["type"]
    return list(merged.values())


def assign_ids(entries: list[dict]) -> list[dict]:
    used: dict[str, dict] = {}
    for entry in entries:
        base = slug_id(entry["pinyin"], entry["english_gloss"])
        candidate = base
        n = 2
        while candidate in used:
            candidate = f"{base}_{n}"
            n += 1
        used[candidate] = entry
        entry["id"] = candidate
    return entries


def build_name_en(entry: dict) -> str:
    pinyin = entry["pinyin"].strip()
    gloss = entry["english_gloss"].strip()
    if pinyin and gloss and gloss.lower() != pinyin.lower():
        return f"{pinyin}/{gloss}"
    return pinyin or gloss


def phase_build_xml(raw_csv: Path, dedup_csv: Path, out_xml: Path) -> None:
    with raw_csv.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    entries = dedupe_and_merge(rows)
    entries = assign_ids(entries)
    entries.sort(key=lambda e: e["id"])

    with dedup_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["id", "type", "name_zh", "pinyin", "english_gloss", "mentioned_in_TEI"]
        )
        writer.writeheader()
        for e in entries:
            writer.writerow(
                {
                    "id": e["id"],
                    "type": e["type"],
                    "name_zh": e["name_zh"],
                    "pinyin": e["pinyin"],
                    "english_gloss": e["english_gloss"],
                    "mentioned_in_TEI": ",".join(sorted(e["sources"])),
                }
            )
    print(f"De-duplicated CSV written to {dedup_csv} -- review/correct it before trusting the XML.")

    root = ET.Element("places")
    for e in entries:
        place = ET.SubElement(root, "place", {"id": e["id"], "type": e["type"] or "Unknown"})
        ET.SubElement(place, "name_zh").text = e["name_zh"]
        ET.SubElement(place, "name_en").text = build_name_en(e)
        ET.SubElement(place, "mentioned_in_TEI").text = ",".join(sorted(e["sources"]))

    ET.indent(root, space="  ")
    ET.ElementTree(root).write(out_xml, encoding="UTF-8", xml_declaration=True)
    print(f"Final XML written to {out_xml}")


# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", default="data", type=Path, help="folder containing the source XML files")
    parser.add_argument("--out-dir", default="output", type=Path, help="folder to write CSV/XML outputs into")
    parser.add_argument("--model", default=MODEL_NAME, help=f"Gemini model id (default: {MODEL_NAME})")
    parser.add_argument(
        "--phase",
        choices=["extract", "build-xml", "all"],
        default="all",
        help="run just the (slow/paid) extraction step, just the local dedupe+build step, or both",
    )
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    raw_csv = args.out_dir / "places_raw.csv"
    dedup_csv = args.out_dir / "authorities_places_deduped.csv"
    out_xml = args.out_dir / "authorities_places.xml"

    if args.phase in ("extract", "all"):
        phase_extract(args.data_dir, raw_csv, args.model)

    if args.phase in ("build-xml", "all"):
        if not raw_csv.exists():
            sys.exit(f"{raw_csv} not found -- run the extract phase first.")
        phase_build_xml(raw_csv, dedup_csv, out_xml)


if __name__ == "__main__":
    main()