"""
Build and query a hybrid (vector + BM25) retrieval index over the counsel corpus.

Usage:
    python retrieval.py "indemnification cap"          # search (builds index first if needed)
    python retrieval.py --build                         # rebuild index only
    python retrieval.py --build "indemnification cap"   # rebuild then search
    python retrieval.py --type contract "force majeure"
    python retrieval.py --matter M-2024-018 "liability cap"
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import chromadb
import voyageai
from dotenv import load_dotenv
from rank_bm25 import BM25Okapi

load_dotenv()

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
CONTRACTS_DIR = DATA_DIR / "contracts"
CASELAW_DIR = DATA_DIR / "caselaw"
CHROMA_DIR = BASE_DIR / "chroma"
BM25_PKL = CHROMA_DIR / "bm25.pkl"

CHUNK_SIZE = 3200     # chars ≈ 800 tokens
CHUNK_OVERLAP = 400   # chars ≈ 100 tokens
CASELAW_MIN_BYTES = 2048  # skip stub files from CourtListener
COLLECTION_NAME = "counsel"
VOYAGE_MODEL = "voyage-law-2"
# Free tier: 3 RPM, 10K TPM.  10 chunks × 800 tok = 8K < 10K limit.
# Standard tier (after adding payment method): raise to 128.
VOYAGE_BATCH = 100  # 100 × ~960 tok ≈ 96K < 120K per-request limit
VOYAGE_SLEEP = 0


# ---------------------------------------------------------------------------
# Document loading
# ---------------------------------------------------------------------------

def _load_matters() -> dict[str, list[str]]:
    """Return {contract_slug: [matter_ids]} from matters.json."""
    matters_path = DATA_DIR / "matters.json"
    if not matters_path.exists():
        return {}
    slug_to_matters: dict[str, list[str]] = {}
    for m in json.loads(matters_path.read_text()):
        for slug in m.get("contract_ids", []):
            slug_to_matters.setdefault(slug, []).append(m["matter_id"])
    return slug_to_matters


def load_documents() -> tuple[list[dict], list[str]]:
    """Return (docs, skipped_filenames). Each doc has text + metadata fields."""
    slug_to_matters = _load_matters()
    docs: list[dict] = []
    skipped: list[str] = []

    for txt_path in sorted(CONTRACTS_DIR.glob("*.txt")):
        slug = txt_path.stem
        json_path = CONTRACTS_DIR / f"{slug}.json"
        meta = json.loads(json_path.read_text()) if json_path.exists() else {}
        docs.append({
            "doc_id": slug,
            "doc_type": "contract",
            "source_path": str(txt_path),
            "text": txt_path.read_text(encoding="utf-8"),
            "title": meta.get("title", slug),
            "citation_or_party": ", ".join(meta.get("party_names", [])),
            "matter_ids": slug_to_matters.get(slug, []),
        })

    for txt_path in sorted(CASELAW_DIR.glob("*.txt")):
        if txt_path.stat().st_size < CASELAW_MIN_BYTES:
            skipped.append(txt_path.name)
            continue
        slug = txt_path.stem
        json_path = CASELAW_DIR / f"{slug}.json"
        meta = json.loads(json_path.read_text()) if json_path.exists() else {}
        docs.append({
            "doc_id": slug,
            "doc_type": "caselaw",
            "source_path": str(txt_path),
            "text": txt_path.read_text(encoding="utf-8"),
            "title": meta.get("case_name", slug),
            "citation_or_party": meta.get("citation", ""),
            "matter_ids": [],
        })

    return docs, skipped


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def chunk_document(doc: dict) -> list[dict]:
    text = doc["text"]
    chunks: list[dict] = []
    start = 0
    idx = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append({
                "id": f"{doc['doc_id']}__chunk{idx}",
                "text": chunk_text,
                "metadata": {
                    "doc_id": doc["doc_id"],
                    "doc_type": doc["doc_type"],
                    "source_path": doc["source_path"],
                    "chunk_index": idx,
                    # pipe-delimited so Chroma $contains works on individual IDs
                    "matter_ids": "|".join(doc["matter_ids"]),
                    "title": doc["title"][:256],
                    "citation_or_party": doc["citation_or_party"][:256],
                },
            })
            idx += 1
        start += CHUNK_SIZE - CHUNK_OVERLAP
    return chunks


# ---------------------------------------------------------------------------
# Index build / load
# ---------------------------------------------------------------------------

def _get_voyage() -> voyageai.Client:
    api_key = os.getenv("VOYAGE_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("VOYAGE_API_KEY not set in .env")
    return voyageai.Client(api_key=api_key)


def _embed(
    voyage: voyageai.Client,
    texts: list[str],
    input_type: str,
    checkpoint_path: Path | None = None,
) -> list[list[float]]:
    """Embed texts in batches with rate-limit backoff and optional checkpoint resume."""
    import time

    # Load checkpoint if available
    start_batch = 0
    embeddings: list[list[float]] = []
    if checkpoint_path and checkpoint_path.exists():
        with open(checkpoint_path, "rb") as f:
            ckpt = pickle.load(f)
        embeddings = ckpt["embeddings"]
        start_batch = ckpt["next_batch"]
        print(f"  ↩  Resumed from checkpoint at batch {start_batch}")

    n = len(texts)
    batches = list(range(0, n, VOYAGE_BATCH))

    for bi, i in enumerate(batches):
        if bi < start_batch:
            continue
        batch = texts[i: i + VOYAGE_BATCH]
        for attempt in range(8):
            try:
                result = voyage.embed(batch, model=VOYAGE_MODEL, input_type=input_type)
                embeddings.extend(result.embeddings)
                done = min(i + VOYAGE_BATCH, n)
                print(f"  {done}/{n} embedded  (batch {bi+1}/{len(batches)})", end="\r")
                # Save checkpoint after every batch
                if checkpoint_path:
                    with open(checkpoint_path, "wb") as f:
                        pickle.dump({"embeddings": embeddings, "next_batch": bi + 1}, f)
                # Throttle: respect free-tier TPM window
                if done < n and VOYAGE_SLEEP > 0:
                    time.sleep(VOYAGE_SLEEP)
                break
            except Exception as e:
                if "RateLimit" in type(e).__name__ or "rate" in str(e).lower():
                    wait = min(60 * (attempt + 1), 300)
                    print(f"\n  ⏳ rate-limited, waiting {wait}s (attempt {attempt+1}/8)…")
                    time.sleep(wait)
                else:
                    raise
        else:
            raise RuntimeError(
                f"Embedding failed after 8 retries at batch {bi}. "
                f"Re-run to resume from checkpoint."
            )

    # Clean up checkpoint on success
    if checkpoint_path and checkpoint_path.exists():
        checkpoint_path.unlink()
    print()
    return embeddings


IndexBundle = tuple  # (chroma_client, collection, bm25, chunk_ids, all_chunks)


def build_index(force: bool = False, sample: int | None = None) -> IndexBundle:
    CHROMA_DIR.mkdir(exist_ok=True)
    chroma = chromadb.PersistentClient(path=str(CHROMA_DIR))

    # Fast path: both Chroma collection and BM25 pkl exist (skip if sampling)
    if not force and not sample and BM25_PKL.exists():
        collection = chroma.get_or_create_collection(COLLECTION_NAME)
        if collection.count() > 0:
            print(f"[index] Loaded existing index — {collection.count()} chunks in Chroma")
            with open(BM25_PKL, "rb") as f:
                bm25_data = pickle.load(f)
            return (chroma, collection,
                    bm25_data["bm25"], bm25_data["chunk_ids"], bm25_data["chunks"])

    # Full (or sampled) build
    docs, skipped = load_documents()
    if sample:
        docs = docs[:sample]
        print(f"[index] --sample {sample}: using first {len(docs)} documents")
    else:
        print(f"[index] {len(docs)} documents loaded")

    all_chunks: list[dict] = []
    for doc in docs:
        all_chunks.extend(chunk_document(doc))
    n_chunks = len(all_chunks)
    n_batches = (n_chunks + VOYAGE_BATCH - 1) // VOYAGE_BATCH
    est_min = int(n_batches * VOYAGE_SLEEP / 60) if VOYAGE_SLEEP else 0
    print(f"[index] {n_chunks} chunks — {n_batches} batches")
    if est_min > 2:
        print(f"[index] ⏱  Free-tier estimate: ~{est_min} min  "
              f"(add payment method at dashboard.voyageai.com to set VOYAGE_SLEEP=0)")

    # Embed with checkpoint resume support
    voyage = _get_voyage()
    ckpt_path = CHROMA_DIR / "embed_checkpoint.pkl"
    print(f"[index] Embedding with {VOYAGE_MODEL} …")
    texts = [c["text"] for c in all_chunks]
    embeddings = _embed(voyage, texts, input_type="document", checkpoint_path=ckpt_path)

    # Wipe + recreate collection so upsert is idempotent
    try:
        chroma.delete_collection(COLLECTION_NAME)
    except Exception:
        pass
    collection = chroma.create_collection(COLLECTION_NAME)

    # Upsert in batches (Chroma handles large payloads better in chunks)
    CHROMA_BATCH = 100
    for i in range(0, len(all_chunks), CHROMA_BATCH):
        batch_chunks = all_chunks[i: i + CHROMA_BATCH]
        batch_embs = embeddings[i: i + CHROMA_BATCH]
        collection.upsert(
            ids=[c["id"] for c in batch_chunks],
            embeddings=batch_embs,
            documents=[c["text"] for c in batch_chunks],
            metadatas=[c["metadata"] for c in batch_chunks],
        )
    print(f"[index] {collection.count()} chunks stored in Chroma at {CHROMA_DIR}")

    # BM25
    tokenized = [c["text"].lower().split() for c in all_chunks]
    bm25 = BM25Okapi(tokenized)
    chunk_ids = [c["id"] for c in all_chunks]
    with open(BM25_PKL, "wb") as f:
        pickle.dump({"bm25": bm25, "chunk_ids": chunk_ids, "chunks": all_chunks}, f)
    print(f"[index] BM25 index saved → {BM25_PKL}")

    if skipped:
        print(f"\n[index] Skipped {len(skipped)} caselaw stubs (< {CASELAW_MIN_BYTES} B):")
        for name in skipped:
            print(f"  • {name}")

    return chroma, collection, bm25, chunk_ids, all_chunks


# ---------------------------------------------------------------------------
# Hybrid search
# ---------------------------------------------------------------------------

def _build_where(doc_type_filter: str | None, matter_id_filter: str | None) -> dict | None:
    conditions = []
    if doc_type_filter:
        conditions.append({"doc_type": {"$eq": doc_type_filter}})
    if matter_id_filter:
        # matter_ids stored as "|M-2024-018|M-2024-031|" — $contains matches substring
        conditions.append({"matter_ids": {"$contains": matter_id_filter}})
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


def _normalize(scores: list[float]) -> list[float]:
    if not scores:
        return []
    mn, mx = min(scores), max(scores)
    if mx == mn:
        return [1.0] * len(scores)
    return [(s - mn) / (mx - mn) for s in scores]


def hybrid_search(
    query: str,
    top_k: int = 8,
    doc_type_filter: str | None = None,
    matter_id_filter: str | None = None,
    *,
    chroma_collection,
    bm25: BM25Okapi,
    chunk_ids: list[str],
    all_chunks: list[dict],
    voyage_client: voyageai.Client,
) -> list[dict]:
    where = _build_where(doc_type_filter, matter_id_filter)
    n_results = max(1, min(top_k * 4, chroma_collection.count()))

    def _vector():
        emb = voyage_client.embed(
            [query], model=VOYAGE_MODEL, input_type="query"
        ).embeddings[0]
        res = chroma_collection.query(
            query_embeddings=[emb],
            n_results=n_results,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        ids_ = res["ids"][0]
        # L2 distance → similarity: lower distance = higher score
        scores_ = [1.0 / (1.0 + d) for d in res["distances"][0]]
        return ids_, scores_, res["metadatas"][0], res["documents"][0]

    def _bm25():
        raw = bm25.get_scores(query.lower().split())
        scored = []
        for i, (cid, score) in enumerate(zip(chunk_ids, raw)):
            m = all_chunks[i]["metadata"]
            if doc_type_filter and m["doc_type"] != doc_type_filter:
                continue
            if matter_id_filter and matter_id_filter not in m["matter_ids"]:
                continue
            scored.append((cid, score, m, all_chunks[i]["text"]))
        scored.sort(key=lambda x: x[1], reverse=True)
        top = scored[:n_results]
        return (
            [x[0] for x in top],
            [x[1] for x in top],
            [x[2] for x in top],
            [x[3] for x in top],
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        vec_f = pool.submit(_vector)
        bm25_f = pool.submit(_bm25)
        v_ids, v_scores, v_metas, v_docs = vec_f.result()
        b_ids, b_scores, b_metas, b_docs = bm25_f.result()

    norm_v = _normalize(v_scores)
    norm_b = _normalize(b_scores)

    merged: dict[str, dict] = {}
    for cid, score, meta, doc in zip(v_ids, norm_v, v_metas, v_docs):
        merged[cid] = {"score": 0.6 * score, "metadata": meta, "text": doc}
    for cid, score, meta, doc in zip(b_ids, norm_b, b_metas, b_docs):
        if cid in merged:
            merged[cid]["score"] += 0.4 * score
        else:
            merged[cid] = {"score": 0.4 * score, "metadata": meta, "text": doc}

    return sorted(merged.values(), key=lambda x: x["score"], reverse=True)[:top_k]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Counsel hybrid retrieval")
    parser.add_argument("query", nargs="?", help="Search query")
    parser.add_argument("--build", action="store_true", help="Force rebuild index")
    parser.add_argument("--sample", type=int, default=None, metavar="N",
                        help="Index only first N docs (quick test on free Voyage tier)")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--type", dest="doc_type", choices=["contract", "caselaw"],
                        help="Filter by document type")
    parser.add_argument("--matter", dest="matter_id", help="Filter contracts by matter ID")
    args = parser.parse_args()

    _, collection, bm25, chunk_ids, all_chunks = build_index(
        force=args.build or bool(args.sample),
        sample=args.sample,
    )

    if not args.query:
        print("[retrieval] Index ready. Pass a query to search.")
        return

    voyage = _get_voyage()
    results = hybrid_search(
        args.query,
        top_k=args.top_k,
        doc_type_filter=args.doc_type,
        matter_id_filter=args.matter_id,
        chroma_collection=collection,
        bm25=bm25,
        chunk_ids=chunk_ids,
        all_chunks=all_chunks,
        voyage_client=voyage,
    )

    print(f'\nTop {len(results)} results for "{args.query}"\n{"─" * 60}')
    for i, r in enumerate(results, 1):
        meta = r["metadata"]
        snippet = r["text"][:300].replace("\n", " ")
        print(f"\n#{i}  [{meta['doc_type'].upper()}]  {meta['title'][:72]}")
        if meta.get("citation_or_party"):
            print(f"     {meta['citation_or_party']}")
        print(f"     score={r['score']:.3f}  chunk={meta['chunk_index']}")
        print(f"     {snippet}…")


if __name__ == "__main__":
    main()
