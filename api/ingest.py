"""
Ingest legal data into /api/data:
  - 25 CUAD contracts  → data/contracts/{slug}.txt + .json
  - ~12 CourtListener opinions → data/caselaw/{slug}.txt + .json
  - 3 synthetic matters  → data/matters.json

Run:  python ingest.py
      python ingest.py --refresh   (force re-download)
"""

import argparse
import ast
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx
from datasets import load_dataset
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
CONTRACTS_DIR = DATA_DIR / "contracts"
CASELAW_DIR = DATA_DIR / "caselaw"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def slugify(text: str, max_len: int = 80) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")[:max_len]


def classify_contract_type(title: str) -> str:
    """
    Map CUAD contract titles to 5 buckets matching the matters in matters.json.
    CUAD contains no employment/MSA contracts by those names, so we broaden:
      msa         → outsourcing / alliance / service / collaboration agreements
      license     → any license / franchise agreement
      employment  → consulting / agency / endorsement / sponsorship / branding
                    (talent/contractor flavour, closest to employment in CUAD)
      distribution → distributor / supply / reseller / transportation
      other       → joint venture / IP / maintenance / everything else
    """
    t = title.upper()
    if any(x in t for x in [
        "OUTSOURC", "ALLIANCE", "SERVICE AGREEMENT", "SERVICES AGREEMENT",
        "MASTER SERVICE", " MSA", "MASTER SERVICES",
    ]):
        return "msa"
    if any(x in t for x in ["LICENSE", "LICENS", "LICENCE", "FRANCHISE"]):
        return "license"
    if any(x in t for x in [
        "CONSULTING", "CONSULTANT", "AGENCY", "ENDORSEMENT",
        "SPONSORSHIP", "BRANDING", "PROMOTION",
    ]):
        return "employment"
    if any(x in t for x in [
        "DISTRIBUTOR", "DISTRIBUTION", "SUPPLY", "SUPPLIER",
        "RESELLER", "TRANSPORTATION",
    ]):
        return "distribution"
    return "other"


def parse_answers(raw) -> list[str]:
    if isinstance(raw, dict):
        return raw.get("text", [])
    if isinstance(raw, str):
        try:
            return ast.literal_eval(raw).get("text", [])
        except Exception:
            return []
    return []


# ---------------------------------------------------------------------------
# Contracts — CUAD via chenghao/cuad_qa
# ---------------------------------------------------------------------------

def ingest_contracts(refresh: bool = False) -> list[dict]:
    CONTRACTS_DIR.mkdir(parents=True, exist_ok=True)

    print("\n[contracts] Loading chenghao/cuad_qa from HuggingFace …")
    ds = load_dataset("chenghao/cuad_qa", split="train")
    print(f"[contracts] {len(ds):,} QA rows loaded")

    # Collapse rows → one entry per contract; collect party names from the
    # "Parties" question type that CUAD annotates.
    contracts: dict[str, dict] = {}
    for row in ds:
        title = row["title"]
        if title not in contracts:
            contracts[title] = {
                "title": title,
                "context": row["context"],
                "contract_type": classify_contract_type(title),
                "parties": [],
            }
        if row["question"].strip().lower() == "parties":
            texts = parse_answers(row["answers"])
            if texts:
                contracts[title]["parties"] = texts

    print(f"[contracts] {len(contracts):,} unique contracts found")

    # Bucket by type
    buckets: dict[str, list] = {
        "msa": [], "license": [], "employment": [], "distribution": [], "other": []
    }
    for c in contracts.values():
        buckets[c["contract_type"]].append(c)

    targets = {"msa": 5, "license": 5, "employment": 5, "distribution": 5, "other": 5}
    selected: list[dict] = []
    for ct, want in targets.items():
        pool = buckets[ct]
        got = pool[:want]
        if len(got) < want:
            print(f"  ⚠  only {len(got)}/{want} for type '{ct}'")
        selected.extend(got)

    print(f"[contracts] Saving {len(selected)} contracts …")
    saved = []
    for c in selected:
        slug = slugify(c["title"])
        txt_path = CONTRACTS_DIR / f"{slug}.txt"
        json_path = CONTRACTS_DIR / f"{slug}.json"

        if txt_path.exists() and json_path.exists() and not refresh:
            saved.append({**c, "slug": slug})
            continue

        txt_path.write_text(c["context"], encoding="utf-8")
        meta = {
            "id": slug,
            "title": c["title"],
            "contract_type": c["contract_type"],
            "party_names": c["parties"],
            "source": "CUAD",
        }
        json_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        saved.append({**meta, "slug": slug, "context": c["context"]})

    return saved


# ---------------------------------------------------------------------------
# Case law — CourtListener v4
# ---------------------------------------------------------------------------

SEARCH_QUERIES = [
    "limitation of liability enforceability",
    "indemnification clause breach",
    "contract interpretation ambiguity",
    "material adverse change clause",
]


def _fetch_opinion_text(client: httpx.Client, opinion_id: int) -> str:
    """Try to get plain text for a single opinion record."""
    try:
        r = client.get(
            f"https://www.courtlistener.com/api/rest/v4/opinions/{opinion_id}/",
            timeout=20,
        )
        if r.status_code == 200:
            data = r.json()
            for field in ("plain_text", "html_with_citations", "html_lawbox",
                          "html_columbia", "html"):
                val = data.get(field, "")
                if val and val.strip():
                    # Strip HTML tags for plain text storage
                    val = re.sub(r"<[^>]+>", " ", val)
                    val = re.sub(r" {2,}", " ", val)
                    return val.strip()
    except Exception as e:
        print(f"  ⚠  opinion text fetch failed for {opinion_id}: {e}")
    return ""


def ingest_caselaw(refresh: bool = False) -> list[dict]:
    CASELAW_DIR.mkdir(parents=True, exist_ok=True)

    token = os.getenv("COURTLISTENER_API_TOKEN", "").strip()
    headers = {"Authorization": f"Token {token}"} if token else {}
    if not token:
        print("[caselaw] ⚠  No COURTLISTENER_API_TOKEN — running unauthenticated "
              "(full opinion text may not be available)")

    seen_cluster_ids: set[int] = set()
    saved: list[dict] = []

    with httpx.Client(headers=headers, timeout=30) as client:
        for query in SEARCH_QUERIES:
            print(f'\n[caselaw] Searching: "{query}"')
            r = None
            for attempt in range(4):
                try:
                    r = client.get(
                        "https://www.courtlistener.com/api/rest/v4/search/",
                        params={
                            "q": query,
                            "type": "o",
                            "order_by": "score desc",
                            "page_size": 3,
                        },
                    )
                    if r.status_code == 429:
                        wait = 10 * (attempt + 1)
                        print(f"  ⏳ rate-limited, waiting {wait}s …")
                        time.sleep(wait)
                        continue
                    r.raise_for_status()
                    break
                except httpx.HTTPStatusError as e:
                    print(f"  ✗  search failed ({e.response.status_code}): {e}")
                    r = None
                    break
            if r is None or not r.is_success:
                continue

            results = r.json().get("results", [])
            fetched = 0
            for op in results:
                if fetched >= 3:
                    break

                cluster_id: int = op["cluster_id"]
                if cluster_id in seen_cluster_ids:
                    continue
                seen_cluster_ids.add(cluster_id)

                case_name: str = op.get("caseName") or op.get("caseNameFull") or ""
                citations: list = op.get("citation") or []
                primary_citation: str = citations[0] if citations else ""
                court: str = op.get("court") or op.get("court_id") or ""
                date_filed: str = op.get("dateFiled") or ""
                nested_opinion = (op.get("opinions") or [{}])[0]
                opinion_id: int = nested_opinion.get("id", cluster_id)
                # Snippet is the best public text — 300-500 chars of the opinion header
                search_snippet: str = nested_opinion.get("snippet", "").strip()

                slug = slugify(f"{cluster_id}-{case_name[:50]}")
                txt_path = CASELAW_DIR / f"{slug}.txt"
                json_path = CASELAW_DIR / f"{slug}.json"

                if txt_path.exists() and json_path.exists() and not refresh:
                    print(f"  • {slug}  [cached]")
                    saved.append({"slug": slug, "case_name": case_name})
                    fetched += 1
                    continue

                # Priority: (1) authenticated full text, (2) search snippet, (3) posture fields
                text = _fetch_opinion_text(client, opinion_id)
                if not text:
                    text = search_snippet
                if not text:
                    text = " ".join(filter(None, [
                        op.get("posture", ""),
                        op.get("procedural_history", ""),
                        op.get("syllabus", ""),
                    ]))
                if not text:
                    text = f"[No text available — {case_name}]"

                txt_path.write_text(text, encoding="utf-8")

                meta = {
                    "id": str(cluster_id),
                    "case_name": case_name,
                    "citation": primary_citation,
                    "court": court,
                    "date_filed": date_filed,
                    "source": "CourtListener",
                }
                json_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                print(f"  ✓ {slug}  ({primary_citation or 'no citation'})")
                saved.append({"slug": slug, "case_name": case_name, **meta})
                fetched += 1

                time.sleep(1.0)  # be polite

    return saved


# ---------------------------------------------------------------------------
# Matters — synthetic glue
# ---------------------------------------------------------------------------

def write_matters(contracts: list[dict], refresh: bool = False) -> None:
    matters_path = DATA_DIR / "matters.json"
    if matters_path.exists() and not refresh:
        print("\n[matters] matters.json already exists — skipping")
        return

    # Assign contracts to matters by type
    by_type: dict[str, list[str]] = {
        "msa": [], "license": [], "employment": [], "distribution": [], "other": []
    }
    for c in contracts:
        ct = c.get("contract_type") or c.get("id", "")
        slug = c.get("slug") or c.get("id", "")
        bucket = ct if ct in by_type else "other"
        by_type[bucket].append(slug)

    msa = by_type["msa"]
    dist = by_type["distribution"]
    lic = by_type["license"]
    emp = by_type["employment"]
    other = by_type["other"]

    # M-2024-018: M&A — needs MSA + distribution contracts (~10)
    helios_ids = (msa + dist)[:10]
    # M-2024-031: Software license renegotiation — license + some other (~8)
    aurora_ids = (lic + other[:3])[:8]
    # M-2025-002: Employment separation — employment + remaining (~7)
    northwind_ids = (emp + other[3:])[:7]

    matters = [
        {
            "matter_id": "M-2024-018",
            "name": "Project Helios — TechCo Acquisition of VendorCorp",
            "partner_name": "Sarah Chen",
            "status": "active",
            "opened_date": "2024-03-12",
            "contract_ids": helios_ids,
        },
        {
            "matter_id": "M-2024-031",
            "name": "Aurora Software License Renegotiation",
            "partner_name": "David Okafor",
            "status": "active",
            "opened_date": "2024-07-01",
            "contract_ids": aurora_ids,
        },
        {
            "matter_id": "M-2025-002",
            "name": "Northwind Employment Separation Wave",
            "partner_name": "Priya Nair",
            "status": "active",
            "opened_date": "2025-01-15",
            "contract_ids": northwind_ids,
        },
    ]

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    matters_path.write_text(json.dumps(matters, indent=2), encoding="utf-8")
    print(f"\n[matters] Written {len(matters)} matters to {matters_path}")
    for m in matters:
        print(f"  {m['matter_id']}: {m['name']}  ({len(m['contract_ids'])} contracts)")


# ---------------------------------------------------------------------------
# Inventory report
# ---------------------------------------------------------------------------

def print_inventory() -> None:
    print("\n" + "=" * 60)
    print("INVENTORY")
    print("=" * 60)

    contracts = sorted(CONTRACTS_DIR.glob("*.txt")) if CONTRACTS_DIR.exists() else []
    print(f"\n  Contracts:  {len(contracts):>3}  ({CONTRACTS_DIR})")
    for p in contracts[:5]:
        print(f"    {p.stem}")
    if len(contracts) > 5:
        print(f"    … and {len(contracts) - 5} more")

    opinions = sorted(CASELAW_DIR.glob("*.txt")) if CASELAW_DIR.exists() else []
    print(f"\n  Opinions:   {len(opinions):>3}  ({CASELAW_DIR})")
    for p in opinions:
        print(f"    {p.stem}")

    matters_path = DATA_DIR / "matters.json"
    if matters_path.exists():
        matters = json.loads(matters_path.read_text())
        print(f"\n  Matters:    {len(matters):>3}  ({matters_path})")
        for m in matters:
            print(f"    {m['matter_id']}  {m['name']}  "
                  f"({len(m['contract_ids'])} contracts)")
    else:
        print("\n  Matters:      0  (not yet created)")

    print()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest legal data corpus")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force re-download even if files already exist",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("COUNSEL DATA INGEST")
    print("=" * 60)

    contracts = ingest_contracts(refresh=args.refresh)
    print(f"\n[contracts] Done — {len(contracts)} contracts saved")

    opinions = ingest_caselaw(refresh=args.refresh)
    print(f"\n[caselaw] Done — {len(opinions)} opinions saved")

    write_matters(contracts, refresh=args.refresh)

    print_inventory()

    n_c = len(list(CONTRACTS_DIR.glob("*.txt"))) if CONTRACTS_DIR.exists() else 0
    n_o = len(list(CASELAW_DIR.glob("*.txt"))) if CASELAW_DIR.exists() else 0
    matters_ok = (DATA_DIR / "matters.json").exists()

    if n_c < 25 or n_o < 10 or not matters_ok:
        print("⚠  Some targets not met — check warnings above")
        sys.exit(1)
    print("✓ All targets met (25 contracts, ≥10 opinions, matters.json)")


if __name__ == "__main__":
    main()
