from django.views.decorators.csrf import csrf_exempt
from diabaApp import models
from rest_framework.renderers import JSONRenderer
from rest_framework.parsers import JSONParser
from django.http import HttpResponse
import io
import json
import math, random , calendar
from datetime import datetime, timedelta
from django.conf import settings
from django.core.cache import cache
from django.db.models import Sum, Count, F, Q, ExpressionWrapper,  OuterRef, Subquery
from django.db.models.functions import Cast, TruncMonth, Coalesce, ExtractMonth, Round, TruncDate
from django.db.models.fields import FloatField
from firebase_admin import messaging
import requests
from django.template.loader import get_template
from django.core.mail import send_mail
from diabaApp.serializer import BannerContentSerializer
from diabaApp.auth_helper import admin_token_required

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL

def _build_redirect_data(request_data):
    """
    Build a unified redirect_data dict from:
      - redirect_data (JSON string or dict)
      - redirect_type ('category'|'subcategory'|'product') + redirect_id / target_id
      - category / category_id, subcategory / subcategory_id, product / product_id
    Returns (redirect_data_or_None, should_update_bool, error_message_or_None).
    """
    empty_vals = [None, "", "null", "None", "undefined"]

    raw_redirect_data = request_data.get("redirect_data")
    if raw_redirect_data not in empty_vals:
        if isinstance(raw_redirect_data, str):
            try:
                parsed = json.loads(raw_redirect_data)
            except Exception:
                return None, False, "Invalid JSON format for redirect_data."
        elif isinstance(raw_redirect_data, dict):
            parsed = raw_redirect_data
        else:
            return None, False, "redirect_data must be a JSON object."
        return parsed, True, None

    redirect_type = request_data.get("redirect_type")
    redirect_id = request_data.get("redirect_id") or request_data.get("target_id")

    cat_id = request_data.get("category_id") or request_data.get("category")
    sub_id = request_data.get("subcategory_id") or request_data.get("subcategory")
    prod_id = request_data.get("product_id") or request_data.get("product")

    if redirect_type not in empty_vals:
        rt = str(redirect_type).strip().lower()
        if rt in ("none", "clear"):
            return None, True, None
        if rt == "category":
            cat_id = redirect_id if redirect_id not in empty_vals else cat_id
        elif rt == "subcategory":
            sub_id = redirect_id if redirect_id not in empty_vals else sub_id
        elif rt == "product":
            prod_id = redirect_id if redirect_id not in empty_vals else prod_id
        else:
            return None, False, "Invalid redirect_type. Allowed values: category, subcategory, product, none."

    if prod_id not in empty_vals:
        prod = models.ProductDetail.objects.filter(id=prod_id, is_deleted=False).first()
        if not prod:
            return None, False, f"Product with id {prod_id} not found."
        return {
            "type": "product",
            "id": prod.id,
            "name": prod.product_name,
            "name_french": prod.product_name_french,
        }, True, None

    if sub_id not in empty_vals:
        sub = models.SubCategoryDetail.objects.filter(id=sub_id).first()
        if not sub:
            return None, False, f"Subcategory with id {sub_id} not found."
        return {
            "type": "subcategory",
            "id": sub.id,
            "category_id": sub.category_id,
            "name": sub.subcategory,
            "name_french": sub.subcategory_french,
        }, True, None

    if cat_id not in empty_vals:
        cat = models.CategoryDetail.objects.filter(id=cat_id).first()
        if not cat:
            return None, False, f"Category with id {cat_id} not found."
        return {
            "type": "category",
            "id": cat.id,
            "name": cat.category,
            "name_french": cat.category_french,
        }, True, None

    return None, False, None


@csrf_exempt
def banner_create_update(request):

    if request.method == "POST":

        banner_id = request.POST.get("id") or request.POST.get("banner_id")
        banner_type = request.POST.get("banner_type")
        language = request.POST.get("language")
        banner_for = (request.POST.get("banner_for") or "app").strip().lower()
        title = request.POST.get("title")
        status = request.POST.get("status", "active")
        image = request.FILES.get("image")

        # Validate banner type
        valid_banner_types = [
            choice[0]
            for choice in models.BannerContent.BANNER_TYPE_CHOICES
        ]

        if banner_type not in valid_banner_types:
            res = {
                "message": "Invalid banner_type.",
                "allowed_values": valid_banner_types
            }

            return HttpResponse(
                JSONRenderer().render(res),
                content_type="application/json",
                status=400
            )

        # Validate language
        valid_languages = [
            choice[0]
            for choice in models.BannerContent.LANGUAGE_CHOICES
        ]

        if language not in valid_languages:
            res = {
                "message": "Invalid language.",
                "allowed_values": valid_languages
            }

            return HttpResponse(
                JSONRenderer().render(res),
                content_type="application/json",
                status=400
            )

        valid_banner_for = [
            choice[0]
            for choice in models.BannerContent.BANNER_FOR_CHOICES
        ]

        if banner_for not in valid_banner_for:
            res = {
                "message": "Invalid banner_for.",
                "allowed_values": valid_banner_for
            }

            return HttpResponse(
                JSONRenderer().render(res),
                content_type="application/json",
                status=400
            )

        redirect_data, should_update_redirect, redirect_err = _build_redirect_data(request.POST)
        if redirect_err:
            return HttpResponse(
                JSONRenderer().render({"message": redirect_err}),
                content_type="application/json",
                status=400,
            )

        # Find existing banner: by id if provided, or by unique key for singleton banner types
        if banner_id not in [None, "", "null", "None"]:
            banner = models.BannerContent.objects.filter(id=banner_id).first()
            if not banner:
                return HttpResponse(
                    JSONRenderer().render({"message": f"Banner with id {banner_id} not found."}),
                    content_type="application/json",
                    status=404,
                )
        elif banner_type == "web_banner":
            banner = None
        else:
            banner = models.BannerContent.objects.filter(
                banner_type=banner_type,
                language=language,
                banner_for=banner_for
            ).first()

        if banner is None:

            banner = models.BannerContent.objects.create(
                banner_type=banner_type,
                language=language,
                banner_for=banner_for,
                title=title,
                image=image,
                redirect_data=redirect_data if should_update_redirect else None,
                status=status
            )

            res = {
                "message": "Banner Added Successfully.",
                "data": BannerContentSerializer(banner).data,
            }

        else:

            if banner_type is not None:
                banner.banner_type = banner_type
            if language is not None:
                banner.language = language
            if banner_for is not None:
                banner.banner_for = banner_for
            if title is not None:
                banner.title = title

            if status is not None:
                banner.status = status

            if image:
                banner.image = image

            if should_update_redirect:
                banner.redirect_data = redirect_data

            banner.save()

            res = {
                "message": "Banner data updated successfully.",
                "data": BannerContentSerializer(banner).data,
            }

        # Clear cached home banners
        for bf in ("app", "web"):
            for lang in ("en", "fr", "all"):
                cache.delete(f"app_home_banners_{bf}_{lang}")

        json_data = JSONRenderer().render(res)

        return HttpResponse(
            json_data,
            content_type="application/json",
            status=200
        )

    res = {
        "message": "Invalid request method."
    }

    json_data = JSONRenderer().render(res)

    return HttpResponse(
        json_data,
        content_type="application/json",
        status=405
    )

@csrf_exempt
@admin_token_required
def banner_list_admin(request):

    if request.method == "POST":
        try:
            body_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}
        except Exception:
            body_data = {}
        if not isinstance(body_data, dict):
            body_data = {}

        banners = models.BannerContent.objects.all().order_by("-id")
        banner_for = body_data.get("banner_for") or request.POST.get("banner_for") or request.GET.get("banner_for")
        if banner_for in ("app", "web"):
            banners = banners.filter(banner_for=banner_for)
        banner_type = body_data.get("banner_type") or request.POST.get("banner_type") or request.GET.get("banner_type")
        if banner_type:
            banners = banners.filter(banner_type=banner_type)

        serializer = BannerContentSerializer(
            banners,
            many=True
        ).data

        res = {
            "data": serializer
        }

        json_data = JSONRenderer().render(res)

        return HttpResponse(
            json_data,
            content_type="application/json",
            status=200
        )

    res = {
        "message": "Invalid request method."
    }

    json_data = JSONRenderer().render(res)

    return HttpResponse(
        json_data,
        content_type="application/json",
        status=405
    )

@csrf_exempt
def banner_list_app(request):

    if request.method == "POST":
        try:
            body_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}
        except Exception:
            body_data = {}
        if not isinstance(body_data, dict):
            body_data = {}

        banner_for = (body_data.get("banner_for") or request.POST.get("banner_for") or request.GET.get("banner_for") or "app").strip().lower()
        banners = models.BannerContent.objects.filter(
            status="active",
            banner_for=banner_for if banner_for in ("app", "web") else "app",
        ).order_by("-id")
        banner_type = body_data.get("banner_type") or request.POST.get("banner_type") or request.GET.get("banner_type")
        if banner_type:
            banners = banners.filter(banner_type=banner_type)

        serializer = BannerContentSerializer(
            banners,
            many=True
        ).data

        res = {
            "data": serializer
        }

        json_data = JSONRenderer().render(res)

        return HttpResponse(
            json_data,
            content_type="application/json",
            status=200
        )

    res = {
        "message": "Invalid request method."
    }

    json_data = JSONRenderer().render(res)

    return HttpResponse(
        json_data,
        content_type="application/json",
        status=405
    )