try:
    import faiss
except ImportError:
    faiss = None
import numpy as np
from threading import Lock
from . import models
try:
    import torch
    import torchvision.models as torchmodels
    import torchvision.transforms as transforms
    import clip
except ImportError:
    torch = None
    torchmodels = None
    transforms = None
    clip = None
import os
import time

import threading

FAISS_INDEX = None
PRODUCT_IDS = None
FAISS_LOCK = Lock()

FAISS_REBUILDING = False

CACHE_CATEGORIES = []
TEXT_FEATURES = None

TEXT_PRODUCT_INDEX = None
TEXT_PRODUCT_IDS = None
TEXT_PRODUCT_LOCK = Lock()
TEXT_PRODUCT_BUILDING = False

device = "cuda" if (torch and torch.cuda.is_available()) else "cpu"
try:
    if clip:
        clip_model, preprocess = clip.load("ViT-B/32", device=device)
        feature_extractor = torch.nn.Sequential(*list(clip_model.children())[:-1]).to(device)
    else:
        clip_model, preprocess, feature_extractor = None, None, None
except (MemoryError, Exception) as e:
    print(f"Warning: Could not load CLIP model in faiss_store ({e}).")
    clip_model, preprocess, feature_extractor = None, None, None

def build_faiss_index():

    print(
    "BUILD PROCESS:",
    os.getpid()
)

    global FAISS_INDEX
    global PRODUCT_IDS

    print("Building FAISS index...")

    vector_fields = [
        "product_image_1_vector",
        "product_image_2_vector",
        "product_image_3_vector",
        "product_image_4_vector",
        "product_image_5_vector",
        "product_image_6_vector",
        "product_image_7_vector",
        "product_image_8_vector",
    ]

    products = models.ProductDetail.objects.only(
        "id",
        *vector_fields
    )
    print(
    "BUILD PROCESS:",
    os.getpid()
)

    vectors = []
    ids = []

    for p in products.iterator(chunk_size=1000):

        for field in vector_fields:

            vector_data = getattr(p, field)

            # print("field======>",field)
            # print("field======>",vector_data)

            if not vector_data:
                continue

            try:
                vec = np.array(
                    vector_data,
                    dtype=np.float32
                ).flatten()

                if vec.shape[0] != 512:
                    continue

                faiss.normalize_L2(
                    vec.reshape(1, -1)
                )

                vectors.append(vec)

                ids.append(p.id)
            except Exception as e:
                # print("error--->",e)
                continue

    print(
    "BUILD PROCESS:",
    os.getpid()
)
    
    if not vectors:
        print("No vectors found")
        return

    vectors_np = np.array(
        vectors,
        dtype=np.float32
    )

    ids_np = np.array(ids)

    new_index = faiss.IndexFlatIP(512)

    new_index.add(vectors_np)

    with FAISS_LOCK:

        global FAISS_INDEX
        global PRODUCT_IDS

        FAISS_INDEX = new_index
        PRODUCT_IDS = ids_np

# def get_faiss_index():
#     global FAISS_INDEX

#     if FAISS_INDEX is None:
#         with FAISS_LOCK:

#             if FAISS_INDEX is None:
#                 build_faiss_index()
        
#     print(f"FAISS_INDEX ----> {FAISS_INDEX} ,PRODUCT_IDS -----> {PRODUCT_IDS}",FAISS_INDEX,PRODUCT_IDS)

#     return FAISS_INDEX, PRODUCT_IDS

def get_faiss_index():
    print(
        "SEARCH PROCESS:",
        os.getpid()
    )

    global FAISS_INDEX
    global PRODUCT_IDS

    if FAISS_INDEX is None:
        build_faiss_index()

    with FAISS_LOCK:

        return (
            FAISS_INDEX,
            PRODUCT_IDS
        )
    
    print(
    "SEARCH PROCESS:",
    os.getpid()
)


def refresh_faiss_index():
    with FAISS_LOCK:
        build_faiss_index()


def add_product_vectors_to_faiss(product_id, vectors_list):
    """
    Incrementally appends new vectors to in-memory FAISS index without full database rebuild.
    Takes ~1ms and does not block the WSGI server or other requests.
    """
    global FAISS_INDEX, PRODUCT_IDS
    if FAISS_INDEX is None or PRODUCT_IDS is None or not vectors_list:
        return
    with FAISS_LOCK:
        try:
            valid_vecs = []
            for v in vectors_list:
                if v is not None:
                    arr = np.array(v, dtype=np.float32).flatten()
                    if arr.shape[0] == 512:
                        faiss.normalize_L2(arr.reshape(1, -1))
                        valid_vecs.append(arr)
            if valid_vecs:
                vecs_np = np.array(valid_vecs, dtype=np.float32)
                FAISS_INDEX.add(vecs_np)
                new_ids = np.array([product_id] * len(valid_vecs))
                PRODUCT_IDS = np.concatenate([PRODUCT_IDS, new_ids])
                print(f"FAISS: incrementally added {len(valid_vecs)} vector(s) for product {product_id}")
        except Exception as e:
            print(f"Error incrementally adding vector to FAISS index: {e}")


def async_refresh_faiss():

    global FAISS_REBUILDING

    if FAISS_REBUILDING:
        return

    def rebuild():

        global FAISS_REBUILDING

        try:

            FAISS_REBUILDING = True

            print(
                "Starting FAISS rebuild..."
            )
            time.sleep(30)

            build_faiss_index()

            print(
                "FAISS rebuild completed"
            )

        except Exception as e:

            print(
                "FAISS rebuild error =====>",
                e
            )

        finally:

            FAISS_REBUILDING = False

    threading.Thread(
        target=rebuild,
        daemon=True
    ).start()


def preload_clip_categories():

    global CACHE_CATEGORIES
    global TEXT_FEATURES

    print("Loading CLIP category embeddings...")

    CACHE_CATEGORIES = list(
        models.ProductDetail.objects
        .values_list(
            "subcategory__subcategory",
            flat=True
        )
        .distinct()
    )

    CACHE_CATEGORIES = [
        c for c in CACHE_CATEGORIES
        if c
    ]

    if not CACHE_CATEGORIES:
        print("No categories found")
        return

    with torch.no_grad():

        text_tokens = clip.tokenize(
            CACHE_CATEGORIES
        ).to(device)

        TEXT_FEATURES = clip_model.encode_text(
            text_tokens
        )

        TEXT_FEATURES /= TEXT_FEATURES.norm(
            dim=-1,
            keepdim=True
        )

    return CACHE_CATEGORIES, TEXT_FEATURES


def _build_product_text_index():
    """Build an in-memory 512-d CLIP text FAISS index over active non-deleted products."""
    global TEXT_PRODUCT_INDEX, TEXT_PRODUCT_IDS, TEXT_PRODUCT_BUILDING
    if not (clip and clip_model and torch and faiss):
        TEXT_PRODUCT_BUILDING = False
        return None, None

    try:
        rows = list(
            models.ProductDetail.objects.filter(status="Active", is_deleted=False)
            .select_related("category", "subcategory")
            .values_list(
                "id",
                "product_name",
                "product_name_french",
                "category__category",
                "subcategory__subcategory",
            )
        )
        if not rows:
            return None, None

        texts = []
        pids = []
        for pid, name_en, name_fr, cat, subcat in rows:
            parts = [p.strip() for p in (name_en, name_fr, cat, subcat) if p and str(p).strip()]
            if not parts:
                continue
            texts.append(" | ".join(parts)[:250])
            pids.append(pid)

        if not texts:
            return None, None

        all_vecs = []
        batch_size = 256
        with torch.no_grad():
            for start in range(0, len(texts), batch_size):
                batch_texts = texts[start:start + batch_size]
                tokens = clip.tokenize(batch_texts, truncate=True).to(device)
                feats = clip_model.encode_text(tokens)
                feats = feats / feats.norm(dim=-1, keepdim=True)
                all_vecs.append(feats.cpu().numpy().astype(np.float32))

        vectors_np = np.vstack(all_vecs)
        faiss.normalize_L2(vectors_np)
        new_index = faiss.IndexFlatIP(vectors_np.shape[1])
        new_index.add(vectors_np)

        with TEXT_PRODUCT_LOCK:
            TEXT_PRODUCT_INDEX = new_index
            TEXT_PRODUCT_IDS = np.array(pids)

        return TEXT_PRODUCT_INDEX, TEXT_PRODUCT_IDS
    finally:
        TEXT_PRODUCT_BUILDING = False


def get_product_text_index():
    """Return cached CLIP text index, warming it up in a background thread so requests never block."""
    global TEXT_PRODUCT_BUILDING
    if TEXT_PRODUCT_INDEX is None and not TEXT_PRODUCT_BUILDING:
        with TEXT_PRODUCT_LOCK:
            if TEXT_PRODUCT_INDEX is None and not TEXT_PRODUCT_BUILDING:
                TEXT_PRODUCT_BUILDING = True
                threading.Thread(target=_build_product_text_index, daemon=True).start()
    return TEXT_PRODUCT_INDEX, TEXT_PRODUCT_IDS


def warmup_faiss_index_async():
    """Start building FAISS image index in background without blocking the HTTP request."""
    global FAISS_REBUILDING
    if FAISS_INDEX is not None or FAISS_REBUILDING:
        return

    def _warm():
        global FAISS_REBUILDING
        try:
            FAISS_REBUILDING = True
            build_faiss_index()
        except Exception as e:
            print("FAISS warmup error =====>", e)
        finally:
            FAISS_REBUILDING = False

    threading.Thread(target=_warm, daemon=True).start()


def ai_semantic_search_ids(query_text, top_k=30, min_text_score=0.62, min_image_score=0.23):
    """
    Multimodal AI product search using CLIP + FAISS:
      1. Encodes query_text into 512-d CLIP space.
      2. Searches CLIP text index (product names + categories + subcategories in EN/FR).
      3. Searches existing CLIP image FAISS index (product photos).
      4. Returns ranked list of unique product IDs.
    """
    if not (clip and clip_model and torch and faiss):
        return []
    q = str(query_text or "").strip()
    if not q:
        return []

    try:
        with torch.no_grad():
            tokens = clip.tokenize([q], truncate=True).to(device)
            q_feat = clip_model.encode_text(tokens)
            q_feat = q_feat / q_feat.norm(dim=-1, keepdim=True)
            q_vec = q_feat.cpu().numpy().astype(np.float32)
    except Exception:
        return []

    scores_by_pid = {}

    # 1. Semantic text-to-text search
    text_idx, text_ids = get_product_text_index()
    if text_idx is not None and text_ids is not None and len(text_ids) > 0:
        k = min(top_k * 2, len(text_ids))
        dists, idxs = text_idx.search(q_vec, k)
        for score, idx in zip(dists[0], idxs[0]):
            if idx < 0 or score < min_text_score:
                continue
            pid = int(text_ids[idx])
            scores_by_pid[pid] = max(scores_by_pid.get(pid, 0.0), float(score))

    # 2. Multimodal text-to-image search (non-blocking: triggers background warmup if not yet built)
    if FAISS_INDEX is None:
        warmup_faiss_index_async()
        img_idx, img_ids = None, None
    else:
        with FAISS_LOCK:
            img_idx, img_ids = FAISS_INDEX, PRODUCT_IDS
    if img_idx is not None and img_ids is not None and len(img_ids) > 0:
        k = min(top_k * 3, len(img_ids))
        dists, idxs = img_idx.search(q_vec, k)
        for score, idx in zip(dists[0], idxs[0]):
            if idx < 0 or score < min_image_score:
                continue
            pid = int(img_ids[idx])
            # Scale image similarity (typically 0.22-0.35) to blend cleanly with text similarity
            boosted = float(score) * 2.5
            scores_by_pid[pid] = max(scores_by_pid.get(pid, 0.0), boosted)

    ranked = sorted(scores_by_pid.items(), key=lambda x: x[1], reverse=True)
    return [pid for pid, _ in ranked[:top_k]]