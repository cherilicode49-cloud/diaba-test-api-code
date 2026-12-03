from diabaApp import models
from django.core.cache import cache
import logging
import requests

logger = logging.getLogger(__name__)


def get_country_from_ip(ip_address, default="Egypt"):
    """Resolve country name from IP address with caching and a short timeout."""
    if not ip_address or str(ip_address).strip() in ["", "null", "None"]:
        return default

    ip_str = str(ip_address).strip()
    cache_key = f"ip_country_{ip_str}"
    cached = cache.get(cache_key)
    if cached:
        return cached

    try:
        resp = requests.get(f"https://ipapi.co/{ip_str}/json/", timeout=2).json()
        if not resp.get("error"):
            country_name = resp.get("country_name") or default
            cache.set(cache_key, country_name, 86400)
            return country_name
    except Exception as e:
        logger.warning("IP geolocation lookup failed for %s: %s", ip_str, e)

    return default


def resolve_customer_country(
    currency_code=None,
    country_calling_code=None,
    user_id=None,
    country=None,
    ip_address=None,
    default_country="Egypt",
):
    """
    Centralized country resolution preserving existing fallback order:
    currency_code -> country_calling_code -> customer's countryCode -> explicit country -> IP lookup -> default.
    """
    empty_vals = (None, "", "null", "None")
    try:
        if currency_code not in empty_vals:
            c_obj = models.CountryWithCurrency.objects.filter(currency_code=currency_code).first()
            if c_obj and c_obj.country_name:
                return c_obj.country_name

        if country_calling_code not in empty_vals:
            c_obj = models.CountryWithCurrency.objects.filter(country_calling_code=country_calling_code).first()
            if c_obj and c_obj.country_name:
                return c_obj.country_name

        if user_id not in empty_vals:
            user = models.CustomerDetail.objects.filter(id=user_id).first()
            if user and user.countryCode not in empty_vals:
                c_obj = models.CountryWithCurrency.objects.filter(country_calling_code=user.countryCode).first()
                if c_obj and c_obj.country_name:
                    return c_obj.country_name

        if country not in empty_vals:
            return country

        return get_country_from_ip(ip_address, default=default_country)
    except Exception as e:
        logger.exception("Error resolving customer country: %s", e)
        return country if country not in empty_vals else default_country

def track_user_activity(
    action_type,
    customer_id=None,
    product_id=None,
    product_name=None,
    payment_method=None,
    payment_gateway=None,
    search_keyword=None,
    category_name=None,
    metadata=None,
    device_id=None,
    device_type=None,
    ip_address=None,
    country=None
):
    """
    Utility function to log user activity into the database safely.
    Works for both registered customers and guest visits.
    """
    try:
        # If product_id is given but product_name is empty, fetch name if available
        if product_id and not product_name:
            try:
                prod = models.ProductDetail.objects.filter(id=product_id).first()
                if prod:
                    product_name = prod.product_name
            except Exception:
                pass

        activity = models.UserActivity.objects.create(
            customer_id=customer_id if customer_id else None,
            action_type=action_type,
            product_id=str(product_id) if product_id is not None else None,
            product_name=product_name,
            payment_method=payment_method,
            payment_gateway=payment_gateway,
            search_keyword=search_keyword,
            category_name=category_name,
            metadata=metadata if isinstance(metadata, dict) else {},
            device_id=device_id,
            device_type=device_type,
            ip_address=ip_address,
            country=country
        )
        return activity
    except Exception as e:
        logger.error(f"Error logging user activity: {e}")
        return None
