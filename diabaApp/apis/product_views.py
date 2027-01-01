import logging
from django.views.decorators.csrf import csrf_exempt
from diabaApp import models
from rest_framework.renderers import JSONRenderer
from rest_framework.parsers import JSONParser
from django.http import HttpResponse
import io
import math, random , calendar
from datetime import datetime, timedelta
from django.conf import settings
from django.db.models import Avg, Sum, Count, F, Q, ExpressionWrapper, OuterRef, Subquery
from django.db.models.functions import Cast, TruncMonth, Coalesce, ExtractMonth, Round, TruncDate
from django.db.models.fields import FloatField
from firebase_admin import messaging
import requests
from django.template.loader import get_template
from django.core.mail import send_mail
from django.http import JsonResponse
from django.db import connection, transaction
from django.db.models.functions import Replace, Lower, Greatest
import uuid
import json
from collections import Counter, defaultdict
import numpy as np
import re
import unicodedata
import difflib
from django.core.cache import cache
from openpyxl import load_workbook
from django.core.files.storage import default_storage as fs

import openpyxl, requests
from django.utils import timezone
from django.db.models import Max, Min
from googletrans import Translator
from django.core.files.base import ContentFile, File
from PIL import Image
logger = logging.getLogger(__name__)
from io import BytesIO
from diabaApp.utils import track_user_activity, get_country_from_ip, resolve_customer_country
from diabaApp.services.search_service import smart_product_search
from diabaApp.services.product_ref_service import (
    generate_product_ref,
    resolve_product_ref,
    InvalidProductReference,
)
from diabaApp.services.pricing_service import (
    extract_price_tiers_from_formdata,
    get_active_price_tiers,
    get_unit_price_for_quantity,
    serialize_price_tiers,
    validate_and_save_price_tiers,
)

from django.contrib.postgres.search import TrigramSimilarity
from diabaApp.auth_helper import admin_token_required
import os 
import threading 
from django.db.models import Q, F, Count, Case, Sum, When, IntegerField, Value, OuterRef, Subquery, ExpressionWrapper, CharField, FloatField
from django.contrib.postgres.search import TrigramWordSimilarity
from openpyxl.styles import PatternFill
import faiss

from diabaApp.faiss_store import get_faiss_index, preload_clip_categories
from diabaApp.serializer import ProductDetailSerializer, ProductImageSerializer, ProductOtherSpecificationSerializer, ProductModelSerializer, \
    ProductModelVariantSerializerAdmin, VendorProductPriceSerializer, ProductModelVariantSerializer, ProductReviewSerializer, \
    PaymentCargoSliderSerializer, ImportantNoteSerializer, ProductDetailAppSerializer, ProductDataSerializer, \
    ProductDetailAppSerializer, ProductDataSerializer, DummyTagProductNameFrenchSerializer, ProductSearchSerializer, DummyTagProductNameEnglishSerializer, \
    ProductTagSearchSerializer, ProductNameSerializer, ProductCountrySerializer, ProductTagSerializer, RecentlyViewProductSerializer, AdminProductDetailSerializer, WebProductDataSerializer

SITE_MEDIA_BASE_URL = 'https://diaba-live.s3.amazonaws.com/'

import torch
import torchvision.models as torchmodels
import torchvision.transforms as transforms
from PIL import Image
import clip

device = "cuda" if torch.cuda.is_available() else "cpu"
model = None
preprocess = None

def get_clip_model():
    global model, preprocess
    if model is None or preprocess is None:
        try:
            model, preprocess = clip.load("ViT-B/32", device=device)
        except (MemoryError, Exception) as e:
            print(f"Warning: Could not load CLIP model ({e}). Visual search feature extraction will be skipped.")
            return None, None
    return model, preprocess

# Extract vector from uploaded file -> convert file to vector
def extract_features_from_file(file):
    _model, _preprocess = get_clip_model()
    if _model is None or _preprocess is None:
        return None
    try:
        image = Image.open(file).convert("RGB")
        image = _preprocess(image).unsqueeze(0).to(device)
        with torch.no_grad():
            features = _model.encode_image(image)
        features = features / features.norm(dim=-1, keepdim=True)
        return features.cpu().numpy().astype("float32")
    except Exception as e:
        print(f"Failed to process file: {e}")
        return None

# Extract vector from image URL -> convert db image to vector
def extract_features_from_url(url):
    try:
        _model, _preprocess = get_clip_model()
        if _model is None or _preprocess is None:
            return None
        response = requests.get(url, timeout=10)
        image = Image.open(BytesIO(response.content)).convert("RGB")
        image = _preprocess(image).unsqueeze(0).to(device)
        with torch.no_grad():
            features = _model.encode_image(image)
        features = features / features.norm(dim=-1, keepdim=True)
        return features.cpu().numpy().astype("float32")
    except Exception as e:
        print(f"Failed to process {url}: {e}")
        return None


def is_uploaded_file(val):
    """
    Checks if a value is a real, non-empty uploaded file object (from request.FILES)
    rather than a string URL, None, empty string, 'null', 'undefined', or a 0-byte empty file input.
    """
    if val is None or val in ['', 'null', 'None', 'undefined']:
        return False
    if isinstance(val, str):
        return False
    if not (hasattr(val, 'read') or hasattr(val, 'chunks')):
        return False
    # CRITICAL: An actual uploaded file MUST have a non-empty filename and size > 0!
    size = getattr(val, 'size', None)
    if size is not None and size <= 0:
        return False
    name = getattr(val, 'name', None)
    if not name or str(name).strip() in ['', 'null', 'None', 'undefined']:
        return False
    return True


def convert_avif_to_jpeg_if_needed(file_obj):
    """
    Converts an uploaded AVIF image to JPEG format if applicable.
    Resets stream pointer safely for subsequent saving.
    """
    if not is_uploaded_file(file_obj):
        return file_obj
    try:
        if hasattr(file_obj, 'seek'):
            file_obj.seek(0)
        img = Image.open(file_obj)
        if getattr(img, 'format', None) == "AVIF":
            if img.mode in ("RGBA", "LA"):
                img = img.convert("RGB")
            buffer = BytesIO()
            img.save(buffer, format="JPEG", quality=90)
            buffer.seek(0)
            base_name, ext = os.path.splitext(getattr(file_obj, 'name', 'image'))
            jpg_name = base_name + ".jpg"
            return ContentFile(buffer.read(), name=jpg_name)
        elif hasattr(file_obj, 'seek'):
            file_obj.seek(0)
    except Exception:
        if hasattr(file_obj, 'seek'):
            try:
                file_obj.seek(0)
            except Exception:
                pass
    return file_obj


def async_generate_product_image_vectors(product_id, image_indices=None):
    """
    Asynchronously extracts CLIP image vectors for product images in a background daemon thread.
    Prevents blocking HTTP responses and avoids request timeouts on frontend clients.
    """
    def _worker():
        try:
            # Refresh thread-local DB connection
            connection.close()
            from diabaApp import models
            product = models.ProductDetail.objects.filter(id=product_id).first()
            if not product:
                return

            indices = image_indices if image_indices else list(range(1, 9))
            updated_fields = []
            extracted_vectors = []

            for idx in indices:
                img_attr = f'product_image_{idx}'
                vec_attr = f'product_image_{idx}_vector'
                img_file = getattr(product, img_attr, None)

                if not img_file or str(img_file) in ['', 'null', 'None']:
                    continue

                feat = None
                # If local file exists, process directly from disk (fastest)
                try:
                    if hasattr(img_file, 'path') and os.path.exists(img_file.path):
                        feat = extract_features_from_file(img_file.path)
                except Exception:
                    feat = None

                # Otherwise extract via URL (e.g. S3 storage)
                if feat is None:
                    try:
                        url = img_file.url
                        if url.startswith('/'):
                            site_url = getattr(settings, 'SITE_URL', 'http://127.0.0.1:8000')
                            url = site_url.rstrip('/') + url
                        feat = extract_features_from_url(url)
                    except Exception as err:
                        feat = None

                if feat is not None:
                    try:
                        if hasattr(feat, 'size') and feat.size > 0:
                            setattr(product, vec_attr, feat.tolist())
                            updated_fields.append(vec_attr)
                            extracted_vectors.append(feat)
                    except Exception as err:
                        pass

            if updated_fields:
                product._skip_faiss_refresh = True
                product.save(update_fields=updated_fields)
                if extracted_vectors:
                    try:
                        from diabaApp.faiss_store import add_product_vectors_to_faiss
                        add_product_vectors_to_faiss(product.id, extracted_vectors)
                    except Exception as faiss_err:
                        print(f"Error appending vectors to FAISS for product {product_id}: {faiss_err}")
        except Exception as ex:
            print(f"async_generate_product_image_vectors exception for product {product_id}: {ex}")
        finally:
            connection.close()

    t = threading.Thread(target=_worker, daemon=True, name=f"vector_worker_prod_{product_id}")
    t.start()



def _resolve_available_country_ids(raw_val):
    """
    Parse available_country from string/list/JSON.
    If value is 'all' (case-insensitive, string or single-element list), return all ProductCountry IDs.
    Returns None when empty/unset, or a list of integer IDs.
    """
    if raw_val in [None, "", "null", "undefined"]:
        return None
    if isinstance(raw_val, str):
        cleaned = raw_val.strip()
        if not cleaned or cleaned.lower() in ("null", "undefined"):
            return None
        if cleaned.lower() == "all":
            return list(models.ProductCountry.objects.values_list("id", flat=True))
        try:
            return [int(x.strip()) for x in cleaned.split(",") if x.strip()]
        except Exception:
            parsed = json.loads(cleaned)
            if isinstance(parsed, str) and parsed.strip().lower() == "all":
                return list(models.ProductCountry.objects.values_list("id", flat=True))
            if isinstance(parsed, list):
                if any(str(x).strip().lower() == "all" for x in parsed):
                    return list(models.ProductCountry.objects.values_list("id", flat=True))
                return [int(x) for x in parsed if str(x).strip()]
            return None
    if isinstance(raw_val, (list, tuple)):
        if any(str(x).strip().lower() == "all" for x in raw_val):
            return list(models.ProductCountry.objects.values_list("id", flat=True))
        return [int(x) for x in raw_val if str(x).strip()]
    return None


@csrf_exempt
def product_model_variant_create(request):
    python_data = {}
    for i, j in request.POST.items():
        python_data.update({i: j})
    for i, j in request.FILES.items():
        python_data.update({i: j})

    # print("python_data--=-=-model_name_french-=-=-=>",python_data)


    product_name = (python_data.get('product_name')).strip()
    product_name_french = (python_data.get('product_name_french')).strip()
    category = python_data.get('category')
    subcategory = python_data.get('subcategory')
    # super_subcategory = python_data.get('super_subcategory')
    description = python_data.get('description')
    description_french = python_data.get('description_french')
    unit_of_measure = python_data.get('unit_of_measure')
    material = python_data.get('material')
    length = python_data.get('length')
    height = python_data.get('height')
    width = python_data.get('width')
    weight = python_data.get('weight')
    color = python_data.get('color')
    min_order_quantity = python_data.get('min_order_quantity')
    max_order_quantity = python_data.get('max_order_quantity')
    quantity = python_data.get('quantity')
    product_image_1 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_1')) if is_uploaded_file(python_data.get('product_image_1')) else None
    product_image_2 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_2')) if is_uploaded_file(python_data.get('product_image_2')) else None
    product_image_3 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_3')) if is_uploaded_file(python_data.get('product_image_3')) else None
    product_image_4 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_4')) if is_uploaded_file(python_data.get('product_image_4')) else None
    product_image_5 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_5')) if is_uploaded_file(python_data.get('product_image_5')) else None
    product_image_6 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_6')) if is_uploaded_file(python_data.get('product_image_6')) else None
    product_image_7 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_7')) if is_uploaded_file(python_data.get('product_image_7')) else None
    product_image_8 = convert_avif_to_jpeg_if_needed(python_data.get('product_image_8')) if is_uploaded_file(python_data.get('product_image_8')) else None
    product_video = python_data.get('product_video') if is_uploaded_file(python_data.get('product_video')) else None
    
    delay_days_air = python_data.get('delay_days_air',None)
    delay_days_ship = python_data.get('delay_days_ship',None)
    delay_days_express = python_data.get('delay_days_express',None)
    product_type = python_data.get('product_type',None)
    product_packaging = python_data.get('product_packaging',None)
    product_packaging_value = python_data.get('product_packaging_value',None)

    if delay_days_air in [None,'','null']:
        delay_days_air = None

    if delay_days_ship in [None,'','null']:
        delay_days_ship = None

    if delay_days_express in [None,'','null']:
        delay_days_express = None

    price = python_data.get('price')
    discount = python_data.get('discount')
    final_price = python_data.get('final_price')
    vendor = python_data.get('vendor')
    product_verification = python_data.get('product_verification')
    # syncWithDimensions = python_data.get('syncWithDimensions')
    carton_length = python_data.get('carton_length')
    carton_width = python_data.get('carton_width')
    carton_height = python_data.get('carton_height')
    carton_weight = python_data.get('carton_weight')
    # syncWithModelOrVariant = python_data.get('syncWithModelOrVariant')
    available_quantity = python_data.get('available_quantity')
    quantity = python_data.get('quantity')
    refpro = python_data.get('refpro', None)
    reuser = python_data.get('reuser', None)
    shipping_via = python_data.get('shipping_via', None)
    country_of_origin = python_data.get('country_of_origin', None)
    product_video = python_data.get('product_video', None)
    available_country = python_data.get('available_country', None)
    tag = python_data.get('tag', None)
    is_inquiry = python_data.get('is_inquiry', None)
    is_active = python_data.get('status', None)
    
    

    other_specification = json.loads(python_data.get('other_specification'))
    
    
    login_flag = python_data.get('login_flag')
    if login_flag == 'Admin':
        status = "Approved"
        product_verification = 'Approved'
        
    else:
        status = "Pending"
        product_verification = 'Pending'

    digits = "123456789"
    random_number = ""
    for i in range(3) :
        random_number += digits[math.floor(random.random() * 9)]

    category_name = models.CategoryDetail.objects.filter(id = category).values_list('category', flat=True)[0][:3].upper()
    subcategory_name = models.SubCategoryDetail.objects.filter(id = subcategory).values_list('subcategory', flat=True)[0][:3].upper()
    product_name_data = (product_name)[:3].upper()
    product_code =  category_name+'_'+subcategory_name+ '_'+ product_name_data + '_' + random_number
    # print(product_code, 'product_codeproduct_code')
    
    try:
        resolved_countries = _resolve_available_country_ids(available_country)
        available_country = resolved_countries if resolved_countries is not None else []
    except Exception:
        available_country = []

    if tag not in [None,"","null"]:
        try:
            tag = [int(x) for x in tag.split(',')]
        except Exception as e:

            tag = json.loads(tag)


    product = models.ProductDetail.objects.create(
        product_name = product_name,
        product_name_french = product_name_french,
        product_code = product_code,
        vendor_id = vendor,
        category_id = category,
        subcategory_id = subcategory,
        # super_subcategory_id = super_subcategory,
        description = description,
        description_french = description_french,
        unit_of_measure = unit_of_measure,
        material = material,
        length = length,
        height = height,
        width = width,
        weight = weight,
        country_of_origin_id = country_of_origin,
        carton_length = length,
        carton_width = width,
        carton_height = height,
        carton_weight = weight,
        # syncWithModelOrVariant = syncWithModelOrVariant,
        available_quantity = available_quantity,
        quantity = quantity,
        color = color,
        min_order_quantity = min_order_quantity,
        max_order_quantity = max_order_quantity,
        product_image_1 = product_image_1,
        product_image_2 = product_image_2,
        product_image_3 = product_image_3,
        product_image_4 = product_image_4,
        product_image_5 = product_image_5,
        product_image_6 = product_image_6,
        product_image_7 = product_image_7,
        product_image_8 = product_image_8,
        product_video = product_video,
        # price = price,
        discount = discount,
        final_price = final_price,
        status = is_active,
        product_verification = product_verification,
        refpro = refpro,
        reuser = reuser,
        shipping_via = shipping_via,
        delay_days_air = delay_days_air,
        delay_days_ship = delay_days_ship,
        delay_days_express = delay_days_express,
        product_type_id = product_type,
        product_packaging_id = product_packaging,
        product_packaging_value = product_packaging_value,
        is_inquiry = is_inquiry
        
    )
    product.save()
    try: 
        product.available_country.set(available_country)
    except Exception as e:
        logger.exception("Unhandled exception: %s", e)
        product.available_country.clear()

    try: 
        product.tag.set(tag)
    except Exception as e:
        logger.exception("Unhandled exception: %s", e)
        product.tag.clear()


    product_id = product.id 

    # Asynchronously extract image feature vectors in background to prevent HTTP blocking
    uploaded_image_slots = [
        idx for idx in range(1, 9)
        if getattr(product, f'product_image_{idx}', None) and str(getattr(product, f'product_image_{idx}', '')) not in ['', 'null', 'None']
    ]
    if uploaded_image_slots:
        async_generate_product_image_vectors(product_id, uploaded_image_slots)


    for specification in other_specification:
        key = specification['key']
        key_french = specification['key_french']
        value = specification['value']
        value_french = specification['value_french']

        create_specification = models.ProductOtherSpecification.objects.create(
            product_id = product_id,
            key = key,
            key_french = key_french,
            value = value,
            value_french = value_french,
        ).save()

    has_prod_tiers, prod_tiers_data = extract_price_tiers_from_formdata(python_data, prefix='price_tiers')
    if has_prod_tiers and prod_tiers_data:
        _, tier_err = validate_and_save_price_tiers(product, prod_tiers_data, variant=None, replace=True)
        if tier_err:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': tier_err}), content_type='application/json', status=400)


    for i in range(500):
        model_name = f'models[{i}][name]'
        model_name_french = f'models[{i}][model_name_french]'
        if python_data.get(model_name):
            model_name = (python_data.get(model_name)).strip()
            model_name_french = (python_data.get(model_name_french)).strip()
            model_image = convert_avif_to_jpeg_if_needed(python_data.get(f'models[{i}][image]')) if is_uploaded_file(python_data.get(f'models[{i}][image]')) else None

            create_model = models.ProductModel.objects.create(
                product_id = product_id,
                model_name = model_name,
                model_name_french = model_name_french,
                model_image = model_image,
                status = 'Active'
            )
            create_model.save()
            list_price = []
            for j in range(500):
                variant_name = f'models[{i}][variants][{j}][name]'
                variant_name_french = f'models[{i}][variants][{j}][variant_name_french]'
                if python_data.get(variant_name):
                    variant_name = (python_data.get(variant_name)).strip()
                    variant_name_french = (python_data.get(variant_name_french)).strip()
                    variant_image = convert_avif_to_jpeg_if_needed(python_data.get(f'models[{i}][variants][{j}][image]')) if is_uploaded_file(python_data.get(f'models[{i}][variants][{j}][image]')) else None
                    variant_price = python_data.get(f'models[{i}][variants][{j}][price]')
                    price_currency = python_data.get('price_currency') or python_data.get('currency')
                    if price_currency == 'XOF' and variant_price not in [None, '', 'null']:
                        try:
                            _xof = models.CurrencyConverter.objects.filter(currency_code='XOF').first()
                            _rate = float(_xof.system_rate) if (_xof and _xof.system_rate) else 589.0
                            variant_price = str(round(float(variant_price) / _rate, 2))
                        except Exception:
                            pass
                    try:
                        list_price.append(float(variant_price))
                    except Exception:
                        list_price.append(variant_price)

                    v_len = str(python_data.get(f'models[{i}][variants][{j}][length]') or length or '')[:50] or None
                    v_hei = str(python_data.get(f'models[{i}][variants][{j}][height]') or height or '')[:50] or None
                    v_wid = str(python_data.get(f'models[{i}][variants][{j}][width]') or width or '')[:50] or None
                    v_wei = str(python_data.get(f'models[{i}][variants][{j}][weight]') or weight or '')[:50] or None
                    v_clen = str(python_data.get(f'models[{i}][variants][{j}][carton_length]') or carton_length or '')[:50] or None
                    v_cwid = str(python_data.get(f'models[{i}][variants][{j}][carton_width]') or carton_width or '')[:50] or None
                    v_chei = str(python_data.get(f'models[{i}][variants][{j}][carton_height]') or carton_height or '')[:50] or None
                    v_cwei = str(python_data.get(f'models[{i}][variants][{j}][carton_weight]') or carton_weight or '')[:50] or None

                    create_variant = models.ProductModelVariant.objects.create(
                        product_id = product_id,
                        model_id = create_model.id,
                        name = variant_name,
                        name_french = variant_name_french,
                        image = variant_image,
                        price = variant_price,
                        length = v_len,
                        height = v_hei,
                        width = v_wid,
                        weight = v_wei,
                        carton_length = v_clen,
                        carton_width = v_cwid,
                        carton_height = v_chei,
                        carton_weight = v_cwei,
                        variant_verification = 'Approved',
                        status = 'Active'

                    )
                    create_variant.save()
                    variant_id = create_variant.id

                    has_var_tiers, var_tiers_data = extract_price_tiers_from_formdata(
                        python_data, prefix=f'models[{i}][variants][{j}][price_tiers]'
                    )
                    if has_var_tiers and var_tiers_data:
                        _, var_tier_err = validate_and_save_price_tiers(
                            product, var_tiers_data, variant=create_variant, replace=True
                        )
                        if var_tier_err:
                            return HttpResponse(
                                JSONRenderer().render({'status': False, 'message': var_tier_err}),
                                content_type='application/json',
                                status=400,
                            )

                    get_vendor_data = f'models[{i}][variants][{j}][vendor]'
                    get_vendor_price = f'models[{i}][variants][{j}][vendor_price]'
                    vendor = python_data.get(get_vendor_data)
                    vendor_price = python_data.get(get_vendor_price)
                   
                    price = models.VendorProductPrice.objects.create(
                        product_id = product_id,
                        model_id = create_model.id,
                        vendor_id = vendor,
                        variant_id = variant_id,
                        price = vendor_price,
                        # quantity = quantity,
                        status = 'Active'
                    ).save()


             
                else:
                    break
        else:
            break    


    if 'list_price' in locals() and list_price:
        try:
            smallest_price = min(list_price)
            product_update = models.ProductDetail.objects.get(id = product_id)
            product_update.price = smallest_price
            product_update._skip_faiss_refresh = True
            product_update.save(update_fields=['price'])
        except Exception:
            pass

    res = {
        'message':'Project create successfully.'        
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)




@csrf_exempt
def product_model_variant_update(request):
    if request.method == 'POST':
        python_data = {}
        for i, j in request.POST.items():
            python_data.update({i: j})
        for i, j in request.FILES.items():
            python_data.update({i: j})

        id = python_data.get('id')
        print(python_data, 'python_data')
        def clean_val(key):
            if key not in python_data:
                return None
            val = python_data.get(key)
            if val is None or val in ['null', 'undefined', 'None']:
                return None
            if isinstance(val, str) and val.strip() in ['', 'null', 'undefined', 'None']:
                return None
            return val

        other_spec_raw = python_data.get('other_specification')
        other_specification = None
        if other_spec_raw not in [None, '', 'null', 'undefined']:
            try:
                other_specification = json.loads(other_spec_raw) if isinstance(other_spec_raw, str) else other_spec_raw
            except Exception:
                other_specification = []

        if models.ProductDetail.objects.filter(id=id).exists():
            get_product = models.ProductDetail.objects.get(id=id)

            # Only update product fields if explicitly provided in request!
            # If omitted, null, or empty string -> PRESERVE existing database value!
            if clean_val('product_name') is not None:
                get_product.product_name = str(clean_val('product_name')).strip()

            if clean_val('product_name_french') is not None:
                get_product.product_name_french = str(clean_val('product_name_french')).strip()

            if clean_val('product_code') is not None:
                get_product.product_code = clean_val('product_code')

            if clean_val('category') is not None:
                get_product.category_id = clean_val('category')

            if clean_val('subcategory') is not None:
                get_product.subcategory_id = clean_val('subcategory')

            if clean_val('description') is not None:
                get_product.description = clean_val('description')

            if clean_val('description_french') is not None:
                get_product.description_french = clean_val('description_french')

            if clean_val('unit_of_measure') is not None:
                get_product.unit_of_measure = clean_val('unit_of_measure')

            if clean_val('material') is not None:
                get_product.material = clean_val('material')

            if clean_val('color') is not None:
                get_product.color = clean_val('color')

            if clean_val('length') is not None:
                get_product.length = clean_val('length')

            if clean_val('height') is not None:
                get_product.height = clean_val('height')

            if clean_val('width') is not None:
                get_product.width = clean_val('width')

            if clean_val('weight') is not None:
                get_product.weight = clean_val('weight')

            if clean_val('carton_length') is not None:
                get_product.carton_length = clean_val('carton_length')

            if clean_val('carton_width') is not None:
                get_product.carton_width = clean_val('carton_width')

            if clean_val('carton_height') is not None:
                get_product.carton_height = clean_val('carton_height')

            if clean_val('carton_weight') is not None:
                get_product.carton_weight = clean_val('carton_weight')

            if clean_val('min_order_quantity') is not None:
                get_product.min_order_quantity = clean_val('min_order_quantity')

            if clean_val('max_order_quantity') is not None:
                get_product.max_order_quantity = clean_val('max_order_quantity')

            if clean_val('quantity') is not None:
                get_product.quantity = clean_val('quantity')

            if clean_val('available_quantity') is not None:
                get_product.available_quantity = clean_val('available_quantity')

            if clean_val('price') is not None:
                get_product.price = clean_val('price')

            if clean_val('discount') is not None:
                get_product.discount = clean_val('discount')

            if clean_val('final_price') is not None:
                get_product.final_price = clean_val('final_price')

            if clean_val('country_of_origin') is not None:
                get_product.country_of_origin_id = clean_val('country_of_origin')

            if clean_val('vendor') is not None:
                get_product.vendor_id = clean_val('vendor')

            if clean_val('refpro') is not None:
                get_product.refpro = clean_val('refpro')

            if clean_val('reuser') is not None:
                get_product.reuser = clean_val('reuser')

            if clean_val('product_verification') is not None:
                get_product.product_verification = clean_val('product_verification')

            if clean_val('shipping_via') is not None:
                get_product.shipping_via = clean_val('shipping_via')

            if clean_val('delay_days_air') is not None:
                get_product.delay_days_air = clean_val('delay_days_air')

            if clean_val('delay_days_ship') is not None:
                get_product.delay_days_ship = clean_val('delay_days_ship')

            if clean_val('delay_days_express') is not None:
                get_product.delay_days_express = clean_val('delay_days_express')

            if clean_val('product_type') is not None:
                get_product.product_type_id = clean_val('product_type')

            if clean_val('product_packaging') is not None:
                get_product.product_packaging_id = clean_val('product_packaging')

            if clean_val('product_packaging_value') is not None:
                get_product.product_packaging_value = clean_val('product_packaging_value')

            if clean_val('status') is not None:
                get_product.status = clean_val('status')

            if clean_val('is_inquiry') is not None:
                get_product.is_inquiry = clean_val('is_inquiry')

            # SAFE PRODUCT IMAGE ASSIGNMENT:
            # Only update product image if a real, non-empty uploaded file is provided!
            # If omitted, null, empty string, or existing URL string: DO NOT TOUCH existing image!
            updated_image_slots = []
            for idx in range(1, 9):
                p_img = python_data.get(f'product_image_{idx}')
                if is_uploaded_file(p_img):
                    p_img = convert_avif_to_jpeg_if_needed(p_img)
                    setattr(get_product, f'product_image_{idx}', p_img)
                    updated_image_slots.append(idx)

            product_video = python_data.get('product_video')
            if is_uploaded_file(product_video):
                get_product.product_video = product_video
            elif product_video and isinstance(product_video, str) and product_video.strip() not in ['', 'null', 'undefined']:
                get_product.product_video = product_video

            get_product._skip_faiss_refresh = True
            get_product.save()

            # Only update countries and tags if explicitly provided in request!
            # NEVER clear them if omitted!
            if 'available_country' in python_data:
                ac_raw = python_data.get('available_country')
                try:
                    ac_list = _resolve_available_country_ids(ac_raw)
                    if ac_list is not None:
                        get_product.available_country.set(ac_list)
                except Exception:
                    pass

            if 'tag' in python_data:
                tag_raw = python_data.get('tag')
                if tag_raw not in [None, '', 'null', 'undefined']:
                    try:
                        if isinstance(tag_raw, str):
                            tag_list = [int(x.strip()) for x in tag_raw.split(',') if x.strip()]
                        else:
                            tag_list = tag_raw
                        get_product.tag.set(tag_list)
                    except Exception:
                        try:
                            get_product.tag.set(json.loads(tag_raw))
                        except Exception:
                            pass

            # ASYNC VECTOR EXTRACTION IN BACKGROUND:
            # Only compute vectors if new image files were uploaded, and do it asynchronously without blocking.
            if updated_image_slots:
                async_generate_product_image_vectors(get_product.id, updated_image_slots)

            # SPECIFICATIONS UPDATE (Only if other_specification was provided in request)
            if other_specification is not None:
                get_ids = []
                for specification in other_specification:
                    key = specification.get('key', '')
                    key_french = specification.get('key_french', '')
                    value = specification.get('value', '')
                    value_french = specification.get('value_french', '')
                    spec_id = specification.get('id')
                
                    if spec_id and models.ProductOtherSpecification.objects.filter(id=spec_id).exists() and spec_id not in [None, '', 'null']:
                        update_data = models.ProductOtherSpecification.objects.get(id=spec_id)
                        update_data.key = key
                        update_data.key_french = key_french
                        update_data.value = value
                        update_data.value_french = value_french
                        update_data.save()
                        get_ids.append(update_data.id)
                    else:
                        create_specification = models.ProductOtherSpecification.objects.create(
                            product_id=get_product.id,
                            key=key,
                            key_french=key_french,
                            value=value,
                            value_french=value_french
                        )
                        get_ids.append(create_specification.id)
                                
                delete_specification = models.ProductOtherSpecification.objects.filter(product=get_product.id).exclude(id__in=get_ids)
                delete_specification.delete()

            has_prod_tiers, prod_tiers_data = extract_price_tiers_from_formdata(python_data, prefix='price_tiers')
            if has_prod_tiers:
                _, tier_err = validate_and_save_price_tiers(get_product, prod_tiers_data, variant=None, replace=True)
                if tier_err:
                    return HttpResponse(JSONRenderer().render({'status': False, 'message': tier_err}), content_type='application/json', status=400)

            # MODELS & VARIANTS UPDATE
            has_models_in_payload = any(k.startswith('models[') for k in python_data.keys())
            not_deleted_models_id = []
            all_variants_price = []
            existing_models_for_prod = list(models.ProductModel.objects.filter(product_id=get_product.id).order_by('id'))

            for i in range(500):
                model_name = f'models[{i}][name]'
                model_name_french = f'models[{i}][model_name_french]'

                if python_data.get(model_name):
                    model_name_val = (python_data.get(model_name)).strip()
                    model_name_french_val = (python_data.get(model_name_french) or '').strip()
                    model_image = python_data.get(f'models[{i}][image]')
                    model_id_val = python_data.get(f'models[{i}][id]') or python_data.get(f'models[{i}][model_id]')

                    matched_model = None
                    if model_id_val not in [None, '', 'null', 'undefined']:
                        matched_model = models.ProductModel.objects.filter(id=model_id_val, product_id=get_product.id).first()

                    if not matched_model and model_name_val:
                        matched_model = models.ProductModel.objects.filter(product_id=get_product.id, model_name=model_name_val).first()

                    if not matched_model and i < len(existing_models_for_prod):
                        matched_model = existing_models_for_prod[i]

                    if matched_model:
                        if model_name_val:
                            matched_model.model_name = model_name_val
                        if model_name_french_val:
                            matched_model.model_name_french = model_name_french_val
                        # SAFE MODEL IMAGE ASSIGNMENT: Only overwrite if an actual uploaded file is provided
                        if is_uploaded_file(model_image):
                            matched_model.model_image = convert_avif_to_jpeg_if_needed(model_image)

                        matched_model.save()
                        not_deleted_models_id.append(matched_model.id)
                        active_model_id = matched_model.id

                    else:
                        new_model_img = convert_avif_to_jpeg_if_needed(model_image) if is_uploaded_file(model_image) else None
                        create_model = models.ProductModel.objects.create(
                            product_id=get_product.id,
                            model_name=model_name_val,
                            model_name_french=model_name_french_val,
                            model_image=new_model_img,
                            status='Active'       
                        )
                        not_deleted_models_id.append(create_model.id)
                        active_model_id = create_model.id

                    has_variants_for_this_model = any(k.startswith(f'models[{i}][variants]') for k in python_data.keys())
                    not_deleted_variant_id = []
                    existing_variants_for_model = list(models.ProductModelVariant.objects.filter(model_id=active_model_id).order_by('id'))

                    for j in range(500):
                        variant_name = f'models[{i}][variants][{j}][name]'
                        variant_name_french = f'models[{i}][variants][{j}][variant_name_french]'

                        if python_data.get(variant_name):
                            variant_name_val = (python_data.get(variant_name)).strip()
                            variant_name_french_val = (python_data.get(variant_name_french) or '').strip()
                            variant_image = python_data.get(f'models[{i}][variants][{j}][image]')
                            variant_price = python_data.get(f'models[{i}][variants][{j}][price]')
                            price_currency = python_data.get('price_currency') or python_data.get('currency')
                            if price_currency == 'XOF' and variant_price not in [None, '', 'null']:
                                try:
                                    _xof = models.CurrencyConverter.objects.filter(currency_code='XOF').first()
                                    _rate = float(_xof.system_rate) if (_xof and _xof.system_rate) else 589.0
                                    variant_price = str(round(float(variant_price) / _rate, 2))
                                except Exception:
                                    pass

                            if variant_price not in [None, '', 'null']:
                                try:
                                    all_variants_price.append(float(variant_price))
                                except Exception:
                                    pass

                            variant_id_val = python_data.get(f'models[{i}][variants][{j}][id]') or python_data.get(f'models[{i}][variants][{j}][variant_id]')

                            v_vendor_id = python_data.get(f'models[{i}][variants][{j}][vendor]') or python_data.get('vendor') or get_product.vendor_id
                            v_vendor_price = python_data.get(f'models[{i}][variants][{j}][vendor_price]')

                            matched_variant = None
                            if variant_id_val not in [None, '', 'null', 'undefined']:
                                matched_variant = models.ProductModelVariant.objects.filter(id=variant_id_val, model_id=active_model_id).first()

                            if not matched_variant and variant_name_val:
                                matched_variant = models.ProductModelVariant.objects.filter(model_id=active_model_id, name=variant_name_val).first()

                            if not matched_variant and j < len(existing_variants_for_model):
                                matched_variant = existing_variants_for_model[j]

                            if matched_variant:
                                if variant_name_val:
                                    matched_variant.name = variant_name_val
                                if variant_name_french_val:
                                    matched_variant.name_french = variant_name_french_val
                                if variant_price not in [None, '', 'null', 'undefined']:
                                    matched_variant.price = variant_price

                                for dim_field in ['length', 'height', 'width', 'weight', 'carton_length', 'carton_width', 'carton_height', 'carton_weight']:
                                    v_val = python_data.get(f'models[{i}][variants][{j}][{dim_field}]')
                                    if v_val not in [None, '', 'null', 'undefined']:
                                        setattr(matched_variant, dim_field, str(v_val)[:50])

                                # SAFE VARIANT IMAGE ASSIGNMENT: Only overwrite if an actual uploaded file is provided!
                                if is_uploaded_file(variant_image):
                                    matched_variant.image = convert_avif_to_jpeg_if_needed(variant_image)
                                
                                matched_variant.save()
                                not_deleted_variant_id.append(matched_variant.id)
                                target_variant_id = matched_variant.id

                            else:
                                new_var_img = convert_avif_to_jpeg_if_needed(variant_image) if is_uploaded_file(variant_image) else None
                                v_len = str(python_data.get(f'models[{i}][variants][{j}][length]') or python_data.get('length') or get_product.length or '')[:50] or None
                                v_hei = str(python_data.get(f'models[{i}][variants][{j}][height]') or python_data.get('height') or get_product.height or '')[:50] or None
                                v_wid = str(python_data.get(f'models[{i}][variants][{j}][width]') or python_data.get('width') or get_product.width or '')[:50] or None
                                v_wei = str(python_data.get(f'models[{i}][variants][{j}][weight]') or python_data.get('weight') or get_product.weight or '')[:50] or None
                                v_clen = str(python_data.get(f'models[{i}][variants][{j}][carton_length]') or python_data.get('carton_length') or get_product.carton_length or '')[:50] or None
                                v_cwid = str(python_data.get(f'models[{i}][variants][{j}][carton_width]') or python_data.get('carton_width') or get_product.carton_width or '')[:50] or None
                                v_chei = str(python_data.get(f'models[{i}][variants][{j}][carton_height]') or python_data.get('carton_height') or get_product.carton_height or '')[:50] or None
                                v_cwei = str(python_data.get(f'models[{i}][variants][{j}][carton_weight]') or python_data.get('carton_weight') or get_product.carton_weight or '')[:50] or None

                                create_variant = models.ProductModelVariant.objects.create(
                                    product_id=get_product.id,
                                    model_id=active_model_id,
                                    name=variant_name_val,
                                    name_french=variant_name_french_val,
                                    image=new_var_img,
                                    price=variant_price,
                                    length=v_len,
                                    height=v_hei,
                                    width=v_wid,
                                    weight=v_wei,
                                    carton_length=v_clen,
                                    carton_width=v_cwid,
                                    carton_height=v_chei,
                                    carton_weight=v_cwei,
                                    variant_verification='Approved'
                                )
                                not_deleted_variant_id.append(create_variant.id)
                                target_variant_id = create_variant.id

                            variant_tier_obj = matched_variant if matched_variant else create_variant
                            has_var_tiers, var_tiers_data = extract_price_tiers_from_formdata(
                                python_data, prefix=f'models[{i}][variants][{j}][price_tiers]'
                            )
                            if has_var_tiers:
                                _, var_tier_err = validate_and_save_price_tiers(
                                    get_product, var_tiers_data, variant=variant_tier_obj, replace=True
                                )
                                if var_tier_err:
                                    return HttpResponse(
                                        JSONRenderer().render({'status': False, 'message': var_tier_err}),
                                        content_type='application/json',
                                        status=400,
                                    )
                            else:
                                models.ProductPriceTier.objects.filter(
                                    product=get_product, variant=variant_tier_obj
                                ).delete()

                            # Sync VendorProductPrice for this variant
                            if v_vendor_id not in [None, '', 'null']:
                                try:
                                    vpp = models.VendorProductPrice.objects.filter(variant_id=target_variant_id).first()
                                    if vpp:
                                        vpp.vendor_id = v_vendor_id
                                        if v_vendor_price not in [None, '', 'null']:
                                            vpp.price = v_vendor_price
                                        vpp.save()
                                    elif v_vendor_price not in [None, '', 'null']:
                                        models.VendorProductPrice.objects.create(
                                            product_id=get_product.id,
                                            model_id=active_model_id,
                                            vendor_id=v_vendor_id,
                                            variant_id=target_variant_id,
                                            price=v_vendor_price,
                                            status='Active'
                                        )
                                except Exception:
                                    pass
                        
                        else:
                            break
                    
                    # Delete variants only if variants were explicitly submitted for this model
                    if has_variants_for_this_model and not_deleted_variant_id:
                        delete_variant = models.ProductModelVariant.objects.filter(model_id=active_model_id).exclude(id__in=not_deleted_variant_id)
                        delete_variant.delete()

                else:
                    break
            
            # Delete models only if models were explicitly submitted in the request
            if has_models_in_payload and not_deleted_models_id:
                delete_model = models.ProductModel.objects.filter(product_id=get_product.id).exclude(id__in=not_deleted_models_id)
                delete_model.delete()

            # Safely update lowest price if variant prices exist
            if all_variants_price:
                try:
                    smallest_price = min(all_variants_price)
                    get_product.price = smallest_price
                    get_product._skip_faiss_refresh = True
                    get_product.save(update_fields=['price'])
                except Exception:
                    pass

            res = {
                'message': 'Product Updated Successfully'
            }
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _attach_price_tiers_to_models(product_id, list_model, country_name='Egypt'):
    """Batch-load ProductPriceTier rows for a product and attach them to product & variants."""
    all_tiers = list(
        models.ProductPriceTier.objects.filter(
            product_id=product_id,
            status='Active',
            is_deleted=False,
        ).order_by('min_quantity', 'id')
    )
    by_variant = defaultdict(list)
    for t in all_tiers:
        by_variant[t.variant_id].append(t)

    product_tiers = serialize_price_tiers(by_variant.get(None, []), country_name=country_name)
    for m_dict in list_model:
        for v_dict in m_dict.get('variants', []):
            vid = v_dict.get('id')
            v_dict['price_tiers'] = serialize_price_tiers(by_variant.get(vid, []), country_name=country_name)
    return product_tiers, list_model


def _parse_json_or_params(request):
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


@csrf_exempt
def product_price_tier_save(request):
    """
    Create or replace quantity-wise price tiers for a product (or specific variant).
    Endpoint: /api/product_price_tier_save/
    Body: {product_id, variant_id (optional), price_tiers: [{min_quantity, max_quantity, price}], replace: true}
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    tiers_data = data.get('price_tiers')
    replace = data.get('replace', True)

    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    product = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
    if not product:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Product not found'}), content_type='application/json', status=404)

    variant = None
    if variant_id not in [None, '', 'null']:
        variant = models.ProductModelVariant.objects.filter(id=variant_id, product=product, is_deleted=False).first()
        if not variant:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Variant not found for this product'}), content_type='application/json', status=404)

    saved, err = validate_and_save_price_tiers(product, tiers_data, variant=variant, replace=bool(replace))
    if err:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': err}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Price tiers saved successfully',
            'data': serialize_price_tiers(saved, country_name='Egypt'),
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_list(request):
    """
    List active quantity-wise price tiers for a product (and optional variant), converted to user currency.
    Endpoint: /api/product_price_tier_list/
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    country = resolve_customer_country(
        currency_code=data.get('currencyCode') or data.get('currency'),
        country_calling_code=data.get('countryCallingCode'),
        country=data.get('countryName'),
        ip_address=data.get('ip_address') or request.META.get('REMOTE_ADDR'),
        default_country='Egypt',
    )

    vid = variant_id if variant_id not in [None, '', 'null'] else None
    tiers = get_active_price_tiers(product_id, variant_id=vid)
    serialized = serialize_price_tiers(tiers, country_name=country)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': serialized,
            'country': country,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_delete(request):
    """
    Soft-delete a specific price tier by id, or all tiers for (product_id, variant_id).
    Endpoint: /api/product_price_tier_delete/
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    tier_id = data.get('id') or data.get('tier_id')
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')

    if tier_id not in [None, '', 'null']:
        updated = models.ProductPriceTier.objects.filter(id=tier_id, is_deleted=False).update(
            is_deleted=True, status='Inactive'
        )
        if not updated:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Price tier not found'}), content_type='application/json', status=404)
    elif product_id not in [None, '', 'null']:
        qs = models.ProductPriceTier.objects.filter(product_id=product_id, is_deleted=False)
        if variant_id not in [None, '', 'null']:
            qs = qs.filter(variant_id=variant_id)
        else:
            qs = qs.filter(variant__isnull=True)
        qs.update(is_deleted=True, status='Inactive')
    else:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id or product_id is required'}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Price tier deleted successfully'}),
        content_type='application/json',
        status=200,
    )


def _get_web_search_context(request, data):
    currency_code = data.get('currencyCode') or data.get('currency')
    country_calling_code = data.get('countryCallingCode')
    country_name_param = data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = data.get('user_id') or data.get('customer') or data.get('customer_id')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )
    return country_name, user_id, ip_address


@csrf_exempt
def web_search_suggestions(request):
    """
    GET / POST /api/web_search_suggestions/
    Two-tier web search autocomplete with unaccented & spelling-mistake matching:
      1. Priority 1: Matching product names (ProductDetail).
      2. Priority 2 (fallback if no product matches): Matching categories & subcategories.
    Paginated with `page_number` and `row_data`.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 10), 1), 50)
    except (ValueError, TypeError):
        row_size = 10

    if not search_str:
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Empty search query',
                'match_type': 'none',
                'data': [],
                'total_records': 0,
                'current_page': page_number,
                'total_pages': 1,
            }),
            content_type='application/json',
            status=200,
        )

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    # Priority 1: Product name search (unaccent + fuzzy/trigram)
    matched_ids = smart_product_search(
        search_str,
        base_queryset=base_qs,
        enable_ai=False,
        return_ids=True,
    )

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    if matched_ids:
        total_records = len(matched_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        page_ids = matched_ids[first_row:last_row]
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=page_ids).only(
                'id', 'product_name', 'product_name_french', 'product_image_1'
            )
        }
        items = []
        for pid in page_ids:
            p = prod_map.get(pid)
            if not p:
                continue
            img_url = None
            try:
                img_url = p.product_image_1.url if p.product_image_1 else None
            except Exception:
                img_url = None
            items.append({
                'type': 'product',
                'id': p.id,
                'product_ref': generate_product_ref(p.id),
                'title': p.product_name,
                'title_french': p.product_name_french,
                'image': img_url,
            })

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Product suggestions retrieved successfully',
                'match_type': 'product',
                'data': items,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )

    # Priority 2: Fallback to Category & Subcategory (unaccent + spelling mistake)
    norm_query = _normalize_unaccent(search_str)
    scored_cats = []

    for cat in models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort']
    ):
        score = max(
            _fuzzy_tag_score(norm_query, cat.category),
            _fuzzy_tag_score(norm_query, cat.category_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = cat.image.url if cat.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 1, cat.id, {
                'type': 'category',
                'id': cat.id,
                'title': cat.category,
                'title_french': cat.category_french,
                'image': img_url,
            }))

    for sub in models.SubCategoryDetail.objects.filter(status='Active').select_related('category'):
        if sub.category and sub.category.category in ['Univers Intime et Confort', 'Intimate Universe and Comfort']:
            continue
        score = max(
            _fuzzy_tag_score(norm_query, sub.subcategory),
            _fuzzy_tag_score(norm_query, sub.subcategory_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = sub.image.url if sub.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 0, sub.id, {
                'type': 'subcategory',
                'id': sub.id,
                'title': sub.subcategory,
                'title_french': sub.subcategory_french,
                'category_id': sub.category_id,
                'image': img_url,
            }))

    scored_cats.sort(key=lambda item: (-item[0], -item[1], item[2]))
    total_records = len(scored_cats)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    page_items = [entry[3] for entry in scored_cats[first_row:last_row]]

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Category and subcategory suggestions retrieved successfully',
            'match_type': 'category_subcategory' if total_records > 0 else 'none',
            'data': page_items,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_results(request):
    """
    GET / POST /api/web_search_results/
    Paginated product results when user clicks a suggestion (type='product'|'category'|'subcategory', id)
    or submits a free-text search query (`search` / `q`).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    item_type = str(data.get('type') or '').strip().lower()
    item_id = data.get('id')
    if item_id in [None, '', 'null', 'None']:
        item_id = None
    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    page_products = []
    total_records = 0

    if item_type == 'product' and item_id is not None:
        clicked_prod = base_qs.filter(id=item_id).first()
        if clicked_prod:
            result_qs = _expand_product_with_related(base_qs, clicked_prod)
            total_records = result_qs.count()
            page_products = list(result_qs[first_row:last_row])
    elif item_type == 'category' and item_id is not None:
        result_qs = base_qs.filter(category_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif item_type == 'subcategory' and item_id is not None:
        result_qs = base_qs.filter(subcategory_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif search_str:
        matched_ids = smart_product_search(
            search_str,
            base_queryset=base_qs,
            return_ids=True,
        )
        if not matched_ids:
            norm_query = _normalize_unaccent(search_str)
            cat_ids = [
                c.id for c in models.CategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, c.category), _fuzzy_tag_score(norm_query, c.category_french)) > 0.0
            ]
            sub_ids = [
                s.id for s in models.SubCategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, s.subcategory), _fuzzy_tag_score(norm_query, s.subcategory_french)) > 0.0
            ]
            if cat_ids or sub_ids:
                fallback_qs = base_qs.filter(Q(category_id__in=cat_ids) | Q(subcategory_id__in=sub_ids)).order_by('-id')
                matched_ids = list(fallback_qs.values_list('id', flat=True))

        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)}
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
    else:
        result_qs = base_qs.order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])

    if search_str or item_id is not None:
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=search_str or f"{item_type}:{item_id}",
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={'type': item_type or 'text', 'id': item_id, 'results_count': total_records},
        )

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Search results retrieved successfully',
            'data': serialized,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )


@csrf_exempt
def product_model_status_update(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)
    id = python_data.get('id')

    product = models.ProductModel.objects.get(id = id)
    product.status = python_data.get('status', product.status)
    product.save()

    res = {
        'message':'Product verification update successfully.'        
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)

    
@csrf_exempt
def product_variant_status_update(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)

    # print("python_Data-=-=-->",python_data)
    id = python_data.get('id')

    product = models.ProductModelVariant.objects.get(id = id)
    product.status = python_data.get('status', product.status)
    product.save()

    res = {
        'message':'Product verification update successfully.'        
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def product_vendor_status_update(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)
    id = python_data.get('id')

    product = models.VendorProductPrice.objects.get(id = id)
    product.status = python_data.get('status', product.status)
    product.save()

    res = {
        'message':'Product verification update successfully.'        
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)



@csrf_exempt
@admin_token_required
def product_detail_admin(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        
        product_check = models.ProductDetail.objects.filter(id = id).count()
        if product_check == 1:
            product = models.ProductDetail.objects.get(id = id)
            data = ProductDetailSerializer(product).data

            get_image = models.ProductImage.objects.filter(product = id)
            image_serializer = ProductImageSerializer(get_image, many=True).data

            get_other_specification = models.ProductOtherSpecification.objects.filter(product = id)
            other_serializer = ProductOtherSpecificationSerializer(get_other_specification, many=True).data

            list_model = []

            all_model = models.ProductModel.objects.filter(product = id).order_by('-id')
            for model in all_model:
                model = models.ProductModel.objects.get(id = model.id)
                model_serializer = ProductModelSerializer(model).data
                get_variants = models.ProductModelVariant.objects.filter(model = model.id).order_by('-id')
                list_variant = []
                for variant in get_variants:
                    variants_data = models.ProductModelVariant.objects.get(id = variant.id)
                    variant_serilizer = ProductModelVariantSerializerAdmin(variants_data).data

                    vendor_data = models.VendorProductPrice.objects.filter(variant= variant.id).order_by('-id')
                    price_serializer = VendorProductPriceSerializer(vendor_data, many=True).data
                    
                    variant_serilizer.update({'vendor_list':price_serializer})
                    list_variant.append(variant_serilizer)

                model_serializer.update({'variants':list_variant})    
                
                list_model.append(model_serializer)
            
            data.update({'image':image_serializer, 'other_data':other_serializer})
            product_tiers, list_model = _attach_price_tiers_to_models(id, list_model, country_name='Egypt')
            data['price_tiers'] = product_tiers

        res={
            'data':data,
            'models':list_model,
            'price_tiers': product_tiers if product_check == 1 else [],
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)



@csrf_exempt
def product_detail_vendor(request):
    if request.method not in ('POST', 'GET'):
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

    id = python_data.get('id') or python_data.get('product_id')
    vendor = python_data.get('vendor') or python_data.get('vendor_id')

    from diabaApp.auth_helper import get_token_from_request, decode_token
    token = get_token_from_request(request)
    is_vendor_token = False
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
            vendor = vend.id
            is_vendor_token = True

    if id in [None, '', 'null']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'id is required.'}),
            content_type='application/json',
            status=400,
        )

    product = models.ProductDetail.objects.filter(id=id, is_deleted=False).first()
    if not product:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Product not found.'}),
            content_type='application/json',
            status=404,
        )

    if is_vendor_token and vendor is not None:
        owns_direct = (product.vendor_id == vendor)
        owns_vpp = models.VendorProductPrice.objects.filter(product_id=product.id, vendor_id=vendor).exists()
        if not owns_direct and not owns_vpp:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'You do not have access to this product.'}),
                content_type='application/json',
                status=403,
            )

    data = ProductDetailSerializer(product).data
    get_image = models.ProductImage.objects.filter(product=product.id)
    image_serializer = ProductImageSerializer(get_image, many=True).data

    get_other_specification = models.ProductOtherSpecification.objects.filter(product=product.id)
    other_serializer = ProductOtherSpecificationSerializer(get_other_specification, many=True).data

    list_model = []
    all_model = models.ProductModel.objects.filter(product=product.id).order_by('-id')
    for model in all_model:
        model_serializer = ProductModelSerializer(model).data
        get_variants = models.ProductModelVariant.objects.filter(model=model.id).order_by('-id')
        list_variant = []
        for variants_data in get_variants:
            variant_serilizer = ProductModelVariantSerializer(variants_data).data
            vendor_data = (
                models.VendorProductPrice.objects.filter(variant=variants_data.id, vendor=vendor).first()
                if vendor not in [None, '', 'null']
                else None
            )
            variant_price = vendor_data.price if vendor_data else getattr(variants_data, 'vendor_price', None)
            variant_serilizer.update({'vendor_price': variant_price})
            list_variant.append(variant_serilizer)

        model_serializer.update({'variants': list_variant})
        list_model.append(model_serializer)

    data.update({'image': image_serializer, 'other_data': other_serializer})
    product_tiers, list_model = _attach_price_tiers_to_models(product.id, list_model, country_name='Egypt')
    data['price_tiers'] = product_tiers

    res = {
        'data': data,
        'models': list_model,
        'price_tiers': product_tiers,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)



@csrf_exempt
def product_detail_app(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        customer = python_data.get('customer') or python_data.get('user_id')

        currencyCode = python_data.get('currencyCode', None)
        country = python_data.get('countryName', 'Egypt')
        ip_address = python_data.get('ip_address')
        print(python_data, 'python_data')
        product = models.ProductDetail.objects.filter(id=id).select_related('subcategory', 'category').first()
        if not product:
            res = {'message': 'Product not found'}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=404)

        # Resolve country for currency and prices using currencyCode
        country = resolve_customer_country(
            currency_code=currencyCode,
            country=country,
            ip_address=ip_address,
            default_country='Egypt',
        )

        # Check if user is found, then check country and find record in DeliveryDayDetail table, else add default data
        user = None
        if customer:
            user = models.CustomerDetail.objects.filter(id=customer).first()

        get_delivery_data = None
        user_c_obj = None
        user_delivery_country = None

        if user:
            if user.country and str(user.country).strip() not in ['None', '', 'null']:
                user_delivery_country = str(user.country).strip()
                user_c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_name__iexact=user_delivery_country) |
                    Q(country_iso_alphaTwo_key__iexact=user_delivery_country)
                ).first()

            if not user_c_obj and user.countryCode and str(user.countryCode).strip() not in ['None', '', 'null']:
                code = str(user.countryCode).strip()
                code_with_plus = code if code.startswith('+') else f"+{code}"
                user_c_obj = models.CountryWithCurrency.objects.filter(
                    Q(country_calling_code=code) | Q(country_calling_code=code_with_plus)
                ).first()
                if user_c_obj and not user_delivery_country:
                    user_delivery_country = user_c_obj.country_name

            delivery_country = user_delivery_country or country

            # Find the record from DeliveryDayDetail table
            if user_c_obj:
                get_delivery_data = models.DeliveryDayDetail.objects.filter(country=user_c_obj).first()
            if not get_delivery_data and user_delivery_country:
                get_delivery_data = models.DeliveryDayDetail.objects.filter(
                    Q(country__country_name__iexact=user_delivery_country) |
                    Q(country__country_iso_alphaTwo_key__iexact=user_delivery_country)
                ).first()
            if not get_delivery_data and user.countryCode:
                code = str(user.countryCode).strip()
                get_delivery_data = models.DeliveryDayDetail.objects.filter(
                    Q(country__country_calling_code=code) | Q(country__country_calling_code=f"+{code}")
                ).first()

            # If not found, add default data to DeliveryDayDetail
            if not get_delivery_data and user_c_obj:
                try:
                    get_delivery_data, _ = models.DeliveryDayDetail.objects.get_or_create(
                        country=user_c_obj,
                        defaults={
                            'express_delivery': 10,
                            'air_delivery': 25,
                            'ship_delivery': 90
                        }
                    )
                except Exception:
                    get_delivery_data = None

            if get_delivery_data:
                express_delivery_days = get_delivery_data.express_delivery if get_delivery_data.express_delivery is not None else 10
                air_delivery_days = get_delivery_data.air_delivery if get_delivery_data.air_delivery is not None else 25
                ship_delivery_days = get_delivery_data.ship_delivery if get_delivery_data.ship_delivery is not None else 90
            else:
                express_delivery_days = 10
                air_delivery_days = 25
                ship_delivery_days = 90
        else:
            delivery_country = country
            # User is not found: try finding DeliveryDayDetail for delivery_country or take default data
            get_delivery_data = models.DeliveryDayDetail.objects.filter(
                Q(country__country_name__iexact=delivery_country) |
                Q(country__country_name__iexact=country)
            ).first()
            if get_delivery_data:
                express_delivery_days = get_delivery_data.express_delivery if get_delivery_data.express_delivery is not None else 10
                air_delivery_days = get_delivery_data.air_delivery if get_delivery_data.air_delivery is not None else 25
                ship_delivery_days = get_delivery_data.ship_delivery if get_delivery_data.ship_delivery is not None else 90
            else:
                express_delivery_days = 10
                air_delivery_days = 25
                ship_delivery_days = 90
        
        delay_days_air = 0
        delay_days_ship = 0
        delay_days_express = 0
        if product.delay_days_air not in [None, '', 'null']:
            delay_days_air = product.delay_days_air
        if product.delay_days_ship not in [None, '', 'null']:
            delay_days_ship = product.delay_days_ship
        if product.delay_days_express not in [None, '', 'null']:
            delay_days_express = product.delay_days_express

        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        express_date_now = now + timedelta(days=express_delivery_days + delay_days_express)
        express_date = express_date_now.strftime('%d').lower()
        express_month = express_date_now.strftime('%B').lower()

        air_date_now = now + timedelta(days=air_delivery_days + delay_days_air)
        air_date = air_date_now.strftime('%d').lower()
        air_month = air_date_now.strftime('%B').lower()

        ship_date_now = now + timedelta(days=ship_delivery_days + delay_days_ship)
        ship_date = ship_date_now.strftime('%d').lower()
        ship_month = ship_date_now.strftime('%B').lower()

        month_map = {
            "january": "janvier",
            "february": "février",
            "march": "mars",
            "april": "avril",
            "may": "mai",
            "june": "juin",
            "july": "juillet",
            "august": "août",
            "september": "septembre",
            "october": "octobre",
            "november": "novembre",
            "december": "décembre"
        }
        express_fr_month = month_map.get(express_month, express_month)
        air_fr_month = month_map.get(air_month, air_month)
        ship_fr_month = month_map.get(ship_month, ship_month)

        express_en = f"before {express_date} {express_month}"
        express_fr = f"avant le {express_date} {express_fr_month}"
        air_en = f"before {air_date} {air_month}"
        air_fr = f"avant le {air_date} {air_fr_month}"
        ship_en = f"before {ship_date} {ship_month}"
        ship_fr = f"avant le {ship_date} {ship_fr_month}"

        # Review data and aggregates
        reviews_qs = models.ProductReview.objects.filter(product=id)
        review_serialiser = ProductReviewSerializer(reviews_qs.order_by('-id')[:5], many=True).data
        review_stats = reviews_qs.aggregate(total_count=Count('id'), total_sum=Sum('rating'))
        total_review = review_stats['total_count'] or 0
        average_review = round(float(review_stats['total_sum'] or 0) / total_review, 1) if total_review > 0 else 0

        # Cached sliders and notes
        slider_data = cache.get_or_set(
            'payment_cargo_slider_active',
            lambda: list(models.PaymentCargoSlider.objects.filter(status='Active')),
            600
        )
        slider_serialser = PaymentCargoSliderSerializer(slider_data, many=True).data

        important_note = cache.get_or_set(
            'important_note_active',
            lambda: models.ImportantNote.objects.filter(status='Active').first(),
            600
        )
        note_serialser = ImportantNoteSerializer(important_note).data if important_note else None

        # Product details & images
        data = ProductDetailAppSerializer(product, context={'country': country, 'delivery_country': delivery_country}).data
        subcategory = product.subcategory.id if product.subcategory else None

        get_image = models.ProductImage.objects.filter(product=id)
        image_serializer = ProductImageSerializer(get_image, many=True).data

        get_other_specification = models.ProductOtherSpecification.objects.filter(product=id)
        other_serializer = ProductOtherSpecificationSerializer(get_other_specification, many=True).data
        data.update({
            'image': image_serializer,
            'other_data': other_serializer,
            'express_delivery_days': express_delivery_days,
            'air_delivery_days': air_delivery_days,
            'ship_delivery_days': ship_delivery_days,
        })

        # Batch load models and variants in 2 single queries
        all_models = list(models.ProductModel.objects.filter(product=id).order_by('-id'))
        all_variants = list(models.ProductModelVariant.objects.filter(model__in=all_models).order_by('-id'))
        variants_by_model = defaultdict(list)
        for v in all_variants:
            variants_by_model[v.model_id].append(v)

        # Batch load cart quantities & wishlist flag if customer
        cart_quantities = {}
        wishlist_flag = False
        total_quantity = 0

        if customer:
            wishlist_flag = models.WishlistDetail.objects.filter(customer=customer, product=id).exists()
            cart_quantities = dict(models.CartDetail.objects.filter(customer=customer, product=id).values_list('variant_id', 'quantity'))

        list_model = []
        for m in all_models:
            model_serializer = ProductModelSerializer(m).data
            m_variants = variants_by_model.get(m.id, [])
            list_variant = []
            for v in m_variants:
                variant_serializer = ProductModelVariantSerializer(v, context={'country': country}).data
                if customer:
                    cart_qty = cart_quantities.get(v.id, 0)
                    if cart_qty not in [0, None, '', 'null']:
                        try:
                            qty_int = int(cart_qty)
                        except (ValueError, TypeError):
                            qty_int = 0
                        total_quantity += qty_int
                        variant_serializer['cart_quantity'] = cart_qty
                    else:
                        variant_serializer['cart_quantity'] = 0
                list_variant.append(variant_serializer)

            model_serializer['variants'] = list_variant
            list_model.append(model_serializer)

        # Batch load related products in 1 query with select_related
        if subcategory:
            related_products = models.ProductDetail.objects.filter(
                subcategory=subcategory,
                status='Active'
            ).exclude(id=product.id).select_related('category', 'subcategory', 'country_of_origin')[:10]
            list_related_product = ProductDataSerializer(related_products, many=True, context={'country': country}).data
        else:
            list_related_product = []

        if customer:
            models.RecentlyViewProduct.objects.update_or_create(
                customer_id=customer,
                product_id=id,
                defaults={'created_at': date_time}
            )

        track_user_activity(
            action_type='PRODUCT_VIEW',
            customer_id=customer if customer else None,
            product_id=product.id,
            product_name=product.product_name,
            country=country,
            ip_address=request.META.get('REMOTE_ADDR')
        )

        product_tiers, list_model = _attach_price_tiers_to_models(product.id, list_model, country_name=country)
        data['price_tiers'] = product_tiers

        res = {
            'data': data,
            'models': list_model,
            'price_tiers': product_tiers,
            'list_related_product': list_related_product,
            'express_en': express_en,
            'express_fr': express_fr,
            'air_en': air_en,
            'air_fr': air_fr,
            'ship_en': ship_en,
            'ship_fr': ship_fr,
            'express_delivery': express_delivery_days,
            'air_delivery': air_delivery_days,
            'ship_delivery': ship_delivery_days,
            'express_delivery_days': express_delivery_days,
            'air_delivery_days': air_delivery_days,
            'ship_delivery_days': ship_delivery_days,
            'delivery_days': {
                'express': express_delivery_days,
                'air': air_delivery_days,
                'ship': ship_delivery_days
            },
            'total_review': total_review,
            'average_review': average_review,
            'review_data': review_serialiser,
            'payment_cargo_slider': slider_serialser,
            'important_note': note_serialser
        }

        if customer:
            res['wishlist_flag'] = wishlist_flag
            res['total_quantity'] = total_quantity

        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _attach_price_tiers_to_models(product_id, list_model, country_name='Egypt'):
    """Batch-load ProductPriceTier rows for a product and attach them to product & variants."""
    all_tiers = list(
        models.ProductPriceTier.objects.filter(
            product_id=product_id,
            status='Active',
            is_deleted=False,
        ).order_by('min_quantity', 'id')
    )
    by_variant = defaultdict(list)
    for t in all_tiers:
        by_variant[t.variant_id].append(t)

    product_tiers = serialize_price_tiers(by_variant.get(None, []), country_name=country_name)
    for m_dict in list_model:
        for v_dict in m_dict.get('variants', []):
            vid = v_dict.get('id')
            v_dict['price_tiers'] = serialize_price_tiers(by_variant.get(vid, []), country_name=country_name)
    return product_tiers, list_model


def _parse_json_or_params(request):
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


@csrf_exempt
def product_price_tier_save(request):
    """
    Create or replace quantity-wise price tiers for a product (or specific variant).
    Endpoint: /api/product_price_tier_save/
    Body: {product_id, variant_id (optional), price_tiers: [{min_quantity, max_quantity, price}], replace: true}
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    tiers_data = data.get('price_tiers')
    replace = data.get('replace', True)

    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    product = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
    if not product:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Product not found'}), content_type='application/json', status=404)

    variant = None
    if variant_id not in [None, '', 'null']:
        variant = models.ProductModelVariant.objects.filter(id=variant_id, product=product, is_deleted=False).first()
        if not variant:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Variant not found for this product'}), content_type='application/json', status=404)

    saved, err = validate_and_save_price_tiers(product, tiers_data, variant=variant, replace=bool(replace))
    if err:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': err}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Price tiers saved successfully',
            'data': serialize_price_tiers(saved, country_name='Egypt'),
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_list(request):
    """
    List active quantity-wise price tiers for a product (and optional variant), converted to user currency.
    Endpoint: /api/product_price_tier_list/
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    country = resolve_customer_country(
        currency_code=data.get('currencyCode') or data.get('currency'),
        country_calling_code=data.get('countryCallingCode'),
        country=data.get('countryName'),
        ip_address=data.get('ip_address') or request.META.get('REMOTE_ADDR'),
        default_country='Egypt',
    )

    vid = variant_id if variant_id not in [None, '', 'null'] else None
    tiers = get_active_price_tiers(product_id, variant_id=vid)
    serialized = serialize_price_tiers(tiers, country_name=country)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': serialized,
            'country': country,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_delete(request):
    """
    Soft-delete a specific price tier by id, or all tiers for (product_id, variant_id).
    Endpoint: /api/product_price_tier_delete/
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    tier_id = data.get('id') or data.get('tier_id')
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')

    if tier_id not in [None, '', 'null']:
        updated = models.ProductPriceTier.objects.filter(id=tier_id, is_deleted=False).update(
            is_deleted=True, status='Inactive'
        )
        if not updated:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Price tier not found'}), content_type='application/json', status=404)
    elif product_id not in [None, '', 'null']:
        qs = models.ProductPriceTier.objects.filter(product_id=product_id, is_deleted=False)
        if variant_id not in [None, '', 'null']:
            qs = qs.filter(variant_id=variant_id)
        else:
            qs = qs.filter(variant__isnull=True)
        qs.update(is_deleted=True, status='Inactive')
    else:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id or product_id is required'}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Price tier deleted successfully'}),
        content_type='application/json',
        status=200,
    )


def _get_web_search_context(request, data):
    currency_code = data.get('currencyCode') or data.get('currency')
    country_calling_code = data.get('countryCallingCode')
    country_name_param = data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = data.get('user_id') or data.get('customer') or data.get('customer_id')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )
    return country_name, user_id, ip_address


@csrf_exempt
def web_search_suggestions(request):
    """
    GET / POST /api/web_search_suggestions/
    Two-tier web search autocomplete with unaccented & spelling-mistake matching:
      1. Priority 1: Matching product names (ProductDetail).
      2. Priority 2 (fallback if no product matches): Matching categories & subcategories.
    Paginated with `page_number` and `row_data`.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 10), 1), 50)
    except (ValueError, TypeError):
        row_size = 10

    if not search_str:
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Empty search query',
                'match_type': 'none',
                'data': [],
                'total_records': 0,
                'current_page': page_number,
                'total_pages': 1,
            }),
            content_type='application/json',
            status=200,
        )

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    # Priority 1: Product name search (unaccent + fuzzy/trigram)
    matched_ids = smart_product_search(
        search_str,
        base_queryset=base_qs,
        enable_ai=False,
        return_ids=True,
    )

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    if matched_ids:
        total_records = len(matched_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        page_ids = matched_ids[first_row:last_row]
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=page_ids).only(
                'id', 'product_name', 'product_name_french', 'product_image_1'
            )
        }
        items = []
        for pid in page_ids:
            p = prod_map.get(pid)
            if not p:
                continue
            img_url = None
            try:
                img_url = p.product_image_1.url if p.product_image_1 else None
            except Exception:
                img_url = None
            items.append({
                'type': 'product',
                'id': p.id,
                'product_ref': generate_product_ref(p.id),
                'title': p.product_name,
                'title_french': p.product_name_french,
                'image': img_url,
            })

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Product suggestions retrieved successfully',
                'match_type': 'product',
                'data': items,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )

    # Priority 2: Fallback to Category & Subcategory (unaccent + spelling mistake)
    norm_query = _normalize_unaccent(search_str)
    scored_cats = []

    for cat in models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort']
    ):
        score = max(
            _fuzzy_tag_score(norm_query, cat.category),
            _fuzzy_tag_score(norm_query, cat.category_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = cat.image.url if cat.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 1, cat.id, {
                'type': 'category',
                'id': cat.id,
                'title': cat.category,
                'title_french': cat.category_french,
                'image': img_url,
            }))

    for sub in models.SubCategoryDetail.objects.filter(status='Active').select_related('category'):
        if sub.category and sub.category.category in ['Univers Intime et Confort', 'Intimate Universe and Comfort']:
            continue
        score = max(
            _fuzzy_tag_score(norm_query, sub.subcategory),
            _fuzzy_tag_score(norm_query, sub.subcategory_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = sub.image.url if sub.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 0, sub.id, {
                'type': 'subcategory',
                'id': sub.id,
                'title': sub.subcategory,
                'title_french': sub.subcategory_french,
                'category_id': sub.category_id,
                'image': img_url,
            }))

    scored_cats.sort(key=lambda item: (-item[0], -item[1], item[2]))
    total_records = len(scored_cats)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    page_items = [entry[3] for entry in scored_cats[first_row:last_row]]

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Category and subcategory suggestions retrieved successfully',
            'match_type': 'category_subcategory' if total_records > 0 else 'none',
            'data': page_items,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_results(request):
    """
    GET / POST /api/web_search_results/
    Paginated product results when user clicks a suggestion (type='product'|'category'|'subcategory', id)
    or submits a free-text search query (`search` / `q`).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    item_type = str(data.get('type') or '').strip().lower()
    item_id = data.get('id')
    if item_id in [None, '', 'null', 'None']:
        item_id = None
    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    page_products = []
    total_records = 0

    if item_type == 'product' and item_id is not None:
        clicked_prod = base_qs.filter(id=item_id).first()
        if clicked_prod:
            result_qs = _expand_product_with_related(base_qs, clicked_prod)
            total_records = result_qs.count()
            page_products = list(result_qs[first_row:last_row])
    elif item_type == 'category' and item_id is not None:
        result_qs = base_qs.filter(category_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif item_type == 'subcategory' and item_id is not None:
        result_qs = base_qs.filter(subcategory_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif search_str:
        matched_ids = smart_product_search(
            search_str,
            base_queryset=base_qs,
            return_ids=True,
        )
        if not matched_ids:
            norm_query = _normalize_unaccent(search_str)
            cat_ids = [
                c.id for c in models.CategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, c.category), _fuzzy_tag_score(norm_query, c.category_french)) > 0.0
            ]
            sub_ids = [
                s.id for s in models.SubCategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, s.subcategory), _fuzzy_tag_score(norm_query, s.subcategory_french)) > 0.0
            ]
            if cat_ids or sub_ids:
                fallback_qs = base_qs.filter(Q(category_id__in=cat_ids) | Q(subcategory_id__in=sub_ids)).order_by('-id')
                matched_ids = list(fallback_qs.values_list('id', flat=True))

        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)}
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
    else:
        result_qs = base_qs.order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])

    if search_str or item_id is not None:
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=search_str or f"{item_type}:{item_id}",
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={'type': item_type or 'text', 'id': item_id, 'results_count': total_records},
        )

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Search results retrieved successfully',
            'data': serialized,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )


@csrf_exempt
def product_search(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        # print("python_data--product_search-->",python_data)

        search = python_data.get('search')
        currencyCode = python_data.get('currencyCode',None)
        countryCallingCode = python_data.get('countryCallingCode',None)
        country = python_data.get('countryName','Egypt')
        ip_address = python_data.get('ip_address')
        user_id = python_data.get('user_id')

        country = resolve_customer_country(
            currency_code=currencyCode,
            country_calling_code=countryCallingCode,
            user_id=user_id,
            country=country,
            ip_address=ip_address,
            default_country='Egypt',
        )

        if search:
            track_user_activity(
                action_type='SEARCH',
                customer_id=user_id if user_id else None,
                search_keyword=search,
                country=country,
                ip_address=ip_address or request.META.get('REMOTE_ADDR')
            )
        
        serach_query = Q()


#         # serach_query &= Q(product_name__icontains = search) | Q(product_name_french__icontains = search) | Q(category__category__icontains = search) | Q(category__category_french__icontains = search)
#         serach_query &= Q(product_name__icontains = search, status='Active') | Q(product_name_french__icontains = search, status='Active') | Q(refpro__icontains = search, status='Active')

# # __istartswith
#         product_list = models.ProductDetail.objects.filter(serach_query).distinct()

        ### code check ## 
        # product_list = models.ProductDetail.objects.filter(Q(product_name__icontains=search) |Q(product_name_french__icontains=search) |Q(refpro__icontains=search),status='Active').annotate(
        # priority=Case(
        # # STARTSWITH (Highest priority)
        # When(
        #     Q(product_name__istartswith=search) |
        #     Q(product_name_french__istartswith=search) |
        #     Q(refpro__istartswith=search),
        #     then=0
        # ),
        # # CONTAINS (Lower priority)
        # default=1,
        # output_field=IntegerField(),
        # )).order_by("priority", "product_name")


        product_list = smart_product_search(
            search,
            base_queryset=models.ProductDetail.objects.filter(status='Active').select_related(
                'category', 'subcategory', 'country_of_origin'
            ),
            limit=100,
        )

        product_serializer = ProductDataSerializer(product_list, many=True,context = {'country':country}).data

        res={
            'data':product_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)



def _expand_product_with_related(base_qs, product_obj):
    """Return clicked product first, followed by same-subcategory and same-category products."""
    if not product_obj:
        return base_qs.none()
    rel_q = Q(id=product_obj.id)
    if product_obj.subcategory_id:
        rel_q |= Q(subcategory_id=product_obj.subcategory_id)
    if product_obj.category_id:
        rel_q |= Q(category_id=product_obj.category_id)
    whens = [When(id=product_obj.id, then=Value(0))]
    if product_obj.subcategory_id:
        whens.append(When(subcategory_id=product_obj.subcategory_id, then=Value(1)))
    if product_obj.category_id:
        whens.append(When(category_id=product_obj.category_id, then=Value(2)))
    return (
        base_qs.filter(rel_q)
        .annotate(
            click_rank=Case(*whens, default=Value(3), output_field=IntegerField())
        )
        .distinct()
        .order_by('click_rank', 'product_name')
    )


def _expand_tag_with_fallback(base_qs, tag_id, search_text=None):
    """Return products for tag_id, expanding with smart_product_search when tag has fewer than 5 items."""
    tag_qs = base_qs.filter(tag__id=tag_id).distinct()
    has_search = search_text not in [None, '', 'null'] and str(search_text).strip() != ''
    if tag_qs.count() >= 5:
        if has_search:
            refined = smart_product_search(search_text, base_queryset=tag_qs)
            return refined if refined.exists() else tag_qs
        return tag_qs

    tag_obj = models.ProductTag.objects.filter(id=tag_id).first()
    fallback_query = (tag_obj.tag if tag_obj and tag_obj.tag else '') or (str(search_text).strip() if has_search else '')
    if not fallback_query:
        return tag_qs

    smart_qs = smart_product_search(fallback_query, base_queryset=base_qs)
    tag_ids = list(tag_qs.values_list('id', flat=True))
    smart_ids = [pid for pid in smart_qs.values_list('id', flat=True) if pid not in tag_ids]
    combined_ids = tag_ids + smart_ids
    if not combined_ids:
        return tag_qs
    order_whens = [When(id=pid, then=Value(idx)) for idx, pid in enumerate(combined_ids)]
    return (
        base_qs.filter(id__in=combined_ids)
        .annotate(_tag_order=Case(*order_whens, default=Value(len(combined_ids)), output_field=IntegerField()))
        .order_by('_tag_order')
    )


def _get_category_subcategory_suggestions(search, country_id, limit=5):
    """Return matching CategoryDetail and SubCategoryDetail items that have active products in country_id."""
    from diabaApp.services.search_service import expand_search_terms
    raw, direct_groups, _ = expand_search_terms(search)
    if not raw or not direct_groups:
        return [], []

    cat_q = Q()
    subcat_q = Q()
    for terms in direct_groups:
        t_cat_q = Q()
        t_sub_q = Q()
        for t in terms:
            t_cat_q |= Q(category__unaccent__icontains=t) | Q(category_french__unaccent__icontains=t)
            t_sub_q |= Q(subcategory__unaccent__icontains=t) | Q(subcategory_french__unaccent__icontains=t)
        cat_q &= t_cat_q
        subcat_q &= t_sub_q

    active_cat_ids = models.ProductDetail.objects.filter(
        available_country__id=country_id, status='Active', category__isnull=False
    ).values_list('category_id', flat=True).distinct()
    active_sub_ids = models.ProductDetail.objects.filter(
        available_country__id=country_id, status='Active', subcategory__isnull=False
    ).values_list('subcategory_id', flat=True).distinct()

    categories = list(
        models.CategoryDetail.objects.filter(id__in=active_cat_ids)
        .filter(cat_q)
        .values('id', 'category', 'category_french')[:limit]
    )
    for c in categories:
        c['type'] = 'Category'

    subcategories = list(
        models.SubCategoryDetail.objects.filter(id__in=active_sub_ids)
        .filter(subcat_q)
        .values('id', 'subcategory', 'subcategory_french', 'category_id')[:limit]
    )
    for s in subcategories:
        s['type'] = 'Subcategory'

    return categories, subcategories


def get_product_result(
    tag,
    country,
    search_by,
    search,
    country_name,
    limit=20,
):
    """Resolve matching products for product_search_by_tag without collapsing broad queries to 1 item."""
    base_qs = models.ProductDetail.objects.filter(
        available_country__id=country,
        status='Active'
    ).select_related('category', 'subcategory', 'country_of_origin')
    has_search = search not in [None, '', 'null'] and str(search).strip() != ''

    if search_by == "Tag" and tag not in [None, '', 'null']:
        result_qs = _expand_tag_with_fallback(base_qs, tag, search_text=search if has_search else None)
    elif has_search:
        result_qs = smart_product_search(search, base_queryset=base_qs, limit=limit)
    elif tag not in [None, '', 'null']:
        product = models.ProductDetail.objects.filter(id=tag).first()
        result_qs = _expand_product_with_related(base_qs, product)
    else:
        result_qs = base_qs.none()

    if limit and result_qs is not None:
        result_qs = result_qs[:limit]

    return ProductSearchSerializer(
        result_qs,
        many=True,
        context={'country': country_name}
    ).data




@csrf_exempt
def product_search_by_tag(request):

    if request.method != "POST":
        return HttpResponse(
            JSONRenderer().render({
                'message': 'Invalid request method'
            }),
            content_type='application/json',
            status=405
        )

    try:

        python_data = JSONParser().parse(
            io.BytesIO(request.body)
        )

        search = python_data.get('search')
        country = python_data.get('country')
        country_name = python_data.get(
            'countryName',
            'Egypt'
        )

        search = re.sub(r"\s+", " ", str(search or "")).strip()

        if search.lower() == 'null':
            search = ""

        search_clean = (
            search
            .replace(" ", "")
            .replace("-", "")
            .replace("_", "")
            .lower()
        )

        cache_key = f"product_search_by_tag_v1:{country}:{country_name}:{search_clean}"
        cached_payload = cache.get(cache_key)
        if cached_payload is not None:
            return HttpResponse(cached_payload, content_type='application/json', status=200)

        serializer_context = {
            'country': country_name
        }

        # =====================================
        # TAG SEARCH
        # =====================================

        tag_queryset = (
            models.ProductTag.objects
            .annotate(
                clean_tag=Lower(
                    Replace(
                        Replace(
                            Replace(
                                'tag',
                                Value(' '),
                                Value('')
                            ),
                            Value('-'),
                            Value('')
                        ),
                        Value('_'),
                        Value('')
                    )
                ),
                priority=Case(
                    When(
                        clean_tag=search_clean,
                        then=0
                    ),
                    When(
                        clean_tag__startswith=search_clean,
                        then=1
                    ),
                    When(
                        tag__istartswith=search,
                        then=2
                    ),
                    When(
                        clean_tag__icontains=search_clean,
                        then=3
                    ),
                    default=4,
                    output_field=IntegerField()
                )
            )
            .filter(
                Q(tag__unaccent__icontains=search) |
                Q(clean_tag__icontains=search_clean),
                productdetail__available_country__id=country
            )
            .distinct()
            .order_by(
                'priority',
                'clean_tag',
                'tag'
            )
        )

        serializer = ProductTagSearchSerializer(
            tag_queryset,
            many=True,
            context=serializer_context
        ).data

        # =====================================
        # CATEGORY & SUBCATEGORY SUGGESTIONS
        # =====================================
        cat_suggestions, subcat_suggestions = _get_category_subcategory_suggestions(search, country)

        # =====================================
        # TAG FOUND
        # =====================================

        if serializer:

            products = get_product_result(
                tag=serializer[0]['id'],
                country=country,
                search_by="Tag",
                search=search,
                country_name=country_name
            )

            return HttpResponse(
                JSONRenderer().render({
                    'status': True,
                    'search_by': 'Tag',
                    'data': serializer,
                    'categories': cat_suggestions,
                    'subcategories': subcat_suggestions,
                    'products': products
                }),
                content_type='application/json',
                status=200
            )

        # =====================================
        # ENGLISH & FRENCH BILINGUAL PRODUCT SEARCH (single pass)
        # =====================================

        product_queryset = list(
            smart_product_search(
                search,
                base_queryset=models.ProductDetail.objects.filter(
                    available_country__id=country,
                    status='Active',
                ).select_related('category', 'subcategory', 'country_of_origin'),
                limit=15,
            )
        )

        serializer = DummyTagProductNameEnglishSerializer(
            product_queryset,
            many=True,
            context=serializer_context
        ).data

        if serializer:

            products = ProductSearchSerializer(
                product_queryset,
                many=True,
                context={'country': country_name}
            ).data

            payload_bytes = JSONRenderer().render({
                'status': True,
                'search_by': 'product_english',
                'data': serializer,
                'categories': cat_suggestions,
                'subcategories': subcat_suggestions,
                'products': products
            })
            cache.set(cache_key, payload_bytes, 60)
            return HttpResponse(
                payload_bytes,
                content_type='application/json',
                status=200
            )

        # =====================================
        # FRENCH PRODUCT SEARCH
        # =====================================

        product_queryset = (
            models.ProductDetail.objects
            .annotate(
                similarity_name=TrigramWordSimilarity(
                    search,
                    'product_name_french'
                ),

                similarity_ref=TrigramWordSimilarity(
                    search,
                    'refpro'
                ),

                clean_product_name_french=Lower(
                    Replace(
                        Replace(
                            Replace(
                                'product_name_french',
                                Value(' '),
                                Value('')
                            ),
                            Value('-'),
                            Value('')
                        ),
                        Value('_'),
                        Value('')
                    )
                ),

                clean_refpro=Lower(
                    Replace(
                        Replace(
                            Replace(
                                'refpro',
                                Value(' '),
                                Value('')
                            ),
                            Value('-'),
                            Value('')
                        ),
                        Value('_'),
                        Value('')
                    )
                ),
            )
            .annotate(
                best_similarity=Greatest(
                    'similarity_name',
                    'similarity_ref'
                )
            )
            .filter(
                available_country__id=country,
                status='Active'
            )
            .filter(
                Q(product_name_french__unaccent__icontains=search) |
                Q(clean_product_name_french__icontains=search_clean) |
                Q(refpro__unaccent__icontains=search) |
                Q(clean_refpro__icontains=search_clean) |
                Q(best_similarity__gt=0.10)
            )
            .distinct()
            .order_by('-best_similarity', 'product_name_french')[:15]
        )

        serializer = DummyTagProductNameFrenchSerializer(
            product_queryset,
            many=True,
            context=serializer_context
        ).data

        if serializer:

            products = get_product_result(
                tag=serializer[0]['id'],
                country=country,
                search_by="product_french",
                search=search,
                country_name=country_name
            )

            return HttpResponse(
                JSONRenderer().render({
                    'status': True,
                    'search_by': 'product_french',
                    'data': serializer,
                    'categories': cat_suggestions,
                    'subcategories': subcat_suggestions,
                    'products': products
                }),
                content_type='application/json',
                status=200
            )

        if cat_suggestions or subcat_suggestions:
            fallback_products = get_product_result(
                tag=None,
                country=country,
                search_by="Category" if cat_suggestions else "Subcategory",
                search=search,
                country_name=country_name,
            )
            return HttpResponse(
                JSONRenderer().render({
                    'status': True,
                    'search_by': 'Category' if cat_suggestions else 'Subcategory',
                    'data': cat_suggestions or subcat_suggestions,
                    'categories': cat_suggestions,
                    'subcategories': subcat_suggestions,
                    'products': fallback_products,
                }),
                content_type='application/json',
                status=200
            )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'search_by': '',
                'data': [],
                'categories': [],
                'subcategories': [],
                'products': []
            }),
            content_type='application/json',
            status=200
        )

    except Exception as e:

        return HttpResponse(
            JSONRenderer().render({
                'status': False,
                'message': str(e)
            }),
            content_type='application/json',
            status=400
        )


@csrf_exempt
def product_search_suggestion(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        search = python_data.get('search')
        base_qs = models.ProductDetail.objects.filter(status='Active')

        country_id = python_data.get('country')
        if country_id not in [None, '', 'null']:
            try:
                base_qs = base_qs.filter(available_country__id=int(country_id))
            except (ValueError, TypeError):
                pass
        else:
            currency_code = python_data.get('currencyCode')
            country_calling_code = python_data.get('countryCallingCode')
            country_name_param = python_data.get('countryName')
            if any(v not in [None, '', 'null'] for v in (currency_code, country_calling_code, country_name_param)):
                resolved_country = resolve_customer_country(
                    currency_code=currency_code,
                    country_calling_code=country_calling_code,
                    country=country_name_param,
                    ip_address=python_data.get('ip_address'),
                    default_country=None,
                )
                if resolved_country:
                    base_qs = base_qs.filter(available_country__country_name__iexact=resolved_country)

        product_list = smart_product_search(
            search,
            base_queryset=base_qs,
            limit=15,
        )
        product_serializer = ProductNameSerializer(product_list, many=True).data

        res={
            'data':product_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


def _apply_product_added_from_filter(filter_condition, data):
    """Apply optional product_added_from / added_from filter to a Q filter_condition."""
    if not isinstance(data, dict):
        return filter_condition
    raw_val = data.get('product_added_from')
    if raw_val in [None, '', 'null', 'undefined']:
        raw_val = data.get('added_from')
    if raw_val in [None, '', 'null', 'undefined']:
        return filter_condition
    cleaned = str(raw_val).strip()
    if not cleaned or cleaned.lower() in ['all', 'null', 'undefined']:
        return filter_condition
    if cleaned.lower() in ['yuwi_go', 'yiwu_go']:
        return filter_condition & (
            Q(product_added_from__iexact='yuwi_go') | Q(product_added_from__iexact='yiwu_go')
        )
    return filter_condition & Q(product_added_from__iexact=cleaned)


@csrf_exempt
@admin_token_required
def product_list_admin(request):
    product= models.ProductDetail.objects.all()
    serializer = ProductDetailSerializer(product, many=True).data
    
    res = {
        'data': serializer
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def all_product_list(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))

    print("python_data--all_product_list--->", python_data)

    today = timezone.now()

    page_number = int(python_data.get('page_number', 1))
    row_size = int(python_data.get('row_data', 10))

    last_row = row_size * page_number
    first_row = last_row - row_size

    category_name = python_data.get('category_name', None)
    search_key = python_data.get('search_key') or python_data.get('search')
    subcategory_name = python_data.get('subcategory_name', None)
    status = python_data.get('status', None)

    filter_condition = Q(is_deleted=False)

    # If authenticated as a vendor via Bearer token, restrict list & search to that vendor's products
    from diabaApp.auth_helper import get_token_from_request, decode_token
    auth_token = get_token_from_request(request)
    if auth_token:
        decoded_auth = decode_token(auth_token)
        if isinstance(decoded_auth, dict) and decoded_auth.get('role') == 'vendor' and decoded_auth.get('vendor_id'):
            auth_vendor_id = decoded_auth['vendor_id']
            vpp_prod_ids = models.VendorProductPrice.objects.filter(
                vendor_id=auth_vendor_id, product_id__isnull=False
            ).values_list('product_id', flat=True)
            filter_condition &= (Q(vendor_id=auth_vendor_id) | Q(id__in=vpp_prod_ids))

    # Category Filter
    if category_name not in [None, '', 'null']:
        filter_condition &= Q(category__category=category_name)

    # Subcategory Filter
    if subcategory_name not in [None, '', 'null']:
        filter_condition &= Q(subcategory__subcategory=subcategory_name)

    # Product Added From Filter
    filter_condition = _apply_product_added_from_filter(filter_condition, python_data)

    # Status Filter
    if status not in [None, '', 'null', 'undefined']:
        status_clean = str(status).strip()
        if status_clean.lower() == 'inactive':
            query_filter = filter_condition & Q(status__iexact='Inactive')
        elif status_clean.lower() == 'active':
            query_filter = filter_condition & Q(status__iexact='Active', product_verification='Approved')
        elif status_clean.lower() == 'bulk':
            query_filter = filter_condition & Q(status__iexact='bulk')
        elif status_clean.lower() in ['yuwi_go', 'yiwu_go']:
            query_filter = filter_condition & (
                Q(status__iexact='yuwi_go') | Q(status__iexact='yiwu_go') | 
                Q(product_added_from__iexact='yuwi_go') | Q(product_added_from__iexact='yiwu_go')
            )
            
        elif status_clean.lower() == 'all':
            query_filter = filter_condition
        else:
            query_filter = filter_condition & Q(status__iexact=status_clean)
    else:
        # Default behavior: Active Approved products
        query_filter = filter_condition & Q(product_verification='Approved')

    # Apply smart search once, then compute counts & main_qs from matched IDs
    has_search = search_key not in [None, '', 'null'] and str(search_key).strip() != ''
    if has_search:
        matched_ids = smart_product_search(
            search_key,
            base_queryset=models.ProductDetail.objects.filter(filter_condition),
            enable_ai=False,
            return_ids=True,
            enable_fuzzy=False,
        )
        if matched_ids:
            id_qs = models.ProductDetail.objects.filter(id__in=matched_ids)
            counts_agg = id_qs.aggregate(
                total_bulk_records=Count('id', filter=Q(status='bulk')),
                total_yuwi_go_records=Count(
                    'id',
                    filter=Q(status='yuwi_go') | Q(status='yiwu_go') | Q(product_added_from='yuwi_go') | Q(product_added_from='yiwu_go'),
                ),
                total_active_records=Count('id', filter=Q(product_verification='Approved', status__iexact='Active')),
                total_inactive_records=Count('id', filter=Q(status__iexact='Inactive')),
            )
            total_bulk_records = counts_agg['total_bulk_records']
            total_yuwi_go_records = counts_agg['total_yuwi_go_records']
            total_active_records = counts_agg['total_active_records']
            total_inactive_records = counts_agg['total_inactive_records']
            filtered_ids = list(
                models.ProductDetail.objects.filter(id__in=matched_ids)
                .filter(query_filter)
                .values_list('id', flat=True)
            )
            filtered_set = set(filtered_ids)
            ordered_filtered_ids = [pid for pid in matched_ids if pid in filtered_set]
            total_records = len(ordered_filtered_ids)
            page_ids = ordered_filtered_ids[first_row:last_row]
            if page_ids:
                page_whens = [When(id=pid, then=Value(idx)) for idx, pid in enumerate(page_ids)]
                all_product = (
                    models.ProductDetail.objects.filter(id__in=page_ids)
                    .select_related('category', 'subcategory', 'vendor')
                    .annotate(_p_order=Case(*page_whens, default=Value(len(page_ids)), output_field=IntegerField()))
                    .order_by('_p_order')
                )
            else:
                all_product = models.ProductDetail.objects.none()
        else:
            total_bulk_records = 0
            total_yuwi_go_records = 0
            total_active_records = 0
            total_inactive_records = 0
            total_records = 0
            all_product = models.ProductDetail.objects.none()
    else:
        base_qs = models.ProductDetail.objects.filter(filter_condition)
        counts_agg = base_qs.aggregate(
            total_bulk_records=Count('id', filter=Q(status='bulk')),
            total_yuwi_go_records=Count(
                'id',
                filter=Q(status='yuwi_go') | Q(status='yiwu_go') | Q(product_added_from='yuwi_go') | Q(product_added_from='yiwu_go'),
            ),
            total_active_records=Count('id', filter=Q(product_verification='Approved', status__iexact='Active')),
            total_inactive_records=Count('id', filter=Q(status__iexact='Inactive')),
        )
        total_bulk_records = counts_agg['total_bulk_records']
        total_yuwi_go_records = counts_agg['total_yuwi_go_records']
        total_active_records = counts_agg['total_active_records']
        total_inactive_records = counts_agg['total_inactive_records']
        main_qs = models.ProductDetail.objects.filter(query_filter).order_by('-id')
        total_records = main_qs.count()
        all_product = main_qs.select_related('category', 'subcategory', 'vendor')[first_row:last_row]

    total_pending_records = cache.get_or_set(
        'total_pending_product_records',
        lambda: models.ProductDetail.objects.filter(
            product_verification='Pending',
            is_deleted=False
        ).count(),
        30
    )

    pending_inquiry_count = cache.get_or_set(
        'pending_inquiry_count_all',
        lambda: models.ProductInquiry.objects.filter(
            status="Pending"
        ).count(),
        30
    )

    # Product List (already sliced & select_related above)

    all_product_list_p = list(all_product)
    product_ids = [p.id for p in all_product_list_p]

    # Single batch query for price aggregates across all page products
    price_map = {}
    if product_ids:
        for row in models.ProductModelVariant.objects.filter(
            product_id__in=product_ids
        ).values('product_id').annotate(
            max_price=Max('price'),
            min_price=Min('price')
        ):
            price_map[row['product_id']] = row

    list_data = []
    for product in all_product_list_p:
        price_data = price_map.get(product.id, {'max_price': None, 'min_price': None})
        serializer = ProductDetailSerializer(product).data
        serializer.update({
            'max_price': price_data.get('max_price'),
            'min_price': price_data.get('min_price')
        })
        list_data.append(serializer)

    # Response
    res = {
        'data': list_data,
        'total_records': total_records,
        'current_page': page_number,
        'total_pages': int(np.ceil(total_records / row_size)) if (row_size > 0 and total_records > 0) else (1 if total_records > 0 else 0),
        'total_pending_records': total_pending_records,
        'pending_inquiry_count': pending_inquiry_count,
        'total_bulk_records': total_bulk_records,
        'total_yuwi_go_records': total_yuwi_go_records,
        'total_yiwu_go_records': total_yuwi_go_records,
        'total_active_records': total_active_records,
        'total_inactive_records': total_inactive_records,
    }

    json_data = JSONRenderer().render(res)

    return HttpResponse(
        json_data,
        content_type='application/json',
        status=200
    )


@csrf_exempt
def product_delete(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        id = python_data.get('id')

        check_product = models.ProductDetail.objects.filter(id=id).count()
        if check_product == 1:
            get_product = models.ProductDetail.objects.get(id=id)
            get_product.is_deleted = True
            get_product.status = 'Inactive'
            get_product.deleted_at = datetime.now()
            get_product.save()

            # Clean active cart items for this product
            models.CartDetail.objects.filter(product=id).delete()

            res={
                'status': True,
                'message':'Product Deleted Successfully'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res={
                'status': False,
                'message':'Product not found'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=404)



@csrf_exempt
def product_status_update(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        product = python_data.get('id')
        status = python_data.get('status')

        check_product = models.ProductDetail.objects.filter(id= product).count()
        if check_product == 1:
           
            update_product = models.ProductDetail.objects.get(id= product)
            update_product.status = status
            update_product.save()

            if status == 'Inactive':
                cart_delete = models.CartDetail.objects.filter(product= product)
                cart_delete.delete()

            

            res={
                'message':'Product Status update Succesfully.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

        else:
            res={
                'message':'Something went wrong.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)


@csrf_exempt
def product_filter_data(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        category = python_data.get('category')
        min_price = float(python_data.get('min_price'))
        max_price = float(python_data.get('max_price'))


        product_list = models.ProductDetail.objects.filter(category= category, price__gte = min_price, price__lte = max_price, status= 'Active')
        product_serializer = ProductDataSerializer(product_list, many=True).data
        

        res={
            'data':product_serializer 
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def product_country_update(request):
    if request.method == "POST":
        all_product = models.ProductDetail.objects.all()
        available_country = [1, 8]
        
        for product in all_product:
            print(product.id, 'product')
            product = models.ProductDetail.objects.get(id = product.id)


            product.available_country.set(available_country)

        res = {
            'data':"serialser"
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def all_product_country(request):
    # print("PRint check")
    if request.method == "POST":
        try:
            python_data = JSONParser().parse(io.BytesIO(request.body))
            countryCode = python_data.get('countryCode',None)
            # print("python_data--->",python_data)
            # print("countryCode--->",countryCode)
            if countryCode in [None,'','null']:
                country_list = models.ProductCountry.objects.annotate(
                    all_first=Case(
                        When(name='All', then=Value(0)),
                        default=Value(1),
                        output_field=IntegerField(),
                    )
                ).order_by('all_first', 'name')
            else:
                country_list = models.ProductCountry.objects.filter(Q(name = 'All')|Q(countryCode = countryCode)).order_by('id')

        except Exception as e:
            logger.exception("Unhandled exception: %s", e)

            country_list = models.ProductCountry.objects.annotate(
                all_first=Case(   
                    When(name='All', then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField(),
                )
            ).order_by('all_first', 'name')
        
        serialser = ProductCountrySerializer(country_list, many=True).data

        # print("country_list------>",country_list)
        # print("serialser------>",serialser)
                
        res = {
            'data':serialser
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def vendor_apply_product_price(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})
        
    # print(python_data, 'python_data')

    if python_data.get('variant_id'):
        variant_id = python_data.get('variant_id')
        vendor = python_data.get('vendor_id')
        vendor_price = python_data.get('vendor_price')
        get_variant = models.ProductModelVariant.objects.get(id = variant_id)
        model_id = get_variant.model.id
        product_id = get_variant.product.id

        create = models.VendorProductPrice.objects.create(
            product_id = product_id,
            model_id = model_id,
            vendor_id = vendor,
            variant_id = variant_id,
            price = vendor_price,
            status = 'Inactive',
        ).save()

        res = {
            'message': "Vendor price added succesfully."
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    
    if python_data.get('model_id'):
        model_id = python_data.get('model_id')
        name = python_data.get('name')
        image = python_data.get('image')
        price = python_data.get('price')
        vendor = python_data.get('vendor_id')
        vendor_price = python_data.get('vendor_price')
        name_french = python_data.get('variant_name_french')

        get_model = models.ProductModel.objects.get(id = model_id)
        product_obj = get_model.product
        product_id = product_obj.id if product_obj else None

        create_variant = models.ProductModelVariant.objects.create(
            product_id = product_id,
            model_id = model_id,
            name = name,
            name_french = name_french,
            image = image,
            price = price,
            length = str(python_data.get('length') or (product_obj.length if product_obj else '') or '')[:50] or None,
            height = str(python_data.get('height') or (product_obj.height if product_obj else '') or '')[:50] or None,
            width = str(python_data.get('width') or (product_obj.width if product_obj else '') or '')[:50] or None,
            weight = str(python_data.get('weight') or (product_obj.weight if product_obj else '') or '')[:50] or None,
            carton_length = str(python_data.get('carton_length') or (product_obj.carton_length if product_obj else '') or '')[:50] or None,
            carton_width = str(python_data.get('carton_width') or (product_obj.carton_width if product_obj else '') or '')[:50] or None,
            carton_height = str(python_data.get('carton_height') or (product_obj.carton_height if product_obj else '') or '')[:50] or None,
            carton_weight = str(python_data.get('carton_weight') or (product_obj.carton_weight if product_obj else '') or '')[:50] or None,
        )
        create_variant.save()
        variant_id = create_variant.id

        create = models.VendorProductPrice.objects.create(
            product_id = product_id,
            model_id = model_id,
            vendor_id = vendor,
            variant_id = variant_id,
            price = vendor_price,
            status = 'Inactive',
        ).save()

        res = {
            'message': "Variant and Vendor price added succesfully."
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    
    if python_data.get('product_id'):

        product_id = python_data.get('product_id')
        name = python_data.get('name')
        image = python_data.get('image')
        
        variant_name = python_data.get('variant_name')
        variant_image = python_data.get('variant_image')
        variant_price = python_data.get('variant_price')
        model_name_french = python_data.get('model_name_french')
        name_french = python_data.get('variant_name_french')
        
        vendor = python_data.get('vendor_id')
        vendor_price = python_data.get('vendor_price')

        create_model = models.ProductModel.objects.create(
            product_id = product_id,
            model_name = name,
            model_name_french = model_name_french,
            model_image = image,
            status = 'Inactive'
        )
        create_model.save()

        model_id = create_model.id

        prod_obj = models.ProductDetail.objects.filter(id = product_id).first()
        create_variant = models.ProductModelVariant.objects.create(
            product_id = product_id,
            model_id = model_id,
            name = variant_name,
            name_french = name_french,
            image = variant_image,
            price = variant_price,
            length = str(python_data.get('length') or (prod_obj.length if prod_obj else '') or '')[:50] or None,
            height = str(python_data.get('height') or (prod_obj.height if prod_obj else '') or '')[:50] or None,
            width = str(python_data.get('width') or (prod_obj.width if prod_obj else '') or '')[:50] or None,
            weight = str(python_data.get('weight') or (prod_obj.weight if prod_obj else '') or '')[:50] or None,
            carton_length = str(python_data.get('carton_length') or (prod_obj.carton_length if prod_obj else '') or '')[:50] or None,
            carton_width = str(python_data.get('carton_width') or (prod_obj.carton_width if prod_obj else '') or '')[:50] or None,
            carton_height = str(python_data.get('carton_height') or (prod_obj.carton_height if prod_obj else '') or '')[:50] or None,
            carton_weight = str(python_data.get('carton_weight') or (prod_obj.carton_weight if prod_obj else '') or '')[:50] or None,
        )
        create_variant.save()
        variant_id = create_variant.id
        
        create = models.VendorProductPrice.objects.create(
            product_id = product_id,
            model_id = model_id,
            vendor_id = vendor,
            variant_id = variant_id,
            price = vendor_price,
            status = 'Inactive',
        ).save()

        res = {
            'message': "Model, Variant and Vendor price added succesfully."
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)


    res = {
        'message': "Something went wrong."
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def vendor_product_price_create(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})
        
    # print(python_data, 'python_data')

    if python_data.get('variant_id'):
        variant_id = python_data.get('variant_id')
        vendor = python_data.get('vendor_id')
        vendor_price = python_data.get('vendor_price')
        get_variant = models.ProductModelVariant.objects.get(id = variant_id)
        model_id = get_variant.model.id
        product_id = get_variant.product.id

        create = models.VendorProductPrice.objects.create(
            product_id = product_id,
            model_id = model_id,
            vendor_id = vendor,
            variant_id = variant_id,
            price = vendor_price,
            status = 'Active',
        ).save()

        res = {
            'message': "Vendor price added succesfully."
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    
    if python_data.get('model_id'):
        model_id = python_data.get('model_id')
        name = python_data.get('name')
        image = python_data.get('image')
        price = python_data.get('price')
        vendor = python_data.get('vendor_id')
        vendor_price = python_data.get('vendor_price')
        name_french = python_data.get('variant_name_french')

        get_model = models.ProductModel.objects.get(id = model_id)
        product_obj = get_model.product
        product_id = product_obj.id if product_obj else None

        create_variant = models.ProductModelVariant.objects.create(
            product_id = product_id,
            model_id = model_id,
            name = name,
            name_french = name_french,
            image = image,
            price = price,
            length = str(python_data.get('length') or (product_obj.length if product_obj else '') or '')[:50] or None,
            height = str(python_data.get('height') or (product_obj.height if product_obj else '') or '')[:50] or None,
            width = str(python_data.get('width') or (product_obj.width if product_obj else '') or '')[:50] or None,
            weight = str(python_data.get('weight') or (product_obj.weight if product_obj else '') or '')[:50] or None,
            carton_length = str(python_data.get('carton_length') or (product_obj.carton_length if product_obj else '') or '')[:50] or None,
            carton_width = str(python_data.get('carton_width') or (product_obj.carton_width if product_obj else '') or '')[:50] or None,
            carton_height = str(python_data.get('carton_height') or (product_obj.carton_height if product_obj else '') or '')[:50] or None,
            carton_weight = str(python_data.get('carton_weight') or (product_obj.carton_weight if product_obj else '') or '')[:50] or None,
        )
        create_variant.save()
        variant_id = create_variant.id

        create = models.VendorProductPrice.objects.create(
            product_id = product_id,
            model_id = model_id,
            vendor_id = vendor,
            variant_id = variant_id,
            price = vendor_price,
            status = 'Active',
        ).save()

        res = {
            'message': "Variant and Vendor price added succesfully."
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    
    if python_data.get('product_id'):

        product_id = python_data.get('product_id')
        name = python_data.get('name')
        image = python_data.get('image')
        
        variant_name = python_data.get('variant_name')
        variant_image = python_data.get('variant_image')
        variant_price = python_data.get('variant_price')
        model_name_french = python_data.get('model_name_french')
        name_french = python_data.get('variant_name_french')
        
        vendor = python_data.get('vendor_id')
        vendor_price = python_data.get('vendor_price')

        create_model = models.ProductModel.objects.create(
            product_id = product_id,
            model_name = name,
            model_name_french = model_name_french,
            model_image = image,
            status = 'Active'
        )
        create_model.save()

        model_id = create_model.id

        prod_obj = models.ProductDetail.objects.filter(id = product_id).first()
        create_variant = models.ProductModelVariant.objects.create(
            product_id = product_id,
            model_id = model_id,
            name = variant_name,
            name_french = name_french,
            image = variant_image,
            price = variant_price,
            length = str(python_data.get('length') or (prod_obj.length if prod_obj else '') or '')[:50] or None,
            height = str(python_data.get('height') or (prod_obj.height if prod_obj else '') or '')[:50] or None,
            width = str(python_data.get('width') or (prod_obj.width if prod_obj else '') or '')[:50] or None,
            weight = str(python_data.get('weight') or (prod_obj.weight if prod_obj else '') or '')[:50] or None,
            carton_length = str(python_data.get('carton_length') or (prod_obj.carton_length if prod_obj else '') or '')[:50] or None,
            carton_width = str(python_data.get('carton_width') or (prod_obj.carton_width if prod_obj else '') or '')[:50] or None,
            carton_height = str(python_data.get('carton_height') or (prod_obj.carton_height if prod_obj else '') or '')[:50] or None,
            carton_weight = str(python_data.get('carton_weight') or (prod_obj.carton_weight if prod_obj else '') or '')[:50] or None,
        )
        create_variant.save()
        variant_id = create_variant.id
        
        create = models.VendorProductPrice.objects.create(
            product_id = product_id,
            model_id = model_id,
            vendor_id = vendor,
            variant_id = variant_id,
            price = vendor_price,
            status = 'Active',
        ).save()

        res = {
            'message': "Model, Variant and Vendor price added succesfully."
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)


    res = {
        'message': "Something went wrong."
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=406)

@csrf_exempt
def product_tag_create(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        tag = python_data.get('tag')
        category = python_data.get('category')
        if models.ProductTag.objects.filter(category = category, tag = tag).count() == 0:
            create = models.ProductTag.objects.create(
                category_id = category,
                tag = tag
            ).save()
            res = {
                'message':'Tag Added succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        else:
            res = {
                'message':'Something Went Wrong.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)


@csrf_exempt
def product_tag_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        category = python_data.get('category')
        tag = python_data.get('tag')
        
        if models.ProductTag.objects.filter(category=category,tag =tag, id = id).count() == 1:
            res = {
                'message':'Tags update succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        elif models.ProductTag.objects.filter(category=category,tag =tag).count() != 0:
            res = {
                'message':'Tags already added.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)
        else:
            tag_count = models.ProductTag.objects.filter(category=category,tag =tag).count()
            if tag_count == 0:
                tag_update = models.ProductTag.objects.get(id = id)
                tag_update.category_id = category 
                tag_update.tag = tag
                tag_update.save()
                res = {
                    'message':'Tags update succesfully.'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
            else:
                res = {
                    'message':'Something Went Wrong.'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)


@csrf_exempt
def product_tag_delete(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')

        print("models.ProductTag.objects.filter(id = id).count()------>",models.ProductTag.objects.filter(id = id).count())

        if models.ProductTag.objects.filter(id = id).count() == 1:
            tag = models.ProductTag.objects.get(id = id)
            tag.delete()
            res = {
                'message':'Tag Delete succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        else:
            res = {
                'message':'Something Went Wrong.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)


@csrf_exempt
def product_tag_list(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        category = python_data.get('category')

        all_product = models.ProductTag.objects.filter(category = category)
        serialiser = ProductTagSerializer(all_product, many=True).data
        
        res = {
            'data':serialiser
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


def serialize_product(product, similarity=None):

    data = {
        "id": product.id,
        "product_name": product.product_name,
        "product_name_french": product.product_name_french,
        "category": (
            product.category.category
            if product.category else ""
        ),
        "subcategory": (
            product.subcategory.subcategory
            if product.subcategory else ""
        ),
        "color": (product.color or "").lower(),
        "product_image_1": (
            product.product_image_1.url
            if product.product_image_1
            else ""
        )
    }

    if similarity is not None:
        data["similarity"] = round(
            similarity,
            3
        )

    return data

def build_fallback_products(products):

    return [
        serialize_product(p)
        for p in products[:10]
    ]


def get_country(data):

    currency_code = data.get("currencyCode")
    calling_code = data.get("countryCallingCode")
    country = data.get("countryName")
    user_id = data.get("user_id")
    ip_address = data.get("ip_address")

    DEFAULT_COUNTRY = "Egypt"

    try:

        if currency_code not in [None, "", "null"]:

            obj = (
                models.CountryWithCurrency.objects
                .filter(currency_code=currency_code)
                .first()
            )

            if obj:
                return obj.country_name

        if calling_code not in [None, "", "null"]:

            obj = (
                models.CountryWithCurrency.objects
                .filter(
                    country_calling_code=calling_code
                )
                .first()
            )

            if obj:
                return obj.country_name

        if user_id:

            user = (
                models.CustomerDetail.objects
                .filter(id=user_id)
                .first()
            )

            if user:

                obj = (
                    models.CountryWithCurrency.objects
                    .filter(
                        country_calling_code=user.countryCode
                    )
                    .first()
                )

                if obj:
                    return obj.country_name

        if country not in [None, "", "null"]:
            return country

        if ip_address:
            return get_country_from_ip(ip_address, default=DEFAULT_COUNTRY)

    except Exception as e:
        print("Country Error =====>", e)

    return DEFAULT_COUNTRY




def fetch_products_by_ids(product_ids):

    queryset = (
        models.ProductDetail.objects
        .filter(
            id__in=product_ids,
            status="Active"
        )
        .select_related(
            "category",
            "subcategory"
        )
        .only(
            "id",
            "product_name",
            "product_name_french",
            "color",
            "product_image_1",
            "category__category",
            "subcategory__subcategory"
        )
    )

    return {
        p.id: p
        for p in queryset
    }


def build_similarity_results(
    results,
    products_map
):

    final = []

    for r in results:

        product = products_map.get(r["id"])

        if not product:
            continue

        similarity = round(
            r["similarity"],
            3
        )

        # Skip almost identical match
        if similarity > 0.995:
            continue

        final.append({
            "id": product.id,
            "product_name": product.product_name,
            "product_name_french": product.product_name_french,
            "category": (
                product.category.category
                if product.category else ""
            ),
            "subcategory": (
                product.subcategory.subcategory
                if product.subcategory else ""
            ),
            "color": (
                product.color or ""
            ).lower(),
            "similarity": similarity,
            "product_image_1": (
                product.product_image_1.url
                if product.product_image_1
                else ""
            )
        })

    return final


def apply_ranking_strategy(products):

    if not products:
        return []

    # Base similarity sorting
    products.sort(
        key=lambda x: x["similarity"],
        reverse=True
    )

    # Detect dominant subcategory
    subcategories = [
        p["subcategory"]
        for p in products
        if p["subcategory"]
    ]

    dominant_subcategory = None

    if subcategories:

        dominant_subcategory = (
            Counter(subcategories)
            .most_common(1)[0][0]
        )

    ranked_products = []

    for p in products:

        score = p["similarity"]

        # Small boost for dominant subcategory
        if (
            dominant_subcategory
            and p["subcategory"]
            == dominant_subcategory
        ):
            score += 0.03

        # Small boost if color exists
        if p["color"]:
            score += 0.01

        p["final_score"] = round(score, 4)

        ranked_products.append(p)

    ranked_products.sort(
        key=lambda x: x["final_score"],
        reverse=True
    )

    return ranked_products[:30]


def deduplicate_products(products):

    seen = set()

    return [
        p for p in products
        if not (
            p["id"] in seen
            or seen.add(p["id"])
        )
    ]

def rank_products(results):

    product_ids = [
        r["id"]
        for r in results
    ]

    products_map = fetch_products_by_ids(
        product_ids
    )

    similarity_results = (
        build_similarity_results(
            results,
            products_map
        )
    )

    ranked = apply_ranking_strategy(
        similarity_results
    )

    return deduplicate_products(
        ranked
    )




def search_similar_products(query_vector, index, ids, top_k=10):
    faiss.normalize_L2(query_vector)
    D, I = index.search(query_vector, top_k)
    results = []
    for sim, idx in zip(D[0], I[0]):
        if idx < len(ids) and sim >= 0.75:
            results.append({"id": ids[idx], "similarity": float(sim)})
    return results



@csrf_exempt
def recommend_products(request):

    if request.method != "POST":

        return JsonResponse(
            {"error": "Invalid request method"},
            status=405
        )

    try:

        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})

        for i,j in request.POST.items():
            python_data.update({i:j})

        country = get_country(
            python_data
        )

        image_file = python_data.get(
            "image"
        )

        if not image_file:

            return JsonResponse(
                {"error": "Image is required"},
                status=400
            )

     

        query_vector = (
            extract_features_from_file(
                image_file
            )
        )

        if (
            query_vector is None
            or query_vector.size == 0
        ):

            return JsonResponse(
                {
                    "error":
                    "Failed to extract image features"
                },
                status=400
            )

        query_vector = np.asarray(
            query_vector,
            dtype="float32"
        ).reshape(1, -1)

        # IMPORTANT NORMALIZATION
        query_vector = (
            query_vector
            / np.linalg.norm(
                query_vector,
                axis=1,
                keepdims=True
            )
        )

    

        index, ids = get_faiss_index()

        if index is None or ids is None:

            return JsonResponse(
                {
                    "error":
                    "FAISS index unavailable"
                },
                status=500
            )

   

        results = search_similar_products(
            query_vector=query_vector,
            index=index,
            ids=ids,
            top_k=50
        )

        print(
            "FAISS Results =====>",
            results
        )

        if not results:

            fallback_products = list(
                models.ProductDetail.objects
                .filter(status="Active")
                .select_related(
                    "category",
                    "subcategory"
                )
                .only(
                    "id",
                    "product_name",
                    "product_name_french",
                    "color",
                    "product_image_1",
                    "category__category",
                    "subcategory__subcategory"
                )[:10]
            )

            return JsonResponse({
                "country": country,
                "predicted_subcategory": "",
                "similar_products":
                    build_fallback_products(
                        fallback_products
                    )
            })

  
        final_results = rank_products(
            results
        )


        if not final_results:

            fallback_products = list(
                models.ProductDetail.objects
                .filter(status="Active")
                .select_related(
                    "category",
                    "subcategory"
                )
                .only(
                    "id",
                    "product_name",
                    "product_name_french",
                    "color",
                    "product_image_1",
                    "category__category",
                    "subcategory__subcategory"
                )[:10]
            )

            return JsonResponse({
                "country": country,
                "predicted_subcategory": "",
                "similar_products":
                    build_fallback_products(
                        fallback_products
                    )
            })

        dominant_subcategory = ""

        subcategories = [
            p["subcategory"]
            for p in final_results
            if p["subcategory"]
        ]

        if subcategories:

            dominant_subcategory = (
                Counter(subcategories)
                .most_common(1)[0][0]
            )

    
        return JsonResponse({

            "country": country,

            "predicted_subcategory":
                dominant_subcategory,

            "similar_products":
                final_results

        })

    except Exception as e:

        print(
            "recommend_products ERROR =====>",
            str(e)
        )

        return JsonResponse(
            {"error": str(e)},
            status=500
        )


@csrf_exempt
def recently_view_product_list(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        customer = python_data.get('customer')

        currencyCode = python_data.get('currencyCode',None)
        countryCallingCode = python_data.get('countryCallingCode',None)
        country = python_data.get('countryName','Egypt')
        ip_address = python_data.get('ip_address')
        user_id = python_data.get('customer')

        country = resolve_customer_country(
            currency_code=currencyCode,
            country_calling_code=countryCallingCode,
            user_id=user_id,
            country=country,
            ip_address=ip_address,
            default_country='Egypt',
        )

        try:
            page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
        except (ValueError, TypeError):
            page_number = 1

        try:
            row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 10), 1)
        except (ValueError, TypeError):
            row_size = 10

        product_qs = models.RecentlyViewProduct.objects.filter(customer=customer).order_by('-id')
        total_records = product_qs.count()
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        last_row = row_size * page_number
        first_row = last_row - row_size

        product = product_qs[first_row:last_row]
        serializer = RecentlyViewProductSerializer(product, many=True, context = {'country':country}).data

        res={
            'data':serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
    


@csrf_exempt
def product_remove_add_to_cart(request):
    if request.method == "POST":
        removed_carted_products = models.WishlistDetail.objects.filter(product__isnull=True)
        res={
            "removed_carted_products":removed_carted_products
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)




# @csrf_exempt
# def bulk_upload(request):
#     if (request.method == "POST"):
#         python_data={}
#         for i,j in request.FILES.items():
#             python_data.update({i:j})
        
#         for i,j in request.POST.items():
#             python_data.update({i:j})
        
#         excel_file = python_data.get('excel_file')
#         flag = python_data.get('flag')

        
#         letters = ['A','B','C','D','E','F','G','H','I','J','K','L','M','N','O','P','Q','R','S','T','U','V','W','X','Y','Z',\
#                 'AA','AB','AC','AD','AE','AF','AG','AH','AI','AJ','AK','AL','AM','AN','AO','AP','AQ','AR','AS','AT','AU','AV','AW','AX','AY','AZ', \
#                 'BA','BB','BC','BD','BE','BF','BG','BH','BI','BJ','BK','BL','BM','BN','BO','BP','BQ','BR','BS','BT','BU','BV','BW','BX','BY','BZ']
            
#         # all_subcategory_list = models.SubCategoryDetail.objects.all()
#         # for get_subcategory in all_subcategory_list:
#         #     get_subcategory.subcategory = get_subcategory.subcategory.strip()
#         #     get_subcategory.subcategory_french = get_subcategory.subcategory_french.strip()
#         #     get_subcategory.save()

#         try:
#             fs = FileSystemStorage()
#             fs.delete('product_import.xlsx')
#         except:
#             pass
            
#         fs = FileSystemStorage()
#         filename = fs.save('product_import.xlsx', excel_file)
#         file_url = fs.url(filename)
#         file_path = fs.path(filename)  
#         workbook = load_workbook(file_path)
#         sheet = workbook.active
#         invalid_count = 0

#         new_filename = 'product_import_data.xlsx'
#         new_file_url = fs.url(new_filename)
#         new_file_path = fs.path(new_filename)  

#         wb = load_workbook(new_file_path)
#         ws = wb.active
#         ws.delete_rows(2, ws.max_row) 
#         wb.save(new_file_path)
        
#         new_workbook = load_workbook(new_file_path)
#         new_sheet = new_workbook.active

#         for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
#             if row_index == 1:
#                 continue
            
#             if row[0] == None:
#                 break
            
#             print(row[0], 'row')
                        
#             category = 	(row[0]).strip()
#             subcategory = (row[1]).strip()
#             unit_of_measure = (row[2]).lower()
#             shipping_via = row[3]
#             country_of_origin = (row[4]).strip()
#             available_country = [v.strip() for v in row[5].split(",")]
#             tags = [t.strip() for t in row[6].split(",")]
#             product_name = 	row[7]
#             description = 	row[8]
#             price = row[9]            
#             final_price = row[10]
#             min_order_quantity = row[11]
#             length = row[12]
#             width = row[13]
#             height = row[14]
#             weight = row[15]
#             vendor = row[16]
#             reuser =row[17]
#             refpro =row[18]
#             product_type =row[19]
#             product_packaging =row[20]
#             product_packaging_value =row[21]

#             print(tags, 'tags')
            

#             get_new_cell = str(letters[0]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[0]  
#             new_workbook.save(new_file_path)
    
#             get_new_cell = str(letters[1]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[1]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[2]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[2]
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[3]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[3]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[4]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[4]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[5]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[5]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[6]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[6]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[7]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[7]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[8]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[8]  
#             new_workbook.save(new_file_path)

#             get_new_cell = str(letters[9]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[9]  
#             new_workbook.save(new_file_path)


#             get_new_cell = str(letters[10]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[10]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[11]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[11]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[12]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[12]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[13]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[13]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[14]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[14]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[15]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[15]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[16]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[16]  
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[17]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[17]  
#             new_workbook.save(new_file_path)


#             get_new_cell = str(letters[18]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[18]  
#             new_workbook.save(new_file_path)

            
#             get_new_cell = str(letters[19]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[19]  
#             new_workbook.save(new_file_path)

#             get_new_cell = str(letters[20]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[20]  
#             new_workbook.save(new_file_path)

#             get_new_cell = str(letters[21]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = row[21]  
#             new_workbook.save(new_file_path)


#             get_new_cell = str(letters[23]) + str(1)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = 'Status' 
#             new_workbook.save(new_file_path)
            
#             get_new_cell = str(letters[24]) + str(1)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = 'Reasons' 
#             new_workbook.save(new_file_path)



#             category_reason = None
#             print("category---->",category)
#             print("subcategory---->",subcategory)
#             check_category = models.CategoryDetail.objects.filter(Q(category__iexact = category)| Q(category_french__iexact = category)).count()
#             # print(check_category, 'check_category')
#             if check_category == 0:
#                 get_cell = str(letters[0]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 category_reason = 'Enter Valid Category'
#                 invalid_count += 1
#                 category_id = None
#             else:
#                 category_id = models.CategoryDetail.objects.get(Q(category__iexact = category)| Q(category_french__iexact = category)).id
                
#             print(category_id, 'category_id')
            
#             sub_category_reason = None
#             check_subcategory = models.SubCategoryDetail.objects.filter(Q(subcategory__iexact =subcategory) | Q(subcategory_french__iexact = subcategory)).count()
#             # print(check_subcategory, 'check_subcategory')
#             if check_subcategory == 1:
#                 check_category_subcategory = models.SubCategoryDetail.objects.annotate(
#                     category_clean=Trim('category__category'),
#                     category_fr_clean=Trim('category__category_french'),
#                     subcategory_clean=Trim('subcategory'),
#                     subcategory_fr_clean=Trim('subcategory_french'),
#                 ).filter(
#                     (Q(category_clean__iexact=category) | Q(category_fr_clean__iexact=category)) &
#                     (Q(subcategory_clean__iexact=subcategory) | Q(subcategory_fr_clean__iexact=subcategory))
#                 ).count()                
                
#                 if check_category_subcategory == 0:
#                     get_cell = str(letters[1]) + str(row_index)
#                     cell_bg = new_sheet[get_cell]
#                     cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                     new_workbook.save(new_file_path)
#                     sub_category_reason = 'This Subcategory not associate with this category'
#                     invalid_count += 1
#             else:
#                 get_cell = str(letters[1]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 sub_category_reason = 'Enter Valid Subcategory'
#                 invalid_count += 1
            
                        
#             unit_of_measure_reason = None
#             if unit_of_measure not in ['kg', 'pcs', 'liters', 'meters', 'tons', 'carton', 'douzaine', "1/2douzaine"]:
#                 get_cell = str(letters[2]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 unit_of_measure_reason = 'Please select one value from the following options: kg, pcs, liters, meters, tons, carton, douzaine, or 1/2 douzaine.'
#                 invalid_count += 1
            


#             shipping_via_reason = None
#             if shipping_via.lower() not in ['By Air', 'by air', 'By Ship', 'by ship', 'Both', 'both']:
#                 get_cell = str(letters[3]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 shipping_via_reason = 'Please select one value from the following options: By Air, By Ship, or Both.'
#                 invalid_count += 1


            

#             country_of_origin_reason = None
#             check_country_of_origin = models.Country.objects.filter(country_name__iexact = country_of_origin).count()
#             # print(check_category, 'check_category')
#             if check_country_of_origin == 0:
#                 get_cell = str(letters[4]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 country_of_origin_reason = 'Enter Valid country of origin'
#                 invalid_count += 1


#             available_country_reason = None
#             list_not_list_country = []

#             available_country = [c.strip() for c in available_country if c.strip()]

#             has_all = any(c.lower() == 'all' for c in available_country)

#             if has_all:
#                 get_new_cell = str(letters[5]) + str(row_index)
#                 cell_new_bg = new_sheet[get_new_cell]
#                 cell_new_bg.value = 'All'
#             else:
#                 for country in available_country:
#                     check_country = models.ProductCountry.objects.filter(Q(name__iexact=country) | Q(name_french__iexact=country)).exists()
#                     if not check_country:
#                         print(country, 'country')
#                         list_not_list_country.append(country)

#                 if list_not_list_country:
#                     get_cell = str(letters[5]) + str(row_index)
#                     cell_bg = new_sheet[get_cell]
#                     cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                     available_country_reason = f'{list_not_list_country} country not mention in system'
#                     invalid_count += 1

#             for tag in tags:
#                 check_tag = models.ProductTag.objects.filter(category_id =category_id, tag = tag ).exists()
#                 if check_tag == 0:
#                     check_tag = models.ProductTag.objects.create(
#                         category_id =category_id, 
#                         tag = tag 
#                     ).save()

#             price_reason = None
#             price_str = str(price).strip()

#             get_cell = str(letters[9]) + str(row_index)
#             cell_bg = new_sheet[get_cell]

#             if price_str.startswith("="):
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 price_reason = 'Formula not allowed. Enter numeric value'
#                 invalid_count += 1

#             else:
#                 try:
#                     # Remove commas and convert
#                     price_value = float(price_str.replace(",", ""))

#                     if price_value < 0:
#                         cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                         price_reason = 'Price cannot be negative'
#                         invalid_count += 1

#                     else:
#                         # Round if needed
#                         price_value = round(price_value)

#                         new_sheet[get_cell].value = price_value
#                         new_workbook.save(new_file_path)

#                 except ValueError:
#                     cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                     price_reason = 'Enter numeric value only'
#                     invalid_count += 1


#             final_price_reason = None
#             final_price_str = str(final_price).strip()

#             get_cell = str(letters[10]) + str(row_index)
#             cell_bg = new_sheet[get_cell]

#             if final_price_str.startswith("="):
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 final_price_reason = 'Formula not allowed. Enter numeric value'
#                 invalid_count += 1

#             else:
#                 try:
#                     # Convert safely
#                     final_price_value = float(final_price_str.replace(",", ""))

#                     if final_price_value < 0:
#                         cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                         final_price_reason = 'Price cannot be negative'
#                         invalid_count += 1

#                     else:
#                         final_price_value = round(final_price_value)

#                         new_sheet[get_cell].value = final_price_value
#                         new_workbook.save(new_file_path)

#                 except ValueError:
#                     cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                     final_price_reason = 'Enter numeric value only'
#                     invalid_count += 1

#             # min_order_quantity_reason = None
#             # if int(min_order_quantity) < 1:
#             #     get_cell = str(letters[10]) + str(row_index)
#             #     cell_bg = new_sheet[get_cell]
#             #     cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#             #     min_order_quantity_reason = 'Min order qunatity not less than 0'
#             #     invalid_count += 1

#             min_order_quantity_reason = None
#             min_order_quantity_str = str(min_order_quantity).strip()

#             get_cell = str(letters[11]) + str(row_index)
#             cell_bg = new_sheet[get_cell]

#             if min_order_quantity_str.startswith("="):
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 min_order_quantity_reason = 'Formula not allowed in Min order quantity. Enter numeric value'
#                 invalid_count += 1

#             else:
#                 try:
#                     # Convert safely (also handles commas)
#                     min_qty_value = int(float(min_order_quantity_str.replace(",", "")))

#                     if min_qty_value < 1:
#                         cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                         min_order_quantity_reason = 'Min order quantity must be at least 1'
#                         invalid_count += 1

#                     else:
#                         new_sheet[get_cell].value = min_qty_value
#                         new_workbook.save(new_file_path)

#                 except ValueError:
#                     cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                     min_order_quantity_reason = 'Enter numeric value only'
#                     invalid_count += 1

             
#             vendor_reason = None
#             check_vendor = models.VendorDetail.objects.filter(email__iexact = vendor).count()
#             # print(check_category, 'check_category')
#             if check_vendor == 0:
#                 get_cell = str(letters[16]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 vendor_reason = 'Enter valid seller email'
#                 invalid_count += 1

#             length_reason = None
#             try:
#                 length_value = float(length)

#                 if length_value < 0:
#                     length_reason = 'Value cannot be negative'
#                 elif length_value == 0:
#                     length_reason = 'Value must be greater than 0'

#             except ValueError:
#                 length_reason = 'Enter numeric values only'

#             if length_reason:
#                 get_cell = str(letters[12]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1

            
#             width_reason = None
#             try:
#                 width_value = float(width)

#                 if width_value < 0:
#                     width_reason = 'Value cannot be negative'
#                 elif width_value == 0:
#                     width_reason = 'Value must be greater than 0'

#             except ValueError:
#                 width_reason = 'Enter numeric values only'

#             if width_reason:
#                 get_cell = str(letters[13]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1
            

#             height_reason = None
#             try:
#                 height_value = float(height)

#                 if height_value < 0:
#                     height_reason = 'Value cannot be negative'
#                 elif height_value == 0:
#                     height_reason = 'Value must be greater than 0'

#             except ValueError:
#                 height_reason = 'Enter numeric values only'

#             if height_reason:
#                 get_cell = str(letters[14]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1

#             weight_reason = None
#             if shipping_via.lower() == "by ship":
#                 try:
#                     weight_value = float(weight)

#                     if weight_value < 0:
#                         weight_reason = 'Value cannot be negative'
#                     elif weight_value == 0:
#                         weight_reason = 'Value must be greater than 0'

#                 except ValueError:
#                     weight_reason = 'Enter numeric values only'

#             if weight_reason:
#                 get_cell = str(letters[15]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1

#             reuser_reason = None
#             if reuser is None or str(reuser).strip() == "":
#                 reuser_reason = 'This field cannot be empty'

#             if reuser_reason:
#                 get_cell = str(letters[17]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1


#             # Refpro validation
#             refpro_reason = None
#             if refpro is None or str(refpro).strip() == "":
#                 refpro_reason = 'This field cannot be empty'

#             if refpro_reason:
#                 get_cell = str(letters[18]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1

#             product_type_reason = None
#             check_product_type = models.ProductType.objects.filter(product_type = product_type).count()
#             if check_product_type == 0:
#                 get_cell = str(letters[19]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 category_reason = 'Enter Valid Product Type'
#                 invalid_count += 1

#             product_packaging_reason = None
#             check_product_packaging = models.ProductPackagingBy.objects.filter(product_packaging = product_packaging).count()
#             if check_product_packaging == 0:
#                 get_cell = str(letters[20]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00",fill_type = "solid")
#                 new_workbook.save(new_file_path)
#                 category_reason = 'Enter Valid Product Packaging By'
#                 invalid_count += 1

#             product_packaging_value_reason = None

#             if isinstance(product_packaging_value, float):
#                 product_packaging_value_reason = 'Enter integer values only'

#             elif not str(product_packaging_value).isdigit():
#                 product_packaging_value_reason = 'Enter integer values only'

#             else:
#                 product_packaging_value_value = int(product_packaging_value)

#                 if product_packaging_value_value < 0:
#                     product_packaging_value_reason = 'Value cannot be negative'
#                 elif product_packaging_value_value == 0:
#                     product_packaging_value_reason = 'Value must be greater than 0'


#             if product_packaging_value_reason:
#                 get_cell = str(letters[21]) + str(row_index)
#                 cell_bg = new_sheet[get_cell]
#                 cell_bg.fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
#                 new_workbook.save(new_file_path)
#                 invalid_count += 1
                        
#             list_reason = []
#             if category_reason != None:
#                 list_reason.append(category_reason)

#             if sub_category_reason != None:
#                 list_reason.append(sub_category_reason)            
            
#             if unit_of_measure_reason != None:
#                 list_reason.append(unit_of_measure_reason)            
            
#             if shipping_via_reason != None:
#                 list_reason.append(shipping_via_reason)
            
#             if country_of_origin_reason != None:
#                 list_reason.append(country_of_origin_reason)
            
#             if available_country_reason != None:
#                 list_reason.append(available_country_reason)

#             if price_reason != None:
#                 list_reason.append(price_reason)
    
#             if final_price_reason != None:
#                 list_reason.append(final_price_reason)
            
#             if min_order_quantity_reason != None:
#                 list_reason.append(min_order_quantity_reason)
            
#             if vendor_reason != None:
#                 list_reason.append(vendor_reason)
            
#             if length_reason != None:
#                 list_reason.append(length_reason)
    
#             if width_reason != None:
#                 list_reason.append(width_reason)
            
#             if height_reason != None:
#                 list_reason.append(height_reason)
            
#             if weight_reason != None:
#                 list_reason.append(weight_reason)    
            
#             if product_type_reason != None:
#                 list_reason.append(product_type_reason)    

#             if product_packaging_reason != None:
#                 list_reason.append(product_packaging_reason)    
            
#             if product_packaging_value_reason != None:
#                 list_reason.append(product_packaging_value_reason)    
    
#             if reuser_reason != None:
#                 list_reason.append(reuser_reason)    
    
#             if refpro_reason != None:
#                 list_reason.append(refpro_reason)    
    


#             # final_reason = ', '.join(map(str, list_reason)) 

#             final_reason = ', '.join(f"'{item}'" for item in list_reason)


#             # print(final_reason, 'fdinal reason check ')
#             if final_reason == '':
#                 row_status = 'Valid'
#                 start_color="3d7d13" 
#                 end_color="3d7d13"
#             else:
#                 row_status = 'Invalid'
#                 start_color="e39830"
#                 end_color="e39830"


#             get_new_cell = str(letters[23]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = str(row_status)
#             cell_new_bg.fill = PatternFill(start_color=start_color, end_color=end_color,fill_type = "solid")
#             new_workbook.save(new_file_path)


#             get_new_cell = str(letters[24]) + str(row_index)
#             cell_new_bg = new_sheet[get_new_cell]
#             new_sheet[get_new_cell].value = str(final_reason)  
#             new_workbook.save(new_file_path)

#         if invalid_count == 0:
#             flag = 'Valid'
#         else:
#             flag = 'Invalid'
#         # link = SITE_MEDIA_BASE_URL + new_filename
#         link = SITE_MEDIA_BASE_URL + new_filename
#         response_data = {
#             "statuscode":200,
#             "status":"Success",
#             'message':'File Upload successulfully.',
#             "invalid_count":invalid_count,
#             "flag":flag,
#             "link":link
#         }
#         json_data = JSONRenderer().render(response_data)
#         return HttpResponse(json_data, content_type= 'application/json')



# @csrf_exempt
# def bulk_upload_submit(request):
#     if (request.method == "POST"):

#         python_data = JSONParser().parse(io.BytesIO(request.body))

#         # flag = python_data.get('flag')
#         link = python_data.get('link')

        now = datetime.now()
#         current_time = now.strftime("%Y-%m-%d, %H:%M:%S")
        
#         letters = ['A','B','C','D','E','F','G','H','I','J','K','L','M','N','O','P','Q','R','S','T','U','V','W','X','Y','Z',\
#                 'AA','AB','AC','AD','AE','AF','AG','AH','AI','AJ','AK','AL','AM','AN','AO','AP','AQ','AR','AS','AT','AU','AV','AW','AX','AY','AZ']
            
        
        
#         fs = FileSystemStorage()
#         file_path = fs.path(link)  
#         workbook = load_workbook(file_path)
#         sheet = workbook.active
#         invalid_count = 0
#         for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
#             if row_index == 1:
#                 continue

                                    
#             category = 	(row[0]).strip()
#             subcategory = (row[1]).strip()
#             unit_of_measure = (row[2]).lower()
#             shipping_via = row[3]
#             country_of_origin = (row[4]).strip()
#             available_country = [v.strip() for v in row[5].split(",")]
#             tags = [t.strip() for t in row[6].split(",")]
#             product_name = 	row[7]
#             description = row[8]
#             price = row[9]            
#             final_price = row[10]
#             min_order_quantity = row[11]
#             length = row[12]
#             width = row[13]
#             height = row[14]
#             weight = row[15]
#             vendor = row[16]
#             reuser =row[17]
#             refpro =row[18]
#             product_type =row[19]
#             product_packaging =row[20]
#             product_packaging_value =row[21]


#             digits = '123456789' 
#             random_number = ""
#             for i in range(3) :
#                 random_number += digits[math.floor(random.random() * 9)]



#             category_name = models.CategoryDetail.objects.filter(Q(category__iexact = category)| Q(category_french__iexact = category)).values_list('category', flat=True)[0][:3].upper()
#             subcategory_name = models.SubCategoryDetail.objects.filter(Q(subcategory__iexact = subcategory)| Q(subcategory_french__iexact = subcategory)).values_list('subcategory', flat=True)[0][:3].upper()
#             product_name_data = (product_name)[:3].upper()
#             product_code =  category_name+'_'+subcategory_name+ '_'+ product_name_data + '_' + random_number

#             category_id = models.CategoryDetail.objects.get(Q(category__iexact = category)| Q(category_french__iexact = category)).id
#             subcategory_id = models.SubCategoryDetail.objects.get(Q(subcategory__iexact = subcategory)| Q(subcategory_french__iexact = subcategory)).id
#             product_type_id = models.ProductType.objects.get(product_type__iexact = product_type).id
#             product_packaging_id = models.ProductPackagingBy.objects.get(product_packaging__iexact = product_packaging).id
            
#             country_of_origin_id = models.Country.objects.get(country_name = country_of_origin).id
#             vendor_id = models.VendorDetail.objects.get(email = vendor).id

#             list_available_country = []
#             for available in available_country:
#                 available_id = models.ProductCountry.objects.get(Q(name__iexact=available) | Q(name_french__iexact=available)).id
#                 list_available_country.append(available_id)

#             list_tags = []
#             for tag in tags:
#                 tag_id = models.ProductTag.objects.get(category =category_id,  tag__exact=tag).id
#                 list_tags.append(tag_id)
            
#             shipping_via = ' '.join(word.capitalize() for word in shipping_via.split())
#             print(shipping_via, 'shipping_via')
#             product = models.ProductDetail.objects.create(
#                 product_name = product_name,
#                 product_name_french = product_name,
#                 product_code = product_code,
#                 vendor_id = vendor_id,
#                 category_id = category_id,
#                 subcategory_id = subcategory_id,
#                 description = description,
#                 description_french = description,
#                 unit_of_measure = unit_of_measure,
#                 length = length,
#                 height = height,
#                 width = width,
#                 weight = weight,
#                 country_of_origin_id = country_of_origin_id,
#                 carton_length = length,
#                 carton_width = width,
#                 carton_height = height,
#                 carton_weight = weight,
#                 product_verification = 'Approved',
#                 min_order_quantity = min_order_quantity,
#                 price = price,
#                 discount = 0,
#                 final_price = final_price,
#                 status = 'bulk',
#                 # status = 'Active',
#                 product_added_from = 'bulk',
#                 refpro = refpro,
#                 reuser = reuser,
#                 product_type_id = product_type_id,
#                 product_packaging_id = product_packaging_id,
#                 product_packaging_value = product_packaging_value,
#                 shipping_via = shipping_via,
#             )
#             product.save()
#             try: 
#                 product.available_country.set(list_available_country)
#             except:
#                 product.available_country.clear()

#             try: 
#                 product.tag.set(list_tags)
#             except:
#                 product.tag.clear()

#             product_id = product.id 
#             create_model = models.ProductModel.objects.create(
#                 product_id = product_id,
#                 model_name = product_name,
#                 model_name_french = product_name,
#                 # model_image = model_image,
#                 status = 'Active'
#             )
#             create_model.save()
#             list_price = []
            
#             create_variant = models.ProductModelVariant.objects.create(
#                 product_id = product_id,
#                 model_id = create_model.id,
#                 name = product_name,
#                 name_french = product_name,
#                 # image = variant_image,
#                 price = final_price,
#                 variant_verification = 'Approved',
#                 status = 'Active'

#             )
#             create_variant.save()
#             variant_id = create_variant.id
         
#             price = models.VendorProductPrice.objects.create(
#                 product_id = product_id,
#                 model_id = create_model.id,
#                 vendor_id = vendor_id,
#                 variant_id = variant_id,
#                 price = price,
#                 # quantity = quantity,
#                 status = 'Active'
#             ).save()

#             smallest_price = final_price
#             product_update = models.ProductDetail.objects.get(id = product_id)
#             product_update.price = smallest_price
#             product_update.save()
            
#         response_data = {
#             "statuscode":200,
#             "status":"Success",
#             'message':'Data submitted successfully.',
#         }
#         json_data = JSONRenderer().render(response_data)
#         return HttpResponse(json_data, content_type= 'application/json')

############## S3 File Store start here ##############
#####          DO NOT DELETE THIS CODE           #####
######################################################

from openpyxl import Workbook

@csrf_exempt
def bulk_upload(request):
    if request.method != "POST":
        return HttpResponse(status=405)


    python_data = {}
    for i, j in request.FILES.items():
        python_data[i] = j
    for i, j in request.POST.items():
        python_data[i] = j

    excel_file = python_data.get('excel_file')
    flag = python_data.get('flag')

    letters = ['A','B','C','D','E','F','G','H','I','J','K','L','M','N','O','P','Q','R','S','T','U','V','W','X','Y','Z',
               'AA','AB','AC','AD','AE','AF','AG','AH','AI','AJ','AK','AL','AM','AN','AO','AP','AQ','AR','AS','AT','AU','AV','AW','AX','AY','AZ',
               'BA','BB','BC','BD','BE','BF','BG','BH','BI','BJ','BK','BL','BM','BN','BO','BP','BQ','BR','BS','BT','BU','BV','BW','BX','BY','BZ']

    # -------- SAVE INPUT FILE TO S3 -------- #
    if fs.exists('product_import.xlsx'):
        fs.delete('product_import.xlsx')

    filename = fs.save('product_import.xlsx', excel_file)

    with fs.open(filename, 'rb') as f:
        workbook = load_workbook(f)

    sheet = workbook.active
    invalid_count = 0
    invalid_rows = []
    new_workbook = Workbook()
    new_sheet = new_workbook.active

    last_category = ""
    last_subcategory = ""
    last_unit_of_measure = "pcs"
    last_shipping_via = "By Air"
    last_country_of_origin = "China"
    last_available_country_raw = "all"
    last_vendor = ""
    last_reuser = ""
    last_refpro = ""
    last_product_type = "Normal"
    last_product_packaging = "Carton"
    last_product_packaging_value = "1"

    for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):

        if row_index == 1:
            for col_index in range(len(row)):
                new_sheet[f"{letters[col_index]}1"] = row[col_index]

            # Add your extra headers
            new_sheet[f"{letters[23]}1"] = "Status"
            new_sheet[f"{letters[24]}1"] = "Reasons"
            continue

        if not row or not any(cell is not None and str(cell).strip() != '' for cell in row):
            continue

        # Check if row has at least category or product_name
        raw_cat = str(row[0]).strip() if (len(row) > 0 and row[0] is not None) else ""
        raw_pname = str(row[7]).strip() if (len(row) > 7 and row[7] is not None) else ""
        if not raw_cat and not raw_pname and not last_category:
            continue

        # -------- READ VALUES WITH FALLBACKS -------- #
        category = raw_cat if raw_cat else last_category
        if category:
            last_category = category

        raw_sub = str(row[1]).strip() if (len(row) > 1 and row[1] is not None) else ""
        subcategory = raw_sub if raw_sub else last_subcategory
        if subcategory:
            last_subcategory = subcategory
        unit_of_measure = str(row[2]).lower()
        shipping_via = row[3]
        country_of_origin = str(row[4]).strip()
        available_country = [v.strip() for v in str(row[5]).split(",")]
        tags = [t.strip() for t in str(row[6]).split(",")]

        product_name = row[7]
        description = row[8]
        price = row[9]
        final_price = row[10]
        min_order_quantity = row[11]

        length = row[12]
        width = row[13]
        height = row[14]
        weight = row[15]
        vendor = row[16]
        reuser = row[17]
        refpro = row[18]
        product_type = row[19]
        product_packaging = row[20]
        product_packaging_value = row[21]

        # -------- COPY ROW -------- #
        for col_index in range(len(row)):
            new_sheet[f"{letters[col_index]}{row_index}"] = row[col_index]

        list_reason = []

        # -------- CATEGORY -------- #
        category_id = None
        if not models.CategoryDetail.objects.filter(
            Q(category__iexact=category) | Q(category_french__iexact=category)
        ).exists():
            new_sheet[f"{letters[0]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Enter Valid Category")
            invalid_count += 1
        else:
            category_id = models.CategoryDetail.objects.filter(
                Q(category__iexact=category) | Q(category_french__iexact=category)
            ).first().id

        # -------- SUBCATEGORY -------- #
        if not models.SubCategoryDetail.objects.filter(
            Q(subcategory__iexact=subcategory) | Q(subcategory_french__iexact=subcategory)
        ).exists():
            new_sheet[f"{letters[1]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Enter Valid Subcategory")
            invalid_count += 1

        # -------- UNIT -------- #
        if unit_of_measure not in ['kg','pcs','liters','meters','tons','carton','douzaine','1/2douzaine']:
            new_sheet[f"{letters[2]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid unit")
            invalid_count += 1

        # -------- SHIPPING -------- #
        if shipping_via not in ['By Air','by air','By Ship','by ship','Both','both']:
            new_sheet[f"{letters[3]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Please select one value from the following options: By Air, By Ship, or Both.")
            invalid_count += 1

        # -------- COUNTRY -------- #
        if not models.Country.objects.filter(country_name__iexact=country_of_origin).exists():
            new_sheet[f"{letters[4]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid country")
            invalid_count += 1

        # -------- AVAILABLE COUNTRY -------- #
#         for country in available_country:
#             if country.lower() != 'all':
#                 if not models.ProductCountry.objects.filter(name__iexact=country).exists():
#                     new_sheet[f"{letters[5]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
#                     list_reason.append(f"{country} not found")
#                     invalid_count += 1

        available_country = [c.strip() for c in available_country if c.strip()]

        # If 'all' exists, keep only 'All'
        if any(country.lower() == 'all' for country in available_country):
            available_country = ['All']

        for country in available_country:
            if country.lower() != 'all':
                if not models.ProductCountry.objects.filter(
                    name__iexact=country
                ).exists():

                    new_sheet[f"{letters[5]}{row_index}"].fill = PatternFill(
                        fill_type="solid",
                        start_color="FFFF00"
                    )

                    list_reason.append(f"{country} not found")
                    invalid_count += 1




        # -------- PRICE -------- #
        try:
            price_val = float(str(price).replace(",", ""))
            if price_val < 0:
                raise Exception()
            new_sheet[f"{letters[9]}{row_index}"] = round(price_val)
        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            new_sheet[f"{letters[9]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid price")
            invalid_count += 1

        # -------- FINAL PRICE -------- #
        try:
            val = float(str(final_price).replace(",", ""))
            if val < 0:
                raise Exception()
            new_sheet[f"{letters[10]}{row_index}"] = round(val)
        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            new_sheet[f"{letters[10]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid final price")
            invalid_count += 1

        # -------- MIN QTY -------- #
        try:
            val = int(float(str(min_order_quantity)))
            if val < 1:
                raise Exception()
            new_sheet[f"{letters[11]}{row_index}"] = val
        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            new_sheet[f"{letters[11]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid min qty")
            invalid_count += 1

        # -------- DIMENSIONS -------- #
        for idx, val in [(12,length),(13,width),(14,height)]:
            try:
                v = float(val)
                if v <= 0:
                    raise Exception()
            except Exception as e:
                logger.exception("Unhandled exception: %s", e)
                new_sheet[f"{letters[idx]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
                list_reason.append("Invalid dimension")
                invalid_count += 1

        if weight is None or str(weight).strip().lower() in ['null', '', '-']:
            # weight = 0
            new_sheet[f"{letters[15]}{row_index}"] =  0
        # -------- VENDOR -------- #
        if not models.VendorDetail.objects.filter(email__iexact=vendor).exists():
            new_sheet[f"{letters[16]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid vendor")
            invalid_count += 1

        # -------- REQUIRED FIELDS -------- #
        if not reuser:
            new_sheet[f"{letters[17]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Reuser empty")
            invalid_count += 1

        if not refpro:
            new_sheet[f"{letters[18]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Refpro empty")
            invalid_count += 1

        # -------- PRODUCT TYPE -------- #
        if not models.ProductType.objects.filter(product_type=product_type).exists():
            new_sheet[f"{letters[19]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid product type")
            invalid_count += 1

        # -------- PACKAGING -------- #
        if not models.ProductPackagingBy.objects.filter(product_packaging=product_packaging).exists():
            new_sheet[f"{letters[20]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid packaging")
            invalid_count += 1

        # -------- PACKAGING VALUE -------- #
        if not str(product_packaging_value).isdigit() or int(product_packaging_value) <= 0:
            new_sheet[f"{letters[21]}{row_index}"].fill = PatternFill(fill_type="solid", start_color="FFFF00")
            list_reason.append("Invalid packaging value")
            invalid_count += 1

        # -------- STATUS -------- #
        status = "Valid" if not list_reason else "Invalid"
        if list_reason:
            invalid_rows.append({
                "row": row_index,
                "product_name": str(product_name).strip() if product_name is not None else "",
                "reasons": list_reason,
            })
        color = "3d7d13" if status == "Valid" else "e39830"

        new_sheet[f"{letters[23]}{row_index}"] = status
        new_sheet[f"{letters[23]}{row_index}"].fill = PatternFill(fill_type="solid", start_color=color)

        # new_sheet[f"{letters[24]}{row_index}"] = ", ".join(list_reason)
        new_sheet[f"{letters[24]}{row_index}"] = ', '.join(f"'{item}'" for item in list_reason)

    # -------- SAVE OUTPUT TO S3 -------- #
    output = BytesIO()
    new_workbook.save(output)
    output.seek(0)

    new_filename = "product_import_data.xlsx"

    if fs.exists(new_filename):
        fs.delete(new_filename)

    fs.save(new_filename, output)

    link = SITE_MEDIA_BASE_URL + new_filename
    print(link, 'link')

    response_data = {
        "statuscode": 200,
        "status": "Success",
        "message": "File processed successfully",
        "invalid_count": invalid_count,
        "flag": "Valid" if invalid_count == 0 else "Invalid",
        "link": link,
        "reasons": invalid_rows,
    }

    return HttpResponse(JSONRenderer().render(response_data), content_type='application/json')


@csrf_exempt
def bulk_upload_submit(request):
    if request.method != "POST":
        return HttpResponse(status=405)

    try:
        python_data = JSONParser().parse(io.BytesIO(request.body))
        link = python_data.get('link')

        if not link:
            return HttpResponse(
                JSONRenderer().render({"status": "Error", "message": "File link required"}),
                content_type='application/json'
            )

        link_str = str(link).strip()
        if link_str.startswith('http://') or link_str.startswith('https://'):
            pass
        else:
            link_str = SITE_MEDIA_BASE_URL + link_str

        # -------- READ FILE FROM S3 -------- #
        filename = os.path.basename(link_str)

        with fs.open(filename, 'rb') as f:
            workbook = load_workbook(f)

        sheet = workbook.active

        created_count = 0
        skipped_rows = []
        last_category_obj = None
        last_subcategory_obj = None
        last_vendor_obj = None
        last_country_obj = None
        last_product_type_obj = None
        last_packaging_obj = None
        last_unit_of_measure = "pcs"
        last_shipping_via = "By Air"
        last_available_countries_list = []
        last_reuser = ""
        last_refpro = ""
        last_product_obj = None
        last_model_obj = None

        def safe_str(val, default=""):
            if val is None:
                return default
            return str(val).strip()

        def safe_float(val, default=0.0):
            if val is None:
                return default
            try:
                cleaned = re.sub(r'\s+', '', str(val)).replace(',', '')
                return float(cleaned) if cleaned != '' else default
            except (ValueError, TypeError):
                return default

        def safe_int(val, default=0):
            if val is None:
                return default
            try:
                cleaned = re.sub(r'\s+', '', str(val)).replace(',', '')
                return int(float(cleaned)) if cleaned != '' else default
            except (ValueError, TypeError):
                return default

        import_currency = str(python_data.get('currency') or 'XOF').strip().upper()
        if import_currency in ('CFA', 'FCFA'):
            import_currency = 'XOF'
        conversion_rate = 1.0
        if import_currency != 'USD':
            curr_obj = models.CurrencyConverter.objects.filter(currency_code=import_currency).first()
            if curr_obj and curr_obj.system_rate and float(curr_obj.system_rate) > 0:
                conversion_rate = float(curr_obj.system_rate)
            elif import_currency == 'XOF':
                conversion_rate = 589.0

        def to_usd(amount_val):
            if conversion_rate > 0 and import_currency != 'USD':
                return round(float(amount_val) / conversion_rate, 8)
            return round(float(amount_val), 8)

        def get_val(r, idx, default=None):
            if len(r) > idx and r[idx] is not None:
                return r[idx]
            return default

        # -------- LOOP THROUGH EXCEL -------- #
        for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):

            if row_index == 1:
                continue  # skip header

            if not row or not any(cell is not None and str(cell).strip() != "" for cell in row):
                continue

            # Safe data extraction
            category = safe_str(get_val(row, 0))
            subcategory = safe_str(get_val(row, 1))
            unit_of_measure = safe_str(get_val(row, 2), "pcs").lower()
            shipping_via = safe_str(get_val(row, 3), "By Air").title()
            country_of_origin = safe_str(get_val(row, 4))

            raw_avail = safe_str(get_val(row, 5))
            available_country = [v.strip() for v in raw_avail.split(",") if v.strip()]
            raw_tags = safe_str(get_val(row, 6))
            tags = [t.strip() for t in raw_tags.split(",") if t.strip()]

            product_name = safe_str(get_val(row, 7))
            description = safe_str(get_val(row, 8))

            cfa_price = safe_float(get_val(row, 9), 0.0)
            cfa_final_price = safe_float(get_val(row, 10), cfa_price)
            price = to_usd(cfa_price)
            final_price = to_usd(cfa_final_price)
            min_order_quantity = safe_int(get_val(row, 11), 1)
            if min_order_quantity < 1:
                min_order_quantity = 1

            length = safe_float(get_val(row, 12), 0.0)
            width = safe_float(get_val(row, 13), 0.0)
            height = safe_float(get_val(row, 14), 0.0)
            weight = safe_float(get_val(row, 15), 0.0)

            vendor = safe_str(get_val(row, 16))
            reuser = safe_str(get_val(row, 17))
            refpro = safe_str(get_val(row, 18))

            product_type = safe_str(get_val(row, 19))
            product_packaging = safe_str(get_val(row, 20))
            product_packaging_value = safe_int(get_val(row, 21), 0)

            # Skip if row has neither category nor product_name
            if not category and not product_name:
                continue

            try:
                # -------- FETCH DATABASE OBJECTS WITH FALLBACKS -------- #
                category_obj = None
                if category:
                    category_obj = models.CategoryDetail.objects.filter(
                        Q(category__iexact=category) | Q(category_french__iexact=category)
                    ).first()
                if not category_obj and last_category_obj:
                    category_obj = last_category_obj

                subcategory_obj = None
                if subcategory:
                    if category_obj:
                        subcategory_obj = models.SubCategoryDetail.objects.filter(
                            category=category_obj
                        ).filter(
                            Q(subcategory__iexact=subcategory) | Q(subcategory_french__iexact=subcategory)
                        ).first()

                    if not subcategory_obj:
                        subcategory_obj = models.SubCategoryDetail.objects.filter(
                            Q(subcategory__iexact=subcategory) | Q(subcategory_french__iexact=subcategory)
                        ).first()

                if not subcategory_obj and last_subcategory_obj:
                    subcategory_obj = last_subcategory_obj

                if not category_obj and subcategory_obj:
                    category_obj = subcategory_obj.category

                if category_obj:
                    last_category_obj = category_obj
                if subcategory_obj:
                    last_subcategory_obj = subcategory_obj

                if not category_obj or not subcategory_obj:
                    skipped_rows.append({
                        "row": row_index,
                        "product_name": product_name,
                        "reason": f"Category '{category}' or Subcategory '{subcategory}' not found in database"
                    })
                    continue

                # Fetch vendor
                vendor_obj = None
                if vendor:
                    vendor_obj = models.VendorDetail.objects.filter(
                        Q(email__iexact=vendor) | Q(vendor_name__iexact=vendor)
                    ).first()

                if not vendor_obj and last_vendor_obj:
                    vendor_obj = last_vendor_obj

                if not vendor_obj:
                    vendor_obj = models.VendorDetail.objects.first()
                if vendor_obj:
                    last_vendor_obj = vendor_obj

                # Fetch ProductType
                product_type_obj = None
                if product_type:
                    product_type_obj = models.ProductType.objects.filter(
                        product_type__iexact=product_type
                    ).first()
                if not product_type_obj and last_product_type_obj:
                    product_type_obj = last_product_type_obj
                if not product_type_obj:
                    product_type_obj = models.ProductType.objects.filter(
                        product_type__iexact='Normal'
                    ).first() or models.ProductType.objects.first()
                if product_type_obj:
                    last_product_type_obj = product_type_obj

                # Fetch Packaging
                packaging_obj = None
                if product_packaging:
                    packaging_obj = models.ProductPackagingBy.objects.filter(
                        product_packaging__iexact=product_packaging
                    ).first()
                if not packaging_obj and last_packaging_obj:
                    packaging_obj = last_packaging_obj
                if not packaging_obj:
                    packaging_obj = models.ProductPackagingBy.objects.filter(
                        product_packaging__iexact='Carton'
                    ).first() or models.ProductPackagingBy.objects.first()
                if packaging_obj:
                    last_packaging_obj = packaging_obj

                # Fetch Country
                country_obj = None
                if country_of_origin:
                    country_obj = models.Country.objects.filter(
                        country_name__iexact=country_of_origin
                    ).first()
                if not country_obj and last_country_obj:
                    country_obj = last_country_obj
                if not country_obj:
                    country_obj = models.Country.objects.filter(id=2).first() or models.Country.objects.first()
                if country_obj:
                    last_country_obj = country_obj

                # Fallback for unit of measure & shipping via
                if not unit_of_measure and last_unit_of_measure:
                    unit_of_measure = last_unit_of_measure
                else:
                    last_unit_of_measure = unit_of_measure or "pcs"

                if shipping_via in ['By Air', 'By Ship', 'Both']:
                    last_shipping_via = shipping_via
                elif last_shipping_via in ['By Air', 'By Ship', 'Both']:
                    shipping_via = last_shipping_via
                else:
                    shipping_via = 'By Air'

                if not reuser and last_reuser:
                    reuser = last_reuser
                else:
                    last_reuser = reuser

                if not refpro and last_refpro:
                    refpro = last_refpro
                else:
                    last_refpro = refpro

                # -------- GENERATE PRODUCT CODE -------- #
                random_number = str(random.randint(1000, 9999))
                cat_code = (category_obj.category or category_obj.category_french or "CAT")[:3].upper()
                sub_code = (subcategory_obj.subcategory or subcategory_obj.subcategory_french or "SUB")[:3].upper()
                prod_code = (product_name or "PRO")[:3].upper()
                product_code = f"{cat_code}_{sub_code}_{prod_code}_{random_number}"

                # -------- AVAILABLE COUNTRIES -------- #
                list_available_country = []
                if not available_country or any(str(a).strip().lower() == 'all' for a in available_country):
                    list_available_country = list(models.ProductCountry.objects.values_list('id', flat=True))
                else:
                    for available in available_country:
                        c_obj = models.ProductCountry.objects.filter(
                            Q(name__iexact=available) | Q(name_french__iexact=available)
                        ).first()
                        if c_obj:
                            list_available_country.append(c_obj.id)
                    if not list_available_country and last_available_countries_list:
                        list_available_country = last_available_countries_list
                    elif not list_available_country:
                        list_available_country = list(models.ProductCountry.objects.values_list('id', flat=True))
                if list_available_country:
                    last_available_countries_list = list_available_country

                # -------- TAGS -------- #
                list_tags = []
                for tag in tags:
                    tag_obj = models.ProductTag.objects.filter(
                        category=category_obj.id,
                        tag__iexact=tag
                    ).first()
                    if not tag_obj:
                        tag_obj, _ = models.ProductTag.objects.get_or_create(
                            category=category_obj,
                            tag=tag
                        )
                    if tag_obj:
                        list_tags.append(tag_obj.id)

                if shipping_via not in ['By Air', 'By Ship', 'Both']:
                    shipping_via = 'By Air'

                # -------- CREATE PRODUCT -------- #
                product = models.ProductDetail.objects.create(
                    product_name=product_name,
                    product_name_french=product_name,
                    product_code=product_code,
                    vendor_id=vendor_obj.id if vendor_obj else None,
                    category_id=category_obj.id,
                    subcategory_id=subcategory_obj.id,
                    description=description,
                    description_french=description,
                    unit_of_measure=unit_of_measure,
                    length=length,
                    height=height,
                    width=width,
                    weight=weight,
                    country_of_origin_id=country_obj.id if country_obj else 2,
                    carton_length=length,
                    carton_width=width,
                    carton_height=height,
                    carton_weight=weight,
                    product_verification='Approved',
                    min_order_quantity=min_order_quantity,
                    price=price,
                    discount=0,
                    final_price=final_price,
                    status='bulk',
                    product_added_from='bulk',
                    refpro=refpro,
                    reuser=reuser,
                    product_type_id=product_type_obj.id if product_type_obj else None,
                    product_packaging_id=packaging_obj.id if packaging_obj else None,
                    product_packaging_value=product_packaging_value,
                    shipping_via=shipping_via,
                    is_deleted=False,
                )

                # -------- MANY TO MANY -------- #
                if list_available_country:
                    product.available_country.set(list_available_country)

                if list_tags:
                    product.tag.set(list_tags)

                # -------- MODEL -------- #
                model_obj = models.ProductModel.objects.create(
                    product_id=product.id,
                    model_name=product_name,
                    model_name_french=product_name,
                    status='Active',
                )

                # -------- VARIANT -------- #
                variant = models.ProductModelVariant.objects.create(
                    product_id=product.id,
                    model_id=model_obj.id,
                    name=product_name,
                    name_french=product_name,
                    price=final_price,
                    variant_verification='Approved',
                    status='Active',
                )

                # -------- VENDOR PRICE -------- #
                if vendor_obj:
                    models.VendorProductPrice.objects.create(
                        product_id=product.id,
                        model_id=model_obj.id,
                        vendor_id=vendor_obj.id,
                        variant_id=variant.id,
                        price=price,
                        status='Active',
                    )

                # -------- UPDATE FINAL PRICE -------- #
                product.price = final_price
                product.save()

                created_count += 1

            except Exception as row_error:
                print(f"Error importing row {row_index} ({product_name}): {row_error}", flush=True)
                skipped_rows.append({
                    "row": row_index,
                    "product_name": product_name,
                    "reason": str(row_error)
                })
                continue

        response_data = {
            "statuscode": 200,
            "status": "Success",
            "message": f"Data submitted successfully. {created_count} products added.",
            "created_count": created_count,
            "skipped_count": len(skipped_rows),
        }
        if skipped_rows:
            response_data["skipped_rows"] = skipped_rows

        return HttpResponse(
            JSONRenderer().render(response_data),
            content_type='application/json'
        )

    except Exception as e:
        return HttpResponse(
            JSONRenderer().render({
                "status": "Error",
                "message": str(e)
            }),
            content_type='application/json'
        )


############## S3 File Store end here ##############
#####          DO NOT DELETE THIS CODE           #####
######################################################



@csrf_exempt
def update_vector(request):
    if request.method == "POST":
        all_products = models.ProductDetail.objects.all().order_by('id')

        for product in all_products:
            print("product------>",product)
            get_product_image_1 = product.product_image_1
            get_product_image_2 = product.product_image_2
            get_product_image_3 = product.product_image_3
            get_product_image_4 = product.product_image_4
            get_product_image_5 = product.product_image_5
            get_product_image_6 = product.product_image_6
            get_product_image_7 = product.product_image_7
            get_product_image_8 = product.product_image_8

            domain_path = ""


            if get_product_image_1 != None and get_product_image_1 != 'null' and get_product_image_1 != '':
                feat = extract_features_from_url(domain_path+get_product_image_1.url)
                try:
                    if feat.size > 0:
                        product.product_image_1_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass
            
            if get_product_image_2 != None and get_product_image_2 != 'null' and get_product_image_2 != '':
                feat = extract_features_from_url(domain_path+get_product_image_2.url)
                try:
                    if feat.size > 0:
                        product.product_image_2_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass

            if get_product_image_3 != None and get_product_image_3 != 'null' and get_product_image_3 != '':
                feat = extract_features_from_url(domain_path+get_product_image_3.url)
                try:
                    if feat.size > 0:
                        product.product_image_3_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass

            if get_product_image_4 != None and get_product_image_4 != 'null' and get_product_image_4 != '':
                feat = extract_features_from_url(domain_path+get_product_image_4.url)
                try:
                    if feat.size > 0:
                        product.product_image_4_vector = feat.tolist()
                        product.save()
                
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass


            if get_product_image_5 != None and get_product_image_5 != 'null' and get_product_image_5 != '':
                feat = extract_features_from_url(domain_path+get_product_image_5.url)
                try:
                    if feat.size > 0:
                        product.product_image_5_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass

            if get_product_image_6 != None and get_product_image_6 != 'null' and get_product_image_6 != '':
                feat = extract_features_from_url(domain_path+get_product_image_6.url)
                try:
                    if feat.size > 0:
                        product.product_image_6_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass

            if get_product_image_7 != None and get_product_image_7 != 'null' and get_product_image_7 != '':
                feat = extract_features_from_url(domain_path+get_product_image_7.url)
                try:
                    if feat.size > 0:
                        product.product_image_7_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass

            if get_product_image_8 != None and get_product_image_8 != 'null' and get_product_image_8 != '':
                feat = extract_features_from_url(domain_path+get_product_image_8.url)
                try:
                    if feat.size > 0:
                        product.product_image_8_vector = feat.tolist()
                        product.save()
                except Exception as e:
                    logger.exception("Unhandled exception: %s", e)
                    pass

        res={
            'message':'Product Vector Updated for all image'
        }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=200)


@csrf_exempt
def all_bulk_product_list(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))
    
    print("python_data--all_product_list--->", python_data)

    today = timezone.now()

    page_number = int(python_data.get('page_number', 1))
    row_size = int(python_data.get('row_data', 10))
    last_row = row_size * page_number
    first_row = last_row - row_size

    category_name = python_data.get('category_name',None)
    search_key = python_data.get('search_key',None)
    subcategory_name = python_data.get('subcategory_name',None)

    filter_condition = Q()

    if category_name not in [None,'','null']:
        filter_condition &= Q(category__category = category_name)
    if subcategory_name not in [None,'','null']:
        filter_condition &= Q(subcategory__subcategory = subcategory_name)
    filter_condition = _apply_product_added_from_filter(filter_condition, python_data)
    if search_key not in [None,'','null']:
        filter_condition &= Q(product_name__icontains = search_key)|Q(refpro__icontains = search_key)
    
    total_records = models.ProductDetail.objects.filter(filter_condition, status= 'bulk').count()
    print(total_records, 'total_records')
    list_data = []
    all_product = models.ProductDetail.objects.filter(filter_condition, status= 'bulk').order_by('-id')[first_row:last_row]
    for product in all_product:
        product = models.ProductDetail.objects.get(id = product.id)
        price_data = models.ProductModelVariant.objects.filter(product=product).aggregate(
            max_price=Max('price'),
            min_price=Min('price')
        )

        max_price = price_data['max_price']
        min_price = price_data['min_price']
        serializer = ProductDetailSerializer(product).data
        serializer.update({'max_price': max_price, 'min_price':min_price})
        list_data.append(serializer)

    
    res = {
        'data': list_data ,
        'total_records':total_records,
        'current_page':page_number,
        'total_pages': int(np.ceil(total_records/row_size))
        }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def product_verification_update(request):
    json_data = request.body
    stream = io.BytesIO(json_data)
    python_data = JSONParser().parse(stream)
    id = python_data.get('id')

    request_form = models.ProductDetail.objects.get(id = id)
    request_form.product_verification = python_data.get('product_verification', request_form.product_verification)
    request_form.save()

    res = {
        'message':'Product verification update successfully.'        
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)

@csrf_exempt
@admin_token_required
def pending_product_verification_list_admin(request):
    try:
        if request.body:
            python_data = JSONParser().parse(io.BytesIO(request.body))
        else:
            python_data = request.GET.dict()
    except Exception:
        python_data = request.GET.dict() if hasattr(request, 'GET') else {}

    page_number = int(python_data.get('page_number', 1) or 1)
    row_size = int(python_data.get('row_data', 10) or 10)
    last_row = row_size * page_number
    first_row = max(0, last_row - row_size)

    category_name = python_data.get('category_name', None)
    subcategory_name = python_data.get('subcategory_name', None)
    search_key = python_data.get('search_key', None)
    if search_key in [None, '', 'null']:
        search_key = python_data.get('search', None)

    filter_condition = Q(product_verification='Pending', is_deleted=False)

    if category_name not in [None, '', 'null']:
        filter_condition &= Q(category__category=category_name)

    if subcategory_name not in [None, '', 'null']:
        filter_condition &= Q(subcategory__subcategory=subcategory_name)

    filter_condition = _apply_product_added_from_filter(filter_condition, python_data)

    if search_key not in [None, '', 'null']:
        search_words = str(search_key).strip().split()
        search_query = Q()
        for word in search_words:
            search_query &= (
                Q(product_name__unaccent__icontains=word) |
                Q(refpro__unaccent__icontains=word) |
                Q(product_code__unaccent__icontains=word) |
                Q(product_name_french__unaccent__icontains=word)
            )
        filter_condition &= search_query

    total_pending_count = models.ProductDetail.objects.filter(filter_condition).count()
    all_product = models.ProductDetail.objects.filter(
        filter_condition
    ).select_related('category', 'subcategory', 'vendor').order_by('-id')[first_row:last_row]
    serializer = ProductDetailSerializer(all_product, many=True).data

    res = {
        'data': serializer,
        'total_pending_product_count': total_pending_count,
        'total_records': total_pending_count,
        'current_page': page_number,
        'total_pages': int(np.ceil(total_pending_count / row_size)) if (row_size > 0 and total_pending_count > 0) else (1 if total_pending_count > 0 else 0),
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type='application/json', status=200)


@csrf_exempt
@admin_token_required
def yuwi_go_product_list_admin(request):
    try:
        if request.body:
            python_data = JSONParser().parse(io.BytesIO(request.body))
        else:
            python_data = request.GET.dict()
    except Exception:
        python_data = request.GET.dict() if hasattr(request, 'GET') else {}

    page_number = int(python_data.get('page_number', 1) or 1)
    row_size = int(python_data.get('row_data', 10) or 10)
    last_row = row_size * page_number
    first_row = max(0, last_row - row_size)

    category_name = python_data.get('category_name', None)
    search_key = python_data.get('search_key') or python_data.get('search')
    subcategory_name = python_data.get('subcategory_name', None)

    filter_condition = Q(is_deleted=False) & (
        Q(status='yuwi_go') | Q(status='yiwu_go') | Q(product_added_from='yuwi_go') | Q(product_added_from='yiwu_go')
    )

    if category_name not in [None, '', 'null']:
        filter_condition &= Q(category__category=category_name)

    if subcategory_name not in [None, '', 'null']:
        filter_condition &= Q(subcategory__subcategory=subcategory_name)

    base_qs = models.ProductDetail.objects.filter(filter_condition)
    if search_key not in [None, '', 'null'] and str(search_key).strip() != '':
        filtered_qs = smart_product_search(search_key, base_queryset=base_qs)
    else:
        filtered_qs = base_qs.order_by('-id')

    total_count = filtered_qs.count()
    all_product = filtered_qs.select_related('category', 'subcategory', 'vendor')[first_row:last_row]

    all_product_list_p = list(all_product)
    product_ids = [p.id for p in all_product_list_p]

    price_map = {}
    if product_ids:
        for row in models.ProductModelVariant.objects.filter(
            product_id__in=product_ids
        ).values('product_id').annotate(
            max_price=Max('price'),
            min_price=Min('price')
        ):
            price_map[row['product_id']] = row

    list_data = []
    for product in all_product_list_p:
        price_data = price_map.get(product.id, {'max_price': None, 'min_price': None})
        serializer = ProductDetailSerializer(product).data
        serializer.update({
            'max_price': price_data.get('max_price'),
            'min_price': price_data.get('min_price')
        })
        list_data.append(serializer)

    res = {
        'data': list_data,
        'total_records': total_count,
        'total_yuwi_go_product_count': total_count,
        'total_yiwu_go_product_count': total_count,
        'current_page': page_number,
        'total_pages': int(np.ceil(total_count / row_size)) if total_count else 0,
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type='application/json', status=200)


@csrf_exempt
def subcategory_wise_product_list(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        # print("python_data--subcategory_wise_product_list-->",python_data)

        currencyCode = python_data.get('currencyCode',None)
        countryCallingCode = python_data.get('countryCallingCode',None)
        country = python_data.get('countryName','Egypt')
        ip_address = python_data.get('ip_address')
        user_id = python_data.get('user_id')

        country = resolve_customer_country(
            currency_code=currencyCode,
            country_calling_code=countryCallingCode,
            user_id=user_id,
            country=country,
            ip_address=ip_address,
            default_country='Egypt',
        )

        subcategory = python_data.get('subcategory')
        subcategory_list = models.ProductDetail.objects.filter(subcategory = subcategory, status = 'Active')
        subcategory_serializer = ProductSearchSerializer(subcategory_list, many=True, context = {'country':country}).data
        res={
            'data':subcategory_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def product_list_tag_result(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        print("python_data---->", python_data)

        tag = python_data.get('tag')
        country = python_data.get('country')
        search_by = python_data.get('search_by')
        search = python_data.get('search')
        currencyCode = python_data.get('currencyCode')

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
        total_records = 0
        total_pages = 1

        try:
            if currencyCode not in [None, '', 'null']:
                country_obj = models.CountryWithCurrency.objects.filter(currency_code=currencyCode).first()
                country_name = country_obj.country_name if country_obj else "Egypt"
            else:
                country_name = "Senegal"
        except Exception:
            country_name = "Egypt"

        tag_result_serializer = []
        base_country_query = Q()

        try:
            country_id = int(country) if country not in [None, '', 'null'] else None
        except (ValueError, TypeError):
            country_id = None

        if country_id is not None:
            base_country_query &= Q(available_country__id=country_id)

            has_search_text = search not in [None, '', 'null'] and str(search).strip() != ''

            # =======================================================
            # TAG / SEARCH BY FILTER (FIXED & LINKED TO BASE QUERY)
            # =======================================================
            clicked_product_obj = None
            sparse_tag_id = None
            if tag not in [None, '', 'null']:
                search_query = Q()

                if search_by == "Tag":
                    sparse_tag_id = tag
                elif search_by == "Category":
                    try:
                        search_query &= Q(category_id=int(tag))
                    except (ValueError, TypeError):
                        search_query &= Q(category__category__unaccent__iexact=str(tag))
                elif search_by == "Subcategory":
                    try:
                        search_query &= Q(subcategory_id=int(tag))
                    except (ValueError, TypeError):
                        search_query &= Q(subcategory__subcategory__unaccent__iexact=str(tag))
                elif not has_search_text:
                    if search_by in ("product_english", "product_french"):
                        clicked_product_obj = models.ProductDetail.objects.filter(id=tag).first()

                base_country_query &= search_query

            # =====================================
            # SEARCH CLEANING
            # =====================================
            search_clean = ""
            if search not in [None, '', 'null']:
                search = str(search).strip()
                search_clean = search.replace(" ", "").replace("-", "").replace("_", "").lower()

            # =====================================
            # BASE QUERYSET
            # =====================================
            products = models.ProductDetail.objects.filter(base_country_query, status='Active')

            # =====================================
            # SMART MULTI-FIELD & FUZZY SEARCH
            # =====================================
            if sparse_tag_id is not None:
                tag_result = _expand_tag_with_fallback(products, sparse_tag_id, search_text=search if has_search_text else None)
            elif clicked_product_obj is not None:
                tag_result = _expand_product_with_related(products, clicked_product_obj)
            elif search_clean:
                tag_result = smart_product_search(search, base_queryset=products)
            else:
                tag_result = products.distinct().order_by('product_name')

            # Paginate and serialize primary results
            total_records = tag_result.count()
            if total_records > 0:
                total_pages = int(math.ceil(total_records / row_size))
                tag_result_serializer = ProductSearchSerializer(
                    tag_result[first_row:last_row], many=True, context={'country': country_name}
                ).data

            # =====================================
            # FALLBACK SEARCH (IF NO RESULTS FOUND)
            # =====================================
            if total_records == 0 and tag not in [None, '', 'null']:
                # Setup cleaner string manipulations on the fields for fallback matching
                products_clean_fields = models.ProductDetail.objects.filter(
                    available_country__id=country, status='Active'
                ).annotate(
                    clean_product_name=Lower(Replace(Replace(Replace('product_name', Value(' '), Value('')), Value('-'), Value('')), Value('_'), Value(''))),
                    clean_product_name_french=Lower(Replace(Replace(Replace('product_name_french', Value(' '), Value('')), Value('-'), Value('')), Value('_'), Value(''))),
                    clean_refpro=Lower(Replace(Replace(Replace('refpro', Value(' '), Value('')), Value('-'), Value('')), Value('_'), Value('')))
                )

                without_tag_result = None
                try:
                    tag_name = models.ProductTag.objects.get(id=tag).tag
                    fallback_search = re.sub(r'(.)\1+', r'\1', tag_name.lower()).replace(" ", "").replace("-", "").replace("_", "")

                    without_tag_result = products_clean_fields.filter(
                        Q(clean_product_name__icontains=fallback_search) |
                        Q(clean_product_name_french__icontains=fallback_search) |
                        Q(clean_refpro__icontains=fallback_search)
                    ).distinct()

                except Exception:
                    if search_clean:
                        without_tag_result = products_clean_fields.filter(
                            Q(clean_product_name__icontains=search_clean) |
                            Q(clean_product_name_french__icontains=search_clean) |
                            Q(clean_refpro__icontains=search_clean)
                        ).distinct()

                if without_tag_result is not None:
                    total_records = without_tag_result.count()
                    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
                    tag_result_serializer = ProductSearchSerializer(
                        without_tag_result[first_row:last_row], many=True, context={'country': country_name}
                    ).data

        res = {
            "data": tag_result_serializer,
            "total_records": total_records,
            "current_page": page_number,
            "total_pages": total_pages,
        }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=200)


@csrf_exempt
def model_update(request):
    if request.method == "POST":
        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})
        
        for i,j in request.POST.items():
            python_data.update({i:j})

        id = python_data.get('id')
        model_name = python_data.get('model_name')
        model_name_french = python_data.get('model_name_french')
        model_image = python_data.get('model_image',None)

        if models.ProductModel.objects.filter(id = id):
            get_model = models.ProductModel.objects.get(id = id)
            get_model.model_name = model_name
            get_model.model_name_french = model_name_french
            
            if not isinstance(model_image, str) and model_image not in [None,'','null']:
                get_model.model_image = model_image

            get_model.save()
            res = {
                'message':'Model Updated Successfully'        
            }
            return HttpResponse(JSONRenderer().render(res), content_type= 'application/json', status=200)

        else:
            res = {
                'message':'Enter Valid id.'        
            }
            return HttpResponse(JSONRenderer().render(res), content_type= 'application/json', status=406)


@csrf_exempt
def variant_update(request):
    if request.method == "POST":
        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})
        
        for i,j in request.POST.items():
            python_data.update({i:j})

        id = python_data.get('id')
        name = python_data.get('name')
        name_french = python_data.get('variant_name_french')
        image = python_data.get('image')
        price = python_data.get('price')
        print(python_data, 'python_data')
        if models.ProductModelVariant.objects.filter(id = id):
            get_variant = models.ProductModelVariant.objects.get(id = id)
            get_variant.name = name
            get_variant.name_french = name_french
            get_variant.price = price
            for dim_field in ['length', 'height', 'width', 'weight', 'carton_length', 'carton_width', 'carton_height', 'carton_weight']:
                if python_data.get(dim_field) is not None:
                    setattr(get_variant, dim_field, str(python_data.get(dim_field))[:50])
            if not isinstance(image, str) and image not in [None,'','null']:
                get_variant.image = image

            get_variant.save()
            print(get_variant.product)
            try:
                list_price = list(models.ProductModelVariant.objects.filter(product = get_variant.product.id).values_list('price', flat = True))
                smallest_price = min(list_price)
                # print(smallest_price, 'smallest_pricesmallest_pricesmallest_price')
                get_product = models.ProductDetail.objects.get(id = get_variant.product.id)
                get_product.price = smallest_price
                get_product.save()
            except Exception as e:
                logger.exception("Unhandled exception: %s", e)
                pass

            res = {
                'message':'Variant Updated Successfully'        
            }
            return HttpResponse(JSONRenderer().render(res), content_type= 'application/json', status=200)

        else:
            res = {
                'message':'Enter Valid id.'        
            }
            return HttpResponse(JSONRenderer().render(res), content_type= 'application/json', status=406)


@csrf_exempt
def vendor_variant_update(request):
    if request.method == "POST":
        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})
        
        for i,j in request.POST.items():
            python_data.update({i:j})

        id = python_data.get('id')
        price = python_data.get('price')
        

        if models.VendorProductPrice.objects.filter(id = id):
            get_vendor_variant = models.VendorProductPrice.objects.get(id = id)
            get_vendor_variant.price = price

            get_vendor_variant.save()
            res = {
                'message':'Variant Price Updated Successfully'        
            }
            return HttpResponse(JSONRenderer().render(res), content_type= 'application/json', status=200)

        else:
            res = {
                'message':'Enter Valid id.'        
            }
            return HttpResponse(JSONRenderer().render(res), content_type= 'application/json', status=406)



@csrf_exempt
@admin_token_required
def all_product_model_variant_list_admin(request):
    if request.method == "POST":
        product_model_variant_list = models.ProductDetail.objects.all().order_by('-id')
        product_model_variant_list_serializer = AdminProductDetailSerializer(product_model_variant_list, many=True).data

        res={
            'data':product_model_variant_list_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _attach_price_tiers_to_models(product_id, list_model, country_name='Egypt'):
    """Batch-load ProductPriceTier rows for a product and attach them to product & variants."""
    all_tiers = list(
        models.ProductPriceTier.objects.filter(
            product_id=product_id,
            status='Active',
            is_deleted=False,
        ).order_by('min_quantity', 'id')
    )
    by_variant = defaultdict(list)
    for t in all_tiers:
        by_variant[t.variant_id].append(t)

    product_tiers = serialize_price_tiers(by_variant.get(None, []), country_name=country_name)
    for m_dict in list_model:
        for v_dict in m_dict.get('variants', []):
            vid = v_dict.get('id')
            v_dict['price_tiers'] = serialize_price_tiers(by_variant.get(vid, []), country_name=country_name)
    return product_tiers, list_model


def _parse_json_or_params(request):
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


@csrf_exempt
def product_price_tier_save(request):
    """
    Create or replace quantity-wise price tiers for a product (or specific variant).
    Endpoint: /api/product_price_tier_save/
    Body: {product_id, variant_id (optional), price_tiers: [{min_quantity, max_quantity, price}], replace: true}
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    tiers_data = data.get('price_tiers')
    replace = data.get('replace', True)

    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    product = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
    if not product:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Product not found'}), content_type='application/json', status=404)

    variant = None
    if variant_id not in [None, '', 'null']:
        variant = models.ProductModelVariant.objects.filter(id=variant_id, product=product, is_deleted=False).first()
        if not variant:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Variant not found for this product'}), content_type='application/json', status=404)

    saved, err = validate_and_save_price_tiers(product, tiers_data, variant=variant, replace=bool(replace))
    if err:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': err}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Price tiers saved successfully',
            'data': serialize_price_tiers(saved, country_name='Egypt'),
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_list(request):
    """
    List active quantity-wise price tiers for a product (and optional variant), converted to user currency.
    Endpoint: /api/product_price_tier_list/
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    country = resolve_customer_country(
        currency_code=data.get('currencyCode') or data.get('currency'),
        country_calling_code=data.get('countryCallingCode'),
        country=data.get('countryName'),
        ip_address=data.get('ip_address') or request.META.get('REMOTE_ADDR'),
        default_country='Egypt',
    )

    vid = variant_id if variant_id not in [None, '', 'null'] else None
    tiers = get_active_price_tiers(product_id, variant_id=vid)
    serialized = serialize_price_tiers(tiers, country_name=country)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': serialized,
            'country': country,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_delete(request):
    """
    Soft-delete a specific price tier by id, or all tiers for (product_id, variant_id).
    Endpoint: /api/product_price_tier_delete/
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    tier_id = data.get('id') or data.get('tier_id')
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')

    if tier_id not in [None, '', 'null']:
        updated = models.ProductPriceTier.objects.filter(id=tier_id, is_deleted=False).update(
            is_deleted=True, status='Inactive'
        )
        if not updated:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Price tier not found'}), content_type='application/json', status=404)
    elif product_id not in [None, '', 'null']:
        qs = models.ProductPriceTier.objects.filter(product_id=product_id, is_deleted=False)
        if variant_id not in [None, '', 'null']:
            qs = qs.filter(variant_id=variant_id)
        else:
            qs = qs.filter(variant__isnull=True)
        qs.update(is_deleted=True, status='Inactive')
    else:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id or product_id is required'}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Price tier deleted successfully'}),
        content_type='application/json',
        status=200,
    )


def _get_web_search_context(request, data):
    currency_code = data.get('currencyCode') or data.get('currency')
    country_calling_code = data.get('countryCallingCode')
    country_name_param = data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = data.get('user_id') or data.get('customer') or data.get('customer_id')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )
    return country_name, user_id, ip_address


@csrf_exempt
def web_search_suggestions(request):
    """
    GET / POST /api/web_search_suggestions/
    Two-tier web search autocomplete with unaccented & spelling-mistake matching:
      1. Priority 1: Matching product names (ProductDetail).
      2. Priority 2 (fallback if no product matches): Matching categories & subcategories.
    Paginated with `page_number` and `row_data`.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 10), 1), 50)
    except (ValueError, TypeError):
        row_size = 10

    if not search_str:
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Empty search query',
                'match_type': 'none',
                'data': [],
                'total_records': 0,
                'current_page': page_number,
                'total_pages': 1,
            }),
            content_type='application/json',
            status=200,
        )

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    # Priority 1: Product name search (unaccent + fuzzy/trigram)
    matched_ids = smart_product_search(
        search_str,
        base_queryset=base_qs,
        enable_ai=False,
        return_ids=True,
    )

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    if matched_ids:
        total_records = len(matched_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        page_ids = matched_ids[first_row:last_row]
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=page_ids).only(
                'id', 'product_name', 'product_name_french', 'product_image_1'
            )
        }
        items = []
        for pid in page_ids:
            p = prod_map.get(pid)
            if not p:
                continue
            img_url = None
            try:
                img_url = p.product_image_1.url if p.product_image_1 else None
            except Exception:
                img_url = None
            items.append({
                'type': 'product',
                'id': p.id,
                'product_ref': generate_product_ref(p.id),
                'title': p.product_name,
                'title_french': p.product_name_french,
                'image': img_url,
            })

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Product suggestions retrieved successfully',
                'match_type': 'product',
                'data': items,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )

    # Priority 2: Fallback to Category & Subcategory (unaccent + spelling mistake)
    norm_query = _normalize_unaccent(search_str)
    scored_cats = []

    for cat in models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort']
    ):
        score = max(
            _fuzzy_tag_score(norm_query, cat.category),
            _fuzzy_tag_score(norm_query, cat.category_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = cat.image.url if cat.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 1, cat.id, {
                'type': 'category',
                'id': cat.id,
                'title': cat.category,
                'title_french': cat.category_french,
                'image': img_url,
            }))

    for sub in models.SubCategoryDetail.objects.filter(status='Active').select_related('category'):
        if sub.category and sub.category.category in ['Univers Intime et Confort', 'Intimate Universe and Comfort']:
            continue
        score = max(
            _fuzzy_tag_score(norm_query, sub.subcategory),
            _fuzzy_tag_score(norm_query, sub.subcategory_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = sub.image.url if sub.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 0, sub.id, {
                'type': 'subcategory',
                'id': sub.id,
                'title': sub.subcategory,
                'title_french': sub.subcategory_french,
                'category_id': sub.category_id,
                'image': img_url,
            }))

    scored_cats.sort(key=lambda item: (-item[0], -item[1], item[2]))
    total_records = len(scored_cats)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    page_items = [entry[3] for entry in scored_cats[first_row:last_row]]

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Category and subcategory suggestions retrieved successfully',
            'match_type': 'category_subcategory' if total_records > 0 else 'none',
            'data': page_items,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_results(request):
    """
    GET / POST /api/web_search_results/
    Paginated product results when user clicks a suggestion (type='product'|'category'|'subcategory', id)
    or submits a free-text search query (`search` / `q`).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    item_type = str(data.get('type') or '').strip().lower()
    item_id = data.get('id')
    if item_id in [None, '', 'null', 'None']:
        item_id = None
    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    page_products = []
    total_records = 0

    if item_type == 'product' and item_id is not None:
        clicked_prod = base_qs.filter(id=item_id).first()
        if clicked_prod:
            result_qs = _expand_product_with_related(base_qs, clicked_prod)
            total_records = result_qs.count()
            page_products = list(result_qs[first_row:last_row])
    elif item_type == 'category' and item_id is not None:
        result_qs = base_qs.filter(category_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif item_type == 'subcategory' and item_id is not None:
        result_qs = base_qs.filter(subcategory_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif search_str:
        matched_ids = smart_product_search(
            search_str,
            base_queryset=base_qs,
            return_ids=True,
        )
        if not matched_ids:
            norm_query = _normalize_unaccent(search_str)
            cat_ids = [
                c.id for c in models.CategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, c.category), _fuzzy_tag_score(norm_query, c.category_french)) > 0.0
            ]
            sub_ids = [
                s.id for s in models.SubCategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, s.subcategory), _fuzzy_tag_score(norm_query, s.subcategory_french)) > 0.0
            ]
            if cat_ids or sub_ids:
                fallback_qs = base_qs.filter(Q(category_id__in=cat_ids) | Q(subcategory_id__in=sub_ids)).order_by('-id')
                matched_ids = list(fallback_qs.values_list('id', flat=True))

        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)}
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
    else:
        result_qs = base_qs.order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])

    if search_str or item_id is not None:
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=search_str or f"{item_type}:{item_id}",
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={'type': item_type or 'text', 'id': item_id, 'results_count': total_records},
        )

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Search results retrieved successfully',
            'data': serialized,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )


@csrf_exempt
def get_product_data_update(request):
    if request.method =="POST":
        
        product_list = models.ProductDetail.objects.all().order_by('id')[:200]
        for product in product_list:
            print(product.id, 'product.id')
            product = models.ProductDetail.objects.get(id = product.id)
            get_all_variant_price = models.ProductModelVariant.objects.filter(product = product.id).values_list('price', flat=True)
            min_price = min(get_all_variant_price)
            # print(min_price, product.product_name)
            product.price = min_price
            product.save()


        res={
            'message':'Product Status update Succesfully.' 
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


def _normalize_unaccent(text):
    """Lowercase, strip accents (NFKD), and collapse whitespace for tag search."""
    if not text:
        return ""
    nfkd = unicodedata.normalize('NFKD', str(text))
    stripped = ''.join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r'\s+', ' ', stripped).strip().lower()


def _fuzzy_tag_score(norm_query, raw_candidate):
    """
    Score how well a tag/category matches the search query, supporting:
    - Exact & prefix/substring unaccented matches
    - Repeated-character typo collapsing (e.g. 'shooes' -> 'shoes')
    - Word-level and full-string fuzzy similarity (spelling mistakes)
    """
    norm_cand = _normalize_unaccent(raw_candidate)
    if not norm_cand or not norm_query:
        return 0.0

    if norm_cand == norm_query:
        return 1.0
    if norm_cand.startswith(norm_query):
        return 0.95
    if norm_query in norm_cand:
        return 0.90

    collapsed_q = re.sub(r'(.)\1+', r'\1', norm_query)
    collapsed_c = re.sub(r'(.)\1+', r'\1', norm_cand)
    if collapsed_q and (collapsed_q == collapsed_c or collapsed_q in collapsed_c):
        return 0.85

    best_ratio = difflib.SequenceMatcher(None, norm_query, norm_cand).ratio()
    if collapsed_q and collapsed_c:
        best_ratio = max(best_ratio, difflib.SequenceMatcher(None, collapsed_q, collapsed_c).ratio())

    cand_words = re.split(r'[\s\-_/]+', norm_cand)
    query_words = re.split(r'[\s\-_/]+', norm_query)
    for qw in query_words:
        if not qw:
            continue
        qw_collapsed = re.sub(r'(.)\1+', r'\1', qw)
        word_best = 0.0
        for cw in cand_words:
            if not cw:
                continue
            if cw.startswith(qw) or qw in cw:
                word_best = max(word_best, 0.88)
                continue
            cw_collapsed = re.sub(r'(.)\1+', r'\1', cw)
            if qw_collapsed == cw_collapsed or qw_collapsed in cw_collapsed:
                word_best = max(word_best, 0.82)
                continue
            r = max(
                difflib.SequenceMatcher(None, qw, cw).ratio(),
                difflib.SequenceMatcher(None, qw_collapsed, cw_collapsed).ratio(),
            )
            word_best = max(word_best, r)
        best_ratio = max(best_ratio, word_best)

    threshold = 0.55 if len(norm_query) >= 4 else 0.65
    return best_ratio if best_ratio >= threshold else 0.0


@csrf_exempt
def all_product_tag_list(request):
    try:
        python_data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}
    except Exception:
        python_data = {}
    if not isinstance(python_data, dict):
        python_data = {}

    try:
        page_number = max(int(python_data.get('page_number', 1)), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(python_data.get('row_data', 10)), 1)
    except (ValueError, TypeError):
        row_size = 10

    search = (
        python_data.get('search')
        or python_data.get('search_key')
        or python_data.get('q')
        or python_data.get('keyword')
        or request.GET.get('search')
        or ''
    )
    search_str = str(search).strip() if search not in [None, '', 'null', 'None'] else ''
    norm_query = _normalize_unaccent(search_str)

    if norm_query:
        import hashlib
        q_hash = hashlib.md5(norm_query.encode('utf-8')).hexdigest()[:12]
        cache_key = f"product_tags_page_{page_number}_size_{row_size}_q_{q_hash}"
    else:
        cache_key = f"product_tags_page_{page_number}_size_{row_size}"

    # Check cache first
    cached_data = cache.get(cache_key)
    if cached_data:
        return HttpResponse(
            JSONRenderer().render(cached_data),
            content_type='application/json',
            status=200
        )

    last_row = row_size * page_number
    first_row = last_row - row_size

    if norm_query:
        rows = models.ProductTag.objects.select_related('category').values_list(
            'id', 'tag', 'category__category', 'category__category_french'
        )
        scored = []
        for tag_id, tag_val, cat_en, cat_fr in rows:
            s_tag = _fuzzy_tag_score(norm_query, tag_val)
            s_cat_en = _fuzzy_tag_score(norm_query, cat_en) * 0.85 if cat_en else 0.0
            s_cat_fr = _fuzzy_tag_score(norm_query, cat_fr) * 0.85 if cat_fr else 0.0
            best = max(s_tag, s_cat_en, s_cat_fr)
            if best > 0.0:
                scored.append((best, tag_id))

        scored.sort(key=lambda item: (-item[0], -item[1]))
        total_tags = len(scored)
        page_ids = [tid for _, tid in scored[first_row:last_row]]
        if page_ids:
            objs_by_id = {
                obj.id: obj
                for obj in models.ProductTag.objects.select_related('category').filter(id__in=page_ids)
            }
            all_product = [objs_by_id[tid] for tid in page_ids if tid in objs_by_id]
        else:
            all_product = []
    else:
        total_tags = models.ProductTag.objects.count()
        all_product = models.ProductTag.objects.select_related('category').all().order_by('-id')[first_row:last_row]

    serializer = ProductTagSerializer(all_product, many=True).data

    res = {
        'data': serializer,
        'total_tags': total_tags
    }

    # Save response in Redis for 5 minutes
    cache.set(cache_key, res, timeout=300)

    json_data = JSONRenderer().render(res)

    return HttpResponse(json_data, content_type='application/json', status=200)


@csrf_exempt
def web_product_list(request):
    """
    Website product listing API with multi-filter support and seeded random pagination.
    Endpoint: /api/web_product_list/
    Supports GET and POST.
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    python_data = {}
    if request.method == "POST" and request.body:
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

    last_row = row_size * page_number
    first_row = last_row - row_size

    currencyCode = python_data.get('currencyCode')
    countryCallingCode = python_data.get('countryCallingCode')
    country_name_param = python_data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        python_data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = python_data.get('user_id') or python_data.get('customer')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currencyCode,
        country_calling_code=countryCallingCode,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )

    qs = (
        models.ProductDetail.objects.filter(status='Active', is_deleted=False)
        .select_related('category', 'subcategory', 'country_of_origin')
        .defer(
            'product_image_1_vector', 'product_image_2_vector',
            'product_image_3_vector', 'product_image_4_vector',
            'product_image_5_vector', 'product_image_6_vector',
            'product_image_7_vector', 'product_image_8_vector',
            'description', 'description_french',
        )
    )

    def _parse_int_list(val):
        if val in [None, '', 'null']:
            return []
        if isinstance(val, list):
            items = val
        elif isinstance(val, str):
            items = [x.strip() for x in val.split(',') if x.strip()]
        else:
            items = [val]
        out = []
        for x in items:
            try:
                out.append(int(x))
            except (ValueError, TypeError):
                pass
        return out

    cat_ids = _parse_int_list(python_data.get('category_id') or python_data.get('category'))
    if cat_ids:
        qs = qs.filter(category_id__in=cat_ids)

    subcat_ids = _parse_int_list(python_data.get('subcategory_id') or python_data.get('subcategory'))
    if subcat_ids:
        qs = qs.filter(subcategory_id__in=subcat_ids)

    cat_refcode = str(python_data.get('category_refcode') or '').strip()
    subcat_refcode = str(python_data.get('subcategory_refcode') or '').strip()
    ref_cat_obj = None
    if cat_refcode and cat_refcode.lower() != 'null':
        if not cat_refcode.isalnum():
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Invalid category_refcode format'}),
                content_type='application/json',
                status=400
            )
        ref_cat_obj = models.CategoryDetail.objects.filter(category_refcode__iexact=cat_refcode, status='Active').first()
        if not ref_cat_obj:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Category not found'}),
                content_type='application/json',
                status=404
            )
        qs = qs.filter(category_id=ref_cat_obj.id)

    if subcat_refcode and subcat_refcode.lower() != 'null':
        if not subcat_refcode.isalnum():
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Invalid subcategory_refcode format'}),
                content_type='application/json',
                status=400
            )
        sub_qs = models.SubCategoryDetail.objects.filter(subcategory_refcode__iexact=subcat_refcode, status='Active')
        if ref_cat_obj is not None:
            sub_qs = sub_qs.filter(category_id=ref_cat_obj.id)
        ref_sub_obj = sub_qs.first()
        if not ref_sub_obj:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Subcategory not found for the requested category'}),
                content_type='application/json',
                status=404
            )
        qs = qs.filter(subcategory_id=ref_sub_obj.id)

    tag_ids = _parse_int_list(python_data.get('tag_id') or python_data.get('tag'))
    if tag_ids:
        qs = qs.filter(tag__id__in=tag_ids)

    country_ids = _parse_int_list(python_data.get('country_id') or python_data.get('country'))
    if country_ids:
        qs = qs.filter(available_country__id__in=country_ids)

    vendor_ids = _parse_int_list(python_data.get('vendor_id') or python_data.get('vendor'))
    if vendor_ids:
        qs = qs.filter(vendor_id__in=vendor_ids)

    shipping_via = str(python_data.get('shipping_via') or '').strip()
    if shipping_via and shipping_via.lower() != 'null':
        qs = qs.filter(shipping_via__iexact=shipping_via)

    has_discount = python_data.get('has_discount')
    if str(has_discount).strip().lower() in ['true', '1', 'yes']:
        qs = qs.exclude(discount__isnull=True).exclude(discount__in=['', '0', '0.0', '0.00', 'null'])

    min_price = python_data.get('min_price')
    if min_price not in [None, '', 'null']:
        try:
            qs = qs.filter(price__gte=float(min_price))
        except (ValueError, TypeError):
            pass

    max_price = python_data.get('max_price')
    if max_price not in [None, '', 'null']:
        try:
            qs = qs.filter(price__lte=float(max_price))
        except (ValueError, TypeError):
            pass

    # MOQ (Minimum Order Quantity) filters: moq / max_moq (<=), min_moq (>=)
    max_moq_raw = python_data.get('moq') if python_data.get('moq') not in [None, '', 'null'] else python_data.get('max_moq')
    min_moq_raw = python_data.get('min_moq') or python_data.get('min_order_quantity')
    if max_moq_raw not in [None, '', 'null']:
        try:
            max_moq_val = int(max_moq_raw)
            qs = qs.filter(min_order_quantity__regex=r'^\d+$').annotate(
                _moq_int=Cast('min_order_quantity', IntegerField())
            ).filter(_moq_int__lte=max_moq_val)
        except (ValueError, TypeError):
            pass
    if min_moq_raw not in [None, '', 'null']:
        try:
            min_moq_val = int(min_moq_raw)
            qs = qs.filter(min_order_quantity__regex=r'^\d+$').annotate(
                _moq_int=Cast('min_order_quantity', IntegerField())
            ).filter(_moq_int__gte=min_moq_val)
        except (ValueError, TypeError):
            pass

    product_type_ids = _parse_int_list(python_data.get('product_type_id') or python_data.get('product_type'))
    if product_type_ids:
        qs = qs.filter(product_type_id__in=product_type_ids)

    def _parse_str_list(val):
        if val in [None, '', 'null']:
            return []
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip() and str(x).strip().lower() != 'null']
        return [x.strip() for x in str(val).split(',') if x.strip() and x.strip().lower() != 'null']

    colors = _parse_str_list(python_data.get('color'))
    if colors:
        color_q = Q()
        for c_val in colors:
            color_q |= Q(color__icontains=c_val)
        qs = qs.filter(color_q)

    materials = _parse_str_list(python_data.get('material'))
    if materials:
        mat_q = Q()
        for m_val in materials:
            mat_q |= Q(material__icontains=m_val)
        qs = qs.filter(mat_q)

    in_stock = python_data.get('in_stock')
    if str(in_stock).strip().lower() in ['true', '1', 'yes']:
        qs = qs.filter(available_quantity__regex=r'^\d+$').annotate(
            _avail_qty_int=Cast('available_quantity', IntegerField())
        ).filter(_avail_qty_int__gt=0)

    is_inquiry_raw = python_data.get('is_inquiry')
    if is_inquiry_raw not in [None, '', 'null']:
        is_inq_str = str(is_inquiry_raw).strip().lower()
        if is_inq_str in ['true', '1', 'yes']:
            qs = qs.filter(is_inquiry=True)
        elif is_inq_str in ['false', '0', 'no']:
            qs = qs.filter(is_inquiry=False)

    min_rating_raw = python_data.get('min_rating')
    if min_rating_raw not in [None, '', 'null']:
        try:
            min_rating_val = float(min_rating_raw)
            qs = qs.annotate(_filter_avg_rating=Avg('productreview__rating')).filter(
                _filter_avg_rating__gte=min_rating_val
            )
        except (ValueError, TypeError):
            pass

    search = re.sub(r"\s+", " ", str(python_data.get('search') or '')).strip()
    if search.lower() == 'null':
        search = ''

    SORT_ALIASES = {
        'price_asc': 'price_low_to_high',
        'low_to_high': 'price_low_to_high',
        'price_desc': 'price_high_to_low',
        'high_to_low': 'price_high_to_low',
        'latest': 'newest',
        'popular': 'best_selling',
        'popularity': 'best_selling',
        'rating': 'top_rated',
        'discount': 'highest_discount',
        'a_to_z': 'name_asc',
        'z_to_a': 'name_desc',
    }
    raw_sort = str(python_data.get('sort_by') or '').strip().lower()
    sort_by = SORT_ALIASES.get(raw_sort, raw_sort)
    if not sort_by:
        sort_by = 'relevance' if search else 'random'

    matched_ids = None
    if search:
        search_base_qs = qs.select_related('category', 'subcategory', 'country_of_origin')
        if sort_by == 'relevance':
            matched_ids = smart_product_search(
                search,
                base_queryset=search_base_qs,
                return_ids=True,
            )
        else:
            qs = smart_product_search(
                search,
                base_queryset=search_base_qs,
            )

    seed = None
    if sort_by == 'newest':
        ordered_qs = qs.distinct().order_by('-id')
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'oldest':
        ordered_qs = qs.distinct().order_by('id')
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'price_low_to_high':
        ordered_qs = qs.distinct().order_by(F('price').asc(nulls_last=True), '-id')
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'price_high_to_low':
        ordered_qs = qs.distinct().order_by(F('price').desc(nulls_last=True), '-id')
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'best_selling':
        ordered_qs = (
            qs.distinct()
            .annotate(_sold_count=Coalesce(Count('productorderdetail', distinct=True), 0))
            .order_by('-_sold_count', '-id')
        )
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'top_rated':
        ordered_qs = (
            qs.distinct()
            .annotate(
                _avg_rating=Coalesce(Avg('productreview__rating'), 0.0, output_field=FloatField()),
                _rev_count=Count('productreview', distinct=True),
            )
            .order_by('-_avg_rating', '-_rev_count', '-id')
        )
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'most_viewed':
        ordered_qs = (
            qs.distinct()
            .annotate(_view_count=Count('recentlyviewproduct', distinct=True))
            .order_by('-_view_count', '-id')
        )
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'highest_discount':
        ordered_qs = (
            qs.distinct()
            .annotate(
                _disc_num=Case(
                    When(discount__regex=r'^\d+(\.\d+)?$', then=Cast('discount', FloatField())),
                    default=Value(0.0),
                    output_field=FloatField(),
                )
            )
            .order_by('-_disc_num', '-id')
        )
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'name_asc':
        ordered_qs = qs.distinct().order_by('product_name', '-id')
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'name_desc':
        ordered_qs = qs.distinct().order_by('-product_name', '-id')
        total_records = ordered_qs.count()
        page_products = ordered_qs[first_row:last_row]
    elif sort_by == 'relevance' and search:
        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {
                p.id: p
                for p in models.ProductDetail.objects.filter(id__in=page_ids).select_related(
                    'category', 'subcategory', 'country_of_origin'
                )
            }
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
        else:
            page_products = []
    else:
        # Random order with 30-min per-user/IP cached seed for stable page refreshes
        force_refresh = str(python_data.get('refresh') or '').strip().lower() in ['true', '1', 'yes']
        raw_seed = python_data.get('seed')
        seed = None
        if not force_refresh and raw_seed not in [None, '', 'null']:
            try:
                seed = int(raw_seed)
            except (ValueError, TypeError):
                seed = None

        if seed is None:
            seed_owner = f"user_{user_id}" if user_id not in [None, '', 'null'] else (f"ip_{ip_address}" if ip_address else "guest")
            seed_cache_key = f"web_product_seed:{seed_owner}"
            if not force_refresh:
                seed = cache.get(seed_cache_key)
            if seed is None:
                seed = random.randint(100000, 999999)
                cache.set(seed_cache_key, seed, 1800)

        id_list = list(qs.distinct().values_list('id', flat=True))
        total_records = len(id_list)
        random.Random(seed).shuffle(id_list)
        page_ids = id_list[first_row:last_row]

        if page_ids:
            prod_map = {
                p.id: p
                for p in models.ProductDetail.objects.filter(id__in=page_ids)
                .select_related('category', 'subcategory', 'country_of_origin')
                .defer(
                    'product_image_1_vector', 'product_image_2_vector',
                    'product_image_3_vector', 'product_image_4_vector',
                    'product_image_5_vector', 'product_image_6_vector',
                    'product_image_7_vector', 'product_image_8_vector',
                    'description', 'description_french',
                )
            }
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
        else:
            page_products = []

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serializer = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    res = {
        'status': True,
        'message': 'Product list retrieved successfully',
        'data': serializer,
        'total_records': total_records,
        'current_page': page_number,
        'total_pages': total_pages,
        'applied_sort': sort_by,
        'sort_options': [
            {'value': 'price_low_to_high', 'label': 'Price: Low to High'},
            {'value': 'price_high_to_low', 'label': 'Price: High to Low'},
            {'value': 'newest', 'label': 'Newest First'},
            {'value': 'oldest', 'label': 'Oldest First'},
            {'value': 'best_selling', 'label': 'Best Selling'},
            {'value': 'top_rated', 'label': 'Top Rated'},
            {'value': 'most_viewed', 'label': 'Most Viewed'},
            {'value': 'highest_discount', 'label': 'Highest Discount'},
            {'value': 'name_asc', 'label': 'Name: A to Z'},
            {'value': 'name_desc', 'label': 'Name: Z to A'},
            {'value': 'relevance', 'label': 'Relevance (Search)'},
            {'value': 'random', 'label': 'Default / Random'},
        ],
    }
    if seed is not None:
        res['seed'] = seed

    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _attach_price_tiers_to_models(product_id, list_model, country_name='Egypt'):
    """Batch-load ProductPriceTier rows for a product and attach them to product & variants."""
    all_tiers = list(
        models.ProductPriceTier.objects.filter(
            product_id=product_id,
            status='Active',
            is_deleted=False,
        ).order_by('min_quantity', 'id')
    )
    by_variant = defaultdict(list)
    for t in all_tiers:
        by_variant[t.variant_id].append(t)

    product_tiers = serialize_price_tiers(by_variant.get(None, []), country_name=country_name)
    for m_dict in list_model:
        for v_dict in m_dict.get('variants', []):
            vid = v_dict.get('id')
            v_dict['price_tiers'] = serialize_price_tiers(by_variant.get(vid, []), country_name=country_name)
    return product_tiers, list_model


def _parse_json_or_params(request):
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


@csrf_exempt
def product_price_tier_save(request):
    """
    Create or replace quantity-wise price tiers for a product (or specific variant).
    Endpoint: /api/product_price_tier_save/
    Body: {product_id, variant_id (optional), price_tiers: [{min_quantity, max_quantity, price}], replace: true}
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    tiers_data = data.get('price_tiers')
    replace = data.get('replace', True)

    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    product = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
    if not product:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Product not found'}), content_type='application/json', status=404)

    variant = None
    if variant_id not in [None, '', 'null']:
        variant = models.ProductModelVariant.objects.filter(id=variant_id, product=product, is_deleted=False).first()
        if not variant:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Variant not found for this product'}), content_type='application/json', status=404)

    saved, err = validate_and_save_price_tiers(product, tiers_data, variant=variant, replace=bool(replace))
    if err:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': err}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Price tiers saved successfully',
            'data': serialize_price_tiers(saved, country_name='Egypt'),
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_list(request):
    """
    List active quantity-wise price tiers for a product (and optional variant), converted to user currency.
    Endpoint: /api/product_price_tier_list/
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    country = resolve_customer_country(
        currency_code=data.get('currencyCode') or data.get('currency'),
        country_calling_code=data.get('countryCallingCode'),
        country=data.get('countryName'),
        ip_address=data.get('ip_address') or request.META.get('REMOTE_ADDR'),
        default_country='Egypt',
    )

    vid = variant_id if variant_id not in [None, '', 'null'] else None
    tiers = get_active_price_tiers(product_id, variant_id=vid)
    serialized = serialize_price_tiers(tiers, country_name=country)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': serialized,
            'country': country,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_delete(request):
    """
    Soft-delete a specific price tier by id, or all tiers for (product_id, variant_id).
    Endpoint: /api/product_price_tier_delete/
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    tier_id = data.get('id') or data.get('tier_id')
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')

    if tier_id not in [None, '', 'null']:
        updated = models.ProductPriceTier.objects.filter(id=tier_id, is_deleted=False).update(
            is_deleted=True, status='Inactive'
        )
        if not updated:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Price tier not found'}), content_type='application/json', status=404)
    elif product_id not in [None, '', 'null']:
        qs = models.ProductPriceTier.objects.filter(product_id=product_id, is_deleted=False)
        if variant_id not in [None, '', 'null']:
            qs = qs.filter(variant_id=variant_id)
        else:
            qs = qs.filter(variant__isnull=True)
        qs.update(is_deleted=True, status='Inactive')
    else:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id or product_id is required'}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Price tier deleted successfully'}),
        content_type='application/json',
        status=200,
    )


def _get_web_search_context(request, data):
    currency_code = data.get('currencyCode') or data.get('currency')
    country_calling_code = data.get('countryCallingCode')
    country_name_param = data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = data.get('user_id') or data.get('customer') or data.get('customer_id')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )
    return country_name, user_id, ip_address


@csrf_exempt
def web_search_suggestions(request):
    """
    GET / POST /api/web_search_suggestions/
    Two-tier web search autocomplete with unaccented & spelling-mistake matching:
      1. Priority 1: Matching product names (ProductDetail).
      2. Priority 2 (fallback if no product matches): Matching categories & subcategories.
    Paginated with `page_number` and `row_data`.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 10), 1), 50)
    except (ValueError, TypeError):
        row_size = 10

    if not search_str:
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Empty search query',
                'match_type': 'none',
                'data': [],
                'total_records': 0,
                'current_page': page_number,
                'total_pages': 1,
            }),
            content_type='application/json',
            status=200,
        )

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    # Priority 1: Product name search (unaccent + fuzzy/trigram)
    matched_ids = smart_product_search(
        search_str,
        base_queryset=base_qs,
        enable_ai=False,
        return_ids=True,
    )

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    if matched_ids:
        total_records = len(matched_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        page_ids = matched_ids[first_row:last_row]
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=page_ids).only(
                'id', 'product_name', 'product_name_french', 'product_image_1'
            )
        }
        items = []
        for pid in page_ids:
            p = prod_map.get(pid)
            if not p:
                continue
            img_url = None
            try:
                img_url = p.product_image_1.url if p.product_image_1 else None
            except Exception:
                img_url = None
            items.append({
                'type': 'product',
                'id': p.id,
                'product_ref': generate_product_ref(p.id),
                'title': p.product_name,
                'title_french': p.product_name_french,
                'image': img_url,
            })

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Product suggestions retrieved successfully',
                'match_type': 'product',
                'data': items,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )

    # Priority 2: Fallback to Category & Subcategory (unaccent + spelling mistake)
    norm_query = _normalize_unaccent(search_str)
    scored_cats = []

    for cat in models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort']
    ):
        score = max(
            _fuzzy_tag_score(norm_query, cat.category),
            _fuzzy_tag_score(norm_query, cat.category_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = cat.image.url if cat.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 1, cat.id, {
                'type': 'category',
                'id': cat.id,
                'title': cat.category,
                'title_french': cat.category_french,
                'image': img_url,
            }))

    for sub in models.SubCategoryDetail.objects.filter(status='Active').select_related('category'):
        if sub.category and sub.category.category in ['Univers Intime et Confort', 'Intimate Universe and Comfort']:
            continue
        score = max(
            _fuzzy_tag_score(norm_query, sub.subcategory),
            _fuzzy_tag_score(norm_query, sub.subcategory_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = sub.image.url if sub.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 0, sub.id, {
                'type': 'subcategory',
                'id': sub.id,
                'title': sub.subcategory,
                'title_french': sub.subcategory_french,
                'category_id': sub.category_id,
                'image': img_url,
            }))

    scored_cats.sort(key=lambda item: (-item[0], -item[1], item[2]))
    total_records = len(scored_cats)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    page_items = [entry[3] for entry in scored_cats[first_row:last_row]]

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Category and subcategory suggestions retrieved successfully',
            'match_type': 'category_subcategory' if total_records > 0 else 'none',
            'data': page_items,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_results(request):
    """
    GET / POST /api/web_search_results/
    Paginated product results when user clicks a suggestion (type='product'|'category'|'subcategory', id)
    or submits a free-text search query (`search` / `q`).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    item_type = str(data.get('type') or '').strip().lower()
    item_id = data.get('id')
    if item_id in [None, '', 'null', 'None']:
        item_id = None
    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    page_products = []
    total_records = 0

    if item_type == 'product' and item_id is not None:
        clicked_prod = base_qs.filter(id=item_id).first()
        if clicked_prod:
            result_qs = _expand_product_with_related(base_qs, clicked_prod)
            total_records = result_qs.count()
            page_products = list(result_qs[first_row:last_row])
    elif item_type == 'category' and item_id is not None:
        result_qs = base_qs.filter(category_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif item_type == 'subcategory' and item_id is not None:
        result_qs = base_qs.filter(subcategory_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif search_str:
        matched_ids = smart_product_search(
            search_str,
            base_queryset=base_qs,
            return_ids=True,
        )
        if not matched_ids:
            norm_query = _normalize_unaccent(search_str)
            cat_ids = [
                c.id for c in models.CategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, c.category), _fuzzy_tag_score(norm_query, c.category_french)) > 0.0
            ]
            sub_ids = [
                s.id for s in models.SubCategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, s.subcategory), _fuzzy_tag_score(norm_query, s.subcategory_french)) > 0.0
            ]
            if cat_ids or sub_ids:
                fallback_qs = base_qs.filter(Q(category_id__in=cat_ids) | Q(subcategory_id__in=sub_ids)).order_by('-id')
                matched_ids = list(fallback_qs.values_list('id', flat=True))

        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)}
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
    else:
        result_qs = base_qs.order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])

    if search_str or item_id is not None:
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=search_str or f"{item_type}:{item_id}",
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={'type': item_type or 'text', 'id': item_id, 'results_count': total_records},
        )

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Search results retrieved successfully',
            'data': serialized,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )


@csrf_exempt
def web_product_detail(request):
    """
    Website product detail endpoint.
    Endpoint: /api/web_product_detail/
    Supports GET and POST.
    Optional Authorization: Bearer <access_token> for authenticated user features
    (recently viewed tracking + list, wishlist_flag, cart quantities).
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request
    token = get_token_from_request(request)
    auth_customer = None
    if token:
        auth_customer, err = get_authenticated_customer(request, allow_body_fallback=False)
        if err or not auth_customer:
            return HttpResponse(
                JSONRenderer().render({
                    'status': False,
                    'message': (err or {}).get('message', 'Authentication failed'),
                    'code': (err or {}).get('error', 'unauthorized'),
                }),
                content_type='application/json',
                status=401
            )

    python_data = {}
    if request.method == "POST" and request.body:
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

    product_id = python_data.get('id') or python_data.get('product_id')
    if product_id in [None, '', 'null']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'id is required'}),
            content_type='application/json',
            status=400
        )

    product = models.ProductDetail.objects.filter(id=product_id).select_related('subcategory', 'category', 'country_of_origin').first()
    if not product:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Product not found'}),
            content_type='application/json',
            status=404
        )

    return _build_web_product_detail_response(request, product, python_data, auth_customer)


@csrf_exempt
def web_product_detail_by_ref(request, product_ref):
    """
    Website product detail endpoint by signed product reference.
    Endpoint: GET /api/products/ref/{product_ref}/
    Validates Django signed reference, enforces active & non-deleted product visibility,
    and returns the standard web product detail response.
    """
    if request.method != "GET":
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    from diabaApp.auth_helper import get_authenticated_customer, get_token_from_request
    token = get_token_from_request(request)
    auth_customer = None
    if token:
        auth_customer, err = get_authenticated_customer(request, allow_body_fallback=False)
        if err or not auth_customer:
            return HttpResponse(
                JSONRenderer().render({
                    'status': False,
                    'message': (err or {}).get('message', 'Authentication failed'),
                    'code': (err or {}).get('error', 'unauthorized'),
                }),
                content_type='application/json',
                status=401
            )

    try:
        product_id = resolve_product_ref(product_ref)
    except InvalidProductReference:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Invalid or malformed product reference'}),
            content_type='application/json',
            status=400
        )

    product = (
        models.ProductDetail.objects.filter(id=product_id, status='Active', is_deleted=False)
        .select_related('subcategory', 'category', 'country_of_origin')
        .first()
    )
    if not product:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Product not found'}),
            content_type='application/json',
            status=404
        )

    python_data = {k: v for k, v in request.GET.items()}
    return _build_web_product_detail_response(request, product, python_data, auth_customer)

def _build_web_product_detail_response(request, product, python_data, auth_customer):
    """Build the website product detail JSON response for a resolved ProductDetail."""
    currencyCode = python_data.get('currencyCode') or python_data.get('currency')
    countryCallingCode = python_data.get('countryCallingCode')
    country_param = python_data.get('countryName')
    ip_address = python_data.get('ip_address') or request.META.get('REMOTE_ADDR')

    country = resolve_customer_country(
        currency_code=currencyCode,
        country_calling_code=countryCallingCode,
        user_id=auth_customer.id if auth_customer else None,
        country=country_param,
        ip_address=ip_address,
        default_country='Egypt',
    )

    delivery_country = country
    user_c_obj = None
    if auth_customer:
        if auth_customer.country and str(auth_customer.country).strip() not in ['None', '', 'null']:
            delivery_country = str(auth_customer.country).strip()
            user_c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_name__iexact=delivery_country) |
                Q(country_iso_alphaTwo_key__iexact=delivery_country)
            ).first()
        if not user_c_obj and auth_customer.countryCode and str(auth_customer.countryCode).strip() not in ['None', '', 'null']:
            code = str(auth_customer.countryCode).strip()
            code_with_plus = code if code.startswith('+') else f"+{code}"
            user_c_obj = models.CountryWithCurrency.objects.filter(
                Q(country_calling_code=code) | Q(country_calling_code=code_with_plus)
            ).first()
            if user_c_obj:
                delivery_country = user_c_obj.country_name

    get_delivery_data = None
    if user_c_obj:
        get_delivery_data = models.DeliveryDayDetail.objects.filter(country=user_c_obj).first()
    if not get_delivery_data:
        get_delivery_data = models.DeliveryDayDetail.objects.filter(
            Q(country__country_name__iexact=delivery_country) |
            Q(country__country_name__iexact=country)
        ).first()

    express_delivery_days = get_delivery_data.express_delivery if (get_delivery_data and get_delivery_data.express_delivery is not None) else 10
    air_delivery_days = get_delivery_data.air_delivery if (get_delivery_data and get_delivery_data.air_delivery is not None) else 25
    ship_delivery_days = get_delivery_data.ship_delivery if (get_delivery_data and get_delivery_data.ship_delivery is not None) else 90

    delay_days_air = product.delay_days_air if product.delay_days_air not in [None, '', 'null'] else 0
    delay_days_ship = product.delay_days_ship if product.delay_days_ship not in [None, '', 'null'] else 0
    delay_days_express = product.delay_days_express if product.delay_days_express not in [None, '', 'null'] else 0

    now = timezone.now()
    date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

    month_map = {
        "january": "janvier", "february": "février", "march": "mars",
        "april": "avril", "may": "mai", "june": "juin",
        "july": "juillet", "august": "août", "september": "septembre",
        "october": "octobre", "november": "novembre", "december": "décembre"
    }

    express_dt = now + timedelta(days=int(express_delivery_days) + int(delay_days_express))
    air_dt = now + timedelta(days=int(air_delivery_days) + int(delay_days_air))
    ship_dt = now + timedelta(days=int(ship_delivery_days) + int(delay_days_ship))

    express_en = f"before {express_dt.strftime('%d').lower()} {express_dt.strftime('%B').lower()}"
    express_fr = f"avant le {express_dt.strftime('%d').lower()} {month_map.get(express_dt.strftime('%B').lower(), express_dt.strftime('%B').lower())}"
    air_en = f"before {air_dt.strftime('%d').lower()} {air_dt.strftime('%B').lower()}"
    air_fr = f"avant le {air_dt.strftime('%d').lower()} {month_map.get(air_dt.strftime('%B').lower(), air_dt.strftime('%B').lower())}"
    ship_en = f"before {ship_dt.strftime('%d').lower()} {ship_dt.strftime('%B').lower()}"
    ship_fr = f"avant le {ship_dt.strftime('%d').lower()} {month_map.get(ship_dt.strftime('%B').lower(), ship_dt.strftime('%B').lower())}"

    reviews_qs = models.ProductReview.objects.filter(product=product.id)
    review_serialiser = ProductReviewSerializer(reviews_qs.order_by('-id')[:5], many=True).data
    review_stats = reviews_qs.aggregate(total_count=Count('id'), total_sum=Sum('rating'))
    total_review = review_stats['total_count'] or 0
    average_review = round(float(review_stats['total_sum'] or 0) / total_review, 1) if total_review > 0 else 0

    slider_data = cache.get_or_set(
        'payment_cargo_slider_active',
        lambda: list(models.PaymentCargoSlider.objects.filter(status='Active')),
        600
    )
    slider_serialser = PaymentCargoSliderSerializer(slider_data, many=True).data

    important_note = cache.get_or_set(
        'important_note_active',
        lambda: models.ImportantNote.objects.filter(status='Active').first(),
        600
    )
    note_serialser = ImportantNoteSerializer(important_note).data if important_note else None

    data = ProductDetailAppSerializer(product, context={'country': country, 'delivery_country': delivery_country}).data

    get_image = models.ProductImage.objects.filter(product=product.id)
    image_serializer = ProductImageSerializer(get_image, many=True).data

    # Collect ALL added images (product_image_1..8 + ProductImage gallery) without duplicates
    all_images = []
    seen_urls = set()
    for i in range(1, 9):
        img_field = getattr(product, f'product_image_{i}', None)
        if img_field:
            try:
                u = img_field.url
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    all_images.append(u)
            except Exception:
                pass
    for img_obj in image_serializer:
        u = img_obj.get('image')
        if u and u not in seen_urls:
            seen_urls.add(u)
            all_images.append(u)

    get_other_specification = models.ProductOtherSpecification.objects.filter(product=product.id)
    other_serializer = ProductOtherSpecificationSerializer(get_other_specification, many=True).data

    data.update({
        'images': all_images,
        'image': image_serializer,
        'other_data': other_serializer,
        'express_delivery_days': express_delivery_days,
        'air_delivery_days': air_delivery_days,
        'ship_delivery_days': ship_delivery_days,
    })

    # Models & variants with localized prices and authenticated cart quantities
    all_models = list(models.ProductModel.objects.filter(product=product.id).order_by('-id'))
    all_variants = list(models.ProductModelVariant.objects.filter(model__in=all_models).order_by('-id'))
    variants_by_model = defaultdict(list)
    for v in all_variants:
        variants_by_model[v.model_id].append(v)

    wishlist_flag = False
    cart_quantities = {}
    total_quantity = 0
    if auth_customer:
        wishlist_flag = models.WishlistDetail.objects.filter(customer=auth_customer.id, product=product.id).exists()
        cart_quantities = dict(models.CartDetail.objects.filter(customer=auth_customer.id, product=product.id).values_list('variant_id', 'quantity'))

    list_model = []
    for m in all_models:
        model_serializer = ProductModelSerializer(m).data
        m_variants = variants_by_model.get(m.id, [])
        list_variant = []
        for v in m_variants:
            variant_serializer = ProductModelVariantSerializer(v, context={'country': country}).data
            if auth_customer:
                cart_qty = cart_quantities.get(v.id, 0)
                try:
                    qty_int = int(cart_qty) if cart_qty not in [None, '', 'null'] else 0
                except (ValueError, TypeError):
                    qty_int = 0
                total_quantity += qty_int
                variant_serializer['cart_quantity'] = qty_int
                variant_serializer['is_in_cart'] = qty_int > 0
            else:
                variant_serializer['cart_quantity'] = 0
                variant_serializer['is_in_cart'] = False
            list_variant.append(variant_serializer)
        model_serializer['variants'] = list_variant
        list_model.append(model_serializer)

    # Related products (subcategory -> category fallback)
    related_qs = models.ProductDetail.objects.none()
    if product.subcategory_id:
        related_qs = models.ProductDetail.objects.filter(
            subcategory_id=product.subcategory_id, status='Active', is_deleted=False
        ).exclude(id=product.id).select_related('category', 'subcategory', 'country_of_origin')[:10]
    if not related_qs.exists() and product.category_id:
        related_qs = models.ProductDetail.objects.filter(
            category_id=product.category_id, status='Active', is_deleted=False
        ).exclude(id=product.id).select_related('category', 'subcategory', 'country_of_origin')[:10]
    list_related_product = WebProductDataSerializer(related_qs, many=True, context={'country': country}).data

    # Authenticated: record & return recently viewed products
    recently_viewed_products = []
    if auth_customer:
        models.RecentlyViewProduct.objects.update_or_create(
            customer_id=auth_customer.id,
            product_id=product.id,
            defaults={'created_at': date_time}
        )
        recent_ids = list(
            models.RecentlyViewProduct.objects.filter(customer_id=auth_customer.id)
            .exclude(product_id=product.id)
            .order_by('-id')
            .values_list('product_id', flat=True)[:10]
        )
        if recent_ids:
            recent_map = {
                p.id: p for p in models.ProductDetail.objects.filter(
                    id__in=recent_ids, status='Active', is_deleted=False
                ).select_related('category', 'subcategory', 'country_of_origin')
            }
            recent_ordered = [recent_map[pid] for pid in recent_ids if pid in recent_map]
            recently_viewed_products = WebProductDataSerializer(recent_ordered, many=True, context={'country': country}).data

    track_user_activity(
        action_type='PRODUCT_VIEW',
        customer_id=auth_customer.id if auth_customer else None,
        product_id=product.id,
        product_name=product.product_name,
        country=country,
        ip_address=ip_address,
    )

    product_tiers, list_model = _attach_price_tiers_to_models(product.id, list_model, country_name=country)
    data['price_tiers'] = product_tiers
    data['has_price_tiers'] = bool(product_tiers)

    # Resolve selected quantity & optional variant for quantity-wise slab pricing
    try:
        min_qty = max(int(product.min_order_quantity or 1), 1)
    except (ValueError, TypeError):
        min_qty = 1
    try:
        raw_qty = python_data.get('quantity')
        selected_qty = max(int(raw_qty), 1) if raw_qty not in [None, '', 'null', 'None'] else min_qty
    except (ValueError, TypeError):
        selected_qty = min_qty

    selected_variant_id = python_data.get('variant_id') or python_data.get('variant')
    selected_variant = None
    if selected_variant_id not in [None, '', 'null', 'None']:
        selected_variant = models.ProductModelVariant.objects.filter(
            id=selected_variant_id, model__product_id=product.id
        ).first()

    from diabaApp.serializer import format_product_price

    # Attach selected-quantity pricing to each variant
    has_positive_variant_price = False
    for m_dict in list_model:
        for v_dict in m_dict.get('variants', []):
            v_tiers = v_dict.get('price_tiers') or []
            v_dict['has_price_tiers'] = bool(v_tiers)
            vid = v_dict.get('id')
            v_obj = next((v for v in all_variants if v.id == vid), None)
            v_usd, v_matched_tier = get_unit_price_for_quantity(product, selected_qty, variant=v_obj)
            if v_usd > 0:
                has_positive_variant_price = True
            v_dict['selected_quantity'] = selected_qty
            v_dict['selected_unit_price'] = format_product_price(v_usd, country_name=country, as_raw_number=True)
            v_dict['selected_unit_price_view'] = format_product_price(v_usd, country_name=country, as_raw_number=False)
            v_dict['selected_total_price'] = format_product_price(v_usd * selected_qty, country_name=country, as_raw_number=True)
            v_dict['selected_total_price_view'] = format_product_price(v_usd * selected_qty, country_name=country, as_raw_number=False)
            v_dict['matched_tier'] = serialize_price_tiers([v_matched_tier], country_name=country)[0] if v_matched_tier else None

    unit_price_usd, matched_tier = get_unit_price_for_quantity(product, selected_qty, variant=selected_variant)
    is_inquiry_product = bool(getattr(product, 'is_inquiry', False)) or (
        unit_price_usd <= 0 and not has_positive_variant_price and not product_tiers
    )

    if is_inquiry_product and unit_price_usd <= 0:
        selected_pricing = {
            'quantity': selected_qty,
            'variant_id': selected_variant.id if selected_variant else None,
            'unit_price_usd': 0.0,
            'unit_price': 0,
            'unit_price_view': format_product_price(0, country_name=country, as_raw_number=False),
            'total_price': 0,
            'total_price_view': format_product_price(0, country_name=country, as_raw_number=False),
            'matched_tier': None,
            'is_inquiry': True,
            'price_on_request': True,
        }
    else:
        selected_pricing = {
            'quantity': selected_qty,
            'variant_id': selected_variant.id if selected_variant else None,
            'unit_price_usd': unit_price_usd,
            'unit_price': format_product_price(unit_price_usd, country_name=country, as_raw_number=True),
            'unit_price_view': format_product_price(unit_price_usd, country_name=country, as_raw_number=False),
            'total_price': format_product_price(unit_price_usd * selected_qty, country_name=country, as_raw_number=True),
            'total_price_view': format_product_price(unit_price_usd * selected_qty, country_name=country, as_raw_number=False),
            'matched_tier': serialize_price_tiers([matched_tier], country_name=country)[0] if matched_tier else None,
            'is_inquiry': is_inquiry_product,
            'price_on_request': False,
        }

    inquiry_setting = cache.get_or_set(
        'inquiry_setting_first',
        lambda: models.InquirySetting.objects.all().first(),
        300,
    )
    inquiry_info = {
        'is_inquiry': is_inquiry_product,
        'can_add_to_cart': not is_inquiry_product,
        'requires_inquiry': is_inquiry_product,
        'inquiry_endpoint': '/api/web_product_inquiry_create/',
        'is_free_inquiry': bool(inquiry_setting.free_inquiry) if inquiry_setting else False,
        'inquiry_price': float(inquiry_setting.inquiry_price) if (inquiry_setting and inquiry_setting.inquiry_price is not None) else 0.0,
        'inquiry_currency': (inquiry_setting.inquiry_currency or 'XOF').upper() if inquiry_setting else 'XOF',
        'prefill': {
            'product_id': product.id,
            'product_name': product.product_name,
            'product_name_french': product.product_name_french,
            'quantity': selected_qty,
            'image': all_images[0] if all_images else None,
        },
    }

    data['product_ref'] = generate_product_ref(product.id)
    data['is_inquiry'] = is_inquiry_product
    data['can_add_to_cart'] = not is_inquiry_product
    data['selected_pricing'] = selected_pricing
    data['inquiry_info'] = inquiry_info

    is_in_cart = total_quantity > 0
    if not is_in_cart and cart_quantities:
        for q_val in cart_quantities.values():
            try:
                if int(q_val or 0) > 0:
                    is_in_cart = True
                    break
            except (TypeError, ValueError):
                pass
    data['is_in_cart'] = is_in_cart

    res = {
        'status': True,
        'is_authenticated': bool(auth_customer),
        'is_in_cart': is_in_cart,
        'is_inquiry': is_inquiry_product,
        'can_add_to_cart': not is_inquiry_product,
        'data': data,
        'models': list_model,
        'price_tiers': product_tiers,
        'selected_pricing': selected_pricing,
        'inquiry_info': inquiry_info,
        'list_related_product': list_related_product,
        'recently_viewed_products': recently_viewed_products,
        'wishlist_flag': wishlist_flag,
        'total_quantity': total_quantity,
        'express_en': express_en,
        'express_fr': express_fr,
        'air_en': air_en,
        'air_fr': air_fr,
        'ship_en': ship_en,
        'ship_fr': ship_fr,
        'express_delivery': express_delivery_days,
        'air_delivery': air_delivery_days,
        'ship_delivery': ship_delivery_days,
        'express_delivery_days': express_delivery_days,
        'air_delivery_days': air_delivery_days,
        'ship_delivery_days': ship_delivery_days,
        'delivery_days': {
            'express': express_delivery_days,
            'air': air_delivery_days,
            'ship': ship_delivery_days
        },
        'total_review': total_review,
        'average_review': average_review,
        'review_data': review_serialiser,
        'payment_cargo_slider': slider_serialser,
        'important_note': note_serialser,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _attach_price_tiers_to_models(product_id, list_model, country_name='Egypt'):
    """Batch-load ProductPriceTier rows for a product and attach them to product & variants."""
    all_tiers = list(
        models.ProductPriceTier.objects.filter(
            product_id=product_id,
            status='Active',
            is_deleted=False,
        ).order_by('min_quantity', 'id')
    )
    by_variant = defaultdict(list)
    for t in all_tiers:
        by_variant[t.variant_id].append(t)

    product_tiers = serialize_price_tiers(by_variant.get(None, []), country_name=country_name)
    for m_dict in list_model:
        for v_dict in m_dict.get('variants', []):
            vid = v_dict.get('id')
            v_dict['price_tiers'] = serialize_price_tiers(by_variant.get(vid, []), country_name=country_name)
    return product_tiers, list_model


def _parse_json_or_params(request):
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


@csrf_exempt
def product_price_tier_save(request):
    """
    Create or replace quantity-wise price tiers for a product (or specific variant).
    Endpoint: /api/product_price_tier_save/
    Body: {product_id, variant_id (optional), price_tiers: [{min_quantity, max_quantity, price}], replace: true}
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    tiers_data = data.get('price_tiers')
    replace = data.get('replace', True)

    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    product = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
    if not product:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Product not found'}), content_type='application/json', status=404)

    variant = None
    if variant_id not in [None, '', 'null']:
        variant = models.ProductModelVariant.objects.filter(id=variant_id, product=product, is_deleted=False).first()
        if not variant:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Variant not found for this product'}), content_type='application/json', status=404)

    saved, err = validate_and_save_price_tiers(product, tiers_data, variant=variant, replace=bool(replace))
    if err:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': err}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Price tiers saved successfully',
            'data': serialize_price_tiers(saved, country_name='Egypt'),
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def product_price_tier_list(request):
    """
    List active quantity-wise price tiers for a product (and optional variant), converted to user currency.
    Endpoint: /api/product_price_tier_list/
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')
    if product_id in [None, '', 'null']:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'product_id is required'}), content_type='application/json', status=400)

    country = resolve_customer_country(
        currency_code=data.get('currencyCode') or data.get('currency'),
        country_calling_code=data.get('countryCallingCode'),
        country=data.get('countryName'),
        ip_address=data.get('ip_address') or request.META.get('REMOTE_ADDR'),
        default_country='Egypt',
    )

    vid = variant_id if variant_id not in [None, '', 'null'] else None
    tiers = get_active_price_tiers(product_id, variant_id=vid)
    serialized = serialize_price_tiers(tiers, country_name=country)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': serialized,
            'country': country,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )


@csrf_exempt
def product_price_tier_delete(request):
    """
    Soft-delete a specific price tier by id, or all tiers for (product_id, variant_id).
    Endpoint: /api/product_price_tier_delete/
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    data = _parse_json_or_params(request)
    tier_id = data.get('id') or data.get('tier_id')
    product_id = data.get('product_id') or data.get('product')
    variant_id = data.get('variant_id') or data.get('variant')

    if tier_id not in [None, '', 'null']:
        updated = models.ProductPriceTier.objects.filter(id=tier_id, is_deleted=False).update(
            is_deleted=True, status='Inactive'
        )
        if not updated:
            return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Price tier not found'}), content_type='application/json', status=404)
    elif product_id not in [None, '', 'null']:
        qs = models.ProductPriceTier.objects.filter(product_id=product_id, is_deleted=False)
        if variant_id not in [None, '', 'null']:
            qs = qs.filter(variant_id=variant_id)
        else:
            qs = qs.filter(variant__isnull=True)
        qs.update(is_deleted=True, status='Inactive')
    else:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'id or product_id is required'}), content_type='application/json', status=400)

    return HttpResponse(
        JSONRenderer().render({'status': True, 'message': 'Price tier deleted successfully'}),
        content_type='application/json',
        status=200,
    )


def _get_web_search_context(request, data):
    currency_code = data.get('currencyCode') or data.get('currency')
    country_calling_code = data.get('countryCallingCode')
    country_name_param = data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = data.get('user_id') or data.get('customer') or data.get('customer_id')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )
    return country_name, user_id, ip_address


@csrf_exempt
def web_search_suggestions(request):
    """
    GET / POST /api/web_search_suggestions/
    Two-tier web search autocomplete with unaccented & spelling-mistake matching:
      1. Priority 1: Matching product names (ProductDetail).
      2. Priority 2 (fallback if no product matches): Matching categories & subcategories.
    Paginated with `page_number` and `row_data`.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 10), 1), 50)
    except (ValueError, TypeError):
        row_size = 10

    if not search_str:
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Empty search query',
                'match_type': 'none',
                'data': [],
                'total_records': 0,
                'current_page': page_number,
                'total_pages': 1,
            }),
            content_type='application/json',
            status=200,
        )

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    # Priority 1: Product name search (unaccent + fuzzy/trigram)
    matched_ids = smart_product_search(
        search_str,
        base_queryset=base_qs,
        enable_ai=False,
        return_ids=True,
    )

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    if matched_ids:
        total_records = len(matched_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        page_ids = matched_ids[first_row:last_row]
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=page_ids).only(
                'id', 'product_name', 'product_name_french', 'product_image_1'
            )
        }
        items = []
        for pid in page_ids:
            p = prod_map.get(pid)
            if not p:
                continue
            img_url = None
            try:
                img_url = p.product_image_1.url if p.product_image_1 else None
            except Exception:
                img_url = None
            items.append({
                'type': 'product',
                'id': p.id,
                'product_ref': generate_product_ref(p.id),
                'title': p.product_name,
                'title_french': p.product_name_french,
                'image': img_url,
            })

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Product suggestions retrieved successfully',
                'match_type': 'product',
                'data': items,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )

    # Priority 2: Fallback to Category & Subcategory (unaccent + spelling mistake)
    norm_query = _normalize_unaccent(search_str)
    scored_cats = []

    for cat in models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort']
    ):
        score = max(
            _fuzzy_tag_score(norm_query, cat.category),
            _fuzzy_tag_score(norm_query, cat.category_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = cat.image.url if cat.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 1, cat.id, {
                'type': 'category',
                'id': cat.id,
                'title': cat.category,
                'title_french': cat.category_french,
                'image': img_url,
            }))

    for sub in models.SubCategoryDetail.objects.filter(status='Active').select_related('category'):
        if sub.category and sub.category.category in ['Univers Intime et Confort', 'Intimate Universe and Comfort']:
            continue
        score = max(
            _fuzzy_tag_score(norm_query, sub.subcategory),
            _fuzzy_tag_score(norm_query, sub.subcategory_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = sub.image.url if sub.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 0, sub.id, {
                'type': 'subcategory',
                'id': sub.id,
                'title': sub.subcategory,
                'title_french': sub.subcategory_french,
                'category_id': sub.category_id,
                'image': img_url,
            }))

    scored_cats.sort(key=lambda item: (-item[0], -item[1], item[2]))
    total_records = len(scored_cats)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    page_items = [entry[3] for entry in scored_cats[first_row:last_row]]

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Category and subcategory suggestions retrieved successfully',
            'match_type': 'category_subcategory' if total_records > 0 else 'none',
            'data': page_items,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_results(request):
    """
    GET / POST /api/web_search_results/
    Paginated product results when user clicks a suggestion (type='product'|'category'|'subcategory', id)
    or submits a free-text search query (`search` / `q`).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    item_type = str(data.get('type') or '').strip().lower()
    item_id = data.get('id')
    if item_id in [None, '', 'null', 'None']:
        item_id = None
    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    page_products = []
    total_records = 0

    if item_type == 'product' and item_id is not None:
        clicked_prod = base_qs.filter(id=item_id).first()
        if clicked_prod:
            result_qs = _expand_product_with_related(base_qs, clicked_prod)
            total_records = result_qs.count()
            page_products = list(result_qs[first_row:last_row])
    elif item_type == 'category' and item_id is not None:
        result_qs = base_qs.filter(category_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif item_type == 'subcategory' and item_id is not None:
        result_qs = base_qs.filter(subcategory_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif search_str:
        matched_ids = smart_product_search(
            search_str,
            base_queryset=base_qs,
            return_ids=True,
        )
        if not matched_ids:
            norm_query = _normalize_unaccent(search_str)
            cat_ids = [
                c.id for c in models.CategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, c.category), _fuzzy_tag_score(norm_query, c.category_french)) > 0.0
            ]
            sub_ids = [
                s.id for s in models.SubCategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, s.subcategory), _fuzzy_tag_score(norm_query, s.subcategory_french)) > 0.0
            ]
            if cat_ids or sub_ids:
                fallback_qs = base_qs.filter(Q(category_id__in=cat_ids) | Q(subcategory_id__in=sub_ids)).order_by('-id')
                matched_ids = list(fallback_qs.values_list('id', flat=True))

        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)}
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
    else:
        result_qs = base_qs.order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])

    if search_str or item_id is not None:
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=search_str or f"{item_type}:{item_id}",
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={'type': item_type or 'text', 'id': item_id, 'results_count': total_records},
        )

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Search results retrieved successfully',
            'data': serialized,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )


def _get_web_search_context(request, data):
    currency_code = data.get('currencyCode') or data.get('currency')
    country_calling_code = data.get('countryCallingCode')
    country_name_param = data.get('countryName')
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    ip_address = (
        data.get('ip_address')
        or (forwarded_for.split(',')[0].strip() if forwarded_for else None)
        or request.META.get('HTTP_X_REAL_IP')
        or request.META.get('REMOTE_ADDR')
    )
    user_id = data.get('user_id') or data.get('customer') or data.get('customer_id')
    if not user_id:
        try:
            from diabaApp.auth_helper import get_authenticated_customer
            auth_cust, _ = get_authenticated_customer(request, allow_body_fallback=False)
            if auth_cust:
                user_id = auth_cust.id
        except Exception:
            pass

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        user_id=user_id,
        country=country_name_param,
        ip_address=ip_address,
        default_country='Egypt',
    )
    return country_name, user_id, ip_address


@csrf_exempt
def web_search_suggestions(request):
    """
    GET / POST /api/web_search_suggestions/
    Two-tier web search autocomplete with unaccented & spelling-mistake matching:
      1. Priority 1: Matching product names (ProductDetail).
      2. Priority 2 (fallback if no product matches): Matching categories & subcategories.
    Paginated with `page_number` and `row_data`.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 10), 1), 50)
    except (ValueError, TypeError):
        row_size = 10

    if not search_str:
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Empty search query',
                'match_type': 'none',
                'data': [],
                'total_records': 0,
                'current_page': page_number,
                'total_pages': 1,
            }),
            content_type='application/json',
            status=200,
        )

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    # Priority 1: Product name search (unaccent + fuzzy/trigram)
    matched_ids = smart_product_search(
        search_str,
        base_queryset=base_qs,
        enable_ai=False,
        return_ids=True,
    )

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    if matched_ids:
        total_records = len(matched_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        page_ids = matched_ids[first_row:last_row]
        prod_map = {
            p.id: p
            for p in models.ProductDetail.objects.filter(id__in=page_ids).only(
                'id', 'product_name', 'product_name_french', 'product_image_1'
            )
        }
        items = []
        for pid in page_ids:
            p = prod_map.get(pid)
            if not p:
                continue
            img_url = None
            try:
                img_url = p.product_image_1.url if p.product_image_1 else None
            except Exception:
                img_url = None
            items.append({
                'type': 'product',
                'id': p.id,
                'product_ref': generate_product_ref(p.id),
                'title': p.product_name,
                'title_french': p.product_name_french,
                'image': img_url,
            })

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Product suggestions retrieved successfully',
                'match_type': 'product',
                'data': items,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )

    # Priority 2: Fallback to Category & Subcategory (unaccent + spelling mistake)
    norm_query = _normalize_unaccent(search_str)
    scored_cats = []

    for cat in models.CategoryDetail.objects.filter(status='Active').exclude(
        category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort']
    ):
        score = max(
            _fuzzy_tag_score(norm_query, cat.category),
            _fuzzy_tag_score(norm_query, cat.category_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = cat.image.url if cat.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 1, cat.id, {
                'type': 'category',
                'id': cat.id,
                'title': cat.category,
                'title_french': cat.category_french,
                'image': img_url,
            }))

    for sub in models.SubCategoryDetail.objects.filter(status='Active').select_related('category'):
        if sub.category and sub.category.category in ['Univers Intime et Confort', 'Intimate Universe and Comfort']:
            continue
        score = max(
            _fuzzy_tag_score(norm_query, sub.subcategory),
            _fuzzy_tag_score(norm_query, sub.subcategory_french),
        )
        if score > 0.0:
            img_url = None
            try:
                img_url = sub.image.url if sub.image else None
            except Exception:
                img_url = None
            scored_cats.append((score, 0, sub.id, {
                'type': 'subcategory',
                'id': sub.id,
                'title': sub.subcategory,
                'title_french': sub.subcategory_french,
                'category_id': sub.category_id,
                'image': img_url,
            }))

    scored_cats.sort(key=lambda item: (-item[0], -item[1], item[2]))
    total_records = len(scored_cats)
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    page_items = [entry[3] for entry in scored_cats[first_row:last_row]]

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Category and subcategory suggestions retrieved successfully',
            'match_type': 'category_subcategory' if total_records > 0 else 'none',
            'data': page_items,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_results(request):
    """
    GET / POST /api/web_search_results/
    Paginated product results when user clicks a suggestion (type='product'|'category'|'subcategory', id)
    or submits a free-text search query (`search` / `q`).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_json_or_params(request)
    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    first_row = (page_number - 1) * row_size
    last_row = page_number * row_size

    item_type = str(data.get('type') or '').strip().lower()
    item_id = data.get('id')
    if item_id in [None, '', 'null', 'None']:
        item_id = None
    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    raw_search = (
        data.get('search')
        or data.get('q')
        or data.get('search_key')
        or data.get('keyword')
        or ''
    )
    search_str = re.sub(r'\s+', ' ', str(raw_search)).strip()
    if search_str.lower() in ('null', 'none'):
        search_str = ''

    base_qs = (
        models.ProductDetail.objects.filter(
            status='Active',
            is_deleted=False,
            product_verification='Approved',
        )
        .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
        .select_related('category', 'subcategory', 'country_of_origin')
    )
    if country_id is not None:
        base_qs = base_qs.filter(available_country=country_id)

    page_products = []
    total_records = 0

    if item_type == 'product' and item_id is not None:
        clicked_prod = base_qs.filter(id=item_id).first()
        if clicked_prod:
            result_qs = _expand_product_with_related(base_qs, clicked_prod)
            total_records = result_qs.count()
            page_products = list(result_qs[first_row:last_row])
    elif item_type == 'category' and item_id is not None:
        result_qs = base_qs.filter(category_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif item_type == 'subcategory' and item_id is not None:
        result_qs = base_qs.filter(subcategory_id=item_id).order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])
    elif search_str:
        matched_ids = smart_product_search(
            search_str,
            base_queryset=base_qs,
            return_ids=True,
        )
        if not matched_ids:
            norm_query = _normalize_unaccent(search_str)
            cat_ids = [
                c.id for c in models.CategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, c.category), _fuzzy_tag_score(norm_query, c.category_french)) > 0.0
            ]
            sub_ids = [
                s.id for s in models.SubCategoryDetail.objects.filter(status='Active')
                if max(_fuzzy_tag_score(norm_query, s.subcategory), _fuzzy_tag_score(norm_query, s.subcategory_french)) > 0.0
            ]
            if cat_ids or sub_ids:
                fallback_qs = base_qs.filter(Q(category_id__in=cat_ids) | Q(subcategory_id__in=sub_ids)).order_by('-id')
                matched_ids = list(fallback_qs.values_list('id', flat=True))

        total_records = len(matched_ids)
        page_ids = matched_ids[first_row:last_row]
        if page_ids:
            prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)}
            page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]
    else:
        result_qs = base_qs.order_by('-id')
        total_records = result_qs.count()
        page_products = list(result_qs[first_row:last_row])

    if search_str or item_id is not None:
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=search_str or f"{item_type}:{item_id}",
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={'type': item_type or 'text', 'id': item_id, 'results_count': total_records},
        )

    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Search results retrieved successfully',
            'data': serialized,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_search_by_image(request):
    """
    POST /api/web_search_by_image/
    Website visual product search using CLIP + FAISS.
    Accepts multipart/form-data with `image` file and optional
    `currencyCode`, `countryName`, `countryCallingCode`, `country_id`, `page_number`, `row_data`.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    data = {}
    for k, v in request.POST.items():
        data[k] = v
    for k, v in request.GET.items():
        data.setdefault(k, v)

    image_file = request.FILES.get('image')
    if not image_file:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'image file is required'}),
            content_type='application/json',
            status=400,
        )

    country_name, user_id, ip_address = _get_web_search_context(request, data)

    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = min(max(int(data.get('row_data') or data.get('row_size') or 20), 1), 50)
    except (ValueError, TypeError):
        row_size = 20

    country_id = data.get('country_id')
    if country_id in [None, '', 'null', 'None']:
        country_id = None

    try:
        query_vector = extract_features_from_file(image_file)
        if query_vector is None or query_vector.size == 0:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Failed to extract image features'}),
                content_type='application/json',
                status=400,
            )

        query_vector = np.asarray(query_vector, dtype='float32').reshape(1, -1)
        norm = np.linalg.norm(query_vector, axis=1, keepdims=True)
        if norm[0][0] > 0:
            query_vector = query_vector / norm

        index, ids = get_faiss_index()
        if index is None or ids is None:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'FAISS index unavailable'}),
                content_type='application/json',
                status=500,
            )

        results = search_similar_products(query_vector=query_vector, index=index, ids=ids, top_k=50)
        final_results = rank_products(results) if results else []

        base_qs = (
            models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
                product_verification='Approved',
            )
            .exclude(category__category__in=['Univers Intime et Confort', 'Intimate Universe and Comfort'])
            .select_related('category', 'subcategory', 'country_of_origin')
        )
        if country_id is not None:
            base_qs = base_qs.filter(available_country=country_id)

        similarity_map = {}
        ordered_ids = []
        dominant_subcategory = ''
        is_fallback = False

        if final_results:
            for item in final_results:
                pid = item.get('id')
                if pid and pid not in similarity_map:
                    similarity_map[pid] = item.get('similarity')
                    ordered_ids.append(pid)

            valid_ids = set(base_qs.filter(id__in=ordered_ids).values_list('id', flat=True))
            ordered_ids = [pid for pid in ordered_ids if pid in valid_ids]

            subcategories = [p.get('subcategory') for p in final_results if p.get('subcategory')]
            if subcategories:
                dominant_subcategory = Counter(subcategories).most_common(1)[0][0]

        if not ordered_ids:
            is_fallback = True
            ordered_ids = list(base_qs.order_by('-id').values_list('id', flat=True)[:20])

        total_records = len(ordered_ids)
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        first_row = (page_number - 1) * row_size
        last_row = page_number * row_size
        page_ids = ordered_ids[first_row:last_row]

        prod_map = {p.id: p for p in base_qs.filter(id__in=page_ids)} if page_ids else {}
        page_products = [prod_map[pid] for pid in page_ids if pid in prod_map]

        serialized = WebProductDataSerializer(page_products, many=True, context={'country': country_name}).data
        for item_dict in serialized:
            pid = item_dict.get('id')
            if pid in similarity_map:
                item_dict['similarity'] = round(float(similarity_map[pid]), 4)

        top_sim = max(similarity_map.values()) if similarity_map else 0.0
        track_user_activity(
            action_type='SEARCH',
            customer_id=user_id,
            search_keyword=dominant_subcategory or 'image_search',
            country=country_name,
            device_type='web',
            ip_address=ip_address,
            metadata={
                'search_type': 'image',
                'predicted_subcategory': dominant_subcategory,
                'top_similarity': round(float(top_sim), 4),
                'results_count': total_records,
                'is_fallback': is_fallback,
            },
        )

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Image search results retrieved successfully',
                'predicted_subcategory': dominant_subcategory,
                'is_fallback': is_fallback,
                'data': serialized,
                'total_records': total_records,
                'current_page': page_number,
                'total_pages': total_pages,
            }),
            content_type='application/json',
            status=200,
        )
    except Exception as exc:
        logger.exception("web_search_by_image error: %s", exc)
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': str(exc)}),
            content_type='application/json',
            status=500,
        )