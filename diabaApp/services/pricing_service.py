from django.db import transaction
from django.db.models import Q
from diabaApp import models


def _safe_float(val, default=0.0):
    try:
        if val in [None, '', 'null', 'None']:
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val, default=None):
    try:
        if val in [None, '', 'null', 'None']:
            return default
        return int(val)
    except (TypeError, ValueError):
        return default


def get_active_price_tiers(product_id, variant_id=None):
    """
    Return active, non-deleted ProductPriceTier rows for a product.
    If variant_id is provided and variant-specific tiers exist, return those;
    otherwise fall back to product-level tiers (variant is NULL).
    """
    if not product_id:
        return models.ProductPriceTier.objects.none()

    base_qs = models.ProductPriceTier.objects.filter(
        product_id=product_id,
        status='Active',
        is_deleted=False,
    ).order_by('min_quantity', 'id')

    if variant_id:
        variant_qs = base_qs.filter(variant_id=variant_id)
        if variant_qs.exists():
            return variant_qs

    return base_qs.filter(variant__isnull=True)


def get_unit_price_for_quantity(product, quantity, variant=None):
    """
    Resolve the base USD unit price for (product, variant, quantity).
    Per-cart-item / per-variant matching:
      1. Variant-specific tiers (if variant has tiers)
      2. Product-level tiers (variant is NULL)
      3. Fallback to variant.price or product.price
    Returns (unit_price_usd: float, matched_tier: ProductPriceTier | None).
    """
    qty = _safe_int(quantity, 1)
    if qty is None or qty < 1:
        qty = 1

    product_id = product.id if hasattr(product, 'id') else product
    variant_id = variant.id if hasattr(variant, 'id') else variant

    tiers = get_active_price_tiers(product_id, variant_id=variant_id)
    matched_tier = tiers.filter(min_quantity__lte=qty).filter(
        Q(max_quantity__gte=qty) | Q(max_quantity__isnull=True)
    ).order_by('-min_quantity', 'id').first()

    if matched_tier is not None:
        return float(matched_tier.price), matched_tier

    # Fallback to variant price, then product price
    if variant is not None and hasattr(variant, 'price'):
        v_price = _safe_float(variant.price, 0.0)
        if v_price > 0:
            return v_price, None

    p_price = _safe_float(getattr(product, 'price', 0.0), 0.0)
    return p_price, None


def serialize_price_tiers(tiers, country_name='Egypt'):
    """Serialize ProductPriceTier rows with USD base price and country-converted display prices."""
    from diabaApp.serializer import format_product_price
    result = []
    for t in tiers:
        usd_price = float(t.price)
        result.append({
            'id': t.id,
            'product_id': t.product_id,
            'variant_id': t.variant_id,
            'min_quantity': t.min_quantity,
            'max_quantity': t.max_quantity,
            'price': usd_price,
            'display_price': format_product_price(usd_price, country_name=country_name, as_raw_number=True),
            'display_price_view': format_product_price(usd_price, country_name=country_name, as_raw_number=False),
            'status': t.status,
        })
    return result


def validate_and_save_price_tiers(product, tiers_data, variant=None, replace=True):
    """
    Validate a list of tier dicts [{min_quantity, max_quantity, price}] for (product, variant)
    and atomically save them. Prevents invalid or overlapping quantity brackets.
    Returns (saved_tiers: list[ProductPriceTier] | None, error_message: str | None).
    """
    if not isinstance(tiers_data, list):
        return None, "price_tiers must be a list"

    normalized = []
    for idx, item in enumerate(tiers_data):
        if not isinstance(item, dict):
            return None, f"Tier at index {idx} must be an object"
        min_q = _safe_int(item.get('min_quantity'))
        max_raw = item.get('max_quantity')
        max_q = _safe_int(max_raw) if max_raw not in [None, '', 'null', 'None'] else None
        price_val = _safe_float(item.get('price'), -1.0)

        if min_q is None or min_q < 1:
            return None, f"Tier {idx + 1}: min_quantity must be >= 1"
        if max_q is not None and max_q < min_q:
            return None, f"Tier {idx + 1}: max_quantity ({max_q}) must be >= min_quantity ({min_q})"
        if price_val <= 0:
            return None, f"Tier {idx + 1}: price must be greater than 0"

        normalized.append((min_q, max_q, price_val))

    # Sort by min_quantity and check for overlaps
    normalized.sort(key=lambda x: (x[0], x[1] if x[1] is not None else float('inf')))
    for i in range(len(normalized) - 1):
        cur_min, cur_max, _ = normalized[i]
        nxt_min, _, _ = normalized[i + 1]
        if cur_max is None or nxt_min <= cur_max:
            return None, (
                f"Overlapping quantity tiers: ({cur_min}-{cur_max or '+'}) "
                f"overlaps with tier starting at {nxt_min}"
            )

    with transaction.atomic():
        if replace:
            models.ProductPriceTier.objects.filter(
                product=product,
                variant=variant,
                is_deleted=False,
            ).update(is_deleted=True, status='Inactive')

        saved = []
        for min_q, max_q, price_val in normalized:
            tier = models.ProductPriceTier.objects.create(
                product=product,
                variant=variant,
                min_quantity=min_q,
                max_quantity=max_q,
                price=price_val,
                status='Active',
                is_deleted=False,
            )
            saved.append(tier)

    return saved, None
