import io
import random
from django.core.cache import cache
from django.db.models import Count, Q
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework.parsers import JSONParser
from rest_framework.renderers import JSONRenderer

from diabaApp import models
from diabaApp.serializer import (
    BannerContentSerializer,
    CategoryDetailSerializer,
    IntroBannerSerializer,
    RecentlyViewProductSerializer,
    WebProductDataSerializer,
)
from diabaApp.utils import resolve_customer_country

RESTRICTED_CATEGORIES = ['Univers Intime et Confort', 'Intimate Universe and Comfort']


def _parse_params(request):
    """Parse JSON body or query/form params safely."""
    data = {}
    if request.body:
        try:
            data = JSONParser().parse(io.BytesIO(request.body))
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
    if not data:
        if request.method == 'GET':
            data = request.GET.dict()
        elif request.POST:
            data = request.POST.dict()
    return data


def _clean_optional_value(val):
    if val in [None, '', 'null', 'None', 'undefined']:
        return None
    return val


def _get_inquiry_banner_payload(banner_for='app', language=None):
    """Fetch active inquiry banner and dynamic InquirySetting."""
    qs = models.BannerContent.objects.filter(
        banner_type='inquiry',
        status='active',
        banner_for=banner_for if banner_for in ('app', 'web') else 'app',
    ).order_by('id')
    if language in ('en', 'fr'):
        qs = qs.filter(language=language)

    banner_obj = qs.first()
    banner_data = BannerContentSerializer(banner_obj).data if banner_obj else None

    inq_setting = models.InquirySetting.objects.all().first()
    setting_data = {
        'free_inquiry': inq_setting.free_inquiry if inq_setting else False,
        'inquiry_price': float(inq_setting.inquiry_price or 0.0) if inq_setting else 0.0,
        'inquiry_currency': (inq_setting.inquiry_currency or 'XOF') if inq_setting else 'XOF',
    }
    return {
        'banner': banner_data,
        'inquiry_setting': setting_data,
    }


@csrf_exempt
def app_home_banners(request):
    """
    Lightweight, cached endpoint for home page banners so banners load first
    independently of the product feed.
    Supports GET or POST with optional: banner_for ('app'|'web'), language ('en'|'fr').
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _parse_params(request)
    banner_for = params.get('banner_for', 'app')
    if banner_for not in ('app', 'web'):
        banner_for = 'app'
    language = _clean_optional_value(params.get('language'))
    if language not in ('en', 'fr'):
        language = None

    cache_key = f"app_home_banners_{banner_for}_{language or 'all'}"
    res = cache.get(cache_key)
    if res is None:
        banner_qs = models.BannerContent.objects.filter(
            status='active',
            banner_for=banner_for,
        ).exclude(banner_type='inquiry').order_by('id')
        if language:
            banner_qs = banner_qs.filter(language=language)

        banners_data = BannerContentSerializer(banner_qs, many=True).data
        intro_banners_data = IntroBannerSerializer(
            models.IntroBanner.objects.all().order_by('id'), many=True
        ).data
        inquiry_banner_payload = _get_inquiry_banner_payload(banner_for=banner_for, language=language)

        res = {
            'status': True,
            'banners': banners_data,
            'intro_banners': intro_banners_data,
            'inquiry_banner': inquiry_banner_payload,
        }
        cache.set(cache_key, res, 300)
    else:
        res = dict(res)

    currency_code = _clean_optional_value(params.get('currencyCode') or params.get('currency'))
    country_calling_code = _clean_optional_value(params.get('countryCallingCode'))
    user_id = _clean_optional_value(params.get('user_id') or params.get('customer_id'))
    country_name = _clean_optional_value(params.get('countryName') or params.get('country')) or 'Egypt'
    ip_address = _clean_optional_value(params.get('ip_address')) or request.META.get('REMOTE_ADDR')

    country = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name,
        ip_address=ip_address,
        default_country='Egypt',
    )
    country_id = _clean_optional_value(params.get('country_id'))
    rand_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=RESTRICTED_CATEGORIES)
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        rand_qs = rand_qs.filter(available_country=country_id)

    candidate_ids = list(rand_qs.values_list('id', flat=True))
    chosen_ids = random.sample(candidate_ids, min(5, len(candidate_ids))) if candidate_ids else []
    random_products = list(rand_qs.filter(id__in=chosen_ids)) if chosen_ids else []
    res['country'] = country
    res['products'] = WebProductDataSerializer(random_products, many=True, context={'country': country}).data

    return HttpResponse(
        JSONRenderer().render(res),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def app_home_feed(request):
    """
    Redesigned home page feed endpoint (separate from legacy app_dashboard).
    Returns:
      - featured_category: last viewed product's category (if logged in & has history),
        else 1 random active category, with up to 10 active products.
      - inquiry_banner: active inquiry banner + dynamic InquirySetting.
      - new_arrivals: latest 10 active approved products.
      - random_categories: 3 random active categories (excluding featured_category),
        each with up to 10 active products.
      - recently_viewed: up to 10 recently viewed products if logged in, else [].
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _parse_params(request)

    user_id = _clean_optional_value(params.get('user_id') or params.get('customer_id'))
    currency_code = _clean_optional_value(params.get('currencyCode'))
    country_calling_code = _clean_optional_value(params.get('countryCallingCode'))
    country_name = _clean_optional_value(params.get('countryName')) or 'Egypt'
    ip_address = _clean_optional_value(params.get('ip_address'))
    country_id = _clean_optional_value(params.get('country_id'))
    banner_for = params.get('banner_for', 'app')
    if banner_for not in ('app', 'web'):
        banner_for = 'app'
    language = _clean_optional_value(params.get('language'))
    if language not in ('en', 'fr'):
        language = None

    country = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name,
        ip_address=ip_address,
        default_country='Egypt',
    )

    base_product_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=RESTRICTED_CATEGORIES)
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_product_qs = base_product_qs.filter(available_country=country_id)

    active_category_qs = models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=RESTRICTED_CATEGORIES
    )
    cat_product_limit = 12
    eligible_category_ids = list(
        base_product_qs.filter(category__in=active_category_qs)
        .values('category_id')
        .annotate(prod_count=Count('id'))
        .filter(prod_count__gte=cat_product_limit)
        .values_list('category_id', flat=True)
    )

    # 1. Featured Category (Step 2)
    featured_category_obj = None
    featured_source = 'random'
    if user_id is not None:
        last_view = (
            models.RecentlyViewProduct.objects.filter(
                customer_id=user_id,
                product__status='Active',
                product__is_deleted=False,
                product__product_verification='Approved',
                product__category__status='Active',
            )
            .exclude(product__category__category__in=RESTRICTED_CATEGORIES)
            .select_related('product__category')
            .order_by('-id')
            .first()
        )
        if last_view and last_view.product and last_view.product.category:
            candidate_cat = last_view.product.category
            if candidate_cat.id in eligible_category_ids:
                featured_category_obj = candidate_cat
                featured_source = 'last_viewed'

    if featured_category_obj is None and eligible_category_ids:
        random_cat_id = random.choice(eligible_category_ids)
        featured_category_obj = active_category_qs.filter(id=random_cat_id).first()
        featured_source = 'random'

    featured_category_payload = None
    excluded_cat_ids = []
    if featured_category_obj is not None:
        excluded_cat_ids.append(featured_category_obj.id)
        featured_products = list(
            base_product_qs.filter(category=featured_category_obj).order_by('-id')[:cat_product_limit]
        )
        featured_category_payload = {
            'source': featured_source,
            'category': CategoryDetailSerializer(featured_category_obj).data,
            'products': WebProductDataSerializer(
                featured_products, many=True, context={'country': country}
            ).data,
        }

    # 2. Inquiry Banner (Step 3)
    inquiry_banner_payload = _get_inquiry_banner_payload(
        banner_for=banner_for, language=language
    )

    # 3. New Arrival Product List (Step 4)
    new_arrivals_qs = list(base_product_qs.order_by('-id')[:10])
    new_arrivals_data = WebProductDataSerializer(
        new_arrivals_qs, many=True, context={'country': country}
    ).data

    # 4. 3 Random Categories with 12 products each, excluding Step 2 category (Step 5)
    remaining_cat_ids = [cid for cid in eligible_category_ids if cid not in excluded_cat_ids]
    chosen_cat_ids = random.sample(remaining_cat_ids, min(3, len(remaining_cat_ids)))
    chosen_cats_map = {
        c.id: c for c in active_category_qs.filter(id__in=chosen_cat_ids)
    }

    random_categories_payload = []
    for cid in chosen_cat_ids:
        cat_obj = chosen_cats_map.get(cid)
        if not cat_obj:
            continue
        cat_products = list(base_product_qs.filter(category=cat_obj).order_by('?')[:cat_product_limit])
        if len(cat_products) < cat_product_limit:
            continue
        random_categories_payload.append({
            'category': CategoryDetailSerializer(cat_obj).data,
            'products': WebProductDataSerializer(
                cat_products, many=True, context={'country': country}
            ).data,
        })

    # 5. Recently Browsed Products if logged in (Step 6)
    recently_viewed_data = []
    if user_id is not None:
        recent_qs = models.RecentlyViewProduct.objects.filter(
            customer_id=user_id,
            product__status='Active',
            product__is_deleted=False,
        )
        if country_id is not None:
            recent_qs = recent_qs.filter(product__available_country=country_id)

        recent_rows = recent_qs.select_related(
            'product', 'product__category', 'product__subcategory', 'product__country_of_origin'
        ).order_by('-id')[:40]

        seen_product_ids = set()
        deduped_recent_products = []
        for row in recent_rows:
            if row.product_id and row.product and row.product_id not in seen_product_ids:
                seen_product_ids.add(row.product_id)
                deduped_recent_products.append(row.product)
                if len(deduped_recent_products) >= 12:
                    break

        recently_viewed_data = WebProductDataSerializer(
            deduped_recent_products, many=True, context={'country': country}
        ).data

    res = {
        'status': True,
        'country': country,
        'featured_category': featured_category_payload,
        'inquiry_banner': inquiry_banner_payload,
        'new_arrivals': new_arrivals_data,
        'random_categories': random_categories_payload,
    }
    if user_id is not None:
        res.update({
            'recently_viewed': recently_viewed_data,
            'recently_title': 'Recently Browsed',
            'recently_title_fr': 'Consulté récemment',
        })
    return HttpResponse(
        JSONRenderer().render(res),
        content_type='application/json',
        status=200,
    )
