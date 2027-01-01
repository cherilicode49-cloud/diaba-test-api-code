import io
import json
from django.db.models import Count, Q
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework.parsers import JSONParser
from rest_framework.renderers import JSONRenderer

from diabaApp import models
from diabaApp.auth_helper import get_authenticated_customer
from diabaApp.serializer import BannerContentSerializer, CategoryDetailSerializer, IntroBannerSerializer, WebProductDataSerializer
from diabaApp.utils import resolve_customer_country, track_user_activity


def _parse_request_params(request):
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
        for k, v in request.POST.items():
            data.setdefault(k, v)
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


def _get_client_ip(request, data=None):
    if isinstance(data, dict) and data.get("ip_address"):
        return data.get("ip_address")
    forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR")


def _resolve_web_country(request, data):
    user_id = data.get("user_id") or data.get("customer") or data.get("customer_id")
    auth_cust = None
    if not user_id:
        try:
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            auth_cust = None
    ip_address = _get_client_ip(request, data)
    country_name = resolve_customer_country(
        currency_code=data.get("currencyCode") or data.get("currency"),
        country_calling_code=data.get("countryCallingCode") or data.get("countryCode"),
        user_id=user_id,
        country=data.get("countryName") or data.get("country"),
        ip_address=ip_address,
        default_country="Egypt",
    )
    return country_name, auth_cust, ip_address


def _parse_int_list(raw):
    if raw in [None, "", "null", "None"]:
        return []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
    else:
        items = [raw]
    out = []
    for item in items:
        try:
            out.append(int(item))
        except (ValueError, TypeError):
            pass
    return out


@csrf_exempt
def web_home_banners(request):
    """
    GET / POST /api/web_home_banners/
    Return active BannerContent records for web (banner_for='web').
    Supports optional `language` (en/fr) and `banner_type` filters.
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "Method not allowed"}),
            content_type="application/json",
            status=405,
        )

    params = _parse_request_params(request)
    banners = models.BannerContent.objects.filter(status="active", banner_for="web").order_by("id")
    language = params.get("language")
    if language in ("en", "fr"):
        banners = banners.filter(language=language)
    banner_type = params.get("banner_type")
    if banner_type:
        banners = banners.filter(banner_type=banner_type)

    serializer = BannerContentSerializer(banners, many=True).data
    intro_obj = models.IntroBanner.objects.all().first()
    intro_data = IntroBannerSerializer(intro_obj).data if intro_obj else None
    return HttpResponse(
        JSONRenderer().render({
            "status": True,
            "message": "Web banners retrieved successfully",
            "data": serializer,
            "intro_banner": intro_data,
        }),
        content_type="application/json",
        status=200,
    )


@csrf_exempt
def web_intro_banner(request):
    """
    GET / POST /api/web_intro_banner/
    Public endpoint returning the fixed IntroBanner for both logged-out and logged-in web users.
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "Method not allowed"}),
            content_type="application/json",
            status=405,
        )

    intro_obj = models.IntroBanner.objects.all().first()
    intro_data = IntroBannerSerializer(intro_obj).data if intro_obj else None
    return HttpResponse(
        JSONRenderer().render({
            "status": True,
            "message": "Web intro banner retrieved successfully",
            "data": intro_data,
        }),
        content_type="application/json",
        status=200,
    )


@csrf_exempt
def web_payment_partner_banners(request):
    """
    GET /api/web_payment_partner_banners/
    Return active payment & logistics partner logos from PaymentCargoSlider.
    """
    if request.method != "GET":
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "GET method required"}),
            content_type="application/json",
            status=405,
        )

    sliders = models.PaymentCargoSlider.objects.filter(
        Q(status__iexact="Active") | Q(status__isnull=True) | Q(status="")
    ).order_by("id")

    items = []
    for slider in sliders:
        logo_url = None
        try:
            if slider.banner:
                logo_url = slider.banner.url
        except Exception:
            logo_url = None
        if not logo_url:
            continue
        items.append({
            "id": slider.id,
            "logo": logo_url,
            "image": logo_url,
            "status": slider.status or "Active",
        })

    return HttpResponse(
        JSONRenderer().render({
            "status": True,
            "message": "Payment partner banners retrieved successfully",
            "data": items,
        }),
        content_type="application/json",
        status=200,
    )


@csrf_exempt
def web_recent_products(request):
    """
    GET / POST /api/web_recent_products/
    - POST: Record a product view (persists RecentlyViewProduct for logged-in users + UserActivity).
    - GET: Return recently viewed products for logged-in users, or by `product_ids` for guests
      (falling back to recent active products).
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "Method not allowed"}),
            content_type="application/json",
            status=405,
        )

    data = _parse_request_params(request)
    country_name, auth_cust, ip_address = _resolve_web_country(request, data)

    if request.method == "POST":
        product_id = data.get("product_id") or data.get("product")
        if product_id in [None, "", "null", "None"]:
            return HttpResponse(
                JSONRenderer().render({"status": False, "message": "product_id is required"}),
                content_type="application/json",
                status=400,
            )

        prod = models.ProductDetail.objects.filter(id=product_id, status="Active", is_deleted=False).first()
        if not prod:
            return HttpResponse(
                JSONRenderer().render({"status": False, "message": "Product not found"}),
                content_type="application/json",
                status=404,
            )

        if auth_cust:
            models.RecentlyViewProduct.objects.filter(customer_id=auth_cust.id, product_id=prod.id).delete()
            models.RecentlyViewProduct.objects.create(
                customer_id=auth_cust.id,
                product_id=prod.id,
                created_at=timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
            )

        track_user_activity(
            action_type="PRODUCT_VIEW",
            customer_id=auth_cust.id if auth_cust else None,
            product_id=prod.id,
            product_name=prod.product_name,
            country=country_name,
            device_id=data.get("device_id"),
            device_type=data.get("device_type") or "web",
            ip_address=ip_address,
            metadata={"source": "web_recent_products"},
        )

        return HttpResponse(
            JSONRenderer().render({
                "status": True,
                "message": "Recent product view recorded",
                "data": {"product_id": prod.id},
            }),
            content_type="application/json",
            status=200,
        )

    # GET: Fetch recent products
    try:
        limit = min(max(int(data.get("limit") or data.get("row_data") or 12), 1), 50)
    except (ValueError, TypeError):
        limit = 12

    ordered_ids = []
    seen = set()

    if auth_cust:
        recent_pids = (
            models.RecentlyViewProduct.objects.filter(customer_id=auth_cust.id)
            .order_by("-id")
            .values_list("product_id", flat=True)[: limit * 2]
        )
        for pid in recent_pids:
            if pid and pid not in seen:
                seen.add(pid)
                ordered_ids.append(pid)
                if len(ordered_ids) >= limit:
                    break
    else:
        raw_list = request.GET.getlist("product_ids")
        guest_pids = _parse_int_list(raw_list if len(raw_list) > 1 else (raw_list[0] if raw_list else data.get("product_ids")))
        for pid in guest_pids:
            if pid not in seen:
                seen.add(pid)
                ordered_ids.append(pid)
                if len(ordered_ids) >= limit:
                    break

    products = []
    if ordered_ids:
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=ordered_ids, status="Active", is_deleted=False)
        }
        products = [prod_map[pid] for pid in ordered_ids if pid in prod_map]

    if not products:
        products = list(
            models.ProductDetail.objects.filter(status="Active", is_deleted=False)
            .order_by("-id")[:limit]
        )

    serialized = WebProductDataSerializer(products, many=True, context={"country": country_name}).data
    return HttpResponse(
        JSONRenderer().render({
            "status": True,
            "message": "Recent products retrieved successfully",
            "data": serialized,
        }),
        content_type="application/json",
        status=200,
    )


@csrf_exempt
def web_new_arrivals(request):
    """
    GET / POST /api/web_new_arrivals/
    Return paginated newest products (sort_by=newest) using the standard ApiProductListResponse format.
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "Method not allowed"}),
            content_type="application/json",
            status=405,
        )

    from diabaApp.apis.product_views import web_product_list

    if request.method == "GET":
        mutable_get = request.GET.copy()
        mutable_get["sort_by"] = "newest"
        request.GET = mutable_get
    else:
        try:
            body_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}
        except Exception:
            body_data = {}
        if not isinstance(body_data, dict):
            body_data = {}
        body_data["sort_by"] = "newest"
        request._body = json.dumps(body_data).encode("utf-8")

    return web_product_list(request)


@csrf_exempt
def web_explore_products(request):
    """
    GET /api/web_explore_products/
    Return Explore Products subsections (optional ?type=category|global|trending):
    - by_category: featured categories + top products per category
    - by_global: global catalog (NOT filtered by country_id/countryName, only price converted by currencyCode)
    - by_trending: top trending/best-selling products
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "Method not allowed"}),
            content_type="application/json",
            status=405,
        )

    data = _parse_request_params(request)
    country_name, _, _ = _resolve_web_country(request, data)
    explore_type = str(data.get("type") or "all").strip().lower()

    try:
        limit = min(max(int(data.get("limit") or data.get("row_data") or 12), 1), 30)
    except (ValueError, TypeError):
        limit = 12

    try:
        category_limit = min(max(int(data.get("category_limit") or 6), 1), 20)
    except (ValueError, TypeError):
        category_limit = 6

    base_active_qs = (
        models.ProductDetail.objects.filter(status="Active", is_deleted=False)
        .exclude(category__category__in=["Univers Intime et Confort", "Intimate Universe and Comfort"])
    )

    result_data = {}

    if explore_type in ("all", "", "category"):
        eligible_cat_ids = list(
            base_active_qs.values("category_id")
            .annotate(prod_count=Count("id"))
            .filter(category_id__isnull=False, prod_count__gte=limit)
            .values_list("category_id", flat=True)
        )
        categories = list(
            models.CategoryDetail.objects.filter(id__in=eligible_cat_ids, status="Active")
            .exclude(category__in=["Univers Intime et Confort", "Intimate Universe and Comfort"])
            .order_by("id")[:category_limit]
        )
        cat_items = []
        for cat in categories:
            cat_products = list(base_active_qs.filter(category_id=cat.id).order_by("-id")[:limit])
            if len(cat_products) < limit:
                continue
            cat_dict = CategoryDetailSerializer(cat).data
            cat_dict["products"] = WebProductDataSerializer(
                cat_products, many=True, context={"country": country_name}
            ).data
            cat_items.append(cat_dict)
        result_data["by_category"] = cat_items

    if explore_type in ("all", "", "global"):
        global_products = list(base_active_qs.order_by("-id")[:limit])
        global_categories = list(
            models.CategoryDetail.objects.filter(status="Active")
            .exclude(category__in=["Univers Intime et Confort", "Intimate Universe and Comfort"])
            .order_by("id")[:category_limit]
        )
        result_data["by_global"] = {
            "categories": CategoryDetailSerializer(global_categories, many=True).data,
            "products": WebProductDataSerializer(
                global_products, many=True, context={"country": country_name}
            ).data,
        }

    if explore_type in ("all", "", "trending"):
        trending_rows = (
            models.ProductOrderDetail.objects.filter(
                product__status="Active",
                product__is_deleted=False,
            )
            .values("product_id")
            .annotate(order_count=Count("id"))
            .order_by("-order_count")[:limit]
        )
        trending_ids = [row["product_id"] for row in trending_rows if row.get("product_id")]
        trending_products = []
        if trending_ids:
            prod_map = {p.id: p for p in base_active_qs.filter(id__in=trending_ids)}
            trending_products = [prod_map[pid] for pid in trending_ids if pid in prod_map]

        if len(trending_products) < limit:
            existing_ids = {p.id for p in trending_products}
            extra = list(
                base_active_qs.exclude(id__in=existing_ids).order_by("-id")[: limit - len(trending_products)]
            )
            trending_products.extend(extra)

        result_data["by_trending"] = WebProductDataSerializer(
            trending_products, many=True, context={"country": country_name}
        ).data

    return HttpResponse(
        JSONRenderer().render({
            "status": True,
            "message": "Explore products retrieved successfully",
            "data": result_data,
        }),
        content_type="application/json",
        status=200,
    )
