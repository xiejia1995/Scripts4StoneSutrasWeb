#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Enrich-places-geo.py
======================

Step 3 (optional, separate from extraction): add coordinates, geo_source,
and a Chinese-Wikipedia link to each <place> in authorities_places.xml.

This is deliberately a separate script from Gemini-place-extractor.py:
  - it doesn't need Gemini at all -- it talks to OpenStreetMap's Nominatim
    geocoder and the Wikipedia search API instead, so it works the same way
    regardless of whether authorities_places.xml came from Approach A (the
    Gemini API script) or Approach B (the Gemini web app, by hand) -- see
    README.md.
  - you'll often want to re-run just this step on its own, e.g. after
    manually fixing a name in the XML, without repeating extraction.

Usage:
    pip install -r requirements_geo.txt
    python Enrich-places-geo.py --in output/authorities_places.xml --out output/authorities_places.xml

(passing the same path to --in and --out edits the file in place; the script
reads the whole tree into memory first, so this is safe)

What it does for each <place>:
    1. Geocode via OSM Nominatim, trying the pinyin part of name_en first and
       falling back to name_zh -> <coordinates><lat>/<lon></coordinates> +
       <geo_source>OSM</geo_source>
    2. Search Chinese Wikipedia using name_zh -> <Wikipedia_link>
    3. If a place already has coordinates / a Wikipedia link, it is left
       alone on a re-run (pass --redo-existing to force a re-fetch of
       everything).
    4. If nothing is found for a place, <geo_source>None</geo_source> is
       still written (matching the target schema), and no <coordinates> /
       <Wikipedia_link> element is added.

Politeness / rate limits (please respect these -- this hits shared public
services, not something billed to your own account):
    - Nominatim's usage policy requires a descriptive User-Agent and at most
      1 request/second. Edit USER_AGENT below to include real contact info
      before running this against more than a handful of places -- Nominatim
      will block generic/anonymous user agents.
    - For heavy use (hundreds+ of places), consider a paid geocoding API or
      your own Nominatim instance instead of the public one.

Accuracy note: OSM Nominatim and Wikipedia search are both doing
free-text matching. For historical/small places (a monastery, a cliff, a
Republican-era village) they will often return nothing, or occasionally the
wrong place if the name is ambiguous. Treat this script's output as a first
pass to be spot-checked, not a final authority file.
"""

from __future__ import annotations

import argparse
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
WIKI_API_URLS = {
    "zh": "https://zh.wikipedia.org/w/api.php",
    "en": "https://en.wikipedia.org/w/api.php",
}
WIKI_ARTICLE_BASE = {
    "zh": "https://zh.wikipedia.org/wiki/",
    "en": "https://en.wikipedia.org/wiki/",
}

# REQUIRED by Nominatim's usage policy: identify yourself with real contact
# info, or your requests may get silently blocked.
USER_AGENT = "authorities-places-enrichment-script/1.0 (contact: replace-with-your-email@example.com)"

REQUEST_PAUSE_SECONDS = 1.1  # Nominatim allows max 1 req/sec; small margin added


def geocode_osm(*queries: str) -> tuple[str, str] | None:
    """Try each query in order (e.g. pinyin, then name_zh) and return
    (lat, lon) as strings for the first one that gets a hit, or None."""
    for query in queries:
        if not query:
            continue
        try:
            resp = requests.get(
                NOMINATIM_URL,
                params={"q": query, "format": "json", "limit": 1},
                headers={"User-Agent": USER_AGENT},
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            print(f"   !! geocoding request failed for {query!r}: {exc}")
            data = None
        time.sleep(REQUEST_PAUSE_SECONDS)
        if data:
            return data[0]["lat"], data[0]["lon"]
    return None


def find_wikipedia_link(name_zh: str, name_en_pinyin: str) -> str | None:
    """Search Chinese Wikipedia first (name_zh), then fall back to English
    Wikipedia (the pinyin/gloss form) if nothing turned up. Return a full
    article URL, or None if neither search found a reasonable match."""
    queries = [("zh", name_zh), ("en", name_en_pinyin)]
    for lang, query in queries:
        if not query:
            continue
        try:
            resp = requests.get(
                WIKI_API_URLS[lang],
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "format": "json",
                    "srlimit": 1,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            print(f"   !! wikipedia ({lang}) search failed for {query!r}: {exc}")
            data = None
        time.sleep(REQUEST_PAUSE_SECONDS)
        hits = (data or {}).get("query", {}).get("search", [])
        if hits:
            title = hits[0]["title"]
            return WIKI_ARTICLE_BASE[lang] + quote(title.replace(" ", "_"))
    return None


def rebuild_place_element(
    place: ET.Element,
    name_zh: str,
    name_en: str,
    mentioned_in_tei: str,
    wiki_link: str | None,
    lat: str | None,
    lon: str | None,
    geo_source: str,
) -> None:
    """Replace a <place>'s children with a fixed, schema-matching order:
    name_zh, name_en, Wikipedia_link?, coordinates?, geo_source, mentioned_in_TEI.
    """
    for child in list(place):
        place.remove(child)

    ET.SubElement(place, "name_zh").text = name_zh
    ET.SubElement(place, "name_en").text = name_en
    if wiki_link:
        ET.SubElement(place, "Wikipedia_link").text = wiki_link
    if lat and lon:
        coords = ET.SubElement(place, "coordinates")
        ET.SubElement(coords, "lat").text = lat
        ET.SubElement(coords, "lon").text = lon
    ET.SubElement(place, "geo_source").text = geo_source
    ET.SubElement(place, "mentioned_in_TEI").text = mentioned_in_tei


def enrich(in_xml: Path, out_xml: Path, redo_existing: bool) -> None:
    tree = ET.parse(in_xml)
    root = tree.getroot()
    places = root.findall("place")
    if not places:
        sys.exit(f"No <place> elements found in {in_xml} -- is this really an authorities_places.xml file?")
    print(f"{len(places)} places to process.")

    for i, place in enumerate(places, 1):
        place_id = place.get("id", "?")
        name_zh = (place.findtext("name_zh") or "").strip()
        name_en = (place.findtext("name_en") or "").strip()
        mentioned_in_tei = (place.findtext("mentioned_in_TEI") or "").strip()
        print(f"[{i}/{len(places)}] {place_id} ({name_zh} / {name_en})")

        existing_lat = place.findtext("coordinates/lat")
        existing_lon = place.findtext("coordinates/lon")
        existing_geo_source = place.findtext("geo_source")
        existing_wiki = place.findtext("Wikipedia_link")

        lat, lon, geo_source = existing_lat, existing_lon, existing_geo_source
        if redo_existing or not (existing_lat and existing_lon):
            # name_en is often "Pinyin/English gloss" -- geocoders do much
            # better on the bare pinyin/romanized form than on the gloss;
            # fall back to the Chinese name if the pinyin form finds nothing.
            pinyin = name_en.split("/")[0].strip()
            result = geocode_osm(pinyin, name_zh)
            if result:
                lat, lon = result
                geo_source = "OSM"
            else:
                lat, lon = None, None
                geo_source = existing_geo_source or "None"
                print("   no coordinates found")

        wiki_link = existing_wiki
        if redo_existing or not existing_wiki:
            pinyin = name_en.split("/")[0].strip()
            wiki_link = find_wikipedia_link(name_zh, pinyin)
            if not wiki_link:
                print("   no Wikipedia page found")

        rebuild_place_element(
            place,
            name_zh=name_zh,
            name_en=name_en,
            mentioned_in_tei=mentioned_in_tei,
            wiki_link=wiki_link,
            lat=lat,
            lon=lon,
            geo_source=geo_source or "None",
        )

    ET.indent(root, space="  ")
    tree.write(out_xml, encoding="UTF-8", xml_declaration=True)
    print(f"Done. Enriched XML written to {out_xml}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="in_xml", required=True, type=Path, help="authorities_places.xml to read")
    parser.add_argument("--out", dest="out_xml", required=True, type=Path, help="where to write the enriched XML")
    parser.add_argument(
        "--redo-existing",
        action="store_true",
        help="re-fetch coordinates/Wikipedia links even for places that already have them",
    )
    args = parser.parse_args()

    if USER_AGENT.endswith("example.com)"):
        print(
            "WARNING: please edit USER_AGENT at the top of this script with your real "
            "contact info before running -- Nominatim's usage policy requires this and "
            "may block generic user agents.",
            file=sys.stderr,
        )

    enrich(args.in_xml, args.out_xml, redo_existing=args.redo_existing)


if __name__ == "__main__":
    main()