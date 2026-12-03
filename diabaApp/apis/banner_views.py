from django.views.decorators.csrf import csrf_exempt
from diabaApp import models
from rest_framework.renderers import JSONRenderer
from rest_framework.parsers import JSONParser
from django.http import HttpResponse
import io
import math, random , calendar
from datetime import datetime, timedelta
from django.conf import settings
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

@csrf_exempt
def banner_create_update(request):

    if request.method == "POST":

        banner_type = request.POST.get("banner_type")
        language = request.POST.get("language")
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

        # Find existing banner for this type + language
        banner = models.BannerContent.objects.filter(
            banner_type=banner_type,
            language=language
        ).first()

        if banner is None:

            banner = models.BannerContent.objects.create(
                banner_type=banner_type,
                language=language,
                title=title,
                image=image,
                status=status
            )

            res = {
                "message": "Banner Added Successfully."
            }

        else:

            if title is not None:
                banner.title = title

            if status is not None:
                banner.status = status

            if image:
                banner.image = image

            banner.save()

            res = {
                "message": "Banner data updated successfully."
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
@admin_token_required
def banner_list_admin(request):

    if request.method == "POST":

        banners = models.BannerContent.objects.all()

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

        banners = models.BannerContent.objects.filter(
            status="active"
        )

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