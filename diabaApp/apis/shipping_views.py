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

from diabaApp.serializer import DeliveryDayDetailSerializer, AvailableCountryForDeliverySerializer
from diabaApp.auth_helper import admin_token_required



BASE_URL = settings.BASE_URL

IMAGE_URL = settings.IMAGE_URL









def calculate_shipping_cost(

        carton_length,

        carton_width,

        carton_height,

        carton_weight,

        quantity,

        price_by_air,

        price_by_ship,

        price_by_express

    ):



        # print("price_by_ship----->",price_by_ship)

        # Convert to float safely

        if carton_length != "-":

            L = float(carton_length or 0)

        else:

            L = 0 

        

        if carton_width != "-":

            W = float(carton_width or 0)

        else:

            W = 0 

        

        if carton_height != "-":

            H = float(carton_height or 0)

        else:

            H = 0 



        if carton_weight != "-":

            weight = float(carton_weight or 0)

        else:

            weight = 0 



        # weight = float(carton_weight or 0)

        qty = int(quantity or 0)



        #CBM per unit

        # print("L", L , "W", W, "H", H)

        cbm_per_unit = (L*W*H) / 1000000  # cm → m conversion



        # print("L=-=------>",L)

        # print("W=-=------>",W)

        # print("H=-=------>",H)

        #  Totals

        total_cbm = cbm_per_unit * qty

        # print(total_cbm, 'total_cbm')

        total_weight = weight * qty



        # print("total_cbm=-=------>",cbm_per_unit, qty )



        #Chargeable weights

        chargeable_air_weight = total_weight      # Billed per KG

        chargeable_express_weight = total_weight      # Billed per KG

        chargeable_sea_weight = total_cbm         # Billed per CBM



        # print("chargeable_sea_weight----->",chargeable_air_weight)



        #Final shipping costs

        # print(chargeable_sea_weight, 'chargeable_sea_weightchargeable_sea_weightchargeable_sea_weight')

        # print("total_cbm====>",total_cbm)

        # print("chargeable_air_weight====>",chargeable_air_weight)

        # print("chargeable_sea_weight====>",chargeable_sea_weight)



        # print("chargeable_air_weight * float(price_by_air or 0)====>",chargeable_air_weight * float(price_by_air or 0))

        # print("chargeable_sea_weight * float(price_by_ship or 0====>",chargeable_sea_weight * float(price_by_ship or 0))

        # print("chargeable_express_weight * float(price_by_express or 0====>",chargeable_express_weight * float(price_by_express or 0))



        total_air_cost = round(chargeable_air_weight * float(price_by_air or 0), 2)

        total_sea_cost = round(chargeable_sea_weight * float(price_by_ship or 0), 2)

        total_express_cost = round(chargeable_express_weight * float(price_by_express or 0), 2)



        return {

            "cbm": round(total_cbm, 6),

            "chargeable_air_weight": round(chargeable_air_weight, 2),

            "chargeable_sea_weight": round(chargeable_sea_weight, 6),

            "total_air_cost": total_air_cost,

            "total_sea_cost": total_sea_cost,

            "total_express_cost": total_express_cost

        }









@csrf_exempt

def get_shipping_cost(request):

    data = JSONParser().parse(io.BytesIO(request.body))



    # print("data--get_shipping_cost-->", data)



    carton_length = data.get("carton_length")

    carton_width = data.get("carton_width")

    carton_height = data.get("carton_height")

    carton_weight = data.get("carton_weight")

    quantity = data.get("quantity") or 1



    # Fallback dimensions/weight from variant or product if missing
    product_id = data.get("product_id") or data.get("product")
    variant_id = data.get("variant_id") or data.get("variant")

    variant_obj = None
    if variant_id:
        try:
            variant_obj = models.ProductModelVariant.objects.filter(id=variant_id).first()
            if variant_obj and not product_id:
                if variant_obj.product_id:
                    product_id = variant_obj.product_id
                elif hasattr(variant_obj, 'model') and hasattr(variant_obj.model, 'product'):
                    product_id = variant_obj.model.product.id
        except Exception:
            pass

    if variant_obj:
        if carton_length in [None, '', '-', 0, '0'] and variant_obj.carton_length:
            carton_length = variant_obj.carton_length
        if carton_width in [None, '', '-', 0, '0'] and variant_obj.carton_width:
            carton_width = variant_obj.carton_width
        if carton_height in [None, '', '-', 0, '0'] and variant_obj.carton_height:
            carton_height = variant_obj.carton_height
        if carton_weight in [None, '', '-', 0, '0'] and variant_obj.carton_weight:
            carton_weight = variant_obj.carton_weight

    if product_id:
        try:
            product_obj = models.ProductDetail.objects.filter(id=product_id).first()
            if product_obj:
                if carton_length in [None, '', '-', 0, '0']:
                    carton_length = product_obj.carton_length
                if carton_width in [None, '', '-', 0, '0']:
                    carton_width = product_obj.carton_width
                if carton_height in [None, '', '-', 0, '0']:
                    carton_height = product_obj.carton_height
                if carton_weight in [None, '', '-', 0, '0']:
                    carton_weight = product_obj.carton_weight
        except Exception:
            pass



    # Destination country & customer resolution (same logic as customer_views.py & serializer.py)

    customer_id = data.get("customer") or data.get("customer_id") or data.get("user_id")

    customer_obj = None

    if customer_id:

        try:

            customer_obj = models.CustomerDetail.objects.filter(id=customer_id).first()

        except Exception:

            customer_obj = None



    country_name = (

        data.get("delivery_country")

        or data.get("country")

        or data.get("country_name")

        or (customer_obj.country if customer_obj else None)

    )

    if not country_name or str(country_name).strip() in ['None', '', 'null']:

        country_name = "Egypt"



    country_calling_code = (

        data.get("countryCode")

        or data.get("country_code")

        or (customer_obj.countryCode if customer_obj else None)

    )

    target_currency = (

        data.get("currency")

        or data.get("currency_code")

        or data.get("currencyCode")

    )



    # Resolve CountryWithCurrency

    price_by = None

    if country_name:

        price_by = models.CountryWithCurrency.objects.filter(country_name__iexact=str(country_name).strip()).first()

    if not price_by and country_calling_code:

        price_by = models.CountryWithCurrency.objects.filter(country_calling_code=str(country_calling_code).strip()).first()

    if not price_by and target_currency:

        price_by = models.CountryWithCurrency.objects.filter(currency_code=str(target_currency).strip()).first()

    if not price_by:

        price_by = models.CountryWithCurrency.objects.filter(country_name="Egypt").first()



    # Always safely initialize currency_code

    if target_currency:

        currency_code = str(target_currency).strip().upper()

    elif price_by and price_by.currency_code:

        currency_code = price_by.currency_code

    elif country_name and str(country_name).strip().lower() == 'egypt':

        currency_code = "USD"

    else:

        currency_code = "USD"



    price_by_air = data.get("price_by_air")

    price_by_ship = data.get("price_by_ship")

    price_by_express = data.get("price_by_express")



    if price_by:

        price_by_air_rate = float(price_by.price_by_air or 0)

        price_by_ship_rate = float(price_by.price_by_ship or 0)

        price_by_express_shipping = float(price_by.express_shipping or 0)



        # Currency Conversion logic (identical to customer_views.py)

        if currency_code and currency_code != price_by.currency_code:

            try:

                if price_by.currency_code != "USD":

                    non_usd_obj = models.CurrencyConverter.objects.filter(currency_code=price_by.currency_code).first()

                    non_usd_rate = float(non_usd_obj.system_rate) if non_usd_obj else 1.0

                    usd_air = price_by_air_rate / non_usd_rate

                    usd_ship = price_by_ship_rate / non_usd_rate

                    usd_express = price_by_express_shipping / non_usd_rate



                    if currency_code != "USD":

                        user_curr = models.CurrencyConverter.objects.filter(currency_code=currency_code).first()

                        user_rate = float(user_curr.system_rate) if user_curr else 1.0

                        calc_air = usd_air * user_rate

                        calc_ship = usd_ship * user_rate

                        calc_express = usd_express * user_rate

                    else:

                        calc_air = usd_air

                        calc_ship = usd_ship

                        calc_express = usd_express

                else:

                    if currency_code != "USD":

                        user_curr = models.CurrencyConverter.objects.filter(currency_code=currency_code).first()

                        user_rate = float(user_curr.system_rate) if user_curr else 1.0

                        calc_air = price_by_air_rate * user_rate

                        calc_ship = price_by_ship_rate * user_rate

                        calc_express = price_by_express_shipping * user_rate

                    else:

                        calc_air = price_by_air_rate

                        calc_ship = price_by_ship_rate

                        calc_express = price_by_express_shipping

            except Exception:

                calc_air = price_by_air_rate

                calc_ship = price_by_ship_rate

                calc_express = price_by_express_shipping

        else:

            calc_air = price_by_air_rate

            calc_ship = price_by_ship_rate

            calc_express = price_by_express_shipping



        # Check if incoming rates from frontend are invalid, missing, or unconverted (< 500 when currency is CFA)

        def is_rate_invalid(passed_val, calculated_val, curr):

            if passed_val in [None, '', '-', 0, '0', 0.0, 'null']:

                return True

            try:

                val = float(passed_val)

                if val <= 0:

                    return True

                # If CFA currency (XOF/XAF) or high-unit currency and rate is tiny (< 500) while db rate is >= 500

                if curr in ['XOF', 'XAF', 'CDF', 'GNF'] and val < 500 and calculated_val >= 500:

                    return True

            except (ValueError, TypeError):

                return True

            return False



        if is_rate_invalid(price_by_air, calc_air, currency_code):

            price_by_air = calc_air

        if is_rate_invalid(price_by_ship, calc_ship, currency_code):

            price_by_ship = calc_ship

        if is_rate_invalid(price_by_express, calc_express, currency_code):

            price_by_express = calc_express

    else:

        # Fallback if country record not found but currency indicates CFA and rates are small USD numbers

        curr = target_currency

        if curr in ['XOF', 'XAF']:

            try:

                conv = models.CurrencyConverter.objects.filter(currency_code=curr).first()

                rate = float(conv.system_rate) if conv else 565.0

                if price_by_air and 0 < float(price_by_air) < 500:

                    price_by_air = float(price_by_air) * rate

                if price_by_ship and 0 < float(price_by_ship) < 500:

                    price_by_ship = float(price_by_ship) * rate

                if price_by_express and 0 < float(price_by_express) < 500:

                    price_by_express = float(price_by_express) * rate

            except Exception:

                pass



    result = calculate_shipping_cost(

        carton_length=carton_length,

        carton_width=carton_width,

        carton_height=carton_height,

        carton_weight=carton_weight,

        quantity=quantity,

        price_by_air=price_by_air,

        price_by_ship=price_by_ship,

        price_by_express=price_by_express,

    )



    air_cost = float(result.get('total_air_cost') or 0)

    sea_cost = float(result.get('total_sea_cost') or 0)

    express_cost = float(result.get('total_express_cost') or 0)



    is_usd = (currency_code == 'USD') or (price_by and getattr(price_by, 'currency_code', None) == 'USD') or (str(country_name).strip().lower() == 'egypt')



    if is_usd:
        result["total_air_cost"] = round(air_cost, 2)
        result["total_sea_cost"] = round(sea_cost, 2)
        result["total_express_cost"] = round(express_cost, 2)
        result["total_air_cost_view"] = f"{round(air_cost, 2):,.2f}".replace(',', ' ')
        result["total_sea_cost_view"] = f"{round(sea_cost, 2):,.2f}".replace(',', ' ')
        result["total_express_cost_view"] = f"{round(express_cost, 2):,.2f}".replace(',', ' ')
        result["price_by_air"] = round(float(price_by_air or 0), 2)
        result["price_by_ship"] = round(float(price_by_ship or 0), 2)
        result["price_by_express"] = round(float(price_by_express or 0), 2)
    else:
        int_air = round(air_cost)
        int_sea = round(sea_cost)
        int_express = round(express_cost)
        result["total_air_cost"] = int_air
        result["total_sea_cost"] = int_sea
        result["total_express_cost"] = int_express
        result["total_air_cost_view"] = f"{int_air:,}".replace(',', ' ')
        result["total_sea_cost_view"] = f"{int_sea:,}".replace(',', ' ')
        result["total_express_cost_view"] = f"{int_express:,}".replace(',', ' ')
        result["price_by_air"] = round(float(price_by_air or 0))
        result["price_by_ship"] = round(float(price_by_ship or 0))
        result["price_by_express"] = round(float(price_by_express or 0))
    
    # print(result, 'result')

    res = {

        'data': result

    }

    # print("res-=-=---->", res)

    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)



@csrf_exempt
def delivery_days_update(request):
    """
    Update Delivery Days.
    Updates shipping delivery days configuration by record ID or by country.
    Accepts express_delivery, air_delivery, ship_delivery days and optional country.
    """
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        country_val = python_data.get('country') or python_data.get('country_id')

        update_data = None
        if id:
            update_data = models.DeliveryDayDetail.objects.filter(id = id).first()
        elif country_val:
            if str(country_val).isdigit():
                update_data = models.DeliveryDayDetail.objects.filter(country__id=int(country_val)).first()
            if not update_data:
                update_data = models.DeliveryDayDetail.objects.filter(country__country_name__iexact=str(country_val).strip()).first()

        if not update_data:
            res = {'message': 'Delivery day detail record not found.'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=404)

        update_data.express_delivery = python_data.get('express_delivery', update_data.express_delivery)
        update_data.air_delivery = python_data.get('air_delivery', update_data.air_delivery)
        update_data.ship_delivery = python_data.get('ship_delivery', update_data.ship_delivery)
        if country_val:
            if str(country_val).isdigit():
                update_data.country_id = int(country_val)
            else:
                c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(country_val).strip()).first()
                if c_obj:
                    update_data.country = c_obj
        update_data.save()

        res = {
            'message':'Delivery days updated Succesfully.',
            'data': DeliveryDayDetailSerializer(update_data).data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def all_delivery_days_list(request):
    """
    Get Delivery Days (App / Public).
    Returns delivery days configuration. If country is provided in body, returns country-specific delivery days; otherwise returns default delivery days.
    """
    if request.method == "POST":
        country = None
        if request.body:
            try:
                python_data = JSONParser().parse(io.BytesIO(request.body))
                country = python_data.get('country') or python_data.get('countryName') or python_data.get('country_id')
            except Exception:
                pass

        if country:
            delivery_data = models.DeliveryDayDetail.objects.filter(
                models.Q(country__id=country) if str(country).isdigit() else models.Q(country__country_name__iexact=country)
            ).first()
            if not delivery_data:
                delivery_data = models.DeliveryDayDetail.objects.first()
        else:
            delivery_data = models.DeliveryDayDetail.objects.first()

        if delivery_data:
            serialser = DeliveryDayDetailSerializer(delivery_data).data
        else:
            serialser = {
                'express_delivery': 10,
                'air_delivery': 25,
                'ship_delivery': 90,
                'country': None,
                'country_name': None
            }

        res = {
            'data':serialser
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
@admin_token_required
def delivery_day_detail_list_admin(request):
    """
    List Delivery Day Details (Admin).
    Returns list of all delivery day details per country with currency and shipping method timeframes.
    Supports optional search or country filtering in query params or POST body.
    """
    if request.method in ["POST", "GET"]:
        python_data = {}
        if request.body:
            try:
                python_data = JSONParser().parse(io.BytesIO(request.body))
            except Exception:
                pass

        search = python_data.get('search') or request.GET.get('search')
        country = python_data.get('country') or python_data.get('country_id') or request.GET.get('country')

        queryset = models.DeliveryDayDetail.objects.all().select_related('country').order_by('-id')

        if search:
            queryset = queryset.filter(
                Q(country__country_name__icontains=search) |
                Q(country__country_calling_code__icontains=search) |
                Q(country__currency_code__icontains=search)
            )

        if country:
            if str(country).isdigit():
                queryset = queryset.filter(country__id=int(country))
            else:
                queryset = queryset.filter(country__country_name__iexact=str(country).strip())

        serializer = DeliveryDayDetailSerializer(queryset, many=True).data
        res = {
            'data': serializer,
            'total_count': queryset.count(),
            'message': 'Delivery day details fetched successfully.'
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    res = {'message': 'Invalid request method.'}
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


# ==============================================================================
# COUNTRY PORT MANAGEMENT (ADMIN) & CUSTOMER PORT LOOKUP
# ==============================================================================

def _parse_port_request(request):
    data = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


def _serialize_country_port(port_obj):
    return {
        'id': port_obj.id,
        'country_id': port_obj.country_id,
        'country_name': port_obj.country.country_name if port_obj.country else None,
        'country_calling_code': port_obj.country.country_calling_code if port_obj.country else None,
        'port_name': port_obj.port_name,
        'port_name_french': port_obj.port_name_french,
        'port_code': port_obj.port_code,
        'city': port_obj.city,
        'is_default': bool(port_obj.is_default),
        'status': port_obj.status,
    }


def _match_country_by_calling_code(code_raw):
    if code_raw in [None, '', 'null', 'None']:
        return None
    code = str(code_raw).strip()
    if not code:
        return None
    code_no_plus = code.lstrip('+')
    code_with_plus = f"+{code_no_plus}"
    return models.CountryWithCurrency.objects.filter(
        Q(country_calling_code=code) |
        Q(country_calling_code=code_no_plus) |
        Q(country_calling_code=code_with_plus)
    ).first()


def _resolve_country_for_port(data, request):
    """Resolve CountryWithCurrency and country_name from customer, phone/calling code, or country params."""
    from diabaApp.utils import resolve_customer_country
    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request

    c_obj = None
    country_name = None

    # 1. Explicit country_id
    cid = data.get('country_id') or data.get('country')
    if cid not in [None, '', 'null', 'None']:
        try:
            c_obj = models.CountryWithCurrency.objects.filter(id=int(cid)).first()
        except (ValueError, TypeError):
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(cid).strip()).first()

    # 2. Customer ID or Bearer token
    if not c_obj:
        cust_id = data.get('customer_id') or data.get('customer') or data.get('user_id')
        customer_obj = None
        if cust_id not in [None, '', 'null', 'None']:
            customer_obj = models.CustomerDetail.objects.filter(id=cust_id).first()
        elif get_token_from_request(request):
            customer_obj, _ = get_authenticated_customer(request, allow_body_fallback=False)

        if customer_obj:
            if customer_obj.countryCode:
                c_obj = _match_country_by_calling_code(customer_obj.countryCode)
            if not c_obj and customer_obj.country and str(customer_obj.country).strip() not in ['None', '', 'null']:
                cname = str(customer_obj.country).strip()
                country_name = cname
                c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_name__iexact=cname) | Q(country_iso_alphaTwo_key__iexact=cname)
                ).first()

    # 3. Explicit countryCode / calling code / mobileNumber
    if not c_obj:
        calling_code = data.get('countryCode') or data.get('country_calling_code')
        c_obj = _match_country_by_calling_code(calling_code)

    if not c_obj:
        mobile = data.get('mobileNumber') or data.get('mobile_number') or data.get('phone')
        if mobile and str(mobile).strip().startswith('+'):
            digits = str(mobile).strip()
            # Try matching longest calling code prefix (1-4 digits)
            for length in (5, 4, 3, 2):
                prefix = digits[:length]
                c_obj = _match_country_by_calling_code(prefix)
                if c_obj:
                    break

    # 4. Explicit countryName / currencyCode / IP fallback
    if not c_obj:
        explicit_name = data.get('countryName') or data.get('country_name')
        if explicit_name not in [None, '', 'null', 'None']:
            country_name = str(explicit_name).strip()
            c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=country_name) | Q(country_iso_alphaTwo_key__iexact=country_name)
            ).first()

    if not c_obj and not country_name:
        resolved = resolve_customer_country(
            currency_code=data.get('currencyCode') or data.get('currency'),
            country_calling_code=data.get('countryCode') or data.get('country_calling_code'),
            country=data.get('countryName'),
            ip_address=data.get('ip_address') or (request.META.get('REMOTE_ADDR') if request else None),
            default_country='Egypt',
        )
        country_name = resolved
        if resolved:
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=resolved).first()

    if c_obj and c_obj.country_name:
        country_name = c_obj.country_name

    return c_obj, (country_name or 'Default')


@csrf_exempt
@admin_token_required
def country_port_add_admin(request):
    """Add one or multiple ports under a CountryWithCurrency."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    country_id = data.get('country_id') or data.get('country')
    if country_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'country_id is required'}), content_type='application/json', status=400)

    c_obj = models.CountryWithCurrency.objects.filter(id=country_id).first()
    if not c_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)

    ports_input = data.get('ports')
    if not isinstance(ports_input, list):
        ports_input = [{
            'port_name': data.get('port_name'),
            'port_name_french': data.get('port_name_french'),
            'port_code': data.get('port_code'),
            'city': data.get('city'),
            'is_default': data.get('is_default', False),
            'status': data.get('status', 'Active'),
        }]

    created_ports = []
    for item in ports_input:
        if not isinstance(item, dict):
            continue
        pname = str(item.get('port_name') or '').strip()
        if not pname:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'port_name is required for every port'}), content_type='application/json', status=400)
        is_def = bool(item.get('is_default', False))
        if is_def:
            models.CountryPort.objects.filter(country=c_obj, is_deleted=False).update(is_default=False)
        p_obj = models.CountryPort.objects.create(
            country=c_obj,
            port_name=pname,
            port_name_french=item.get('port_name_french'),
            port_code=item.get('port_code'),
            city=item.get('city'),
            is_default=is_def,
            status=item.get('status') or 'Active',
            is_deleted=False,
        )
        created_ports.append(_serialize_country_port(p_obj))

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Port(s) added successfully',
            'data': created_ports,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_list_admin(request):
    """List ports for admin (optionally filtered by country_id, status, search_key)."""
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    qs = models.CountryPort.objects.filter(is_deleted=False).select_related('country')

    country_id = data.get('country_id') or data.get('country')
    if country_id not in [None, '', 'null', 'all']:
        qs = qs.filter(country_id=country_id)

    status_val = data.get('status')
    if status_val not in [None, '', 'null', 'all']:
        qs = qs.filter(status__iexact=str(status_val).strip())

    search_key = data.get('search_key') or data.get('search')
    if search_key not in [None, '', 'null']:
        s = str(search_key).strip()
        qs = qs.filter(
            Q(port_name__icontains=s) |
            Q(port_name_french__icontains=s) |
            Q(port_code__icontains=s) |
            Q(city__icontains=s) |
            Q(country__country_name__icontains=s)
        )

    total_records = qs.count()
    page_number = max(int(data.get('page_number') or 1), 1)
    row_size = int(data.get('row_data') or 0)
    if row_size > 0:
        first_row = (page_number - 1) * row_size
        page_qs = qs[first_row:first_row + row_size]
        total_pages = int(np.ceil(total_records / row_size)) if total_records else 0
    else:
        page_qs = qs
        total_pages = 1 if total_records else 0

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': [_serialize_country_port(p) for p in page_qs],
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_update_admin(request):
    """Update an existing CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    p_obj = models.CountryPort.objects.filter(id=port_id, is_deleted=False).first()
    if not p_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    if data.get('country_id') not in [None, '', 'null']:
        c_obj = models.CountryWithCurrency.objects.filter(id=data.get('country_id')).first()
        if not c_obj:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)
        p_obj.country = c_obj

    for field in ('port_name', 'port_name_french', 'port_code', 'city', 'status'):
        if field in data and data[field] not in [None, 'null']:
            setattr(p_obj, field, data[field])

    if 'is_default' in data and data['is_default'] is not None:
        is_def = bool(data['is_default'])
        if is_def:
            models.CountryPort.objects.filter(country=p_obj.country, is_deleted=False).exclude(id=p_obj.id).update(is_default=False)
        p_obj.is_default = is_def

    p_obj.save()
    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port updated successfully', 'data': _serialize_country_port(p_obj)}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_delete_admin(request):
    """Soft-delete a CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    updated = models.CountryPort.objects.filter(id=port_id, is_deleted=False).update(is_deleted=True, status='Inactive')
    if not updated:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port deleted successfully'}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def customer_port_list(request):
    """
    Return active ports for the customer's country (resolved via customer_id, Bearer token,
    countryCode/calling code, mobileNumber, or countryName).
    If no ports are registered for that country, returns a default fallback: "<CountryName> Port".
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    c_obj, country_name = _resolve_country_for_port(data, request)

    ports_qs = models.CountryPort.objects.none()
    if c_obj:
        ports_qs = models.CountryPort.objects.filter(
            country=c_obj,
            status='Active',
            is_deleted=False,
        ).select_related('country').order_by('-is_default', 'port_name', 'id')

    if ports_qs.exists():
        serialized = [_serialize_country_port(p) for p in ports_qs]
        default_port = serialized[0]['port_name']
        is_fallback = False
    else:
        default_port = f"{country_name} Port"
        serialized = [{
            'id': None,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'country_calling_code': c_obj.country_calling_code if c_obj else None,
            'port_name': default_port,
            'port_name_french': f"Port {country_name}",
            'port_code': None,
            'city': None,
            'is_default': True,
            'is_default_fallback': True,
            'status': 'Active',
        }]
        is_fallback = True

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'is_default_fallback': is_fallback,
            'default_port_name': default_port,
            'data': serialized,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def delivery_day_detail_add_admin(request):
    """
    Add Delivery Day Detail (Admin).
    Creates a new delivery day timeframe record for a country with express_delivery, air_delivery, and ship_delivery days.
    """
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}

        country_val = python_data.get('country') or python_data.get('country_id') or python_data.get('countryName')
        if not country_val:
            res = {'message': 'Country is required.'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

        c_obj = None
        if str(country_val).isdigit():
            c_obj = models.CountryWithCurrency.objects.filter(id=int(country_val)).first()
        if not c_obj:
            c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=str(country_val).strip()) |
                Q(country_iso_alphaTwo_key__iexact=str(country_val).strip())
            ).first()

        if not c_obj:
            res = {'message': f'Country "{country_val}" not found in CountryWithCurrency.'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

        existing = models.DeliveryDayDetail.objects.filter(country=c_obj).first()
        if existing:
            res = {
                'message': f'Delivery day detail already exists for {c_obj.country_name}.',
                'data': DeliveryDayDetailSerializer(existing).data
            }
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

        express_delivery = python_data.get('express_delivery', 10)
        air_delivery = python_data.get('air_delivery', 25)
        ship_delivery = python_data.get('ship_delivery', 90)

        new_detail = models.DeliveryDayDetail.objects.create(
            country=c_obj,
            express_delivery=express_delivery,
            air_delivery=air_delivery,
            ship_delivery=ship_delivery
        )

        serializer = DeliveryDayDetailSerializer(new_detail).data
        res = {
            'message': 'Delivery day detail added successfully.',
            'data': serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    res = {'message': 'Invalid request method.'}
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


# ==============================================================================
# COUNTRY PORT MANAGEMENT (ADMIN) & CUSTOMER PORT LOOKUP
# ==============================================================================

def _parse_port_request(request):
    data = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


def _serialize_country_port(port_obj):
    return {
        'id': port_obj.id,
        'country_id': port_obj.country_id,
        'country_name': port_obj.country.country_name if port_obj.country else None,
        'country_calling_code': port_obj.country.country_calling_code if port_obj.country else None,
        'port_name': port_obj.port_name,
        'port_name_french': port_obj.port_name_french,
        'port_code': port_obj.port_code,
        'city': port_obj.city,
        'is_default': bool(port_obj.is_default),
        'status': port_obj.status,
    }


def _match_country_by_calling_code(code_raw):
    if code_raw in [None, '', 'null', 'None']:
        return None
    code = str(code_raw).strip()
    if not code:
        return None
    code_no_plus = code.lstrip('+')
    code_with_plus = f"+{code_no_plus}"
    return models.CountryWithCurrency.objects.filter(
        Q(country_calling_code=code) |
        Q(country_calling_code=code_no_plus) |
        Q(country_calling_code=code_with_plus)
    ).first()


def _resolve_country_for_port(data, request):
    """Resolve CountryWithCurrency and country_name from customer, phone/calling code, or country params."""
    from diabaApp.utils import resolve_customer_country
    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request

    c_obj = None
    country_name = None

    # 1. Explicit country_id
    cid = data.get('country_id') or data.get('country')
    if cid not in [None, '', 'null', 'None']:
        try:
            c_obj = models.CountryWithCurrency.objects.filter(id=int(cid)).first()
        except (ValueError, TypeError):
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(cid).strip()).first()

    # 2. Customer ID or Bearer token
    if not c_obj:
        cust_id = data.get('customer_id') or data.get('customer') or data.get('user_id')
        customer_obj = None
        if cust_id not in [None, '', 'null', 'None']:
            customer_obj = models.CustomerDetail.objects.filter(id=cust_id).first()
        elif get_token_from_request(request):
            customer_obj, _ = get_authenticated_customer(request, allow_body_fallback=False)

        if customer_obj:
            if customer_obj.countryCode:
                c_obj = _match_country_by_calling_code(customer_obj.countryCode)
            if not c_obj and customer_obj.country and str(customer_obj.country).strip() not in ['None', '', 'null']:
                cname = str(customer_obj.country).strip()
                country_name = cname
                c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_name__iexact=cname) | Q(country_iso_alphaTwo_key__iexact=cname)
                ).first()

    # 3. Explicit countryCode / calling code / mobileNumber
    if not c_obj:
        calling_code = data.get('countryCode') or data.get('country_calling_code')
        c_obj = _match_country_by_calling_code(calling_code)

    if not c_obj:
        mobile = data.get('mobileNumber') or data.get('mobile_number') or data.get('phone')
        if mobile and str(mobile).strip().startswith('+'):
            digits = str(mobile).strip()
            # Try matching longest calling code prefix (1-4 digits)
            for length in (5, 4, 3, 2):
                prefix = digits[:length]
                c_obj = _match_country_by_calling_code(prefix)
                if c_obj:
                    break

    # 4. Explicit countryName / currencyCode / IP fallback
    if not c_obj:
        explicit_name = data.get('countryName') or data.get('country_name')
        if explicit_name not in [None, '', 'null', 'None']:
            country_name = str(explicit_name).strip()
            c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=country_name) | Q(country_iso_alphaTwo_key__iexact=country_name)
            ).first()

    if not c_obj and not country_name:
        resolved = resolve_customer_country(
            currency_code=data.get('currencyCode') or data.get('currency'),
            country_calling_code=data.get('countryCode') or data.get('country_calling_code'),
            country=data.get('countryName'),
            ip_address=data.get('ip_address') or (request.META.get('REMOTE_ADDR') if request else None),
            default_country='Egypt',
        )
        country_name = resolved
        if resolved:
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=resolved).first()

    if c_obj and c_obj.country_name:
        country_name = c_obj.country_name

    return c_obj, (country_name or 'Default')


@csrf_exempt
@admin_token_required
def country_port_add_admin(request):
    """Add one or multiple ports under a CountryWithCurrency."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    country_id = data.get('country_id') or data.get('country')
    if country_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'country_id is required'}), content_type='application/json', status=400)

    c_obj = models.CountryWithCurrency.objects.filter(id=country_id).first()
    if not c_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)

    ports_input = data.get('ports')
    if not isinstance(ports_input, list):
        ports_input = [{
            'port_name': data.get('port_name'),
            'port_name_french': data.get('port_name_french'),
            'port_code': data.get('port_code'),
            'city': data.get('city'),
            'is_default': data.get('is_default', False),
            'status': data.get('status', 'Active'),
        }]

    created_ports = []
    for item in ports_input:
        if not isinstance(item, dict):
            continue
        pname = str(item.get('port_name') or '').strip()
        if not pname:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'port_name is required for every port'}), content_type='application/json', status=400)
        is_def = bool(item.get('is_default', False))
        if is_def:
            models.CountryPort.objects.filter(country=c_obj, is_deleted=False).update(is_default=False)
        p_obj = models.CountryPort.objects.create(
            country=c_obj,
            port_name=pname,
            port_name_french=item.get('port_name_french'),
            port_code=item.get('port_code'),
            city=item.get('city'),
            is_default=is_def,
            status=item.get('status') or 'Active',
            is_deleted=False,
        )
        created_ports.append(_serialize_country_port(p_obj))

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Port(s) added successfully',
            'data': created_ports,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_list_admin(request):
    """List ports for admin (optionally filtered by country_id, status, search_key)."""
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    qs = models.CountryPort.objects.filter(is_deleted=False).select_related('country')

    country_id = data.get('country_id') or data.get('country')
    if country_id not in [None, '', 'null', 'all']:
        qs = qs.filter(country_id=country_id)

    status_val = data.get('status')
    if status_val not in [None, '', 'null', 'all']:
        qs = qs.filter(status__iexact=str(status_val).strip())

    search_key = data.get('search_key') or data.get('search')
    if search_key not in [None, '', 'null']:
        s = str(search_key).strip()
        qs = qs.filter(
            Q(port_name__icontains=s) |
            Q(port_name_french__icontains=s) |
            Q(port_code__icontains=s) |
            Q(city__icontains=s) |
            Q(country__country_name__icontains=s)
        )

    total_records = qs.count()
    page_number = max(int(data.get('page_number') or 1), 1)
    row_size = int(data.get('row_data') or 0)
    if row_size > 0:
        first_row = (page_number - 1) * row_size
        page_qs = qs[first_row:first_row + row_size]
        total_pages = int(np.ceil(total_records / row_size)) if total_records else 0
    else:
        page_qs = qs
        total_pages = 1 if total_records else 0

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': [_serialize_country_port(p) for p in page_qs],
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_update_admin(request):
    """Update an existing CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    p_obj = models.CountryPort.objects.filter(id=port_id, is_deleted=False).first()
    if not p_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    if data.get('country_id') not in [None, '', 'null']:
        c_obj = models.CountryWithCurrency.objects.filter(id=data.get('country_id')).first()
        if not c_obj:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)
        p_obj.country = c_obj

    for field in ('port_name', 'port_name_french', 'port_code', 'city', 'status'):
        if field in data and data[field] not in [None, 'null']:
            setattr(p_obj, field, data[field])

    if 'is_default' in data and data['is_default'] is not None:
        is_def = bool(data['is_default'])
        if is_def:
            models.CountryPort.objects.filter(country=p_obj.country, is_deleted=False).exclude(id=p_obj.id).update(is_default=False)
        p_obj.is_default = is_def

    p_obj.save()
    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port updated successfully', 'data': _serialize_country_port(p_obj)}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_delete_admin(request):
    """Soft-delete a CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    updated = models.CountryPort.objects.filter(id=port_id, is_deleted=False).update(is_deleted=True, status='Inactive')
    if not updated:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port deleted successfully'}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def customer_port_list(request):
    """
    Return active ports for the customer's country (resolved via customer_id, Bearer token,
    countryCode/calling code, mobileNumber, or countryName).
    If no ports are registered for that country, returns a default fallback: "<CountryName> Port".
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    c_obj, country_name = _resolve_country_for_port(data, request)

    ports_qs = models.CountryPort.objects.none()
    if c_obj:
        ports_qs = models.CountryPort.objects.filter(
            country=c_obj,
            status='Active',
            is_deleted=False,
        ).select_related('country').order_by('-is_default', 'port_name', 'id')

    if ports_qs.exists():
        serialized = [_serialize_country_port(p) for p in ports_qs]
        default_port = serialized[0]['port_name']
        is_fallback = False
    else:
        default_port = f"{country_name} Port"
        serialized = [{
            'id': None,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'country_calling_code': c_obj.country_calling_code if c_obj else None,
            'port_name': default_port,
            'port_name_french': f"Port {country_name}",
            'port_code': None,
            'city': None,
            'is_default': True,
            'is_default_fallback': True,
            'status': 'Active',
        }]
        is_fallback = True

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'is_default_fallback': is_fallback,
            'default_port_name': default_port,
            'data': serialized,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def delivery_day_detail_update_admin(request):
    """
    Update Delivery Day Detail (Admin).
    Updates express_delivery, air_delivery, ship_delivery days or reassigns country for an existing record by id.
    """
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}

        detail_id = python_data.get('id')
        country_val = python_data.get('country') or python_data.get('country_id') or python_data.get('countryName')

        detail_obj = None
        if detail_id:
            detail_obj = models.DeliveryDayDetail.objects.filter(id=detail_id).first()
        elif country_val:
            if str(country_val).isdigit():
                detail_obj = models.DeliveryDayDetail.objects.filter(country__id=int(country_val)).first()
            if not detail_obj:
                detail_obj = models.DeliveryDayDetail.objects.filter(country__country_name__iexact=str(country_val).strip()).first()

        if not detail_obj:
            res = {'message': 'Delivery day detail record not found.'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=404)

        if 'country' in python_data or 'country_id' in python_data:
            c_val = python_data.get('country') or python_data.get('country_id')
            if c_val:
                c_obj = None
                if str(c_val).isdigit():
                    c_obj = models.CountryWithCurrency.objects.filter(id=int(c_val)).first()
                if not c_obj:
                    c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(c_val).strip()).first()
                if c_obj:
                    dup = models.DeliveryDayDetail.objects.filter(country=c_obj).exclude(id=detail_obj.id).first()
                    if dup:
                        res = {'message': f'Delivery day detail already exists for {c_obj.country_name}.'}
                        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)
                    detail_obj.country = c_obj

        if 'express_delivery' in python_data:
            detail_obj.express_delivery = python_data.get('express_delivery')

        if 'air_delivery' in python_data:
            detail_obj.air_delivery = python_data.get('air_delivery')

        if 'ship_delivery' in python_data:
            detail_obj.ship_delivery = python_data.get('ship_delivery')

        detail_obj.save()

        serializer = DeliveryDayDetailSerializer(detail_obj).data
        res = {
            'message': 'Delivery days updated successfully.',
            'data': serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    res = {'message': 'Invalid request method.'}
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


# ==============================================================================
# COUNTRY PORT MANAGEMENT (ADMIN) & CUSTOMER PORT LOOKUP
# ==============================================================================

def _parse_port_request(request):
    data = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


def _serialize_country_port(port_obj):
    return {
        'id': port_obj.id,
        'country_id': port_obj.country_id,
        'country_name': port_obj.country.country_name if port_obj.country else None,
        'country_calling_code': port_obj.country.country_calling_code if port_obj.country else None,
        'port_name': port_obj.port_name,
        'port_name_french': port_obj.port_name_french,
        'port_code': port_obj.port_code,
        'city': port_obj.city,
        'is_default': bool(port_obj.is_default),
        'status': port_obj.status,
    }


def _match_country_by_calling_code(code_raw):
    if code_raw in [None, '', 'null', 'None']:
        return None
    code = str(code_raw).strip()
    if not code:
        return None
    code_no_plus = code.lstrip('+')
    code_with_plus = f"+{code_no_plus}"
    return models.CountryWithCurrency.objects.filter(
        Q(country_calling_code=code) |
        Q(country_calling_code=code_no_plus) |
        Q(country_calling_code=code_with_plus)
    ).first()


def _resolve_country_for_port(data, request):
    """Resolve CountryWithCurrency and country_name from customer, phone/calling code, or country params."""
    from diabaApp.utils import resolve_customer_country
    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request

    c_obj = None
    country_name = None

    # 1. Explicit country_id
    cid = data.get('country_id') or data.get('country')
    if cid not in [None, '', 'null', 'None']:
        try:
            c_obj = models.CountryWithCurrency.objects.filter(id=int(cid)).first()
        except (ValueError, TypeError):
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(cid).strip()).first()

    # 2. Customer ID or Bearer token
    if not c_obj:
        cust_id = data.get('customer_id') or data.get('customer') or data.get('user_id')
        customer_obj = None
        if cust_id not in [None, '', 'null', 'None']:
            customer_obj = models.CustomerDetail.objects.filter(id=cust_id).first()
        elif get_token_from_request(request):
            customer_obj, _ = get_authenticated_customer(request, allow_body_fallback=False)

        if customer_obj:
            if customer_obj.countryCode:
                c_obj = _match_country_by_calling_code(customer_obj.countryCode)
            if not c_obj and customer_obj.country and str(customer_obj.country).strip() not in ['None', '', 'null']:
                cname = str(customer_obj.country).strip()
                country_name = cname
                c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_name__iexact=cname) | Q(country_iso_alphaTwo_key__iexact=cname)
                ).first()

    # 3. Explicit countryCode / calling code / mobileNumber
    if not c_obj:
        calling_code = data.get('countryCode') or data.get('country_calling_code')
        c_obj = _match_country_by_calling_code(calling_code)

    if not c_obj:
        mobile = data.get('mobileNumber') or data.get('mobile_number') or data.get('phone')
        if mobile and str(mobile).strip().startswith('+'):
            digits = str(mobile).strip()
            # Try matching longest calling code prefix (1-4 digits)
            for length in (5, 4, 3, 2):
                prefix = digits[:length]
                c_obj = _match_country_by_calling_code(prefix)
                if c_obj:
                    break

    # 4. Explicit countryName / currencyCode / IP fallback
    if not c_obj:
        explicit_name = data.get('countryName') or data.get('country_name')
        if explicit_name not in [None, '', 'null', 'None']:
            country_name = str(explicit_name).strip()
            c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=country_name) | Q(country_iso_alphaTwo_key__iexact=country_name)
            ).first()

    if not c_obj and not country_name:
        resolved = resolve_customer_country(
            currency_code=data.get('currencyCode') or data.get('currency'),
            country_calling_code=data.get('countryCode') or data.get('country_calling_code'),
            country=data.get('countryName'),
            ip_address=data.get('ip_address') or (request.META.get('REMOTE_ADDR') if request else None),
            default_country='Egypt',
        )
        country_name = resolved
        if resolved:
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=resolved).first()

    if c_obj and c_obj.country_name:
        country_name = c_obj.country_name

    return c_obj, (country_name or 'Default')


@csrf_exempt
@admin_token_required
def country_port_add_admin(request):
    """Add one or multiple ports under a CountryWithCurrency."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    country_id = data.get('country_id') or data.get('country')
    if country_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'country_id is required'}), content_type='application/json', status=400)

    c_obj = models.CountryWithCurrency.objects.filter(id=country_id).first()
    if not c_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)

    ports_input = data.get('ports')
    if not isinstance(ports_input, list):
        ports_input = [{
            'port_name': data.get('port_name'),
            'port_name_french': data.get('port_name_french'),
            'port_code': data.get('port_code'),
            'city': data.get('city'),
            'is_default': data.get('is_default', False),
            'status': data.get('status', 'Active'),
        }]

    created_ports = []
    for item in ports_input:
        if not isinstance(item, dict):
            continue
        pname = str(item.get('port_name') or '').strip()
        if not pname:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'port_name is required for every port'}), content_type='application/json', status=400)
        is_def = bool(item.get('is_default', False))
        if is_def:
            models.CountryPort.objects.filter(country=c_obj, is_deleted=False).update(is_default=False)
        p_obj = models.CountryPort.objects.create(
            country=c_obj,
            port_name=pname,
            port_name_french=item.get('port_name_french'),
            port_code=item.get('port_code'),
            city=item.get('city'),
            is_default=is_def,
            status=item.get('status') or 'Active',
            is_deleted=False,
        )
        created_ports.append(_serialize_country_port(p_obj))

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Port(s) added successfully',
            'data': created_ports,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_list_admin(request):
    """List ports for admin (optionally filtered by country_id, status, search_key)."""
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    qs = models.CountryPort.objects.filter(is_deleted=False).select_related('country')

    country_id = data.get('country_id') or data.get('country')
    if country_id not in [None, '', 'null', 'all']:
        qs = qs.filter(country_id=country_id)

    status_val = data.get('status')
    if status_val not in [None, '', 'null', 'all']:
        qs = qs.filter(status__iexact=str(status_val).strip())

    search_key = data.get('search_key') or data.get('search')
    if search_key not in [None, '', 'null']:
        s = str(search_key).strip()
        qs = qs.filter(
            Q(port_name__icontains=s) |
            Q(port_name_french__icontains=s) |
            Q(port_code__icontains=s) |
            Q(city__icontains=s) |
            Q(country__country_name__icontains=s)
        )

    total_records = qs.count()
    page_number = max(int(data.get('page_number') or 1), 1)
    row_size = int(data.get('row_data') or 0)
    if row_size > 0:
        first_row = (page_number - 1) * row_size
        page_qs = qs[first_row:first_row + row_size]
        total_pages = int(np.ceil(total_records / row_size)) if total_records else 0
    else:
        page_qs = qs
        total_pages = 1 if total_records else 0

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': [_serialize_country_port(p) for p in page_qs],
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_update_admin(request):
    """Update an existing CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    p_obj = models.CountryPort.objects.filter(id=port_id, is_deleted=False).first()
    if not p_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    if data.get('country_id') not in [None, '', 'null']:
        c_obj = models.CountryWithCurrency.objects.filter(id=data.get('country_id')).first()
        if not c_obj:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)
        p_obj.country = c_obj

    for field in ('port_name', 'port_name_french', 'port_code', 'city', 'status'):
        if field in data and data[field] not in [None, 'null']:
            setattr(p_obj, field, data[field])

    if 'is_default' in data and data['is_default'] is not None:
        is_def = bool(data['is_default'])
        if is_def:
            models.CountryPort.objects.filter(country=p_obj.country, is_deleted=False).exclude(id=p_obj.id).update(is_default=False)
        p_obj.is_default = is_def

    p_obj.save()
    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port updated successfully', 'data': _serialize_country_port(p_obj)}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_delete_admin(request):
    """Soft-delete a CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    updated = models.CountryPort.objects.filter(id=port_id, is_deleted=False).update(is_deleted=True, status='Inactive')
    if not updated:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port deleted successfully'}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def customer_port_list(request):
    """
    Return active ports for the customer's country (resolved via customer_id, Bearer token,
    countryCode/calling code, mobileNumber, or countryName).
    If no ports are registered for that country, returns a default fallback: "<CountryName> Port".
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    c_obj, country_name = _resolve_country_for_port(data, request)

    ports_qs = models.CountryPort.objects.none()
    if c_obj:
        ports_qs = models.CountryPort.objects.filter(
            country=c_obj,
            status='Active',
            is_deleted=False,
        ).select_related('country').order_by('-is_default', 'port_name', 'id')

    if ports_qs.exists():
        serialized = [_serialize_country_port(p) for p in ports_qs]
        default_port = serialized[0]['port_name']
        is_fallback = False
    else:
        default_port = f"{country_name} Port"
        serialized = [{
            'id': None,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'country_calling_code': c_obj.country_calling_code if c_obj else None,
            'port_name': default_port,
            'port_name_french': f"Port {country_name}",
            'port_code': None,
            'city': None,
            'is_default': True,
            'is_default_fallback': True,
            'status': 'Active',
        }]
        is_fallback = True

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'is_default_fallback': is_fallback,
            'default_port_name': default_port,
            'data': serialized,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def delivery_day_detail_delete_admin(request):
    """
    Delete Delivery Day Detail (Admin).
    Permanently deletes a DeliveryDayDetail configuration record by ID.
    """
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}
        detail_id = python_data.get('id')

        if not detail_id:
            res = {'message': 'id is required.'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

        detail_obj = models.DeliveryDayDetail.objects.filter(id=detail_id).first()
        if not detail_obj:
            res = {'message': 'Delivery day detail record not found.'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=404)

        detail_obj.delete()
        res = {'message': 'Delivery day detail deleted successfully.'}
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    res = {'message': 'Invalid request method.'}
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


# ==============================================================================
# COUNTRY PORT MANAGEMENT (ADMIN) & CUSTOMER PORT LOOKUP
# ==============================================================================

def _parse_port_request(request):
    data = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


def _serialize_country_port(port_obj):
    return {
        'id': port_obj.id,
        'country_id': port_obj.country_id,
        'country_name': port_obj.country.country_name if port_obj.country else None,
        'country_calling_code': port_obj.country.country_calling_code if port_obj.country else None,
        'port_name': port_obj.port_name,
        'port_name_french': port_obj.port_name_french,
        'port_code': port_obj.port_code,
        'city': port_obj.city,
        'is_default': bool(port_obj.is_default),
        'status': port_obj.status,
    }


def _match_country_by_calling_code(code_raw):
    if code_raw in [None, '', 'null', 'None']:
        return None
    code = str(code_raw).strip()
    if not code:
        return None
    code_no_plus = code.lstrip('+')
    code_with_plus = f"+{code_no_plus}"
    return models.CountryWithCurrency.objects.filter(
        Q(country_calling_code=code) |
        Q(country_calling_code=code_no_plus) |
        Q(country_calling_code=code_with_plus)
    ).first()


def _resolve_country_for_port(data, request):
    """Resolve CountryWithCurrency and country_name from customer, phone/calling code, or country params."""
    from diabaApp.utils import resolve_customer_country
    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request

    c_obj = None
    country_name = None

    # 1. Explicit country_id
    cid = data.get('country_id') or data.get('country')
    if cid not in [None, '', 'null', 'None']:
        try:
            c_obj = models.CountryWithCurrency.objects.filter(id=int(cid)).first()
        except (ValueError, TypeError):
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(cid).strip()).first()

    # 2. Customer ID or Bearer token
    if not c_obj:
        cust_id = data.get('customer_id') or data.get('customer') or data.get('user_id')
        customer_obj = None
        if cust_id not in [None, '', 'null', 'None']:
            customer_obj = models.CustomerDetail.objects.filter(id=cust_id).first()
        elif get_token_from_request(request):
            customer_obj, _ = get_authenticated_customer(request, allow_body_fallback=False)

        if customer_obj:
            if customer_obj.countryCode:
                c_obj = _match_country_by_calling_code(customer_obj.countryCode)
            if not c_obj and customer_obj.country and str(customer_obj.country).strip() not in ['None', '', 'null']:
                cname = str(customer_obj.country).strip()
                country_name = cname
                c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_name__iexact=cname) | Q(country_iso_alphaTwo_key__iexact=cname)
                ).first()

    # 3. Explicit countryCode / calling code / mobileNumber
    if not c_obj:
        calling_code = data.get('countryCode') or data.get('country_calling_code')
        c_obj = _match_country_by_calling_code(calling_code)

    if not c_obj:
        mobile = data.get('mobileNumber') or data.get('mobile_number') or data.get('phone')
        if mobile and str(mobile).strip().startswith('+'):
            digits = str(mobile).strip()
            # Try matching longest calling code prefix (1-4 digits)
            for length in (5, 4, 3, 2):
                prefix = digits[:length]
                c_obj = _match_country_by_calling_code(prefix)
                if c_obj:
                    break

    # 4. Explicit countryName / currencyCode / IP fallback
    if not c_obj:
        explicit_name = data.get('countryName') or data.get('country_name')
        if explicit_name not in [None, '', 'null', 'None']:
            country_name = str(explicit_name).strip()
            c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=country_name) | Q(country_iso_alphaTwo_key__iexact=country_name)
            ).first()

    if not c_obj and not country_name:
        resolved = resolve_customer_country(
            currency_code=data.get('currencyCode') or data.get('currency'),
            country_calling_code=data.get('countryCode') or data.get('country_calling_code'),
            country=data.get('countryName'),
            ip_address=data.get('ip_address') or (request.META.get('REMOTE_ADDR') if request else None),
            default_country='Egypt',
        )
        country_name = resolved
        if resolved:
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=resolved).first()

    if c_obj and c_obj.country_name:
        country_name = c_obj.country_name

    return c_obj, (country_name or 'Default')


@csrf_exempt
@admin_token_required
def country_port_add_admin(request):
    """Add one or multiple ports under a CountryWithCurrency."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    country_id = data.get('country_id') or data.get('country')
    if country_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'country_id is required'}), content_type='application/json', status=400)

    c_obj = models.CountryWithCurrency.objects.filter(id=country_id).first()
    if not c_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)

    ports_input = data.get('ports')
    if not isinstance(ports_input, list):
        ports_input = [{
            'port_name': data.get('port_name'),
            'port_name_french': data.get('port_name_french'),
            'port_code': data.get('port_code'),
            'city': data.get('city'),
            'is_default': data.get('is_default', False),
            'status': data.get('status', 'Active'),
        }]

    created_ports = []
    for item in ports_input:
        if not isinstance(item, dict):
            continue
        pname = str(item.get('port_name') or '').strip()
        if not pname:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'port_name is required for every port'}), content_type='application/json', status=400)
        is_def = bool(item.get('is_default', False))
        if is_def:
            models.CountryPort.objects.filter(country=c_obj, is_deleted=False).update(is_default=False)
        p_obj = models.CountryPort.objects.create(
            country=c_obj,
            port_name=pname,
            port_name_french=item.get('port_name_french'),
            port_code=item.get('port_code'),
            city=item.get('city'),
            is_default=is_def,
            status=item.get('status') or 'Active',
            is_deleted=False,
        )
        created_ports.append(_serialize_country_port(p_obj))

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Port(s) added successfully',
            'data': created_ports,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_list_admin(request):
    """List ports for admin (optionally filtered by country_id, status, search_key)."""
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    qs = models.CountryPort.objects.filter(is_deleted=False).select_related('country')

    country_id = data.get('country_id') or data.get('country')
    if country_id not in [None, '', 'null', 'all']:
        qs = qs.filter(country_id=country_id)

    status_val = data.get('status')
    if status_val not in [None, '', 'null', 'all']:
        qs = qs.filter(status__iexact=str(status_val).strip())

    search_key = data.get('search_key') or data.get('search')
    if search_key not in [None, '', 'null']:
        s = str(search_key).strip()
        qs = qs.filter(
            Q(port_name__icontains=s) |
            Q(port_name_french__icontains=s) |
            Q(port_code__icontains=s) |
            Q(city__icontains=s) |
            Q(country__country_name__icontains=s)
        )

    total_records = qs.count()
    page_number = max(int(data.get('page_number') or 1), 1)
    row_size = int(data.get('row_data') or 0)
    if row_size > 0:
        first_row = (page_number - 1) * row_size
        page_qs = qs[first_row:first_row + row_size]
        total_pages = int(np.ceil(total_records / row_size)) if total_records else 0
    else:
        page_qs = qs
        total_pages = 1 if total_records else 0

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': [_serialize_country_port(p) for p in page_qs],
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_update_admin(request):
    """Update an existing CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    p_obj = models.CountryPort.objects.filter(id=port_id, is_deleted=False).first()
    if not p_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    if data.get('country_id') not in [None, '', 'null']:
        c_obj = models.CountryWithCurrency.objects.filter(id=data.get('country_id')).first()
        if not c_obj:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)
        p_obj.country = c_obj

    for field in ('port_name', 'port_name_french', 'port_code', 'city', 'status'):
        if field in data and data[field] not in [None, 'null']:
            setattr(p_obj, field, data[field])

    if 'is_default' in data and data['is_default'] is not None:
        is_def = bool(data['is_default'])
        if is_def:
            models.CountryPort.objects.filter(country=p_obj.country, is_deleted=False).exclude(id=p_obj.id).update(is_default=False)
        p_obj.is_default = is_def

    p_obj.save()
    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port updated successfully', 'data': _serialize_country_port(p_obj)}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_delete_admin(request):
    """Soft-delete a CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    updated = models.CountryPort.objects.filter(id=port_id, is_deleted=False).update(is_deleted=True, status='Inactive')
    if not updated:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port deleted successfully'}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def customer_port_list(request):
    """
    Return active ports for the customer's country (resolved via customer_id, Bearer token,
    countryCode/calling code, mobileNumber, or countryName).
    If no ports are registered for that country, returns a default fallback: "<CountryName> Port".
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    c_obj, country_name = _resolve_country_for_port(data, request)

    ports_qs = models.CountryPort.objects.none()
    if c_obj:
        ports_qs = models.CountryPort.objects.filter(
            country=c_obj,
            status='Active',
            is_deleted=False,
        ).select_related('country').order_by('-is_default', 'port_name', 'id')

    if ports_qs.exists():
        serialized = [_serialize_country_port(p) for p in ports_qs]
        default_port = serialized[0]['port_name']
        is_fallback = False
    else:
        default_port = f"{country_name} Port"
        serialized = [{
            'id': None,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'country_calling_code': c_obj.country_calling_code if c_obj else None,
            'port_name': default_port,
            'port_name_french': f"Port {country_name}",
            'port_code': None,
            'city': None,
            'is_default': True,
            'is_default_fallback': True,
            'status': 'Active',
        }]
        is_fallback = True

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'is_default_fallback': is_fallback,
            'default_port_name': default_port,
            'data': serialized,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def delivery_day_available_countries_admin(request):
    """
    Get Available Countries for Delivery Days (Admin).
    Returns list of all country data from CountryWithCurrency that DO NOT yet have a DeliveryDayDetail record created.
    No parameters required. Simply trigger this API (GET or POST) to get all unconfigured country records.
    """
    if request.method == "GET" or request.method == "POST":
        # Get all country IDs already configured in DeliveryDayDetail
        existing_country_ids = models.DeliveryDayDetail.objects.filter(
            country__isnull=False
        ).values_list('country_id', flat=True)

        # Exclude configured countries from CountryWithCurrency
        queryset = models.CountryWithCurrency.objects.exclude(
            id__in=existing_country_ids
        ).order_by('country_name')

        serializer = AvailableCountryForDeliverySerializer(queryset, many=True).data
        res = {
            'data': serializer,
            'total_count': queryset.count(),
            'message': 'Available countries fetched successfully.'
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    res = {'message': 'Invalid request method.'}
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


# ==============================================================================
# COUNTRY PORT MANAGEMENT (ADMIN) & CUSTOMER PORT LOOKUP
# ==============================================================================

def _parse_port_request(request):
    data = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


def _serialize_country_port(port_obj):
    return {
        'id': port_obj.id,
        'country_id': port_obj.country_id,
        'country_name': port_obj.country.country_name if port_obj.country else None,
        'country_calling_code': port_obj.country.country_calling_code if port_obj.country else None,
        'port_name': port_obj.port_name,
        'port_name_french': port_obj.port_name_french,
        'port_code': port_obj.port_code,
        'city': port_obj.city,
        'is_default': bool(port_obj.is_default),
        'status': port_obj.status,
    }


def _match_country_by_calling_code(code_raw):
    if code_raw in [None, '', 'null', 'None']:
        return None
    code = str(code_raw).strip()
    if not code:
        return None
    code_no_plus = code.lstrip('+')
    code_with_plus = f"+{code_no_plus}"
    return models.CountryWithCurrency.objects.filter(
        Q(country_calling_code=code) |
        Q(country_calling_code=code_no_plus) |
        Q(country_calling_code=code_with_plus)
    ).first()


def _resolve_country_for_port(data, request):
    """Resolve CountryWithCurrency and country_name from customer, phone/calling code, or country params."""
    from diabaApp.utils import resolve_customer_country
    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request

    c_obj = None
    country_name = None

    # 1. Explicit country_id
    cid = data.get('country_id') or data.get('country')
    if cid not in [None, '', 'null', 'None']:
        try:
            c_obj = models.CountryWithCurrency.objects.filter(id=int(cid)).first()
        except (ValueError, TypeError):
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=str(cid).strip()).first()

    # 2. Customer ID or Bearer token
    if not c_obj:
        cust_id = data.get('customer_id') or data.get('customer') or data.get('user_id')
        customer_obj = None
        if cust_id not in [None, '', 'null', 'None']:
            customer_obj = models.CustomerDetail.objects.filter(id=cust_id).first()
        elif get_token_from_request(request):
            customer_obj, _ = get_authenticated_customer(request, allow_body_fallback=False)

        if customer_obj:
            if customer_obj.countryCode:
                c_obj = _match_country_by_calling_code(customer_obj.countryCode)
            if not c_obj and customer_obj.country and str(customer_obj.country).strip() not in ['None', '', 'null']:
                cname = str(customer_obj.country).strip()
                country_name = cname
                c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_name__iexact=cname) | Q(country_iso_alphaTwo_key__iexact=cname)
                ).first()

    # 3. Explicit countryCode / calling code / mobileNumber
    if not c_obj:
        calling_code = data.get('countryCode') or data.get('country_calling_code')
        c_obj = _match_country_by_calling_code(calling_code)

    if not c_obj:
        mobile = data.get('mobileNumber') or data.get('mobile_number') or data.get('phone')
        if mobile and str(mobile).strip().startswith('+'):
            digits = str(mobile).strip()
            # Try matching longest calling code prefix (1-4 digits)
            for length in (5, 4, 3, 2):
                prefix = digits[:length]
                c_obj = _match_country_by_calling_code(prefix)
                if c_obj:
                    break

    # 4. Explicit countryName / currencyCode / IP fallback
    if not c_obj:
        explicit_name = data.get('countryName') or data.get('country_name')
        if explicit_name not in [None, '', 'null', 'None']:
            country_name = str(explicit_name).strip()
            c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=country_name) | Q(country_iso_alphaTwo_key__iexact=country_name)
            ).first()

    if not c_obj and not country_name:
        resolved = resolve_customer_country(
            currency_code=data.get('currencyCode') or data.get('currency'),
            country_calling_code=data.get('countryCode') or data.get('country_calling_code'),
            country=data.get('countryName'),
            ip_address=data.get('ip_address') or (request.META.get('REMOTE_ADDR') if request else None),
            default_country='Egypt',
        )
        country_name = resolved
        if resolved:
            c_obj = models.CountryWithCurrency.objects.filter(country_name__iexact=resolved).first()

    if c_obj and c_obj.country_name:
        country_name = c_obj.country_name

    return c_obj, (country_name or 'Default')


@csrf_exempt
@admin_token_required
def country_port_add_admin(request):
    """Add one or multiple ports under a CountryWithCurrency."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    country_id = data.get('country_id') or data.get('country')
    if country_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'country_id is required'}), content_type='application/json', status=400)

    c_obj = models.CountryWithCurrency.objects.filter(id=country_id).first()
    if not c_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)

    ports_input = data.get('ports')
    if not isinstance(ports_input, list):
        ports_input = [{
            'port_name': data.get('port_name'),
            'port_name_french': data.get('port_name_french'),
            'port_code': data.get('port_code'),
            'city': data.get('city'),
            'is_default': data.get('is_default', False),
            'status': data.get('status', 'Active'),
        }]

    created_ports = []
    for item in ports_input:
        if not isinstance(item, dict):
            continue
        pname = str(item.get('port_name') or '').strip()
        if not pname:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'port_name is required for every port'}), content_type='application/json', status=400)
        is_def = bool(item.get('is_default', False))
        if is_def:
            models.CountryPort.objects.filter(country=c_obj, is_deleted=False).update(is_default=False)
        p_obj = models.CountryPort.objects.create(
            country=c_obj,
            port_name=pname,
            port_name_french=item.get('port_name_french'),
            port_code=item.get('port_code'),
            city=item.get('city'),
            is_default=is_def,
            status=item.get('status') or 'Active',
            is_deleted=False,
        )
        created_ports.append(_serialize_country_port(p_obj))

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Port(s) added successfully',
            'data': created_ports,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_list_admin(request):
    """List ports for admin (optionally filtered by country_id, status, search_key)."""
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    qs = models.CountryPort.objects.filter(is_deleted=False).select_related('country')

    country_id = data.get('country_id') or data.get('country')
    if country_id not in [None, '', 'null', 'all']:
        qs = qs.filter(country_id=country_id)

    status_val = data.get('status')
    if status_val not in [None, '', 'null', 'all']:
        qs = qs.filter(status__iexact=str(status_val).strip())

    search_key = data.get('search_key') or data.get('search')
    if search_key not in [None, '', 'null']:
        s = str(search_key).strip()
        qs = qs.filter(
            Q(port_name__icontains=s) |
            Q(port_name_french__icontains=s) |
            Q(port_code__icontains=s) |
            Q(city__icontains=s) |
            Q(country__country_name__icontains=s)
        )

    total_records = qs.count()
    page_number = max(int(data.get('page_number') or 1), 1)
    row_size = int(data.get('row_data') or 0)
    if row_size > 0:
        first_row = (page_number - 1) * row_size
        page_qs = qs[first_row:first_row + row_size]
        total_pages = int(np.ceil(total_records / row_size)) if total_records else 0
    else:
        page_qs = qs
        total_pages = 1 if total_records else 0

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': [_serialize_country_port(p) for p in page_qs],
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_update_admin(request):
    """Update an existing CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    p_obj = models.CountryPort.objects.filter(id=port_id, is_deleted=False).first()
    if not p_obj:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    if data.get('country_id') not in [None, '', 'null']:
        c_obj = models.CountryWithCurrency.objects.filter(id=data.get('country_id')).first()
        if not c_obj:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Country not found'}), content_type='application/json', status=404)
        p_obj.country = c_obj

    for field in ('port_name', 'port_name_french', 'port_code', 'city', 'status'):
        if field in data and data[field] not in [None, 'null']:
            setattr(p_obj, field, data[field])

    if 'is_default' in data and data['is_default'] is not None:
        is_def = bool(data['is_default'])
        if is_def:
            models.CountryPort.objects.filter(country=p_obj.country, is_deleted=False).exclude(id=p_obj.id).update(is_default=False)
        p_obj.is_default = is_def

    p_obj.save()
    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port updated successfully', 'data': _serialize_country_port(p_obj)}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def country_port_delete_admin(request):
    """Soft-delete a CountryPort."""
    if request.method != 'POST':
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    port_id = data.get('id') or data.get('port_id')
    if port_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id is required'}), content_type='application/json', status=400)

    updated = models.CountryPort.objects.filter(id=port_id, is_deleted=False).update(is_deleted=True, status='Inactive')
    if not updated:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Port not found'}), content_type='application/json', status=404)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Port deleted successfully'}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def customer_port_list(request):
    """
    Return active ports for the customer's country (resolved via customer_id, Bearer token,
    countryCode/calling code, mobileNumber, or countryName).
    If no ports are registered for that country, returns a default fallback: "<CountryName> Port".
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_port_request(request)
    c_obj, country_name = _resolve_country_for_port(data, request)

    ports_qs = models.CountryPort.objects.none()
    if c_obj:
        ports_qs = models.CountryPort.objects.filter(
            country=c_obj,
            status='Active',
            is_deleted=False,
        ).select_related('country').order_by('-is_default', 'port_name', 'id')

    if ports_qs.exists():
        serialized = [_serialize_country_port(p) for p in ports_qs]
        default_port = serialized[0]['port_name']
        is_fallback = False
    else:
        default_port = f"{country_name} Port"
        serialized = [{
            'id': None,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'country_calling_code': c_obj.country_calling_code if c_obj else None,
            'port_name': default_port,
            'port_name_french': f"Port {country_name}",
            'port_code': None,
            'city': None,
            'is_default': True,
            'is_default_fallback': True,
            'status': 'Active',
        }]
        is_fallback = True

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'country_id': c_obj.id if c_obj else None,
            'country_name': country_name,
            'is_default_fallback': is_fallback,
            'default_port_name': default_port,
            'data': serialized,
        }),
        content_type='application/json',
        status=200,
    )