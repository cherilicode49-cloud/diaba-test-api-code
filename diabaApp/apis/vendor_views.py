import logging
from django.views.decorators.csrf import csrf_exempt
from diabaApp import models
from rest_framework.renderers import JSONRenderer
from rest_framework.parsers import JSONParser
from django.http import HttpResponse
import io
import math, random , calendar
from datetime import datetime, timedelta
from django.template.loader import get_template
from django.core.mail import send_mail
from django.contrib.auth.hashers import check_password, make_password
from django.utils.crypto import get_random_string
from django.conf import settings
from django.db.models import Sum, Count, F
import json
from django.http import JsonResponse
from django.db.models import Max, Min
from django.db.models.functions import Cast, TruncMonth, Coalesce, ExtractMonth, Round, TruncDate
from django.utils import timezone
from django.db.models import Sum, Count, F, Q

import  requests
from diabaApp.serializer import VendorDetailSerializer, ProductDetailSerializer, ProductModelSerializer, AdminProductModelVariantSerializer, \
    VendorProductPriceSerializer, AdminProductDataSerializer, AdminProductModelDataSerializer, VendorProductvariantSerializer, \
    VendorDataSerializer, VendorProductDataSerializer, ProductSearchSerializer, UserActivitySerializer
from diabaApp.auth_helper import admin_token_required, vendor_token_required, get_token_from_request, decode_token
from diabaApp.utils import track_user_activity

logger = logging.getLogger(__name__)


@csrf_exempt
def vendor_update(request):
    if request.method == 'POST':
        # python_data = JSONParser().parse(io.BytesIO(request.body))
        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})
        
        for i,j in request.POST.items():
            python_data.update({i:j})
        
        # print(python_data, 'python_data')
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        id = python_data.get('id')
        check_vendor = models.VendorDetail.objects.filter(id = id).count()
        if check_vendor == 1:
            get_vendor_email = models.VendorDetail.objects.get(id = id)
            get_email = get_vendor_email.email
            email = python_data.get('email')
            if get_email == email:
                vendor = models.VendorDetail.objects.get(id = id)
                vendor.email = python_data.get('email', vendor.email)
                vendor.category_id = python_data.get('category', vendor.category)
                # vendor.subcategory_id = python_data.get('subcategory', vendor.subcategory)
                vendor.company_name = python_data.get('company_name', vendor.company_name)
                vendor.business_type = python_data.get('business_type', vendor.business_type)
                vendor.legal_form = python_data.get('legal_form', vendor.legal_form)
                vendor.city = python_data.get('city', vendor.city)
                vendor.country = python_data.get('country', vendor.country)
                vendor.company_start_date = python_data.get('company_start_date', vendor.company_start_date)
                vendor.office_address = python_data.get('office_address', vendor.office_address)
                vendor.total_employee = python_data.get('total_employee', vendor.total_employee)
                vendor.production_capacity = python_data.get('production_capacity', vendor.production_capacity)
                vendor.vendor_name = python_data.get('vendor_name', vendor.vendor_name)
                vendor.document_type = python_data.get('document_type', vendor.document_type)
                if type(python_data.get('document')) != str:
                    vendor.document = python_data.get('document', vendor.document)

                vendor.is_verify = python_data.get('is_verify', vendor.is_verify)
                vendor.website = python_data.get('website', vendor.website)
                vendor.save()
            else:
                check_email = models.VendorDetail.objects.filter(email = email).count()
                if check_email == 1:
                    res = {
                        'message':'This email is already registerd.'        
                        }
                    json_data = JSONRenderer().render(res)
                    return HttpResponse(json_data, content_type= 'application/json', status=406)
                else:
                    digits = "abcdefghjiklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                    password = ""
                    for i in range(8) :
                        password += digits[math.floor(random.random() * 52)]

                    vendor = models.VendorDetail.objects.get(id = id)
                    vendor.email = python_data.get('email', vendor.email)
                    vendor.category_id = python_data.get('category', vendor.category)
                    # vendor.subcategory_id = python_data.get('subcategory', vendor.subcategory)
                    vendor.company_name = python_data.get('company_name', vendor.company_name)
                    vendor.business_type = python_data.get('business_type', vendor.business_type)
                    vendor.legal_form = python_data.get('legal_form', vendor.legal_form)
                    vendor.city = python_data.get('city', vendor.city)
                    vendor.country = python_data.get('country', vendor.country)
                    vendor.company_start_date = python_data.get('company_start_date', vendor.company_start_date)
                    vendor.office_address = python_data.get('office_address', vendor.office_address)
                    vendor.total_employee = python_data.get('total_employee', vendor.total_employee)
                    vendor.production_capacity = python_data.get('production_capacity', vendor.production_capacity)
                    vendor.vendor_name = python_data.get('vendor_name', vendor.vendor_name)
                    vendor.document_type = python_data.get('document_type', vendor.document_type)
                    if type(python_data.get('document')) != str:
                        vendor.document = python_data.get('document', vendor.document)

                    vendor.is_verify = python_data.get('is_verify', vendor.is_verify)
                    vendor.website = python_data.get('website', vendor.website)
                    vendor.password = password
                    vendor.save()
                    email = vendor.email
                    try:
                        context = {
                            'email':email,
                            'password': password
                        }
                        htmlgen = get_template("vendor_confirm_mail.html").render(context)

                        send_mail(
                            subject='Your Updated Login Credentials for Diaba Marketplace',
                            message='password',
                            from_email=settings.EMAIL_HOST_USER,
                            recipient_list=[email],
                            fail_silently=False,
                            html_message=htmlgen
                        )
                        
                        # print("MAIL SENT SUCCESSFULLY-=-=-=-=-=-=-=-")
                    except Exception as e:
                        print("print------>",e)


            res = {
                'message':"vendor Update Successfully.",
                
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        else: 
            res = {
                'message':'Something went wrong.'        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)



@csrf_exempt
def vendor_detail(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)
    vendor = python_data.get('vendor')
    check_vendor = models.VendorDetail.objects.filter(id = vendor).count()
    if check_vendor == 1:
        list_data = []
        vendor_data = models.VendorDetail.objects.get(id = vendor)
        vendor_seraliser = VendorDetailSerializer(vendor_data).data
        
        get_all_product = models.VendorProductPrice.objects.filter(vendor = vendor).values_list('product', flat=True)
        get_all_product = list(set(get_all_product))
        get_all_product = [item for item in get_all_product if item is not None]
        
        list_data = []
        for product in get_all_product:
            product = models.ProductDetail.objects.get(id = product)
            get_all_product_serializer = ProductDetailSerializer(product).data
            get_all_model = models.ProductModel.objects.filter(product = product)
            
            list_model = []
            for model in get_all_model:
                model = models.ProductModel.objects.get(id = model.id)
                model_serializer = ProductModelSerializer(model).data
                get_all_variant = models.ProductModelVariant.objects.filter(model = model)

                list_variant = []
                for variant in get_all_variant:
                    variant = models.ProductModelVariant.objects.get(id = variant.id)
                    variant_serialiser = AdminProductModelVariantSerializer(variant).data
                    
                    check_varint = models.VendorProductPrice.objects.filter(variant = variant.id, vendor = vendor).count()
                    if check_varint == 1:
                        # print(variant, 'avriant')
                        varint = models.VendorProductPrice.objects.get(variant = variant, vendor = vendor)
                        price_serialiser = VendorProductPriceSerializer(varint).data
                    
                        variant_serialiser.update({'vendor_data':price_serialiser})
                    
                        list_variant.append(variant_serialiser)

                model_serializer.update({'variant_data':list_variant})
            
                list_model.append(model_serializer)

            get_all_product_serializer.update({'model':list_model})
            list_data.append(get_all_product_serializer)

        res = {
            'data':vendor_seraliser,
            'product_data': list_data
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)

    res = {
        'meassage': "Something went wrong."
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
@admin_token_required
def vendor_detail_admin(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        vendor = python_data.get('vendor')
        
        get_vendor_data = models.VendorDetail.objects.get(id = vendor)
        data = VendorDetailSerializer(get_vendor_data).data
        
        res={
            'data':data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)



def _authenticate_admin_or_vendor(request):
    """Allow either an active Admin or active Vendor Bearer token."""
    token = get_token_from_request(request)
    if not token:
        return None, None, HttpResponse(
            JSONRenderer().render({
                'status': False,
                'message': 'Authentication required. Please include Authorization: Bearer <access_token>',
                'code': 'missing_token',
            }),
            content_type='application/json',
            status=401,
        )
    decoded = decode_token(token)
    if 'error' in decoded:
        return None, None, HttpResponse(
            JSONRenderer().render({
                'status': False,
                'message': decoded.get('message', 'Authentication failed'),
                'code': decoded.get('error', 'unauthorized'),
            }),
            content_type='application/json',
            status=401,
        )
    role = decoded.get('role')
    if role == 'admin' and decoded.get('admin_id'):
        adm = models.AdminDetail.objects.filter(id=decoded['admin_id'], status='Active').first()
        if adm:
            return 'admin', None, None
    elif role == 'vendor' and decoded.get('vendor_id'):
        vend = models.VendorDetail.objects.filter(id=decoded['vendor_id'], status='Active').first()
        if vend:
            return 'vendor', vend, None
    return None, None, HttpResponse(
        JSONRenderer().render({
            'status': False,
            'message': 'Admin or vendor token required',
            'code': 'invalid_token',
        }),
        content_type='application/json',
        status=401,
    )


@csrf_exempt
def vendor_product_admin(request):
    if request.method not in ('POST', 'GET'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    role, auth_vendor, err_resp = _authenticate_admin_or_vendor(request)
    if err_resp:
        return err_resp

    python_data = _extract_vendor_params(request)
    if role == 'vendor' and auth_vendor is not None:
        vendor = auth_vendor.id
    else:
        vendor = python_data.get('vendor') or python_data.get('vendor_id')

    if vendor in [None, '', 'null']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'vendor is required.', 'data': []}),
            content_type='application/json',
            status=400,
        )

    vpp_product_ids = set(
        models.VendorProductPrice.objects.filter(vendor_id=vendor, product_id__isnull=False)
        .values_list('product_id', flat=True)
        .distinct()
    )
    direct_product_ids = set(
        models.ProductDetail.objects.filter(vendor_id=vendor, is_deleted=False)
        .values_list('id', flat=True)
    )
    all_product_ids = sorted(vpp_product_ids | direct_product_ids)

    products_qs = (
        models.ProductDetail.objects.filter(id__in=all_product_ids, is_deleted=False)
        .select_related('category', 'subcategory', 'vendor')
        .order_by('-id')
    )
    search_term = str(python_data.get('search_key') or python_data.get('search') or python_data.get('product_name') or '').strip()
    if search_term:
        products_qs = products_qs.filter(
            Q(product_name__icontains=search_term)
            | Q(product_name_french__icontains=search_term)
            | Q(product_code__icontains=search_term)
            | Q(refpro__icontains=search_term)
        )

    total_records = products_qs.count()
    has_pagination = any(
        python_data.get(k) not in [None, '', 'null']
        for k in ('page_number', 'page', 'row_data', 'row_size', 'page_size')
    )
    if has_pagination:
        try:
            page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
        except (ValueError, TypeError):
            page_number = 1
        try:
            row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 10), 1)
        except (ValueError, TypeError):
            row_size = 10
        last_row = row_size * page_number
        first_row = last_row - row_size
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 0
        products_page = products_qs[first_row:last_row]
    else:
        page_number = 1
        total_pages = 1 if total_records > 0 else 0
        products_page = products_qs

    list_data = []
    for get_product_data in products_page:
        product_id = get_product_data.id
        product_data = AdminProductDataSerializer(get_product_data).data

        price_data = models.ProductModelVariant.objects.filter(product_id=product_id).aggregate(
            max_price=Max('price'),
            min_price=Min('price'),
        )
        max_price = price_data['max_price']
        min_price = price_data['min_price']

        vpp_rows = list(
            models.VendorProductPrice.objects.filter(product_id=product_id, vendor_id=vendor)
        )
        vpp_by_variant = {r.variant_id: r for r in vpp_rows if r.variant_id is not None}

        if product_id in vpp_product_ids:
            model_ids = list({r.model_id for r in vpp_rows if r.model_id is not None})
            models_qs = models.ProductModel.objects.filter(id__in=model_ids).order_by('-id')
        else:
            models_qs = models.ProductModel.objects.filter(product_id=product_id).order_by('-id')

        list_model = []
        for get_model_data in models_qs:
            model_data = AdminProductModelDataSerializer(get_model_data).data

            if product_id in vpp_product_ids:
                variant_ids = [
                    r.variant_id for r in vpp_rows
                    if r.model_id == get_model_data.id and r.variant_id is not None
                ]
                variants_qs = models.ProductModelVariant.objects.filter(id__in=variant_ids).order_by('-id')
            else:
                variants_qs = models.ProductModelVariant.objects.filter(
                    product_id=product_id, model_id=get_model_data.id
                ).order_by('-id')

            list_variant = []
            for get_variant_data in variants_qs:
                variant_data = AdminProductModelVariantSerializer(get_variant_data).data
                vpp_obj = vpp_by_variant.get(get_variant_data.id)
                vendor_data = VendorProductvariantSerializer(vpp_obj).data if vpp_obj else None
                variant_data.update({'vendor_data': vendor_data})
                list_variant.append(variant_data)

            model_data.update({'variant_data': list_variant})
            list_model.append(model_data)

        product_data.update({
            'model_data': list_model,
            'max_price': max_price,
            'min_price': min_price,
        })
        list_data.append(product_data)

    res = {
        'data': list_data,
        'total_records': total_records,
        'current_page': page_number,
        'total_pages': total_pages,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

@csrf_exempt
def vendor_name_list(request):
    if request.method == "POST":    
        vendor_list = models.VendorDetail.objects.all()
        serializer = VendorDataSerializer(vendor_list, many=True).data
        res={
            'data':serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

      
@csrf_exempt
def vendor_list_category_subcategory(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        # print(python_data, 'python_data')
        category = int(python_data.get('category'))
        subcategory = int(python_data.get('subcategory'))

        
        vendor_list = models.VendorDetail.objects.filter(category=category, subcategory = subcategory)
        serializer = VendorDataSerializer(vendor_list, many=True).data
        res={
            'data':serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def variant_vendor_list(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        variant = python_data.get('variant')

        list_vendor = models.VendorProductPrice.objects.filter(variant = variant)
        vendor_data = VendorProductDataSerializer(list_vendor, many=True).data
        
        res={
    
            'data':vendor_data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)



@csrf_exempt
def vendor_search_product(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)

    category = python_data.get('category')
    subcategory = python_data.get('subcategory')
    super_subcategory = python_data.get('super_subcategory')
    product_name = python_data.get('product_name')
    # print(python_data, 'python_data')
    filter_condition = {}
        
    
    if category and category != None and category != "null" and category != "":
        filter_condition['category'] = category

    if subcategory and subcategory != None and subcategory != "null" and subcategory != "":
        filter_condition['subcategory'] = subcategory

    if super_subcategory and super_subcategory != None and super_subcategory != "null" and super_subcategory != "":
        filter_condition['super_subcategory'] = super_subcategory     

    if product_name and product_name != None and product_name != "null" and product_name != "":
        filter_condition['product_name__icontains'] = product_name     

    # print(filter_condition, 'filter_condition')
    if filter_condition != {}:
        get_product_list = models.ProductDetail.objects.filter(**filter_condition).order_by('-id')
        serializer = ProductSearchSerializer(get_product_list, many=True).data
    else:
        serializer = []

    res = {
        'data': serializer 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)

@csrf_exempt
def vendor_product_search(request):
    python_data = _extract_vendor_params(request)
    product_name = str(python_data.get('product_name') or python_data.get('search_key') or python_data.get('search') or '').strip()

    vendor_id = None
    token = get_token_from_request(request)
    if token:
        decoded = decode_token(token)
        if 'error' in decoded:
            return HttpResponse(
                JSONRenderer().render({
                    'status': False,
                    'message': decoded.get('message', 'Authentication failed'),
                    'code': decoded.get('error', 'unauthorized'),
                }),
                content_type='application/json',
                status=401,
            )
        if decoded.get('role') == 'vendor' and decoded.get('vendor_id'):
            vend = models.VendorDetail.objects.filter(id=decoded['vendor_id'], status='Active').first()
            if not vend:
                return HttpResponse(
                    JSONRenderer().render({'status': False, 'message': 'vendor account not found or inactive', 'code': 'vendor_not_found'}),
                    content_type='application/json',
                    status=401,
                )
            vendor_id = vend.id

    if vendor_id is None:
        raw_vendor = python_data.get('vendor') or python_data.get('vendor_id')
        if raw_vendor not in [None, '', 'null']:
            vendor_id = raw_vendor

    qs = models.ProductDetail.objects.filter(is_deleted=False)
    if vendor_id is not None:
        vpp_ids = models.VendorProductPrice.objects.filter(
            vendor_id=vendor_id, product_id__isnull=False
        ).values_list('product_id', flat=True)
        qs = qs.filter(Q(vendor_id=vendor_id) | Q(id__in=vpp_ids)).distinct()

    if product_name:
        qs = qs.filter(
            Q(product_name__icontains=product_name)
            | Q(product_name_french__icontains=product_name)
            | Q(product_code__icontains=product_name)
            | Q(refpro__icontains=product_name)
        )

    ordered_qs = qs.order_by('-id')
    total_records = ordered_qs.count()
    has_pagination = any(
        python_data.get(k) not in [None, '', 'null']
        for k in ('page_number', 'page', 'row_data', 'row_size', 'page_size')
    )
    if has_pagination:
        try:
            page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
        except (ValueError, TypeError):
            page_number = 1
        try:
            row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 10), 1)
        except (ValueError, TypeError):
            row_size = 10
        last_row = row_size * page_number
        first_row = last_row - row_size
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 0
        page_qs = ordered_qs[first_row:last_row]
    else:
        page_number = 1
        total_pages = 1 if total_records > 0 else 0
        page_qs = ordered_qs

    serializer = ProductSearchSerializer(page_qs, many=True).data
    return HttpResponse(
        JSONRenderer().render({
            'data': serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )

            
@csrf_exempt
def vendor_approve_reject(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        id = python_data.get('id')
        is_verify = python_data.get('is_verify')

        check_vendor = models.VendorDetail.objects.filter(id = id).count()
        if check_vendor == 1:
            vendor = models.VendorDetail.objects.get(id = id)
            vendor.is_verify = python_data.get('is_verify', vendor.is_verify)
            if is_verify == "rejected":
                vendor.reject_reason = python_data.get('reject_reason', vendor.reject_reason)
            vendor.save()        
            res={
                'message':'Vendor Status Update Successfully'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res = {
                'message':'Enter Valid id.'        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)

@csrf_exempt
def pending_order_vendor_count(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        vendor = python_data.get('vendor')

        product_count = models.VendorOrderDetail.objects.filter(vendor = vendor, variant__status = "pending").count()
        
        res={
            'total_count': product_count
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def vendor_credentials_resend(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        vendor = models.VendorDetail.objects.filter(id=id).first()
        if not vendor:
            return HttpResponse(
                JSONRenderer().render({'message': 'Vendor Not Found'}),
                content_type='application/json',
                status=406,
            )

        # Stored vendor.password is a one-way PBKDF2 hash and cannot be decrypted,
        # so generate a fresh password, email it, and update the stored hash only if email succeeds.
        new_password = get_random_string(10)
        try:
            context = {
                'vendor_email': vendor.email,
                'vendor_password': new_password,
                'vendor_name': vendor.company_name,
                'current_year': datetime.now().year,
            }
            htmlgen = get_template("resend_vendor_creds.html").render(context)
            send_mail(
                subject='Diaba - Login Credentials',
                message=f'Email: {vendor.email}\nPassword: {new_password}',
                from_email=settings.EMAIL_HOST_USER,
                recipient_list=[vendor.email],
                fail_silently=False,
                html_message=htmlgen,
            )
            vendor.password = make_password(new_password)
            vendor.save(update_fields=['password'])
        except Exception as e:
            logger.exception("Failed to resend vendor credentials for vendor_id=%s: %s", id, e)
            print(e, 'Check the data ')
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': f'Failed to send credentials email: {e}'}),
                content_type='application/json',
                status=500,
            )

        return HttpResponse(
            JSONRenderer().render({'message': 'Vendor credentials resent successfully.'}),
            content_type='application/json',
            status=200,
        )


@csrf_exempt
def vendor_revenue(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        vendor = python_data.get('vendor')

        today = datetime.today()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)

        start_of_month = today.replace(day=1)

        if today.month == 12:
            next_month = today.replace(year=today.year + 1, month=1, day=1)
        else:
            next_month = today.replace(month=today.month + 1, day=1)

        end_of_month = next_month - timedelta(days=1)
        
        # today_data = list(models.VendorPaymentTracker.objects.filter(vendor = vendor, created_at__date = today.date()).values_list('amount', flat=True))
        # today_revenue = int(sum(today_data))

        active_products = models.ProductDetail.objects.filter(vendor = vendor, status = "Active").count()

        total_orders_count = models.VendorOrderDetail.objects.filter(vendor = vendor).count()
        total_order_data = models.VendorOrderDetail.objects.filter(vendor = vendor)
        total_variants = models.VendorProductPrice.objects.filter(vendor = vendor).count()

        total_revenue = 0.0
        for order in total_order_data:
            get_vendor_variant = models.VendorProductPrice.objects.filter(variant = order.variant.variant.id, vendor = vendor).first()
            if get_vendor_variant and get_vendor_variant.price not in [None, '', 'null']:
                total_revenue += float(str(get_vendor_variant.price).replace(',', '').strip()) * int(order.variant.quantity)
        total_revenue = round(total_revenue, 2)
        
        amount_data = list(models.VendorPaymentTracker.objects.filter(vendor = vendor, payment_type="Pay").values_list('amount', flat=True))
        # total_order_data = models.VendorPaymentTracker.objects.filter(vendor = vendor, payment_type="Pay").count()
        # total_revenue = int(sum(amount_data))

        average_order_value = round(total_revenue / total_orders_count, 2) if total_orders_count > 0 else 0

        pending_order_count =  models.VendorOrderDetail.objects.filter(vendor = vendor, variant__vendor_status = "pending").count()

        pending_products = models.ProductDetail.objects.filter(vendor = vendor, product_verification = "Pending").count()

        res = {
            'active_products' : active_products,
            'total_orders_count' : total_orders_count,
            'total_variants' : total_variants,

            # 'total_order_data' : total_order_data,
            'total_revenue':total_revenue,
            'average_order_value':average_order_value,

            'pending_order_count':pending_order_count,
            'pending_products':pending_products,

        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def vendor_total_income(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        vendor = python_data.get('vendor')
        total_income = models.VendorPaymentTracker.objects.filter(vendor = vendor, payment_type = 'Pay').aggregate(total_income = Sum('amount'))['total_income'] or 0
        res = {
            'total_income': total_income
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def vendor_total_payout(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        vendor = python_data.get('vendor')
        total_payout = models.VendorPaymentTracker.objects.filter(vendor = vendor, payment_type = 'Paid').aggregate(total_payout = Sum('amount'))['total_payout'] or 0
        res = {
            'total_payout': total_payout
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def vendor_pending_payment(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        vendor = python_data.get('vendor')
        pending_payment = models.VendorPaymentTracker.objects.filter(vendor = vendor).order_by('-id').values_list('remaining_amount', flat=True).first() or 0
        res = {
            'pending_payment': pending_payment
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def vendor_analytics_count(request):
    if request.method == "POST":
        current_dt = datetime.now()

        last_30_days = current_dt - timedelta(days=30)

        total_vendor = models.VendorDetail.objects.all().count()
        new_vendor = models.VendorDetail.objects.filter(created_at_datetime__gt = last_30_days).count()

        all_vendor_profit = list(models.VendorOrderDetail.objects.annotate(
            total_profit = Sum('variant__total_vendor_price')
        ).values_list('total_profit', flat=True))
        print("all_vendor_profit===>",all_vendor_profit)

        total_vendor_profit = sum(profit for profit in all_vendor_profit if isinstance(profit,int))

        res={
            "total_vendor":total_vendor,
            "new_vendor":new_vendor,
            "total_vendor_profit":total_vendor_profit,
        }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=200)


@csrf_exempt
def vendor_monthly_user(request):
    if request.method == "POST":
        try:
            json_data = request.body
            stream = io.BytesIO(json_data)
            python_data = JSONParser().parse(stream)
        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            res={
                "message":"Send Me atleast Year with value None/null in Payload"
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)
        
        year = python_data.get('year')

        if year in [None,'','null']:
            year = datetime.now().year

        year = int(year)

        start = datetime(year, 1, 1)
        end = datetime(year+1, 1, 1)

        customer_qs = models.VendorDetail.objects.filter(
            created_at_datetime__gt = start, 
            created_at_datetime__lt = end
        )

        monthly_data = (
            customer_qs.annotate(month = ExtractMonth('created_at_datetime')).values('month').annotate(count=Count('id')).order_by('month')
        )
        total_customer_count = customer_qs.count()

        result = {calendar.month_abbr[i].upper(): 0 for i in range(1, 13)}

        result.update({
            calendar.month_abbr[item['month']].upper(): item['count']
            for item in monthly_data
        })

        res = {
            "year": year,
            "data": result,
            "total_customer_count":total_customer_count
        }

        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200) 

     
@csrf_exempt
def top_vendor_net_profit(request):
    if request.method == "POST":
        vendor_order_detail = models.VendorOrderDetail.objects.values(
            'vendor',
            company_name = F('vendor__company_name'),
            ).annotate(
            total_profit = Sum('variant__total_vendor_price')
        ).filter(total_profit__isnull = False).order_by('-total_profit')[:5]

        res = {
            'vendor_order_detail':vendor_order_detail
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def categories_wise_vendor(request):
    if request.method == "POST":
        vendor_order_detail = models.VendorOrderDetail.objects.values(
            category_french = F('variant__product__category__category_french'),
        ).annotate(vendor_count = Count('vendor',distinct=True))

        res = {
            'vendor_order_detail':vendor_order_detail
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def vendor_list_analyse(request):
    if request.method == "POST":
        vendor_order_detail = models.VendorOrderDetail.objects.values(
            'vendor',
            company_name = F('vendor__company_name'),
            status = F('vendor__status'),
            category_name = F('variant__product__category__category'),
            ).annotate(
            total_profit = Sum('variant__total_vendor_price'),
            total_order = Count('vendor'),
        ).filter(total_profit__isnull = False).order_by('-total_profit')[:5]

        res = {
            'vendor_order_detail':vendor_order_detail
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def all_vendor_list(request):
    if request.method not in ('POST', 'GET'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    python_data = _extract_vendor_params(request)
    search_key = str(python_data.get('search_key') or python_data.get('search') or '').strip()
    if search_key.lower() == 'null':
        search_key = ''

    try:
        page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 10), 1)
    except (ValueError, TypeError):
        row_size = 10

    last_row = row_size * page_number
    first_row = last_row - row_size

    search_query = Q()
    if search_key:
        search_query = (
            Q(company_name__icontains=search_key)
            | Q(vendor_name__icontains=search_key)
            | Q(phone_number__icontains=search_key)
            | Q(email__icontains=search_key)
        )

    vendor_qs = models.VendorDetail.objects.filter(search_query).select_related('category', 'subcategory').order_by('-id')
    vendor_count = vendor_qs.count()
    total_pages = int(math.ceil(vendor_count / row_size)) if vendor_count > 0 else 0
    vendor_list = vendor_qs[first_row:last_row]
    serializer = VendorDetailSerializer(vendor_list, many=True).data

    res = {
        'data': serializer,
        'vendor_count': vendor_count,
        'total_records': vendor_count,
        'current_page': page_number,
        'total_pages': total_pages,
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type='application/json', status=200)


def _extract_vendor_params(request):
    """Extract parameters from JSON body, POST form, and GET query string."""
    params = {}
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                params.update(parsed)
        except Exception:
            pass
    for k, v in request.POST.items():
        params.setdefault(k, v)
    for k, v in request.GET.items():
        params.setdefault(k, v)
    return params


@csrf_exempt
@vendor_token_required
def vendor_password_update(request):
    """
    POST /api/vendor_password_update/
    JWT-authenticated endpoint allowing a vendor (e.g. on first-time login) to update their password.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_vendor_params(request)
    new_password = params.get('new_password') or params.get('password')
    confirm_password = params.get('confirm_password')
    current_password = params.get('current_password') or params.get('old_password')

    if not new_password or len(str(new_password)) < 6:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'new_password must be at least 6 characters.'}),
            content_type='application/json',
            status=400,
        )

    if confirm_password is not None and str(confirm_password) != str(new_password):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'new_password and confirm_password do not match.'}),
            content_type='application/json',
            status=400,
        )

    vendor = request.vendor
    if current_password is not None and str(current_password) != '':
        is_match = check_password(str(current_password), vendor.password) or (vendor.password == str(current_password))
        if not is_match:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Current password is incorrect.'}),
                content_type='application/json',
                status=400,
            )

    vendor.password = make_password(str(new_password))
    vendor.save(update_fields=['password'])

    track_user_activity(
        action_type='VENDOR_PASSWORD_UPDATE',
        metadata={
            'role': 'vendor',
            'vendor_id': vendor.id,
            'vendor_email': vendor.email,
            'vendor_name': vendor.vendor_name,
            'company_name': vendor.company_name,
        },
        ip_address=request.META.get('REMOTE_ADDR'),
    )

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Password updated successfully.'}),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@vendor_token_required
def vendor_activity_track(request):
    """
    POST /api/vendor_activity_track/
    JWT-authenticated endpoint to track vendor activity (login, password change, product/order actions).
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_vendor_params(request)
    action_type = str(params.get('action_type') or '').strip()
    if not action_type:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'action_type is required.'}),
            content_type='application/json',
            status=400,
        )

    vendor = request.vendor
    extra_meta = params.get('metadata') if isinstance(params.get('metadata'), dict) else {}
    merged_meta = {
        **extra_meta,
        'role': 'vendor',
        'vendor_id': vendor.id,
        'vendor_email': vendor.email,
        'vendor_name': vendor.vendor_name,
        'company_name': vendor.company_name,
    }

    activity = track_user_activity(
        action_type=action_type[:50],
        product_id=params.get('product_id') or params.get('product'),
        product_name=params.get('product_name'),
        search_keyword=params.get('search_keyword') or params.get('search'),
        category_name=params.get('category_name'),
        metadata=merged_meta,
        device_id=params.get('device_id'),
        device_type=params.get('device_type'),
        ip_address=params.get('ip_address') or request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR'),
        country=params.get('country') or vendor.country,
    )

    if not activity:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Failed to record vendor activity.'}),
            content_type='application/json',
            status=500,
        )

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Vendor activity tracked successfully.',
            'activity_id': activity.id,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def vendor_activity_list(request):
    """
    GET / POST /api/vendor_activity_list/
    Admin JWT-authenticated endpoint to list tracked vendor activities.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_vendor_params(request)
    try:
        page_number = max(int(params.get('page_number') or params.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(params.get('row_data') or params.get('row_size') or params.get('page_size') or 20), 1)
    except (ValueError, TypeError):
        row_size = 20

    qs = models.UserActivity.objects.filter(metadata__role='vendor').order_by('-id')
    vendor_id = params.get('vendor_id') or params.get('vendor')
    if vendor_id not in [None, '', 'null']:
        try:
            qs = qs.filter(metadata__vendor_id=int(vendor_id))
        except (ValueError, TypeError):
            pass

    action_type = str(params.get('action_type') or '').strip()
    if action_type:
        qs = qs.filter(action_type__iexact=action_type)

    total_records = qs.count()
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 0
    last_row = row_size * page_number
    first_row = last_row - row_size

    data = UserActivitySerializer(qs[first_row:last_row], many=True).data
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': data,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )