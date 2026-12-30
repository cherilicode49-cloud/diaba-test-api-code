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
from django.contrib.auth.hashers import check_password, make_password

import requests
from django.template.loader import get_template
from django.core.mail import send_mail
from diabaApp.serializer import InfluencerDetailSerializer, PromocodeDetailSerializer

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL




@csrf_exempt
def influencer_login(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        print(python_data, 'python_data')
        email = python_data.get('email')
        password = python_data.get('password')
        
        if models.InfluencerDetail.objects.filter(email = email).exists():
            user = models.InfluencerDetail.objects.filter(email=email).first()
            is_valid = False
            if user and user.password and password:
                if check_password(password, user.password):
                    is_valid = True
                elif user.password == password:
                    is_valid = True
                    user.password = make_password(password)
                    user.save(update_fields=['password'])

            if is_valid:
                from diabaApp.auth_helper import generate_tokens_for_influencer
                tokens = generate_tokens_for_influencer(user)
                user_id = user.id
                res={
                    'message':'Login Successfully.',
                    'influencer_id':user_id,
                    'role':'influencer',
                    'token': tokens['access_token'],
                    'access_token': tokens['access_token'],
                    'refresh_token': tokens['refresh_token'],
                }
                return JsonResponse(res, content_type= 'application/json', status=200)
            else:
                res={
                    'message':'Enter valid password.'
                }
                return JsonResponse(res, content_type= 'application/json', status=406)


        else:
            res={
                'message':'Influencer Not Found Contact Admin '
            }
            return JsonResponse(res, content_type= 'application/json', status=406)

@csrf_exempt
def influencer_update(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        print(python_data, 'python_data')
        email = python_data.get('email')
        countryCode = python_data.get('countryCode')
        mobileNumber = python_data.get('mobileNumber')
        name = python_data.get('name')
        commission = python_data.get('commission')
        id = python_data.get('id')

        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        check_email = models.InfluencerDetail.objects.filter(email = email).count()
        if check_email == 1:
            influencer = models.InfluencerDetail.objects.get(id = id)
            influencer.countryCode = python_data.get('countryCode', influencer.countryCode)
            influencer.mobileNumber = python_data.get('mobileNumber', influencer.mobileNumber)
            influencer.name = python_data.get('name', influencer.name)
            influencer.commission = python_data.get('commission', influencer.commission)
            influencer.country = python_data.get('country', influencer.country)
            influencer.password = python_data.get('password', influencer.password)
            influencer.save()

            res={
                'message':"Influencer update successfully."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res = {
                'message':"This email is already linked to an existing account. Please use another one."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)
        

@csrf_exempt
def influencer_status_update(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))

        id = python_data.get('id')
        status = python_data.get('status')
      

        check_email = models.InfluencerDetail.objects.filter(id = id).count()
        if check_email == 1:
            influencer = models.InfluencerDetail.objects.get(id = id)
            influencer.status = python_data.get('status', influencer.status)
            influencer.save()
            res={
                'message':"Influencer status update successfully."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res={
                'message':"Something went Wrong."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)

                     
@csrf_exempt
def influencer_detail(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        influencer = python_data.get('influencer')
        
        if models.InfluencerDetail.objects.filter(id = influencer).exists():
            influencer_data = models.InfluencerDetail.objects.get(id = influencer)
            serializer = InfluencerDetailSerializer(influencer_data).data
                
            res = {
                'data': serializer 
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        else:
            res={
                'message':"Influencer Not Found."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)


@csrf_exempt
def all_influencer_list(request):
    all_influencer = models.InfluencerDetail.objects.all().order_by('-id')
    serializer = InfluencerDetailSerializer(all_influencer, many=True).data

    res = {
        'data': serializer 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def promocode_create(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))

        influencer = python_data.get('influencer')
        promocode = str(python_data.get('promocode') or "").strip()
        no_of_promocode = python_data.get('no_of_promocode')
        expiry_date = python_data.get('expiry_date')
        discount = python_data.get('discount')
        product_id = python_data.get('product') or python_data.get('product_id')
        raw_promocode_type = python_data.get('promocode_type')

        if not promocode:
            return HttpResponse(JSONRenderer().render({'message': 'Promocode name is required.'}), content_type='application/json', status=400)

        if raw_promocode_type not in [None, '', 'null']:
            normalized_type = str(raw_promocode_type).strip().lower()
            if normalized_type == 'product':
                promocode_type = 'Product'
            elif normalized_type == 'overall':
                promocode_type = 'Overall'
            else:
                return HttpResponse(
                    JSONRenderer().render({'message': 'Invalid promocode_type. Must be "Overall" or "Product".'}),
                    content_type='application/json',
                    status=400,
                )
        else:
            promocode_type = 'Product' if product_id not in [None, '', 'null'] else 'Overall'

        product_obj = None

        if promocode_type == 'Product':
            if product_id in [None, '', 'null']:
                return HttpResponse(
                    JSONRenderer().render({'message': 'Product ID is required when promocode_type is Product.'}),
                    content_type='application/json',
                    status=400,
                )
            product_obj = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
            if not product_obj:
                return HttpResponse(JSONRenderer().render({'message': 'Invalid product ID. Product does not exist.'}), content_type='application/json', status=400)

            # Enforce 1 product : 1 promo code : 1 influencer
            existing_active = models.PromocodeDetail.objects.filter(product_id=product_id, status='Active').first()
            if existing_active:
                return HttpResponse(
                    JSONRenderer().render({
                        'message': f"An active promocode '{existing_active.promocode}' already exists for product '{product_obj.product_name}'."
                    }),
                    content_type='application/json',
                    status=406
                )

        if models.PromocodeDetail.objects.filter(promocode__iexact=promocode).exists():
            return HttpResponse(JSONRenderer().render({'message': 'Promocode with this name already exists.'}), content_type='application/json', status=406)

        promocode_obj = models.PromocodeDetail.objects.create(
            influencer_id=influencer,
            product_id=product_id if promocode_type == 'Product' else None,
            promocode_type=promocode_type,
            promocode=promocode,
            no_of_promocode=no_of_promocode,
            remaining_promocode=no_of_promocode,
            expiry_date=expiry_date,
            discount=discount,
            status='Active',
            created_at=datetime.now(),
        )

        res = {
            'message': 'Promocode created successfully.',
            'id': promocode_obj.id,
            'promocode': promocode_obj.promocode,
            'promocode_type': promocode_type,
            'product_id': product_id if promocode_type == 'Product' else None,
            'product_name': product_obj.product_name if product_obj else None,
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

                        
@csrf_exempt
def all_promocode_list(request):
    all_promocode = models.PromocodeDetail.objects.all().order_by('-id')
    serializer = PromocodeDetailSerializer(all_promocode, many=True).data

    res = {
        'data': serializer 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)

                        
@csrf_exempt
def promocode_list(request):
    all_promocode = models.PromocodeDetail.objects.filter(status = "Active").order_by('-id')
    serializer = PromocodeDetailSerializer(all_promocode, many=True).data

    res = {
        'data': serializer 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


def _parse_promo_expiry(val):
    if val in [None, '', 'null', 'None']:
        return None
    s = str(val).strip()
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%Y/%m/%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


@csrf_exempt
def web_promocode_list(request):
    """
    Website active promocode listing API.
    Endpoint: /api/web_promocode_list/
    Supports GET and POST. Filters active, non-expired, and available promocodes.
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    python_data = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                python_data.update(parsed)
        except Exception:
            pass
        for k, v in request.POST.items():
            python_data.setdefault(k, v)
    for k, v in request.GET.items():
        python_data.setdefault(k, v)

    try:
        page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1

    try:
        row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 20), 1)
    except (ValueError, TypeError):
        row_size = 20

    qs = models.PromocodeDetail.objects.filter(status__iexact='Active').select_related('influencer', 'product').order_by('-id')

    promocode_type = str(python_data.get('promocode_type') or '').strip()
    if promocode_type and promocode_type.lower() != 'null':
        qs = qs.filter(promocode_type__iexact=promocode_type)

    product_id = python_data.get('product_id')
    include_overall = str(python_data.get('include_overall') or '').strip().lower() in ['true', '1', 'yes']
    if product_id not in [None, '', 'null', 'None']:
        try:
            pid = int(product_id)
            if include_overall:
                qs = qs.filter(Q(product_id=pid) | Q(promocode_type__iexact='Overall'))
            else:
                qs = qs.filter(product_id=pid)
        except (ValueError, TypeError):
            pass

    search = str(python_data.get('search') or '').strip()
    if search and search.lower() != 'null':
        qs = qs.filter(
            Q(promocode__icontains=search)
            | Q(product__product_name__icontains=search)
            | Q(product__product_code__icontains=search)
        )

    include_expired = str(python_data.get('include_expired') or '').strip().lower() in ['true', '1', 'yes']
    today = datetime.now().date()

    valid_promos = []
    for promo in qs:
        if not include_expired:
            exp = _parse_promo_expiry(promo.expiry_date)
            if exp is not None and exp < today:
                continue
        rem = promo.remaining_promocode
        if rem not in [None, '', 'null', 'None']:
            try:
                if int(float(str(rem).strip())) <= 0:
                    continue
            except (ValueError, TypeError):
                pass
        valid_promos.append(promo)

    total_records = len(valid_promos)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    first_row = (page_number - 1) * row_size
    last_row = first_row + row_size
    page_promos = valid_promos[first_row:last_row]

    serializer = PromocodeDetailSerializer(page_promos, many=True).data
    res = {
        'status': True,
        'message': 'Active promocode list retrieved successfully',
        'data': serializer,
        'total_records': total_records,
        'current_page': page_number,
        'total_pages': total_pages,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


@csrf_exempt
def promocode_list_influencer(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))
    influencer = python_data.get('influencer')
    all_promocode = models.PromocodeDetail.objects.filter(influencer = influencer).order_by('-id')
    serializer = PromocodeDetailSerializer(all_promocode, many=True).data

    res = {
        'data': serializer 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)



@csrf_exempt
def promocode_status_update(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))

        id = python_data.get('id')
        status = python_data.get('status')
      

        check_email = models.PromocodeDetail.objects.filter(id = id).count()
        if check_email == 1:
            promocode = models.PromocodeDetail.objects.get(id = id)
            promocode.status = python_data.get('status', promocode.status)
            promocode.save()
            res={
                'message':"promocode status update successfully."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res={
                'message':"Something went Wrong."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)
