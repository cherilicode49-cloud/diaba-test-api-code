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
from django.http import JsonResponse
from django.db import connection, transaction
import uuid
import json
import openpyxl, requests
from django.utils import timezone
from django.db.models import Max, Min
from googletrans import Translator
from django.core.files.base import ContentFile, File

from diabaApp.serializer import DailyPriceSerializer

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL
LOGIN = "toubasi"
API_KEY = "5893b5f784a5e13fb525df276cbcbb49"
TOKEN = "f4043c2be69d324bafbe1ea0ac00898c"
SUBJECT = "test_API"
SIGNATURE = "DIABA"



def custom_404(request, exception):
    return JsonResponse({
        "status": False,
        "message": "Page not found"
    }, status=404)



@csrf_exempt
def translator_check(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        text = python_data.get('text')
        dest_lang = "fr" 

        translator = Translator()
        translation = translator.translate(text, dest=dest_lang)

        
        res={
            'data':translation.text
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def convert_product_french(request):
    if request.method == 'POST':
        # json_data = request.body
        # stream = io.BytesIO(json_data)
        # python_data = JSONParser().parse(stream)
        # id = python_data.get('id')
        dest_lang = "fr" 

        # product_data = models.ProductDetail.objects.get(id = id)
        # all_field_serializer = ProductDetailTransalteSerializer(product_data).data
        # list_data = []
        # print(all_field_serializer, 'all_field_serializer')
        # for key, value in all_field_serializer.items():
        #     # print(key, value, 'fieldfield')
        #     try_dict = {}
        #     if key != 'id':
        #         parameter = key + '_french'

        #         if value != '' and value != None and value != 'Approved' and value != 'Active' and type(value) != int:
        #             translator = Translator()
        #             translation = translator.translate(value, dest=dest_lang)
        #             value = translation.text
        #             print(value, 'value')
                
        #         try_dict.update({parameter:value})
        #         list_data.append(try_dict)
        # print(list_data)
        
        all_product_data = models.ProductDetail.objects.all()
        for product in all_product_data:
            product_id = product.id
            product_name = product.product_name
            
            translator = Translator()
            translation = translator.translate(product_name, dest=dest_lang)
            value = translation.text
            # print(value, 'value')

            data = models.ProductDetail.objects.get(id = product_id)
            data.product_name_french = value
            data.save()

        res={
            'data':'list_data'
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)



def _guess_image_ext(img_url, content_type=""):
    """Infer safe image file extension from URL or HTTP Content-Type."""
    clean_url = str(img_url).split("?")[0].lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if clean_url.endswith(ext):
            return ext
    ct = (content_type or "").lower()
    if "png" in ct:
        return ".png"
    if "webp" in ct:
        return ".webp"
    if "gif" in ct:
        return ".gif"
    return ".jpg"


@csrf_exempt
def download_image(img_url):
    if img_url in [None, '', 'null']:
        return None
    url_str = str(img_url).strip()
    if not url_str.startswith(("http://", "https://")):
        return None
    try:
        response = requests.get(url_str, timeout=15)
        if response.status_code == 200 and response.content:
            ext = _guess_image_ext(url_str, response.headers.get("Content-Type", ""))
            return ContentFile(response.content, name=f"{uuid.uuid4().hex}{ext}")
    except Exception:
        return None
    return None


@csrf_exempt
def bulk_import(request):
    """
    POST /api/bulk_import/
    Unified cross-platform (Windows & Linux) multi-sheet Excel bulk product importer.
    Reads the uploaded Excel workbook in-memory and returns per-row tracking metrics.
    """
    if request.method != "POST":
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    bulk_import_excel = (
        request.FILES.get("bulk_import_excel")
        or request.FILES.get("excel_file")
        or request.FILES.get("file")
    )
    if bulk_import_excel in [None, '', 'null']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'No Excel File Found or The File May be Corrupted'}),
            content_type='application/json',
            status=406,
        )

    try:
        file_bytes = bulk_import_excel.read()
        workbook = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': f'Invalid Excel file: {exc}'}),
            content_type='application/json',
            status=400,
        )

    if "product" not in workbook.sheetnames:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Missing required "product" sheet in Excel workbook.'}),
            content_type='application/json',
            status=400,
        )

    product_sheet = workbook["product"]

    import_currency = (
        request.POST.get("currency")
        or request.GET.get("currency")
        or "XOF"
    ).strip().upper()
    if import_currency in ("CFA", "FCFA"):
        import_currency = "XOF"

    conversion_rate = 1.0
    if import_currency != "USD":
        curr_obj = models.CurrencyConverter.objects.filter(currency_code=import_currency).first()
        if curr_obj and curr_obj.system_rate and float(curr_obj.system_rate) > 0:
            conversion_rate = float(curr_obj.system_rate)
        elif import_currency == "XOF":
            conversion_rate = 589.0

    def _to_usd(raw_val):
        if raw_val is None or str(raw_val).strip() in ("", "None", "null"):
            return None
        try:
            num = float(str(raw_val).replace(",", "").strip())
            if conversion_rate > 0 and import_currency != "USD":
                return round(num / conversion_rate, 6)
            return round(num, 6)
        except (ValueError, TypeError):
            return None

    from collections import defaultdict
    specs_by_pid = defaultdict(list)
    if "otherspecification" in workbook.sheetnames:
        for spec_row in workbook["otherspecification"].iter_rows(min_row=2, values_only=True):
            if not spec_row or not any(c is not None and str(c).strip() != "" for c in spec_row):
                continue
            padded = list(spec_row) + [None] * max(0, 5 - len(spec_row))
            specs_by_pid[padded[0]].append(padded[:5])

    models_by_pid = defaultdict(list)
    if "model" in workbook.sheetnames:
        for m_row in workbook["model"].iter_rows(min_row=2, values_only=True):
            if not m_row or not any(c is not None and str(c).strip() != "" for c in m_row):
                continue
            padded = list(m_row) + [None] * max(0, 6 - len(m_row))
            models_by_pid[padded[0]].append(padded[:6])

    variants_by_mid = defaultdict(list)
    if "variant" in workbook.sheetnames:
        for v_row in workbook["variant"].iter_rows(min_row=2, values_only=True):
            if not v_row or not any(c is not None and str(c).strip() != "" for c in v_row):
                continue
            padded = list(v_row) + [None] * max(0, 5 - len(v_row))
            variants_by_mid[padded[0]].append(padded[:5])

    created_product_ids = []
    errors = []

    for row_idx, row in enumerate(product_sheet.iter_rows(min_row=2, values_only=True), start=2):
        if not row or not any(c is not None and str(c).strip() != "" for c in row):
            continue

        padded = list(row) + [None] * max(0, 35 - len(row))
        (
            unique_product_id,
            product_name,
            product_name_french,
            category,
            subcategory,
            super_subcategory,
            country_of_origin,
            description,
            description_french,
            unit_of_measure,
            material,
            length,
            height,
            width,
            weight,
            color,
            carton_length,
            carton_width,
            carton_height,
            carton_weight,
            available_quantity,
            quantity,
            min_order_quantity,
            max_order_quantity,
            product_image_1,
            product_image_2,
            product_image_3,
            product_image_4,
            price,
            discount,
            final_price,
            shipping_via,
            refpro,
            reuser,
            product_images,
        ) = padded[:35]

        if not product_name or not str(product_name).strip():
            errors.append({"row": row_idx, "product_name": None, "error": "product_name is required."})
            continue

        try:
            with transaction.atomic():
                random_number = "".join(str(random.randint(1, 9)) for _ in range(3))

                category_name = ""
                subcategory_name = ""
                category_id = None
                subcategory_id = None
                country_of_origin_id = None

                if category and str(category).strip():
                    cat_obj = models.CategoryDetail.objects.filter(category__iexact=str(category).strip()).first()
                    if cat_obj:
                        category_name = (cat_obj.category or "")[:3].upper()
                        category_id = cat_obj.id

                if subcategory and str(subcategory).strip():
                    sub_obj = models.SubCategoryDetail.objects.filter(subcategory__iexact=str(subcategory).strip()).first()
                    if sub_obj:
                        subcategory_name = (sub_obj.subcategory or "")[:3].upper()
                        subcategory_id = sub_obj.id

                if country_of_origin and str(country_of_origin).strip():
                    country_obj = models.Country.objects.filter(
                        country_name__iexact=str(country_of_origin).strip()
                    ).first()
                    if country_obj:
                        country_of_origin_id = country_obj.id

                product_name_str = str(product_name).strip()
                product_name_data = product_name_str[:3].upper()
                product_code = f"{category_name}_{subcategory_name}_{product_name_data}_{random_number}"

                usd_price = _to_usd(price)
                usd_final_price = _to_usd(final_price)

                product_create = models.ProductDetail.objects.create(
                    product_name=product_name_str,
                    product_name_french=product_name_french,
                    product_code=product_code,
                    category_id=category_id,
                    subcategory_id=subcategory_id,
                    country_of_origin_id=country_of_origin_id,
                    description=description,
                    description_french=description_french,
                    unit_of_measure=unit_of_measure,
                    material=material,
                    length=length,
                    height=height,
                    width=width,
                    weight=weight,
                    carton_length=carton_length,
                    carton_width=carton_width,
                    carton_height=carton_height,
                    carton_weight=carton_weight,
                    available_quantity=available_quantity,
                    quantity=quantity,
                    color=color,
                    min_order_quantity=min_order_quantity,
                    max_order_quantity=max_order_quantity,
                    product_image_1=download_image(product_image_1),
                    product_image_2=download_image(product_image_2),
                    product_image_3=download_image(product_image_3),
                    product_image_4=download_image(product_image_4),
                    price=usd_price,
                    discount=discount,
                    final_price=str(usd_final_price) if usd_final_price is not None else None,
                    status='Inactive',
                    product_verification='Approved',
                    shipping_via=shipping_via,
                    refpro=refpro,
                    reuser=reuser,
                )

                if product_images:
                    for img_url in str(product_images).split(","):
                        img_file = download_image(img_url)
                        if img_file:
                            models.ProductImage.objects.create(
                                product_id=product_create.id,
                                image=img_file,
                            )

                for _, key, key_french, value, value_french in specs_by_pid.get(unique_product_id, []):
                    models.ProductOtherSpecification.objects.create(
                        product_id=product_create.id,
                        key=key,
                        key_french=key_french,
                        value=value,
                        value_french=value_french,
                    )

                for _, unique_model_id, model_name, model_name_french, model_image, m_status in models_by_pid.get(unique_product_id, []):
                    product_model = models.ProductModel.objects.create(
                        product_id=product_create.id,
                        model_name=model_name,
                        model_name_french=model_name_french,
                        model_image=download_image(model_image),
                        status=m_status or 'Active',
                    )
                    for _, v_name, v_name_french, v_image, v_price in variants_by_mid.get(unique_model_id, []):
                        usd_v_price = _to_usd(v_price)
                        models.ProductModelVariant.objects.create(
                            product_id=product_create.id,
                            model_id=product_model.id,
                            name=v_name,
                            name_french=v_name_french,
                            image=download_image(v_image),
                            price=usd_v_price,
                            variant_verification='Approved',
                            status='Active',
                        )

                created_product_ids.append(product_create.id)
        except Exception as row_exc:
            errors.append({
                "row": row_idx,
                "product_name": product_name_str,
                "error": str(row_exc),
            })

    res = {
        'status': len(errors) == 0,
        'message': 'Bulk Import Successfull' if not errors else 'Bulk Import Completed With Errors',
        'source_currency': import_currency,
        'conversion_rate': conversion_rate,
        'created_count': len(created_product_ids),
        'failed_count': len(errors),
        'created_product_ids': created_product_ids,
        'errors': errors,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def send_sms(login, api_key, token, subject, signature, recipient, content,base_url="https://api.orangesmspro.sn:8443/api", verify_ssl=False):
    """
    Send SMS using Orange SMS Pro API
    """
    # Step 1: Generate timestamp and key
    timestamp = int(time.time())
    msg_to_encrypt = f"{token}{subject}{signature}{recipient}{content}{timestamp}"
    key = hmac.new(api_key.encode("utf-8"), msg_to_encrypt.encode("utf-8"), hashlib.sha1).hexdigest()

    # Step 2: Build query params
    params = {
        "token": token,
        "subject": subject,
        "signature": signature,
        "recipient": recipient,
        "content": content,
        "timestamp": timestamp,
        "key": key,
    }

    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }

    try:
        response = requests.get(
            base_url,
            params=params,
            headers=headers,
            auth=HTTPBasicAuth(login, token),
            verify=verify_ssl
        )
        data = {
            "status_code": response.status_code,
            "body": response.json() if response.headers.get("Content-Type") == "application/json" else response.text,
        }

        # print(True, data)
        return {
            "status_code": response.status_code,
            "body": response.json() if response.headers.get("Content-Type") == "application/json" else response.text,
        }

    except requests.RequestException as e:
        # print(False, str(e)) 
        return {"status_code": 500, "error": str(e)}

@csrf_exempt
def send_sms_api(request):
    if request.method == "POST":
        recipient = '221774115164'
        # recipient = '919265096459'
        digits = '123456789' 
        OTP = ""
        for i in range(4):
            OTP += digits[math.floor(random.random() * 9)]

        content = f'Your Diaba verification code is {OTP}. It will expire in 5 minutes. Do not share this code with anyone.'
        result = send_sms(
            LOGIN, API_KEY, TOKEN, SUBJECT, SIGNATURE, recipient, content
        )
    
        res={
            'message':'Chat Room not found'
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)

@csrf_exempt
def convert_string_date_to_datetime(request):
    if request.method == "POST":
        all_records = models.CustomerDetail.objects.all()

        updated_count = 0
        failed_records = []

        for record in all_records:

            if record.created_at not in [None, '', 'null']:

                try:

                    # convert string -> datetime
                    dt = datetime.strptime(
                        record.created_at,
                        "%Y-%m-%d, %H:%M:%S"
                    )

                    # make timezone aware (recommended)
                    dt = timezone.make_aware(dt)

                    # save into DateTimeField
                    record.created_at_datetime = dt

                    record.save(update_fields=["created_at_datetime"])

                    updated_count += 1

                except Exception as e:

                    failed_records.append({
                        "id": record.id,
                        "date": record.created_at,
                        "error": str(e)
                    })

        return JsonResponse({
            "status": "success",
            "updated_count": updated_count,
            "failed_records": failed_records
        })

    return JsonResponse({
        "status": "failed",
        "message": "POST method required"
    })


def fix_created_at_format(request):
    if request.GET.get("key") != "dateUpdate@icode49":
        return JsonResponse({"error": "Unauthorized"}, status=403)
    
    try:
        updated_count = 0
        failed_count = 0

        with transaction.atomic():
            records = models.OrderDetail.objects.exclude(created_at__isnull=True)

            for obj in records:
                if obj.created_at and "," in obj.created_at:
                    try:
                        # Convert: "2026-03-23, 07:19:46" -> datetime
                        parsed_date = datetime.strptime(obj.created_at, "%Y-%m-%d, %H:%M:%S")

                        # Save back in clean format (string for now)
                        obj.created_at = parsed_date.strftime("%Y-%m-%d %H:%M:%S")
                        obj.save(update_fields=["created_at"])

                        updated_count += 1
                    except Exception:
                        failed_count += 1

        return JsonResponse({
            "status": "success",
            "updated": updated_count,
            "failed": failed_count
        })

            # orders = models.OrderDetail.objects.filter(created_at__isnull=True)

            # updated_count = 0
            # failed_count = 0

            # for order in orders:
            #     if not order.created_at:
            #         continue

            #     try:
            #         # convert string → datetime
            #         created_dt = datetime.strptime(
            #             order.created_at,
            #             "%Y-%m-%d, %H:%M:%S"
            #         )

            #         # add 15 minutes expiry
            #         expire_dt = created_dt + timedelta(minutes=15)

            #         order.expire_at = expire_dt
            #         order.save(update_fields=['created_at'])

            #         updated_count += 1

            #     except Exception as e:
            #         failed_count += 1
            #         print(f"Error for order {order.id}: {e}")
        # return JsonResponse({
        #     "status": "success",
        #     "updated": updated_count,
        #     "failed": failed_count
        # })

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "error": str(e)
        }, status=500)
      

@csrf_exempt
def daily_price(request):
    price_update = models.DailyPrice.objects.last()
    price = DailyPriceSerializer(price_update).data
    res={
        'data':price
    }
    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def daily_price_update(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)
    
    id = python_data.get('id')
    price_by_air = python_data.get('price_by_air')
    price_by_ship = python_data.get('price_by_ship')

    price_update = models.DailyPrice.objects.get(id = id)
    price_update.price_by_air = price_by_air
    price_update.price_by_ship = price_by_ship
    price_update.save()

    res={
        'message':'Price Update successfully.',

    }
    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def check_user(request):
    title = 'Trye'
    token = 'crfwj79jS8SzZSp7DR1bnu:APA91bFT2XqK-5KSyTgNWS06LkelLrDB_LP1OoB2Glk5aw9uXXEGA7VZgKqruVp4EtZmtM2S0pITTNqoycCKjfmZGnJulVkOYU8FXRyACeaKEbTpO8wZAus'
    try:
        message = messaging.Message(
        notification=messaging.Notification(
                title=title,
                body="Renew Now!",
            ),
            data={
                'notification_type' : "order"
            },
            token=token
            # tokens=token_chunk,
        )
        try:
            response = messaging.send(message)

            print("Notification Sent Successfully")

            # Process the response
            # print(f'{response.success_count} messages were sent successfully')
            # print(f'{response.failure_count} messages failed')

            # if response.failed_tokens:
            #     print("------5------")
            #     print('List of failed tokens and their errors:')
            #     for error in response.failed_tokens:
            #         print(f'  Token: {error.token}, Error: {error.exception}')

            # print("------6------")
        except Exception as e:
            print(f"An error occurred while sending multicast message: {e}")
    except Exception as e:
        print('Error---->',e)
    
    res = {
        'data': 'list_data' 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def need_to_change(request):
    if request.method == "POST":
        
        all_product = models.ProductDetail.objects.all()
        for product in all_product:
            print(product, 'product')
            all_product = models.ProductDetail.objects.get(id = product.id)

            product.available_country.set([1])
            
        res={
            "message":"Done"
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

from googletrans import Translator

@csrf_exempt
def google_transalate(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)

    text = python_data.get('text')
    translator = Translator()

    result = translator.translate(text, src='en', dest='fr')
    res = {
        'data': result.text
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


from django.core.management import call_command

@csrf_exempt
def convert_base_price_to_usd_api(request):
    try:
        dry_run = False
        reverse = False
        custom_rate = None

        if request.method == 'POST':
            if request.body:
                stream = io.BytesIO(request.body)
                python_data = JSONParser().parse(stream)
                dry_run = python_data.get('dry_run', False)
                reverse = python_data.get('reverse', False)
                custom_rate = python_data.get('rate', None)
                only_final_price = python_data.get('only_final_price', False)
        else:
            dry_run = request.GET.get('dry_run', 'false').lower() == 'true'
            reverse = request.GET.get('reverse', 'false').lower() == 'true'
            custom_rate = request.GET.get('rate', None)
            only_final_price = request.GET.get('only_final_price', 'false').lower() == 'true'

        out = io.StringIO()
        kwargs = {'stdout': out, 'stderr': out}
        if dry_run:
            kwargs['dry_run'] = True
        if reverse:
            kwargs['reverse'] = True
        if custom_rate:
            kwargs['rate'] = float(custom_rate)
        if only_final_price:
            kwargs['only_final_price'] = True

        call_command('convert_base_price_to_usd', **kwargs)

        res = {
            'status': True,
            'message': 'Base price conversion completed successfully.',
            'log': out.getvalue()
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)
    except Exception as e:
        res = {
            'status': False,
            'message': str(e)
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=500)


    