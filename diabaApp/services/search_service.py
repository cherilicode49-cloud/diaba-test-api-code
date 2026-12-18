import re
import logging
import unicodedata
from django.db.models import Q, Case, When, IntegerField, Value, Exists, OuterRef
from django.db.models.functions import Greatest
from django.contrib.postgres.search import TrigramWordSimilarity
from diabaApp import models

logger = logging.getLogger(__name__)

# Direct EN <-> FR & spelling equivalents (kept separate from broader related synonyms)
_DIRECT_TRANSLATION_GROUPS = [
    {"cosmetic", "cosmetics", "cosmetique", "cosmetiques", "cosmétique", "cosmétiques"},
    {"shoe", "shoes", "chaussure", "chaussures"},
    {"bag", "bags", "sac", "sacs"},
    {"watch", "watches", "montre", "montres"},
    {"phone", "phones", "telephone", "téléphone"},
    {"cloth", "clothes", "clothing", "vetement", "vetements", "vêtement", "vêtements"},
    {"dress", "dresses", "robe", "robes"},
    {"shirt", "shirts", "chemise", "chemises"},
    {"pant", "pants", "trouser", "trousers", "pantalon", "pantalons"},
    {"electronic", "electronics", "electronique", "électronique"},
    {"hair", "cheveu", "cheveux"},
    {"wig", "wigs", "perruque", "perruques"},
    {"extension", "extensions", "meche", "mèche", "meches", "mèches"},
    {"perfume", "perfumes", "parfum", "parfums"},
    {"cream", "creams", "creme", "crème", "crèmes"},
    {"soap", "soaps", "savon", "savons"},
    {"oil", "oils", "huile", "huiles"},
    {"serum", "sérum"},
    {"lipstick", "lipsticks", "rouge à lèvres"},
    {"baby", "babies", "bebe", "bébé"},
    {"kid", "kids", "child", "children", "enfant", "enfants"},
    {"kitchen", "cuisine"},
    {"utensil", "utensils", "ustensile", "ustensiles"},
    {"home", "house", "maison"},
    {"furniture", "meuble", "meubles"},
    {"decor", "décoration", "decoration"},
    {"jewelry", "jewellery", "bijou", "bijoux"},
    {"necklace", "collier"},
    {"bracelet", "bracelets"},
    {"ring", "bague"},
    {"toy", "toys", "jouet", "jouets"},
    {"game", "games", "jeu", "jeux"},
    {"glass", "glasses", "sunglasses", "lunette", "lunettes"},
    {"light", "lights", "lumiere", "lumière"},
    {"lamp", "lamps", "lampe", "lampes"},
    {"car", "voiture"},
    {"bottle", "bottles", "bouteille", "bouteilles"},
    {"headphone", "headphones", "earphone", "earphones", "ecouteur", "écouteur", "écouteurs", "casque"},
    {"charger", "chargeur"},
    {"cable", "câble"},
]

_DIRECT_MAP = {}
for _group in _DIRECT_TRANSLATION_GROUPS:
    for _term in _group:
        _DIRECT_MAP.setdefault(_term, set()).update(_group)

# Broad bidirectional English <-> French & e-commerce synonym groups (used as fallback if direct terms yield nothing)
_SYNONYM_GROUPS = [
    {"cosmetic", "cosmetics", "cosmetique", "cosmetiques", "cosmétique", "cosmétiques", "beauty", "beaute", "beauté", "makeup", "maquillage", "skincare", "soins", "soin"},
    {"shoe", "shoes", "sneaker", "sneakers", "footwear", "chaussure", "chaussures", "basket", "baskets"},
    {"bag", "bags", "handbag", "handbags", "backpack", "purse", "sac", "sacs", "sacoche"},
    {"watch", "watches", "smartwatch", "montre", "montres"},
    {"phone", "phones", "smartphone", "mobile", "telephone", "téléphone", "portable"},
    {"cloth", "clothes", "clothing", "apparel", "fashion", "outfit", "vetement", "vetements", "vêtement", "vêtements", "mode", "habit", "habits"},
    {"dress", "dresses", "robe", "robes"},
    {"shirt", "shirts", "tshirt", "t-shirt", "chemise", "chemises"},
    {"pant", "pants", "trouser", "trousers", "jeans", "pantalon", "pantalons"},
    {"electronic", "electronics", "gadget", "gadgets", "electronique", "électronique", "appareil", "appareils"},
    {"hair", "wig", "wigs", "extension", "extensions", "cheveu", "cheveux", "perruque", "perruques", "meche", "mèche", "meches", "mèches"},
    {"perfume", "perfumes", "fragrance", "scent", "cologne", "parfum", "parfums"},
    {"cream", "creams", "lotion", "moisturizer", "creme", "crème", "crèmes"},
    {"soap", "soaps", "cleanser", "savon", "savons"},
    {"oil", "oils", "serum", "huile", "huiles", "sérum"},
    {"lipstick", "lipsticks", "gloss", "rouge", "levre", "lèvre", "lèvres"},
    {"baby", "babies", "kid", "kids", "child", "children", "bebe", "bébé", "enfant", "enfants"},
    {"kitchen", "cookware", "utensil", "utensils", "cuisine", "ustensile", "ustensiles"},
    {"home", "house", "decor", "furniture", "maison", "meuble", "meubles", "décoration"},
    {"jewelry", "jewellery", "necklace", "bracelet", "ring", "earring", "earrings", "bijou", "bijoux", "collier", "bague"},
    {"toy", "toys", "game", "games", "jouet", "jouets", "jeu", "jeux"},
    {"glass", "glasses", "sunglasses", "eyewear", "lunette", "lunettes"},
    {"light", "lights", "lamp", "lamps", "led", "lampe", "lampes", "lumiere", "lumière"},
    {"car", "auto", "automotive", "vehicle", "voiture", "automobile"},
    {"sport", "sports", "fitness", "gym"},
    {"bottle", "bottles", "flask", "bouteille", "bouteilles", "gourde"},
    {"headphone", "headphones", "earphone", "earphones", "earbud", "earbuds", "ecouteur", "écouteur", "écouteurs", "casque"},
    {"charger", "cable", "adapter", "chargeur", "câble"},
]

_SYNONYM_MAP = {}
for _group in _SYNONYM_GROUPS:
    for _term in _group:
        _SYNONYM_MAP.setdefault(_term, set()).update(_group)


def _stem_word(word):
    """Simple English/French singularization helper."""
    variants = {word}
    if len(word) > 4 and word.endswith("ies"):
        variants.add(word[:-3] + "y")
    elif len(word) > 4 and word.endswith("es"):
        variants.add(word[:-2])
        variants.add(word[:-1])
    elif len(word) > 3 and word.endswith("s"):
        variants.add(word[:-1])
    return variants


def expand_search_terms(search_text):
    """
    Returns (cleaned_query, direct_term_groups, broad_term_groups).
    - direct_term_groups: exact word, repeat-collapsed, stems, and direct EN<->FR translations.
    - broad_term_groups: direct terms + broader category/product synonyms.
    """
    raw = re.sub(r"\s+", " ", str(search_text or "")).strip()
    if not raw or raw.lower() == "null":
        return "", [], []

    normalized = re.sub(r"[^\w\sÀ-ÿ-]", " ", raw.lower())
    words = [w.strip("-_") for w in normalized.split() if w.strip("-_")]

    # Filter tiny French/English stop words and single-char tokens when longer meaningful words exist
    stop_words = {"de", "du", "la", "le", "les", "et", "en", "of", "the", "and", "for", "a", "an", "au", "aux", "des"}
    meaningful = [w for w in words if w not in stop_words and len(w) >= 2]
    if not meaningful:
        meaningful = [w for w in words if w not in stop_words and (len(w) >= 2 or w.isdigit())] or words

    direct_groups = []
    broad_groups = []
    for w in meaningful:
        collapsed = re.sub(r"(.)\1+", r"\1", w)
        variants = set(_stem_word(w))
        if len(collapsed) >= 3 and collapsed != w:
            variants.update(_stem_word(collapsed))

        direct_expanded = set(variants)
        for v in variants:
            if v in _DIRECT_MAP:
                direct_expanded.update(_DIRECT_MAP[v])

        broad_expanded = set(direct_expanded)
        for v in variants:
            if v in _SYNONYM_MAP:
                broad_expanded.update(_SYNONYM_MAP[v])

        direct_groups.append(direct_expanded)
        broad_groups.append(broad_expanded)

    return raw, direct_groups, broad_groups


def _prune_redundant_terms(terms):
    """
    Remove terms whose accent-folded form is already covered by a shorter term in `terms`
    (since `unaccent__icontains` is accent-insensitive and substring-matching).
    """
    folded = []
    for t in terms:
        ascii_t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode("ascii").lower()
        if ascii_t:
            folded.append((ascii_t, t))
    folded.sort(key=lambda x: (len(x[0]), x[0]))
    kept_ascii = []
    kept_raw = []
    for ascii_t, raw_t in folded:
        if any(k in ascii_t for k in kept_ascii):
            continue
        kept_ascii.append(ascii_t)
        kept_raw.append(raw_t)
    return kept_raw


def _tag_exists_q(terms):
    """Non-multiplying EXISTS subquery for ProductTag matching (avoids M2M row duplication)."""
    tag_q = Q()
    for t in terms:
        tag_q |= Q(tag__unaccent__icontains=t)
    return Exists(models.ProductTag.objects.filter(productdetail=OuterRef("pk")).filter(tag_q))


def _build_indexed_word_field_q(terms):
    """Matches any term in `terms` on the 4 raw gin_trgm_ops-indexed fields using plain icontains."""
    q = Q()
    for t in terms:
        q |= (
            Q(product_name__icontains=t)
            | Q(product_name_french__icontains=t)
            | Q(product_code__icontains=t)
            | Q(refpro__icontains=t)
        )
    return q


def _build_word_field_q(terms, include_description=False):
    """Matches any term in `terms` across structured product fields (and optionally description)."""
    pruned = _prune_redundant_terms(terms)
    q = _tag_exists_q(pruned)
    for t in pruned:
        field_q = (
            Q(product_name__unaccent__icontains=t)
            | Q(product_name_french__unaccent__icontains=t)
            | Q(product_code__unaccent__icontains=t)
            | Q(refpro__unaccent__icontains=t)
            | Q(category__category__unaccent__icontains=t)
            | Q(category__category_french__unaccent__icontains=t)
            | Q(subcategory__subcategory__unaccent__icontains=t)
            | Q(subcategory__subcategory_french__unaccent__icontains=t)
        )
        if include_description:
            field_q |= (
                Q(description__unaccent__icontains=t)
                | Q(description_french__unaccent__icontains=t)
            )
        q |= field_q
    return q


def _rank_and_order(queryset, raw, term_groups, default_rank=30, include_cat_tag=True):
    """Annotates relevance rank (prefix > exact title > category/subcategory/tag > other) and orders."""
    prefix_q = (
        Q(product_name__unaccent__istartswith=raw)
        | Q(product_name_french__unaccent__istartswith=raw)
        | Q(product_code__unaccent__istartswith=raw)
        | Q(refpro__unaccent__istartswith=raw)
    )
    name_exact_q = (
        Q(product_name__unaccent__icontains=raw)
        | Q(product_name_french__unaccent__icontains=raw)
        | Q(product_code__unaccent__icontains=raw)
        | Q(refpro__unaccent__icontains=raw)
    )
    whens = [
        When(prefix_q, then=Value(120)),
        When(name_exact_q, then=Value(100)),
    ]
    if include_cat_tag and term_groups:
        first_terms = _prune_redundant_terms(term_groups[0])
        cat_tag_q = _tag_exists_q(first_terms)
        for t in first_terms:
            cat_tag_q |= (
                Q(category__category__unaccent__icontains=t)
                | Q(category__category_french__unaccent__icontains=t)
                | Q(subcategory__subcategory__unaccent__icontains=t)
                | Q(subcategory__subcategory_french__unaccent__icontains=t)
            )
        whens.append(When(cat_tag_q, then=Value(60)))

    return (
        queryset.annotate(
            search_rank=Case(
                *whens,
                default=Value(default_rank),
                output_field=IntegerField(),
            )
        )
        .order_by("-search_rank", "product_name")
    )


def _order_by_id_list(qs, ordered_ids):
    """Order queryset to match an explicit list of product IDs."""
    order_whens = [When(id=pid, then=Value(idx)) for idx, pid in enumerate(ordered_ids)]
    return (
        qs.filter(id__in=ordered_ids)
        .annotate(
            ai_rank=Case(
                *order_whens,
                default=Value(len(ordered_ids)),
                output_field=IntegerField(),
            )
        )
        .distinct()
        .order_by("ai_rank")
    )


def _get_semantic_ids(raw, top_k=30):
    """Use configured semantic embeddings; only fall back to legacy CLIP store if unconfigured."""
    try:
        from diabaApp.services.semantic_search_service import (
            ai_related_product_ids,
            is_semantic_search_configured,
        )
        if is_semantic_search_configured():
            return ai_related_product_ids(raw, top_k=top_k) or []
    except Exception as exc:
        logger.warning("Semantic embedding search error: %s", exc)

    try:
        from diabaApp.faiss_store import ai_semantic_search_ids
        return ai_semantic_search_ids(raw, top_k=top_k) or []
    except Exception as exc:
        logger.warning("CLIP semantic search fallback error: %s", exc)
        return []


def smart_product_search(search_text, base_queryset=None, limit=None, enable_ai=True, return_ids=False, enable_fuzzy=True):
    """
    Tiered multi-field, bilingual, typo-tolerant product search:
    1. Direct terms (word, stems, direct EN<->FR translations) on structured fields (title, code, refpro, category, subcategory, tag).
    2. Broad synonyms on structured fields (only if Tier 1 yields 0 results).
    3. Broad synonyms including description/description_french (only if Tiers 1-2 yield 0 results).
    4. Multi-word OR fallback across structured fields (if multi-word AND yields 0 results).
    5. TrigramWordSimilarity typo-tolerant fallback.
    """
    qs = base_queryset if base_queryset is not None else models.ProductDetail.objects.filter(status="Active")
    raw, direct_groups, broad_groups = expand_search_terms(search_text)

    if not raw or not direct_groups:
        result = qs.distinct().order_by("product_name")
        if return_ids:
            res = result[:limit] if limit else result
            return list(res.values_list("id", flat=True))
        return result[:limit] if limit else result

    is_gibberish = bool(re.search(r"([a-zA-Z])\1{3,}", raw))

    def _pick(tier_qs, blend_ai=True):
        if blend_ai and enable_ai and not is_gibberish:
            max_direct = limit if limit is not None else 50
            direct_ids = list(tier_qs.values_list("id", flat=True)[:max_direct])
            if not direct_ids:
                return None
            if limit is None or len(direct_ids) < limit:
                ai_ids = _get_semantic_ids(raw, top_k=limit or 40)
                if ai_ids:
                    direct_set = set(direct_ids)
                    extra_ids = [pid for pid in ai_ids if pid not in direct_set]
                    if extra_ids:
                        combined_ids = direct_ids + extra_ids
                        if limit is not None:
                            combined_ids = combined_ids[:limit]
                        if return_ids:
                            return combined_ids
                        combined_qs = _order_by_id_list(qs, combined_ids)
                        return list(combined_qs[:limit]) if limit is not None else combined_qs
            if return_ids:
                return direct_ids
            if limit is not None:
                return list(tier_qs[:limit])
            return tier_qs

        if return_ids:
            sliced = tier_qs[:limit] if limit is not None else tier_qs
            ids = list(sliced.values_list("id", flat=True))
            return ids if ids else None
        if limit is not None:
            rows = list(tier_qs[:limit])
            return rows if rows else None
        return tier_qs if tier_qs.exists() else None

    # 0. Fast exact phrase / SKU / refpro hit for multi-word queries (zero M2M/category joins)
    if len(direct_groups) >= 2:
        # 0a. Plain icontains first so PostgreSQL can use raw gin_trgm_ops indexes
        indexed_phrase_q = (
            Q(product_name__icontains=raw)
            | Q(product_name_french__icontains=raw)
            | Q(product_code__icontains=raw)
            | Q(refpro__icontains=raw)
        )
        hit = _pick(_rank_and_order(qs.filter(indexed_phrase_q), raw, direct_groups, default_rank=100, include_cat_tag=False))
        if hit is not None:
            return hit

        # 0b. Accent-insensitive exact phrase fallback (handles e.g. unaccented paste vs accented DB title)
        exact_phrase_q = (
            Q(product_name__unaccent__icontains=raw)
            | Q(product_name_french__unaccent__icontains=raw)
            | Q(product_code__unaccent__icontains=raw)
            | Q(refpro__unaccent__icontains=raw)
        )
        hit = _pick(_rank_and_order(qs.filter(exact_phrase_q), raw, direct_groups, default_rank=100, include_cat_tag=False))
        if hit is not None:
            return hit

        # 0c. Multi-word AND across the 4 gin_trgm_ops-indexed fields (handles dash/punctuation mismatches fast)
        indexed_and_q = Q()
        for terms in direct_groups:
            indexed_and_q &= _build_indexed_word_field_q(terms)
        hit = _pick(_rank_and_order(qs.filter(indexed_and_q), raw, direct_groups, default_rank=80, include_cat_tag=False))
        if hit is not None:
            return hit

    # 1. Direct terms on structured fields (no description noise, no loose synonym noise)
    direct_and_q = Q()
    for terms in direct_groups:
        direct_and_q &= _build_word_field_q(terms, include_description=False)
    hit = _pick(_rank_and_order(qs.filter(direct_and_q), raw, direct_groups, default_rank=80))
    if hit is not None:
        return hit

    # 2. Broad synonyms on structured fields (skip for long pasted titles >= 4 words)
    if len(direct_groups) < 4:
        broad_and_q = Q()
        for terms in broad_groups:
            broad_and_q &= _build_word_field_q(terms, include_description=False)
        hit = _pick(_rank_and_order(qs.filter(broad_and_q), raw, broad_groups, default_rank=50))
        if hit is not None:
            return hit

        # 3. Broad synonyms including description / description_french
        desc_and_q = Q()
        for terms in broad_groups:
            desc_and_q &= _build_word_field_q(terms, include_description=True)
        hit = _pick(_rank_and_order(qs.filter(desc_and_q), raw, broad_groups, default_rank=30))
        if hit is not None:
            return hit

    # 4. If multi-word AND was too strict, try OR across the most distinctive words (>= 3 chars)
    if len(broad_groups) > 1:
        or_groups = [g for g in broad_groups if any(len(str(t)) >= 3 for t in g)] or broad_groups
        if len(or_groups) > 4:
            or_groups = sorted(or_groups, key=lambda g: max((len(str(t)) for t in g), default=0), reverse=True)[:4]

        # 4a. Fast indexed OR across the 4 gin_trgm_ops-indexed fields first
        indexed_or_query = Q()
        for terms in or_groups:
            indexed_or_query |= _build_indexed_word_field_q(terms)
        hit = _pick(_rank_and_order(qs.filter(indexed_or_query), raw, or_groups, default_rank=20, include_cat_tag=False))
        if hit is not None:
            return hit

        # 4b. Unaccent + category/tag OR fallback
        or_query = Q()
        for terms in or_groups:
            or_query |= _build_word_field_q(terms, include_description=False)
        hit = _pick(_rank_and_order(qs.filter(or_query), raw, or_groups, default_rank=20))
        if hit is not None:
            return hit

    if not enable_fuzzy and not enable_ai:
        return [] if return_ids else qs.none()

    # Skip fuzzy/AI guessing for obvious keyboard-mash / repeated-character gibberish (e.g. "ssssssddddd")
    if is_gibberish:
        return [] if return_ids else qs.none()

    # 5. Typo-tolerant fallback using TrigramWordSimilarity across core indexed/short fields (no M2M tag join)
    fuzzy_qs = None
    if enable_fuzzy:
        fuzzy_query_str = re.sub(r"(.)\1+", r"\1", raw.lower())
        fuzzy_qs = qs.annotate(
            sim_name=TrigramWordSimilarity(fuzzy_query_str, "product_name"),
            sim_name_fr=TrigramWordSimilarity(fuzzy_query_str, "product_name_french"),
            sim_code=TrigramWordSimilarity(fuzzy_query_str, "product_code"),
            sim_ref=TrigramWordSimilarity(fuzzy_query_str, "refpro"),
        ).annotate(
            best_sim=Greatest("sim_name", "sim_name_fr", "sim_code", "sim_ref")
        )

        strict_fuzzy = fuzzy_qs.filter(best_sim__gt=0.32).order_by("-best_sim", "product_name")
        hit = _pick(strict_fuzzy)
        if hit is not None:
            return hit

    # 6. AI Semantic Search fallback (cloud embeddings or CLIP text-to-text + text-to-image via FAISS)
    if enable_ai:
        ai_ids = _get_semantic_ids(raw, top_k=limit or 30)
        if ai_ids:
            hit = _pick(_order_by_id_list(qs, ai_ids), blend_ai=False)
            if hit is not None:
                return hit

    if not enable_fuzzy or fuzzy_qs is None:
        return [] if return_ids else qs.none()

    relaxed_fuzzy = fuzzy_qs.filter(best_sim__gt=0.28).distinct().order_by("-best_sim", "product_name")
    if return_ids:
        res = relaxed_fuzzy[:limit] if limit else relaxed_fuzzy
        return list(res.values_list("id", flat=True))
    return relaxed_fuzzy[:limit] if limit else relaxed_fuzzy
