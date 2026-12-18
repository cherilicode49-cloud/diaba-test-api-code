import json
import logging
import os
import threading
from collections import OrderedDict

import faiss
import numpy as np
import requests
from django.conf import settings

from diabaApp import models

logger = logging.getLogger(__name__)

_INDEX_LOCK = threading.Lock()
_FAISS_INDEX = None
_PRODUCT_IDS = None
_INDEX_PROVIDER = None
_INDEX_MODEL = None

_QUERY_CACHE_LOCK = threading.Lock()
_QUERY_EMBED_CACHE = OrderedDict()
_MAX_QUERY_CACHE = 1000

_LOCAL_MODEL_LOCK = threading.Lock()
_LOCAL_MODEL = None
_LOCAL_MODEL_NAME = None

_DEFAULT_MIN_SCORE = 0.42


def _get_setting(name, default=""):
    return getattr(settings, name, None) or os.environ.get(name, default)


def get_ai_provider_config():
    """
    Resolve active embedding provider and credentials from Django settings or environment.
    Returns (provider, api_key, model) or (None, None, None) if not configured.
    """
    preferred = (_get_setting("AI_SEARCH_PROVIDER", "auto") or "auto").strip().lower()
    gemini_key = (_get_setting("GEMINI_API_KEY") or _get_setting("GOOGLE_API_KEY") or "").strip()
    openai_key = (_get_setting("OPENAI_API_KEY") or "").strip()

    if preferred == "local":
        model = _get_setting("AI_LOCAL_EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2")
        return "local", "local", model

    if preferred == "gemini" or (preferred == "auto" and gemini_key):
        if gemini_key:
            model = _get_setting("AI_EMBEDDING_MODEL", "gemini-embedding-001")
            return "gemini", gemini_key, model

    if preferred == "openai" or (preferred == "auto" and openai_key):
        if openai_key:
            model = _get_setting("AI_EMBEDDING_MODEL", "text-embedding-3-small")
            return "openai", openai_key, model

    try:
        import sentence_transformers  # noqa: F401
        model = _get_setting("AI_LOCAL_EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2")
        return "local", "local", model
    except ImportError:
        pass

    return None, None, None


def is_semantic_search_configured():
    provider, api_key, _ = get_ai_provider_config()
    return bool(provider and api_key)


def _cache_dir():
    base = getattr(settings, "BASE_DIR", os.getcwd())
    path = os.path.join(str(base), "faiss_cache")
    os.makedirs(path, exist_ok=True)
    return path


def _cache_paths():
    cdir = _cache_dir()
    return (
        os.path.join(cdir, "semantic_products.index"),
        os.path.join(cdir, "semantic_products_ids.json"),
        os.path.join(cdir, "semantic_products_meta.json"),
    )


def _normalize_vectors(arr):
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return (arr / norms).astype(np.float32)


def _embed_texts_gemini(texts, api_key, model, task_type="RETRIEVAL_DOCUMENT", timeout=15):
    model_path = model if model.startswith("models/") else f"models/{model}"
    if len(texts) == 1:
        url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:embedContent?key={api_key}"
        payload = {
            "model": model_path,
            "content": {"parts": [{"text": texts[0]}]},
            "taskType": task_type,
        }
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
        vec = resp.json()["embedding"]["values"]
        return _normalize_vectors(np.array([vec], dtype=np.float32))

    url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:batchEmbedContents?key={api_key}"
    payload = {
        "requests": [
            {
                "model": model_path,
                "content": {"parts": [{"text": t}]},
                "taskType": task_type,
            }
            for t in texts
        ]
    }
    resp = requests.post(url, json=payload, timeout=timeout)
    resp.raise_for_status()
    vecs = [item["values"] for item in resp.json()["embeddings"]]
    return _normalize_vectors(np.array(vecs, dtype=np.float32))


def _embed_texts_openai(texts, api_key, model, timeout=15):
    url = "https://api.openai.com/v1/embeddings"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "input": texts,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = sorted(resp.json()["data"], key=lambda item: item["index"])
    vecs = [item["embedding"] for item in data]
    return _normalize_vectors(np.array(vecs, dtype=np.float32))


def _get_local_model(model_name):
    global _LOCAL_MODEL, _LOCAL_MODEL_NAME
    with _LOCAL_MODEL_LOCK:
        if _LOCAL_MODEL is not None and _LOCAL_MODEL_NAME == model_name:
            return _LOCAL_MODEL
        from sentence_transformers import SentenceTransformer
        _LOCAL_MODEL = SentenceTransformer(model_name)
        _LOCAL_MODEL_NAME = model_name
        return _LOCAL_MODEL


def _embed_texts_local(texts, model_name):
    st_model = _get_local_model(model_name)
    vecs = st_model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return np.array(vecs, dtype=np.float32)


def embed_texts(texts, is_query=False, timeout=15):
    """
    Generate L2-normalized float32 embeddings for a list of strings.
    Returns numpy array of shape (len(texts), dim) or None if unconfigured/failed.
    """
    provider, api_key, model = get_ai_provider_config()
    if not provider or not api_key or not texts:
        return None

    clean_texts = [str(t or "").strip()[:2000] or "product" for t in texts]
    if provider == "local":
        return _embed_texts_local(clean_texts, model)
    if provider == "gemini":
        task = "RETRIEVAL_QUERY" if is_query else "RETRIEVAL_DOCUMENT"
        return _embed_texts_gemini(clean_texts, api_key, model, task_type=task, timeout=timeout)
    if provider == "openai":
        return _embed_texts_openai(clean_texts, api_key, model, timeout=timeout)
    return None


def _get_query_embedding(query_text):
    provider, _, model = get_ai_provider_config()
    if not provider:
        return None
    cache_key = (provider, model, query_text.lower())
    with _QUERY_CACHE_LOCK:
        cached = _QUERY_EMBED_CACHE.get(cache_key)
        if cached is not None:
            _QUERY_EMBED_CACHE.move_to_end(cache_key)
            return cached

    vec = embed_texts([query_text], is_query=True, timeout=4)
    if vec is None:
        return None

    with _QUERY_CACHE_LOCK:
        _QUERY_EMBED_CACHE[cache_key] = vec
        if len(_QUERY_EMBED_CACHE) > _MAX_QUERY_CACHE:
            _QUERY_EMBED_CACHE.popitem(last=False)
    return vec


def build_product_document(product):
    """Build bilingual, attribute-rich text describing a ProductDetail for embedding."""
    parts = []
    if product.product_name:
        parts.append(product.product_name.strip())
    if product.product_name_french and product.product_name_french.strip() != (product.product_name or "").strip():
        parts.append(product.product_name_french.strip())

    if product.category:
        cat_parts = [c for c in [product.category.category, product.category.category_french] if c]
        if cat_parts:
            parts.append("Category: " + " / ".join(cat_parts))

    if product.subcategory:
        sub_parts = [s for s in [product.subcategory.subcategory, product.subcategory.subcategory_french] if s]
        if sub_parts:
            parts.append("Subcategory: " + " / ".join(sub_parts))

    tags = [t.tag for t in product.tag.all() if getattr(t, "tag", None)]
    if tags:
        parts.append("Tags: " + ", ".join(tags))

    if product.color:
        parts.append(f"Color: {product.color}")
    if product.material:
        parts.append(f"Material: {product.material}")

    desc = (product.description or "").strip()
    if desc:
        parts.append(desc[:300])
    desc_fr = (product.description_french or "").strip()
    if desc_fr and desc_fr != desc:
        parts.append(desc_fr[:300])

    return " | ".join(parts)


def build_semantic_index(batch_size=50, progress_callback=None):
    """
    Embed all active, non-deleted products and persist the FAISS IndexFlatIP to disk.
    Returns (total_indexed, provider, model).
    """
    global _FAISS_INDEX, _PRODUCT_IDS, _INDEX_PROVIDER, _INDEX_MODEL

    provider, api_key, model = get_ai_provider_config()
    if not provider or not api_key:
        raise RuntimeError(
            "No AI embedding API key configured. Set GEMINI_API_KEY or OPENAI_API_KEY in settings or environment."
        )

    qs = (
        models.ProductDetail.objects.filter(status="Active", is_deleted=False)
        .select_related("category", "subcategory")
        .prefetch_related("tag")
        .order_by("id")
    )
    products = list(qs)
    if not products:
        raise RuntimeError("No active products found to index.")

    all_vecs = []
    all_ids = []

    for start in range(0, len(products), batch_size):
        batch = products[start : start + batch_size]
        docs = [build_product_document(p) for p in batch]
        vecs = embed_texts(docs, is_query=False, timeout=30)
        if vecs is None or len(vecs) != len(batch):
            raise RuntimeError(f"Failed to embed product batch starting at {start}")
        all_vecs.append(vecs)
        all_ids.extend(p.id for p in batch)
        if progress_callback:
            progress_callback(min(start + len(batch), len(products)), len(products))

    matrix = np.vstack(all_vecs).astype(np.float32)
    index = faiss.IndexFlatIP(matrix.shape[1])
    index.add(matrix)

    idx_path, ids_path, meta_path = _cache_paths()
    faiss.write_index(index, idx_path)
    with open(ids_path, "w", encoding="utf-8") as f:
        json.dump(all_ids, f)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({"provider": provider, "model": model, "count": len(all_ids)}, f)

    with _INDEX_LOCK:
        _FAISS_INDEX = index
        _PRODUCT_IDS = all_ids
        _INDEX_PROVIDER = provider
        _INDEX_MODEL = model

    return len(all_ids), provider, model


def _load_semantic_index():
    global _FAISS_INDEX, _PRODUCT_IDS, _INDEX_PROVIDER, _INDEX_MODEL

    provider, _, model = get_ai_provider_config()
    if not provider:
        return None, None

    with _INDEX_LOCK:
        if _FAISS_INDEX is not None and _PRODUCT_IDS is not None and _INDEX_PROVIDER == provider and _INDEX_MODEL == model:
            return _FAISS_INDEX, _PRODUCT_IDS

        idx_path, ids_path, meta_path = _cache_paths()
        if not (os.path.exists(idx_path) and os.path.exists(ids_path) and os.path.exists(meta_path)):
            return None, None

        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            if meta.get("provider") != provider or meta.get("model") != model:
                return None, None
            index = faiss.read_index(idx_path)
            with open(ids_path, "r", encoding="utf-8") as f:
                ids = json.load(f)
            _FAISS_INDEX = index
            _PRODUCT_IDS = ids
            _INDEX_PROVIDER = provider
            _INDEX_MODEL = model
            return _FAISS_INDEX, _PRODUCT_IDS
        except Exception as exc:
            logger.warning("Failed to load semantic FAISS index: %s", exc)
            return None, None


def ai_related_product_ids(query_text, top_k=30, min_score=None):
    """
    Return semantically related ProductDetail IDs ordered by cosine similarity.
    Falls back to [] if API key or FAISS index is not ready.
    """
    q = str(query_text or "").strip()
    if not q or not is_semantic_search_configured():
        return []

    index, product_ids = _load_semantic_index()
    if index is None or not product_ids:
        return []

    try:
        q_vec = _get_query_embedding(q)
        if q_vec is None:
            return []
        threshold = min_score if min_score is not None else float(_get_setting("AI_SEARCH_MIN_SCORE", _DEFAULT_MIN_SCORE))
        k = min(max(int(top_k), 1), len(product_ids))
        scores, idxs = index.search(q_vec, k)
        results = []
        for score, idx in zip(scores[0], idxs[0]):
            if idx < 0 or idx >= len(product_ids):
                continue
            if float(score) >= threshold:
                results.append(product_ids[idx])
        return results
    except Exception as exc:
        logger.warning("Semantic product search failed: %s", exc)
        return []


_WARMUP_STARTED = False
_WARMUP_LOCK = threading.Lock()


def warmup_semantic_search_async():
    """Preload FAISS index and local embedding model in a background daemon thread."""
    global _WARMUP_STARTED
    with _WARMUP_LOCK:
        if _WARMUP_STARTED:
            return
        _WARMUP_STARTED = True

    def _run():
        try:
            provider, _, model = get_ai_provider_config()
            if not provider:
                return
            _load_semantic_index()
            if provider == "local":
                _get_local_model(model)
        except Exception as exc:
            logger.warning("Semantic search warmup failed: %s", exc)

    t = threading.Thread(target=_run, name="semantic-search-warmup", daemon=True)
    t.start()
