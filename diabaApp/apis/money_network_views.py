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
from django.http import JsonResponse

import requests
from django.template.loader import get_template
from django.core.mail import send_mail
from diabaApp.serializer import CountryWiseBankDetailSerializer, MoneyNetworkSerializer

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL

@csrf_exempt
def all_money_network_list(request):
    """Return all countries and their configured money network options."""
    list_data = []
    all_country = models.CountryMoneyNetwork.objects.all()
    for country in all_country:
        country = models.CountryMoneyNetwork.objects.get(id = country.id)
        country_dict = {}
        title = country.country_name
        key = country.key

        all_network = models.MoneyNetwork.objects.filter(country = country.id).order_by('id')
        serializer = MoneyNetworkSerializer(all_network, many=True).data
        country_dict.update({'title':title, 'key':key, 'options':serializer})
        list_data.append(country_dict)

    res = {
        'data': list_data 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def money_network_list(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        country_key = str(python_data.get('country_key') or '').strip().upper()
        currency = str(
            python_data.get('currency')
            or python_data.get('currencyCode')
            or python_data.get('currency_code')
            or ''
        ).strip().upper()

        # Resolve user's calling country code from payload or CustomerDetail
        raw_country_code = (
            python_data.get('countryCode')
            or python_data.get('country_code')
            or python_data.get('countryCallingCode')
            or python_data.get('calling_code')
        )
        customer_id = python_data.get('customer') or python_data.get('customer_id') or python_data.get('user_id')
        if not raw_country_code and customer_id:
            raw_country_code = models.CustomerDetail.objects.filter(
                id=customer_id
            ).values_list('countryCode', flat=True).first()

        normalized_code = str(raw_country_code or '').strip()
        if normalized_code and not normalized_code.startswith('+'):
            normalized_code = f'+{normalized_code}'

        raw_amount = python_data.get('amount')
        try:
            amount = float(str(raw_amount).replace(',', '').strip()) if raw_amount not in [None, '', 'null'] else 0.0
        except (ValueError, TypeError):
            amount = 0.0

        print(python_data, 'python_data')

        stripe_option = {
            "label": "Carte bancaire",
            "value": "stripe",
            "icon": "https://diaba-live.s3.eu-west-3.amazonaws.com/image/network_icon/credit-card.png",
        }

        # Check if user is from Senegal (+221); fallback to country_key == 'SN' only when no countryCode/customer is given
        is_senegal = (normalized_code == '+221') if normalized_code else (country_key == 'SN')

        if not is_senegal:
            # Non-Senegal users get only the card (Stripe) option
            serializer = [stripe_option]
        else:
            effective_country_key = 'SN'
            if currency == 'USD':
                usd_networks = models.MoneyNetwork.objects.filter(
                    country__key=effective_country_key,
                    status="Active",
                    value__iexact="bictorys"
                ).order_by('id')
                serializer = list(MoneyNetworkSerializer(usd_networks, many=True).data)
                if not any(item.get('value') == 'stripe' for item in serializer):
                    serializer.append(stripe_option)
            else:
                cash_record = models.CountryCashLimit.objects.filter(
                    country__country_iso_alphaTwo_key=effective_country_key
                ).first()

                if cash_record:
                    cash_limit = float(cash_record.cash_limit or 0)
                    print(cash_record, cash_limit)
                    if cash_limit > amount:
                        print(True)
                        all_network = models.MoneyNetwork.objects.filter(
                            country__key=effective_country_key, status="Active"
                        ).exclude(value__in=["cash", "bank"]).order_by('id')
                        serializer = list(MoneyNetworkSerializer(all_network, many=True).data)
                    else:
                        print(False)
                        all_network = models.MoneyNetwork.objects.filter(
                            country__key=effective_country_key, status="Active"
                        ).order_by('id')
                        serializer = list(MoneyNetworkSerializer(all_network, many=True).data)

                        bank_detail = models.CountryWiseBankDetail.objects.filter(
                            country__country_iso_alphaTwo_key=effective_country_key
                        ).order_by('id').first()
                        if bank_detail:
                            bank_detail_serializer = CountryWiseBankDetailSerializer(bank_detail).data
                            for item in serializer:
                                if item.get('value') == 'bank':
                                    item['bank_detail'] = bank_detail_serializer
                else:
                    all_network = models.MoneyNetwork.objects.filter(
                        country__key=effective_country_key, status="Active"
                    ).order_by('id')
                    serializer = list(MoneyNetworkSerializer(all_network, many=True).data)

                if not any(item.get('value') == 'stripe' for item in serializer):
                    serializer.append(stripe_option)

        if not serializer:
            serializer = [stripe_option]

        res = {
            'data': serializer
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type='application/json', status=200)
