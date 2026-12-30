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
from decimal import Decimal
from django.utils import timezone

from diabaApp.serializer import ProductInquirySerializer, VendorDelayNoteSerializer, VendorDetailExistsInDelayNote
from diabaApp.apis.wallet_views import get_all_currency_rates, convert_to_usd, calculate_locked_values
from diabaApp.auth_helper import admin_token_required, strict_customer_token_required

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL

@csrf_exempt
def product_inquiry_form(request):
    if request.method == "POST":
        try:
            product_data_raw = request.POST.get("product_data", "[]")
            if isinstance(product_data_raw, str):
                product_data = json.loads(product_data_raw)
            elif isinstance(product_data_raw, list):
                product_data = product_data_raw
            else:
                product_data = []

            customer_id = request.POST.get("customer_id")

            # Dynamic setting check for inquiry price & free_inquiry toggle
            setting = models.InquirySetting.objects.all().first()
            configured_price = float(setting.inquiry_price) if (setting and setting.inquiry_price is not None) else 0.0
            configured_currency = (setting.inquiry_currency if (setting and setting.inquiry_currency) else "XOF").upper().strip()

            # Respect is_free_inquiry from request.POST if provided, else fallback to setting
            raw_is_free = request.POST.get("is_free_inquiry")
            if raw_is_free is not None:
                if isinstance(raw_is_free, str):
                    is_free_inquiry = raw_is_free.strip().lower() in ['true', '1', 'yes']
                else:
                    is_free_inquiry = bool(raw_is_free)
            else:
                is_free_inquiry = setting.free_inquiry if setting else False

            raw_amount = request.POST.get("amount") or request.POST.get("total_amount")
            bictorys_id = request.POST.get("bictorys_transaction_id")
            payment_ref = request.POST.get("payment_reference")

            # Extract currency parameter sent by frontend
            raw_currency = (
                request.POST.get("currency") or 
                request.POST.get("currency_code") or 
                request.POST.get("currency_name")
            )
            if not raw_currency and product_data and isinstance(product_data, list) and len(product_data) > 0:
                raw_currency = product_data[0].get("currency") or product_data[0].get("currency_code")

            currency = (raw_currency or configured_currency or "XOF").upper().strip()

            # Determine payment parameters
            if is_free_inquiry:
                payment_type = "Free"
                payment_id = bictorys_id or f"FREE-{uuid.uuid4().hex[:10].upper()}"
                reference_id = payment_ref or f"FREE-REF-{uuid.uuid4().hex[:8].upper()}"
                total_amount = "0"
                status = "Success"
            else:
                payment_type = request.POST.get("payment_type", "Bictorys") or "Bictorys"
                payment_id = bictorys_id or f"TX-{uuid.uuid4().hex[:10].upper()}"
                reference_id = payment_ref or f"REF-{uuid.uuid4().hex[:8].upper()}"
                total_amount = str(raw_amount) if raw_amount is not None else str(configured_price)
                status = "Success"

            with transaction.atomic():
                payment_transaction = models.ProductRequestTransaction.objects.create(
                    customer_id=customer_id,
                    payment_type=payment_type,
                    payment_id=payment_id,
                    reference_id=reference_id,
                    total_amount=total_amount,
                    currency=currency,
                    status=status,
                    created_at=timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                )

                print(request.POST, 'product_data', flush=True)
                inquiry_code = f"INQ-{uuid.uuid4().hex[:8].upper()}"
                created_inquiry_ids = []

                for index, product in enumerate(product_data):
                    product_name = product.get("product_name")
                    description = product.get("description")
                    quantity = product.get("quantity")

                    try: 
                        quantity = int(quantity)
                    except (ValueError, TypeError):
                        res = {
                            'message': 'Quantity should be an integer.'
                        }
                        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=406)
                    
                    product_inquiry = models.ProductInquiry.objects.create(
                        transaction_id=payment_transaction.id,
                        customer_id=customer_id,
                        inquiry_code=inquiry_code,
                        product_name=product_name,
                        description=description,
                        quantity=quantity,
                        created_at=timezone.now()
                    )
                    created_inquiry_ids.append(product_inquiry.id)

                    # Look for images under various possible field keys: images_0, images_0[], images, images[]
                    images = (
                        request.FILES.getlist(f"images_{index}") or 
                        request.FILES.getlist(f"images_{index}[]") or 
                        (request.FILES.getlist("images") if len(product_data) == 1 else []) or
                        (request.FILES.getlist("images[]") if len(product_data) == 1 else [])
                    )

                    for image in images:
                        models.ProductInquiryImages.objects.create(
                            inquiry=product_inquiry,
                            image=image
                        )

                # AUTOMATIC WALLET TRANSFER:
                # If is_free_inquiry is True: no record is added to wallet.
                # If is_free_inquiry is False: automatic payable amount transferred to customer wallet using frontend-sent currency.
                wallet_credit_info = None
                if not is_free_inquiry and customer_id:
                    try:
                        payable_num = float(str(total_amount).replace(',', '').strip())
                    except (ValueError, TypeError):
                        payable_num = 0.0

                    if payable_num > 0:
                        customer = models.CustomerDetail.objects.filter(id=customer_id).first()
                        if customer:
                            now = timezone.now()
                            rates = get_all_currency_rates()
                            sent_curr = (currency or configured_currency or "XOF").upper().strip()
                            usd_amount = convert_to_usd(payable_num, sent_curr, rates)
                            locked_values = calculate_locked_values(usd_amount, rates)
                            locked_values[sent_curr] = round(payable_num, 2)

                            wallet = models.CustomerWallet.objects.select_for_update().filter(customer=customer).first()
                            if not wallet:
                                wallet = models.CustomerWallet.objects.create(
                                    customer=customer,
                                    balance=Decimal(str(round(payable_num, 2))),
                                    currency=sent_curr,
                                    status='Active'
                                )
                                balance_before = Decimal('0.00')
                                balance_after = wallet.balance
                            else:
                                balance_before = wallet.balance
                                # If existing wallet had 0 balance or default USD with 0 balance, adopt the sent currency
                                if wallet.balance == 0:
                                    wallet.currency = sent_curr
                                    credit_val = Decimal(str(round(payable_num, 2)))
                                elif wallet.currency.upper() == sent_curr:
                                    credit_val = Decimal(str(round(payable_num, 2)))
                                else:
                                    # Convert according to wallet's current currency
                                    wallet_rate = rates.get(wallet.currency.upper(), 1.0)
                                    converted_val = round(usd_amount * wallet_rate, 2) if wallet.currency.upper() != 'USD' else round(usd_amount, 2)
                                    credit_val = Decimal(str(converted_val))

                                balance_after = balance_before + credit_val
                                wallet.balance = balance_after
                                wallet.save(update_fields=['balance', 'currency', 'updated_at'])

                            tx_ref = f"WTX-INQ-{now.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
                            models.WalletTransaction.objects.create(
                                wallet=wallet,
                                customer=customer,
                                transaction_type='Credit',
                                amount=Decimal(str(round(payable_num, 2))),
                                currency=sent_curr,
                                balance_before=balance_before,
                                balance_after=balance_after,
                                source_type='Inquiry_Payment',
                                source_id=inquiry_code,
                                transaction_ref=tx_ref,
                                description=f"Automatic inquiry transfer to wallet: {inquiry_code} ({payable_num} {sent_curr})",
                                rates_snapshot=rates,
                                locked_values=locked_values,
                                status='Success'
                            )

                            payment_transaction.is_wallet_transferred = True
                            payment_transaction.wallet_transferred_at = now
                            payment_transaction.save(update_fields=['is_wallet_transferred', 'wallet_transferred_at'])

                            models.ProductInquiry.objects.filter(id__in=created_inquiry_ids).update(
                                is_wallet_transferred=True,
                                wallet_transferred_at=now
                            )

                            wallet_credit_info = {
                                'transaction_ref': tx_ref,
                                'credited_amount': payable_num,
                                'currency': sent_curr,
                                'wallet_balance': float(wallet.balance),
                                'wallet_currency': wallet.currency,
                                'locked_values': locked_values
                            }

            res = {
                'message': 'Inquiry Submitted Successfully',
                'inquiry_code': inquiry_code,
                'is_free_inquiry': is_free_inquiry,
                'wallet_credited': bool(wallet_credit_info),
            }
            if wallet_credit_info:
                res['wallet_data'] = wallet_credit_info
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

        except Exception as e:
            import traceback
            traceback.print_exc()
            res = {
                'message': f'Failed to submit inquiry: {str(e)}'
            }
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=500)
    else:
        print(request.method, "request.method")
        res = {
            'message': 'something went wrong'
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=500)


@csrf_exempt
@strict_customer_token_required
def web_product_inquiry_create(request):
    """
    POST /api/web_product_inquiry_create/
    JWT-authenticated web endpoint for product inquiry submission (same flow as product_inquiry_form).
    Accepts form-data (multipart/form-data / application/x-www-form-urlencoded) only.
    """
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'POST method required'}), content_type='application/json', status=405)

    if request.content_type and 'application/json' in request.content_type.lower():
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Only form-data is supported for this endpoint.'}),
            content_type='application/json',
            status=415,
        )

    try:
        data_dict = {k: v for k, v in request.POST.items()}

        raw_pd = data_dict.get("product_data")
        if raw_pd is None and data_dict.get("product_name"):
            product_data = [{
                "product_name": data_dict.get("product_name"),
                "description": data_dict.get("description"),
                "quantity": data_dict.get("quantity", 1),
                "currency": data_dict.get("currency") or data_dict.get("currency_code"),
            }]
        elif isinstance(raw_pd, str):
            product_data = json.loads(raw_pd)
        elif isinstance(raw_pd, list):
            product_data = raw_pd
        else:
            product_data = []

        if not product_data:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'product_data or product_name is required.'}),
                content_type='application/json',
                status=400,
            )
        print(data_dict, 'data_dictdata_dict')
        customer_id = request.customer.id
        setting = models.InquirySetting.objects.all().first()
        configured_price = float(setting.inquiry_price) if (setting and setting.inquiry_price is not None) else 0.0
        configured_currency = (setting.inquiry_currency if (setting and setting.inquiry_currency) else "XOF").upper().strip()

        raw_is_free = data_dict.get("is_free_inquiry")
        if raw_is_free is not None:
            is_free_inquiry = raw_is_free.strip().lower() in ['true', '1', 'yes'] if isinstance(raw_is_free, str) else bool(raw_is_free)
        else:
            is_free_inquiry = setting.free_inquiry if setting else False

        raw_amount = data_dict.get("amount") or data_dict.get("total_amount")
        bictorys_id = data_dict.get("bictorys_transaction_id")
        payment_ref = data_dict.get("payment_reference")
        raw_currency = data_dict.get("currency") or data_dict.get("currency_code") or data_dict.get("currency_name")
        if not raw_currency and isinstance(product_data, list) and len(product_data) > 0:
            raw_currency = (
                product_data[0].get("currency")
                or product_data[0].get("currency_code")
                or product_data[0].get("currency_name")
            )
        currency_norm = (raw_currency or configured_currency or "XOF").upper().strip()
        currency_aliases = {
            "US DOLLAR": "USD",
            "US DOLLARS": "USD",
            "DOLLAR": "USD",
            "DOLLARS": "USD",
            "$": "USD",
            "CFA": "XOF",
            "FCFA": "XOF",
            "CFA FRANC": "XOF",
            "WEST AFRICAN CFA FRANC": "XOF",
            "CENTRAL AFRICAN CFA FRANC": "XAF",
            "CONGOLESE FRANC": "CDF",
            "GUINEAN FRANC": "GNF",
            "EURO": "EUR",
            "€": "EUR",
        }
        currency = currency_aliases.get(currency_norm, currency_norm)

        if is_free_inquiry:
            payment_type = "Free"
            payment_id = bictorys_id or f"FREE-{uuid.uuid4().hex[:10].upper()}"
            reference_id = payment_ref or f"FREE-REF-{uuid.uuid4().hex[:8].upper()}"
            total_amount = "0"
            status_val = "Success"
        else:
            payment_type = data_dict.get("payment_type", "Bictorys") or "Bictorys"
            payment_id = bictorys_id or f"TX-{uuid.uuid4().hex[:10].upper()}"
            reference_id = payment_ref or f"REF-{uuid.uuid4().hex[:8].upper()}"
            total_amount = str(raw_amount) if raw_amount is not None else str(configured_price)
            status_val = "Success"

        with transaction.atomic():
            payment_transaction = models.ProductRequestTransaction.objects.create(
                customer_id=customer_id,
                payment_type=payment_type,
                payment_id=payment_id,
                reference_id=reference_id,
                total_amount=total_amount,
                currency=currency,
                status=status_val,
                created_at=timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
            )
            inquiry_code = f"INQ-{uuid.uuid4().hex[:8].upper()}"
            created_inquiry_ids = []

            for index, product in enumerate(product_data):
                try:
                    qty = int(product.get("quantity"))
                except (ValueError, TypeError):
                    return HttpResponse(
                        JSONRenderer().render({'status': False, 'message': 'Quantity should be an integer.'}),
                        content_type='application/json',
                        status=406,
                    )
                desc_val = (
                    product.get("description")
                    or product.get("product_description")
                    or product.get("desc")
                    or product.get("details")
                    or product.get("note")
                    or product.get("message")
                    or data_dict.get("description")
                    or data_dict.get("product_description")
                    or data_dict.get("desc")
                    or data_dict.get("details")
                    or data_dict.get("note")
                    or data_dict.get("message")
                )
                product_inquiry = models.ProductInquiry.objects.create(
                    transaction_id=payment_transaction.id,
                    customer_id=customer_id,
                    inquiry_code=inquiry_code,
                    product_name=product.get("product_name"),
                    description=desc_val,
                    quantity=qty,
                    created_at=timezone.now(),
                )
                created_inquiry_ids.append(product_inquiry.id)

                images = (
                    request.FILES.getlist(f"images_{index}") or
                    request.FILES.getlist(f"images_{index}[]") or
                    request.FILES.getlist(f"images[{index}]") or
                    request.FILES.getlist(f"images[{index}][]") or
                    request.FILES.getlist(f"image_{index}") or
                    request.FILES.getlist(f"image_{index}[]") or
                    request.FILES.getlist(f"image[{index}]") or
                    (
                        request.FILES.getlist("images")
                        or request.FILES.getlist("images[]")
                        or request.FILES.getlist("image")
                        or request.FILES.getlist("image[]")
                        or [file_obj for _, file_list in request.FILES.lists() for file_obj in file_list]
                        if len(product_data) == 1 else []
                    )
                )
                for image in images:
                    if not image:
                        continue
                    try:
                        with transaction.atomic():
                            models.ProductInquiryImages.objects.create(inquiry=product_inquiry, image=image)
                    except Exception as img_err:
                        print(f"Skipping inquiry image upload due to error: {img_err}")

            wallet_credit_info = None
            if not is_free_inquiry:
                try:
                    payable_num = float(str(total_amount).replace(',', '').strip())
                except (ValueError, TypeError):
                    payable_num = 0.0
                if payable_num > 0:
                    now = timezone.now()
                    rates = get_all_currency_rates()
                    sent_curr = (currency or configured_currency or "XOF").upper().strip()
                    usd_amount = convert_to_usd(payable_num, sent_curr, rates)
                    locked_values = calculate_locked_values(usd_amount, rates)
                    locked_values[sent_curr] = round(payable_num, 2)

                    customer = request.customer
                    wallet = models.CustomerWallet.objects.select_for_update().filter(customer=customer).first()
                    if not wallet:
                        wallet = models.CustomerWallet.objects.create(
                            customer=customer,
                            balance=Decimal(str(round(payable_num, 2))),
                            currency=sent_curr,
                            status='Active',
                        )
                        balance_before = Decimal('0.00')
                        balance_after = wallet.balance
                    else:
                        balance_before = wallet.balance
                        if wallet.balance == 0:
                            wallet.currency = sent_curr
                            credit_val = Decimal(str(round(payable_num, 2)))
                        elif wallet.currency.upper() == sent_curr:
                            credit_val = Decimal(str(round(payable_num, 2)))
                        else:
                            wallet_rate = rates.get(wallet.currency.upper(), 1.0)
                            converted_val = round(usd_amount * wallet_rate, 2) if wallet.currency.upper() != 'USD' else round(usd_amount, 2)
                            credit_val = Decimal(str(converted_val))
                        balance_after = balance_before + credit_val
                        wallet.balance = balance_after
                        wallet.save(update_fields=['balance', 'currency', 'updated_at'])

                    tx_ref = f"WTX-INQ-{now.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
                    models.WalletTransaction.objects.create(
                        wallet=wallet,
                        customer=customer,
                        transaction_type='Credit',
                        amount=Decimal(str(round(payable_num, 2))),
                        currency=sent_curr,
                        balance_before=balance_before,
                        balance_after=balance_after,
                        source_type='Inquiry_Payment',
                        source_id=inquiry_code,
                        transaction_ref=tx_ref,
                        description=f"Automatic inquiry transfer to wallet: {inquiry_code} ({payable_num} {sent_curr})",
                        rates_snapshot=rates,
                        locked_values=locked_values,
                        status='Success',
                    )
                    payment_transaction.is_wallet_transferred = True
                    payment_transaction.wallet_transferred_at = now
                    payment_transaction.save(update_fields=['is_wallet_transferred', 'wallet_transferred_at'])
                    models.ProductInquiry.objects.filter(id__in=created_inquiry_ids).update(
                        is_wallet_transferred=True,
                        wallet_transferred_at=now,
                    )
                    wallet_credit_info = {
                        'transaction_ref': tx_ref,
                        'credited_amount': payable_num,
                        'currency': sent_curr,
                        'wallet_balance': float(wallet.balance),
                        'wallet_currency': wallet.currency,
                        'locked_values': locked_values,
                    }

        res = {
            'status': True,
            'message': 'Inquiry Submitted Successfully',
            'inquiry_code': inquiry_code,
            'inquiry_ids': created_inquiry_ids,
            'is_free_inquiry': is_free_inquiry,
            'wallet_credited': bool(wallet_credit_info),
        }
        if wallet_credit_info:
            res['wallet_data'] = wallet_credit_info
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)
    except Exception as e:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': f'Failed to submit inquiry: {str(e)}'}), content_type='application/json', status=500)


@csrf_exempt
@strict_customer_token_required
def web_customer_inquiry_list(request):
    """
    GET / POST /api/web_customer_inquiry_list/
    JWT-authenticated web endpoint returning the logged-in customer's inquiries.
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    python_data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                python_data.update(parsed)
        except Exception:
            pass
    for k, v in request.GET.items():
        python_data.setdefault(k, v)

    try:
        page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 10), 1)
    except (ValueError, TypeError):
        row_size = 10

    status_filter = str(python_data.get('status') or '').strip()
    search_str = str(python_data.get('search') or '').strip()

    base_qs = models.ProductInquiry.objects.filter(customer=request.customer.id).order_by('-id')
    if search_str:
        base_qs = base_qs.filter(
            Q(product_name__icontains=search_str) |
            Q(inquiry_code__icontains=search_str) |
            Q(description__icontains=search_str)
        )

    counts = {
        'all': base_qs.count(),
        'pending': base_qs.filter(status__iexact='Pending').count(),
        'closed': base_qs.filter(status__iexact='Closed').count(),
    }

    filtered_qs = base_qs
    if status_filter and status_filter.lower() != 'all':
        filtered_qs = filtered_qs.filter(status__iexact=status_filter)

    total_records = filtered_qs.count()
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    last_row = row_size * page_number
    first_row = last_row - row_size

    serialiser = ProductInquirySerializer(filtered_qs[first_row:last_row], many=True).data
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': serialiser,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
            'counts': counts,
        }),
        content_type='application/json',
        status=200,
    )



@csrf_exempt
def customer_inquiry_list(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        customer = python_data.get('customer')

        try:
            page_number = max(int(python_data.get('page_number') or python_data.get('page') or 1), 1)
        except (ValueError, TypeError):
            page_number = 1

        try:
            row_size = max(int(python_data.get('row_data') or python_data.get('row_size') or python_data.get('page_size') or 10), 1)
        except (ValueError, TypeError):
            row_size = 10

        status_filter = str(python_data.get('status') or '').strip()
        search_str = str(python_data.get('search') or '').strip()

        base_qs = models.ProductInquiry.objects.filter(customer=customer).order_by('-id')

        if search_str:
            base_qs = base_qs.filter(
                Q(product_name__icontains=search_str) |
                Q(inquiry_code__icontains=search_str) |
                Q(description__icontains=search_str)
            )

        counts = {
            'all': base_qs.count(),
            'pending': base_qs.filter(status__iexact='Pending').count(),
            'closed': base_qs.filter(status__iexact='Closed').count(),
        }

        filtered_qs = base_qs
        if status_filter and status_filter.lower() != 'all':
            filtered_qs = filtered_qs.filter(status__iexact=status_filter)

        total_records = filtered_qs.count()
        total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
        last_row = row_size * page_number
        first_row = last_row - row_size

        get_inquiry = filtered_qs[first_row:last_row]
        serialiser = ProductInquirySerializer(get_inquiry, many=True).data

        res = {
            'data': serialiser,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
            'counts': counts,
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


@csrf_exempt
def product_inquiry_status_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        inquiry_id = python_data.get('inquiry_id')
        status = python_data.get('status')

        get_inquiry = models.ProductInquiry.objects.get(id = inquiry_id)
        get_inquiry.status = status
        get_inquiry.save()

        res={
            'message':'Inquiry Status Updated'
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
@admin_token_required
def export_product_inquiry_list(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        print("Python_data-=-=-=--->",python_data)

        user_type = python_data.get('user_type')

        inquiry_list = models.ProductInquiry.objects.all().order_by('-id')
        inquiry_list_serializer = ProductInquirySerializer(inquiry_list, many=True).data

        headers = [
            "Inquiry Code",
            "Product Name",
            "Description",
            "Quantity",
            "Customer Name",
            
        ]

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Inquiry List"

        field_map = {
            'Inquiry Code':'inquiry_code',
            'Product Name':'product_name',
            'Description':'description',
            'Quantity':'quantity',
            'Customer Name':'customer_name',
        }
        if user_type == "admin":
            headers.append("Customer Country Code")
            headers.append("Customer Mobile")
            headers.append("Customer Email")
        
            field_map.update({
                'Customer Email':'customer_email',          
                'Customer Country Code':'customer_countryCode',
                'Customer Mobile':'customer_mobileNumber',
            })
      
        ws.append(headers)
      
        for row in inquiry_list_serializer:  # list_data = your queryset/serializer output
            ws.append([row.get(field_map[h], "") for h in headers])


        # Create the HTTP response
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="customer_list.xlsx"'

        wb.save(response)


        # res={
        #     'data':response
        # }
        # json_data = JSONRenderer().render(res)
        # return HttpResponse(json_data, content_type= 'application/json', status=200)

        return response

@csrf_exempt
def product_inquiry_list(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        print("python_data=====>",python_data)

        page_number = int(python_data.get('page_number', 1))
        row_size = int(python_data.get('row_data', 10))
        last_row = row_size * page_number
        first_row = last_row - row_size
        
        search_key = python_data.get('search_key')
        status = python_data.get('status')
        filter_condition = Q()

        if status not in [None,'','null']:
            filter_condition &= Q(status = status)

        if search_key not in [None,'','null']:
            filter_condition &= Q(customer__name__icontains = search_key)| Q(inquiry_code__icontains = search_key) | Q(product_name__icontains = search_key) | Q(customer__mobileNumber__icontains = search_key)

        total_inquiry_count = models.ProductInquiry.objects.filter(filter_condition).order_by('-id').count()
        inquiry_list = models.ProductInquiry.objects.filter(filter_condition).order_by('-id')[first_row:last_row]
        inquiry_list_serializer = ProductInquirySerializer(inquiry_list, many=True).data


        res={
            'data':inquiry_list_serializer,
            'total_inquiry_count':total_inquiry_count,
            'total_count':total_inquiry_count
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def delay_note_create(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        vendor_ids = python_data.get('vendor_ids')
        note = python_data.get('note')
        start_at = python_data.get('start_at')
        end_at = python_data.get('end_at')
        
        created_at = datetime.now()

        delay_note_code = f"DN-{uuid.uuid4().hex[:8].upper()}"

        # try:
        #     vendor_list = [int(x) for x in vendor_ids.split(',')]
        # except Exception as e:

        #     vendor_list = json.loads(vendor_ids)

        delay_note_exists = models.VendorDelayNote.objects.filter(
            start_at__gte = start_at,
            end_at__lte = end_at,
            vendor__id__in = vendor_ids
        ).exists()

        if delay_note_exists:
            res={
                "message":"A delay note already exists among selected vandors during this time period."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

        delay_note = models.VendorDelayNote.objects.create(
            delay_note_code = delay_note_code,
            note = note,
            start_at = start_at,
            end_at = end_at,
            created_at = created_at,
        )
        delay_note.vendor.set(vendor_ids)
        delay_note.save()

        res={
            'message':'Delay Note Added'
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

        
@csrf_exempt
def delay_note_list(request):
    if request.method == "POST":
        delay_notes = models.VendorDelayNote.objects.all().order_by('-id')
        delay_notes_serializer = VendorDelayNoteSerializer(delay_notes, many=True).data

        res={
            'data':delay_notes_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def delay_note_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        id = python_data.get('id')
        vendor_ids = python_data.get('vendor_ids')
        note = python_data.get('note')
        start_at = python_data.get('start_at')
        end_at = python_data.get('end_at')

        delay_note_exists = models.VendorDelayNote.objects.filter(
            start_at__gte = start_at,
            end_at__lte = end_at,
            vendor__id__in = vendor_ids
        ).exclude(id=id).exists()

        if delay_note_exists:
            res={
                "message":"A delay note already exists among selected vandors during this time period."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)
        
        delay_note = models.VendorDelayNote.objects.get(id = id)
        delay_note.note = note
        delay_note.start_at = start_at
        delay_note.end_at = end_at
        delay_note.vendor.set(vendor_ids)
        delay_note.save()

        res={
            'message':'Delay Note Updated'
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def delay_note_status_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        status = python_data.get('status')

        delay_note = models.VendorDelayNote.objects.get(id=id)
        delay_note.status = status
        delay_note.save()

        res={
            'message':'Delay Note Status Updated'
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def vendor_list_with_delay_note(request):
    if request.method == "POST":
        vendor_list = models.VendorDetail.objects.all().order_by('vendor_name')
        vendor_list_serializer = VendorDetailExistsInDelayNote(vendor_list, many=True).data

        res={
            'data':vendor_list_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def inquiry_amount(request):
    """
    App-side endpoint to fetch the current inquiry price amount and multi-currency values.
    Endpoint: /api/inquiry_amount/
    
    Supports GET and POST.
    Optional parameters:
      - currency: user's requested display currency (e.g. 'XOF', 'USD', 'EUR', 'CNY')
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    python_data = {}
    if request.body:
        try:
            python_data = JSONParser().parse(io.BytesIO(request.body))
        except Exception:
            pass

    req_currency = python_data.get('currency') or request.GET.get('currency')

    setting = models.InquirySetting.objects.all().first()
    if not setting:
        setting = models.InquirySetting.objects.create(
            inquiry_price=0.00,
            inquiry_currency='XOF',
            free_inquiry=False
        )

    is_free = bool(setting.free_inquiry)
    base_price = float(setting.inquiry_price or 0.0)
    base_currency = (setting.inquiry_currency or 'XOF').upper().strip()

    rates = get_all_currency_rates()

    if is_free or base_price <= 0:
        usd_amount = 0.0
        all_conversions = {curr: 0.0 for curr in rates}
        display_amount = 0.0
        target_currency = (req_currency or base_currency).upper().strip()
    else:
        usd_amount = convert_to_usd(base_price, base_currency, rates)
        all_conversions = calculate_locked_values(usd_amount, rates)
        target_currency = (req_currency or base_currency).upper().strip()
        display_amount = all_conversions.get(target_currency, base_price)

    data = {
        'is_free_inquiry': is_free,
        # 'free_inquiry': is_free,
        # 'inquiry_price': base_price,
        # 'inquiry_currency': base_currency,
        'amount': display_amount,
        'currency': target_currency,
        'all_currencies': all_conversions,
        # 'rates': rates
    }

    res = {
        'status': True,
        'message': 'Inquiry amount retrieved successfully',
        'data': data
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


