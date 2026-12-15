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
from PIL import Image
from io import BytesIO
import os 
from diabaApp.serializer import ProductRequestSerializer, WebProductDataSerializer, CartDetailSerializer
from diabaApp.utils import track_user_activity, resolve_customer_country
from diabaApp.auth_helper import strict_customer_token_required



@csrf_exempt
def add_to_wishlist(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        customer = python_data.get('customer')
        product = python_data.get('product')

        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        check_customer = models.CustomerDetail.objects.filter(id =customer).count()
        if check_customer == 1:
            check_product = models.ProductDetail.objects.filter(id = product).count()
            if check_product == 1:
                prod_obj = models.ProductDetail.objects.filter(id=product).first()
                product_name = prod_obj.product_name if prod_obj else None

                check_wishlist = models.WishlistDetail.objects.filter(customer= customer,product=product).count()
                if check_wishlist == 0:
                    create = models.WishlistDetail.objects.create(
                        customer_id= customer,
                        product_id=product,
                        created_at = date_time
                    ).save()
                    
                    track_user_activity(
                        action_type='PRODUCT_WISHLIST',
                        customer_id=customer,
                        product_id=product,
                        product_name=product_name,
                        metadata={'action': 'added_to_wishlist'},
                        ip_address=request.META.get('REMOTE_ADDR')
                    )

                    res={
                        'message':"Product successfully added to your wishlist."
                    }
                    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

                if check_wishlist == 1:
                    delete_data = models.WishlistDetail.objects.get(customer_id= customer,product_id=product)
                    delete_data.delete()

                    track_user_activity(
                        action_type='PRODUCT_WISHLIST',
                        customer_id=customer,
                        product_id=product,
                        product_name=product_name,
                        metadata={'action': 'removed_from_wishlist'},
                        ip_address=request.META.get('REMOTE_ADDR')
                    )

                    res={
                        'message':"Product removed from your wishlist."
                    }
                    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

                else:
                    res={
                        'message':"Something Went Wrong."
                    }
                    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)
            else:
                res={
                    'message':"Please Enter Valid Product."
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)
        else:
            res={
                'message':"Please Enter Valid Customer."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)


@csrf_exempt
def add_to_cart(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))


        all_cart = python_data.get('cart')

        for cart in all_cart:
            customer = cart.get('customer')
            product = cart.get('product')
            variant = cart.get('variant')
            quantity = cart.get('quantity')
            shipping_via = cart.get('shipping_via')

            # print(python_data, 'python_data')
            now = datetime.now()
            date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

            check_customer = models.CustomerDetail.objects.filter(id =customer).count()
            if check_customer == 1:
                check_product = models.ProductDetail.objects.filter(id = product).count()
                if check_product == 1:
                    prod_obj = models.ProductDetail.objects.filter(id=product).first()
                    product_name = prod_obj.product_name if prod_obj else None

                    check_cart = models.CartDetail.objects.filter(customer= customer,product=product, variant = variant).count()
                    # print(check_cart, 'check_cartcheck_cart')
                    if check_cart == 0:
                        create = models.CartDetail.objects.create(
                            customer_id= customer,
                            product_id=product,
                            variant_id =variant,
                            quantity = quantity,
                            shipping_via = shipping_via,
                            created_at = date_time
                        ).save()
                        
                        track_user_activity(
                            action_type='ADD_TO_CART',
                            customer_id=customer,
                            product_id=product,
                            product_name=product_name,
                            metadata={'variant_id': variant, 'quantity': quantity, 'shipping_via': shipping_via},
                            ip_address=request.META.get('REMOTE_ADDR')
                        )

                        res={
                            'message':"Product successfully added to your cart."
                        }
                        # return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

                    if check_cart == 1:
                        cart_id = models.CartDetail.objects.filter(customer= customer,product=product, variant = variant).values_list('id', flat=True)[0]
                        variant_quantity = models.CartDetail.objects.filter(id = cart_id).values_list('quantity', flat=True)[0]
                        # print(variant_quantity, 'variant_quantity')
                        add_variant = int(variant_quantity) + quantity

                        cart_update = models.CartDetail.objects.get(id = cart_id)
                        cart_update.quantity = add_variant
                        cart_update.save()
                        
                        track_user_activity(
                            action_type='ADD_TO_CART',
                            customer_id=customer,
                            product_id=product,
                            product_name=product_name,
                            metadata={'variant_id': variant, 'quantity': add_variant, 'shipping_via': shipping_via, 'action': 'update_qty'},
                            ip_address=request.META.get('REMOTE_ADDR')
                        )

                        res={
                            'message':"Product successfully added to your cart."
                        }
                        # return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

@csrf_exempt
def product_remove_from_cart(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        cart = python_data.get('cart')
        
        check_cart = models.CartDetail.objects.filter(id= cart).count()
        if check_cart == 1:
            cart_data = models.CartDetail.objects.get(id = cart)
            customer_id = cart_data.customer_id
            product_id = cart_data.product_id
            product_name = cart_data.product.product_name if cart_data.product else None

            track_user_activity(
                action_type='REMOVE_FROM_CART',
                customer_id=customer_id,
                product_id=product_id,
                product_name=product_name,
                metadata={'cart_id': cart, 'quantity': cart_data.quantity},
                ip_address=request.META.get('REMOTE_ADDR')
            )

            cart_data.delete()

            res={
                'message':"Product Remove From Cart."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res={
                'message':"Someting went wrong."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)


def _extract_web_wishlist_params(request):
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
@strict_customer_token_required
def web_wishlist_toggle(request):
    """
    POST /api/web_wishlist_toggle/
    JWT-authenticated web endpoint to add/remove a product in the logged-in customer's wishlist.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_web_wishlist_params(request)
    product_id = params.get('product_id') or params.get('product')
    if product_id in [None, '', 'null']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'product_id is required.'}),
            content_type='application/json',
            status=400,
        )

    prod_obj = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
    if not prod_obj:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Product not found.'}),
            content_type='application/json',
            status=404,
        )

    customer_id = request.customer.id
    existing = models.WishlistDetail.objects.filter(customer_id=customer_id, product_id=prod_obj.id)
    if existing.exists():
        existing.delete()
        track_user_activity(
            action_type='PRODUCT_WISHLIST',
            customer_id=customer_id,
            product_id=prod_obj.id,
            product_name=prod_obj.product_name,
            metadata={'action': 'removed_from_wishlist', 'source': 'web'},
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'in_wishlist': False,
                'product_id': prod_obj.id,
                'message': 'Product removed from your wishlist.',
            }),
            content_type='application/json',
            status=200,
        )

    models.WishlistDetail.objects.create(
        customer_id=customer_id,
        product_id=prod_obj.id,
        created_at=timezone.now().strftime('%Y-%m-%d, %H:%M:%S'),
    )
    track_user_activity(
        action_type='PRODUCT_WISHLIST',
        customer_id=customer_id,
        product_id=prod_obj.id,
        product_name=prod_obj.product_name,
        metadata={'action': 'added_to_wishlist', 'source': 'web'},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'in_wishlist': True,
            'product_id': prod_obj.id,
            'message': 'Product successfully added to your wishlist.',
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@strict_customer_token_required
def web_customer_wishlist(request):
    """
    GET / POST /api/web_customer_wishlist/
    JWT-authenticated web endpoint returning the logged-in customer's wishlist with localized prices.
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_web_wishlist_params(request)
    try:
        page_number = max(int(params.get('page_number') or params.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(params.get('row_data') or params.get('row_size') or params.get('page_size') or 10), 1)
    except (ValueError, TypeError):
        row_size = 10

    currency_code = params.get('currencyCode') or params.get('currency')
    country_calling_code = params.get('countryCallingCode')
    country_param = params.get('countryName')
    ip_address = params.get('ip_address') or request.META.get('REMOTE_ADDR')
    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        country=country_param,
        ip_address=ip_address,
        user_id=request.customer.id,
    )

    wishlist_qs = (
        models.WishlistDetail.objects.filter(
            customer_id=request.customer.id,
            product__isnull=False,
            product__is_deleted=False,
        )
        .select_related('product', 'product__category', 'product__subcategory', 'product__country_of_origin')
        .order_by('-id')
    )
    total_records = wishlist_qs.count()
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    last_row = row_size * page_number
    first_row = last_row - row_size

    page_items = list(wishlist_qs[first_row:last_row])
    products = [item.product for item in page_items]
    serialized_products = WebProductDataSerializer(products, many=True, context={'country': country_name}).data

    data = []
    for wishlist_item, product_data in zip(page_items, serialized_products):
        entry = dict(product_data)
        entry['wishlist_id'] = wishlist_item.id
        entry['wishlist_created_at'] = wishlist_item.created_at
        entry['is_wishlisted'] = True
        data.append(entry)

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Wishlist retrieved successfully',
            'data': data,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@strict_customer_token_required
def web_cart_add(request):
    """
    POST /api/web_cart_add/
    JWT-authenticated web endpoint to add item(s) to the logged-in customer's cart.
    Accepts either { product_id, variant_id, quantity, shipping_via } or { cart: [...] }.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_web_wishlist_params(request)
    items = params.get('cart') if isinstance(params.get('cart'), list) else [params]
    customer_id = request.customer.id
    date_time = timezone.now().strftime('%Y-%m-%d, %H:%M:%S')

    last_cart_obj = None
    added_count = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        product_id = item.get('product_id') or item.get('product')
        variant_id = item.get('variant_id') or item.get('variant') or None
        shipping_via = item.get('shipping_via') or 'By Air'
        try:
            qty = max(int(item.get('quantity') or 1), 1)
        except (ValueError, TypeError):
            qty = 1

        if product_id in [None, '', 'null']:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'product_id is required.'}),
                content_type='application/json',
                status=400,
            )

        prod_obj = models.ProductDetail.objects.filter(id=product_id, is_deleted=False).first()
        if not prod_obj:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Product not found.'}),
                content_type='application/json',
                status=404,
            )

        if variant_id in ['', 'null']:
            variant_id = None
        if variant_id is not None:
            if not models.ProductModelVariant.objects.filter(id=variant_id, product_id=prod_obj.id, is_deleted=False).exists():
                return HttpResponse(
                    JSONRenderer().render({'status': False, 'message': 'Variant not found for this product.'}),
                    content_type='application/json',
                    status=404,
                )

        existing = models.CartDetail.objects.filter(
            customer_id=customer_id,
            product_id=prod_obj.id,
            variant_id=variant_id,
        ).first()

        if existing:
            existing.quantity = int(existing.quantity or 0) + qty
            if item.get('shipping_via'):
                existing.shipping_via = shipping_via
            existing.save()
            last_cart_obj = existing
            action_meta = 'update_qty'
        else:
            last_cart_obj = models.CartDetail.objects.create(
                customer_id=customer_id,
                product_id=prod_obj.id,
                variant_id=variant_id,
                quantity=qty,
                shipping_via=shipping_via,
                created_at=date_time,
            )
            action_meta = 'added'

        added_count += 1
        track_user_activity(
            action_type='ADD_TO_CART',
            customer_id=customer_id,
            product_id=prod_obj.id,
            product_name=prod_obj.product_name,
            metadata={
                'variant_id': variant_id,
                'quantity': last_cart_obj.quantity,
                'shipping_via': shipping_via,
                'action': action_meta,
                'source': 'web',
            },
            ip_address=request.META.get('REMOTE_ADDR'),
        )

    total_cart_items = models.CartDetail.objects.filter(customer_id=customer_id).count()
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Product successfully added to your cart.',
            'cart_id': last_cart_obj.id if last_cart_obj else None,
            'quantity': last_cart_obj.quantity if last_cart_obj else 0,
            'added_count': added_count,
            'total_cart_items': total_cart_items,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@strict_customer_token_required
def web_cart_update(request):
    """
    POST /api/web_cart_update/
    JWT-authenticated web endpoint to update quantity / shipping_via of a cart item.
    If quantity <= 0, removes the item from cart.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_web_wishlist_params(request)
    customer_id = request.customer.id
    cart_id = params.get('cart_id') or params.get('id')
    product_id = params.get('product_id') or params.get('product')
    variant_id = params.get('variant_id') or params.get('variant') or None

    if cart_id not in [None, '', 'null']:
        cart_obj = models.CartDetail.objects.filter(id=cart_id, customer_id=customer_id).first()
    elif product_id not in [None, '', 'null']:
        cart_obj = models.CartDetail.objects.filter(
            customer_id=customer_id,
            product_id=product_id,
            variant_id=variant_id if variant_id not in ['', 'null'] else None,
        ).first()
    else:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'cart_id or product_id is required.'}),
            content_type='application/json',
            status=400,
        )

    if not cart_obj:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Cart item not found.'}),
            content_type='application/json',
            status=404,
        )

    raw_qty = params.get('quantity')
    if raw_qty is not None:
        try:
            qty = int(raw_qty)
        except (ValueError, TypeError):
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Invalid quantity.'}),
                content_type='application/json',
                status=400,
            )
        if qty <= 0:
            cart_obj.delete()
            total_cart_items = models.CartDetail.objects.filter(customer_id=customer_id).count()
            return HttpResponse(
                JSONRenderer().render({
                    'status': True,
                    'removed': True,
                    'message': 'Product removed from cart.',
                    'total_cart_items': total_cart_items,
                }),
                content_type='application/json',
                status=200,
            )
        cart_obj.quantity = qty

    if params.get('shipping_via'):
        cart_obj.shipping_via = params.get('shipping_via')
    cart_obj.save()

    total_cart_items = models.CartDetail.objects.filter(customer_id=customer_id).count()
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Cart updated successfully.',
            'cart_id': cart_obj.id,
            'quantity': cart_obj.quantity,
            'shipping_via': cart_obj.shipping_via,
            'total_cart_items': total_cart_items,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@strict_customer_token_required
def web_cart_remove(request):
    """
    POST / DELETE /api/web_cart_remove/
    JWT-authenticated web endpoint to remove a cart item (or clear_all=true).
    """
    if request.method not in ('POST', 'DELETE'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_web_wishlist_params(request)
    customer_id = request.customer.id
    clear_all = str(params.get('clear_all') or '').strip().lower() in ('true', '1', 'yes')

    if clear_all:
        deleted_count, _ = models.CartDetail.objects.filter(customer_id=customer_id).delete()
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Cart cleared successfully.',
                'deleted_count': deleted_count,
                'total_cart_items': 0,
            }),
            content_type='application/json',
            status=200,
        )

    cart_id = params.get('cart_id') or params.get('id') or params.get('cart')
    if cart_id in [None, '', 'null']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'cart_id is required.'}),
            content_type='application/json',
            status=400,
        )

    cart_obj = models.CartDetail.objects.filter(id=cart_id, customer_id=customer_id).first()
    if not cart_obj:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Cart item not found.'}),
            content_type='application/json',
            status=404,
        )

    track_user_activity(
        action_type='REMOVE_FROM_CART',
        customer_id=customer_id,
        product_id=cart_obj.product_id,
        product_name=cart_obj.product.product_name if cart_obj.product else None,
        metadata={'cart_id': cart_obj.id, 'quantity': cart_obj.quantity, 'source': 'web'},
        ip_address=request.META.get('REMOTE_ADDR'),
    )
    cart_obj.delete()
    total_cart_items = models.CartDetail.objects.filter(customer_id=customer_id).count()

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Product removed from cart.',
            'total_cart_items': total_cart_items,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@strict_customer_token_required
def web_cart_list(request):
    """
    GET / POST /api/web_cart_list/
    JWT-authenticated web endpoint returning the logged-in customer's cart items
    with localized prices, quantity-wise tier pricing, line totals, and subtotal.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_web_wishlist_params(request)
    currency_code = params.get('currencyCode') or params.get('currency')
    country_calling_code = params.get('countryCallingCode')
    country_param = params.get('countryName') or params.get('country')
    ip_address = params.get('ip_address') or request.META.get('REMOTE_ADDR')

    country_name = resolve_customer_country(
        currency_code=currency_code,
        country_calling_code=country_calling_code,
        country=country_param,
        ip_address=ip_address,
        user_id=request.customer.id,
    )

    cart_qs = (
        models.CartDetail.objects.filter(
            customer_id=request.customer.id,
            product__isnull=False,
            product__is_deleted=False,
        )
        .select_related('product', 'variant', 'variant__model')
        .order_by('-id')
    )
    cart_items = list(cart_qs)
    serialized = CartDetailSerializer(cart_items, many=True, context={'country': country_name}).data

    from diabaApp.apis.customer_views import _apply_cart_tier_price
    subtotal = 0.0
    total_quantity = 0
    currency_symbol = '$'
    for item_dict, cart_obj in zip(serialized, cart_items):
        _apply_cart_tier_price(item_dict, cart_obj, country_name)
        unit_price = float(item_dict.get('price') or 0)
        qty = int(cart_obj.quantity or 0)
        line_total = round(unit_price * qty, 2)
        item_dict['line_total'] = line_total
        subtotal += line_total
        total_quantity += qty
        if item_dict.get('currency'):
            currency_symbol = item_dict['currency']

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Cart retrieved successfully.',
            'data': serialized,
            'subtotal': round(subtotal, 2),
            'currency': currency_symbol,
            'country_name': country_name,
            'total_cart_items': len(serialized),
            'total_quantity': total_quantity,
        }),
        content_type='application/json',
        status=200,
    )

