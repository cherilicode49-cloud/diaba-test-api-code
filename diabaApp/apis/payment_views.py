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
from django.conf import settings
from django.db.models import Sum, Count, F, Q
import json
from django.http import JsonResponse
from django.db.models import Max, Min
from django.db.models.functions import Cast, TruncMonth, Coalesce, ExtractMonth, Round, TruncDate
from django.utils import timezone
import numpy as np
from django.core.files.base import ContentFile, File
from diabaApp.payment_gateway import APIDTSClient
from diabaApp.apis.wallet_views import get_all_currency_rates, convert_to_usd
from weasyprint import HTML
from decimal import Decimal
from firebase_admin import messaging
import uuid
from django.shortcuts import render
from urllib.parse import urlparse, parse_qs
from django.template.loader import render_to_string

import time
import hmac
import hashlib

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL
import  requests
import io
import uuid
import stripe

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt

from rest_framework.parsers import JSONParser
from rest_framework.renderers import JSONRenderer
from diabaApp.utils import track_user_activity


def _get_client_ip(request):
    if not request:
        return None
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def _extract_customer_id(python_data, order=None):
    if order and getattr(order, 'customer_id', None):
        return order.customer_id
    if isinstance(python_data, dict):
        cid = python_data.get('customer') or python_data.get('customer_id')
        if cid:
            return cid
        order_payload = python_data.get('order_payload')
        if isinstance(order_payload, dict):
            return order_payload.get('customer') or order_payload.get('customer_id')
    return None


def _track_payment_activity(
    request,
    action_type,
    payment_gateway,
    payment_method=None,
    python_data=None,
    order=None,
    metadata=None,
):
    data = python_data if isinstance(python_data, dict) else {}
    track_user_activity(
        action_type=action_type,
        customer_id=_extract_customer_id(data, order=order),
        payment_method=payment_method or payment_gateway,
        payment_gateway=payment_gateway,
        metadata=metadata or {},
        device_id=data.get('device_id'),
        device_type=data.get('device_type'),
        ip_address=data.get('ip_address') or _get_client_ip(request),
        country=data.get('country'),
    )

@csrf_exempt
def cash_in_view(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))

    amount = python_data.get("amount")
    phone = python_data.get("phone")
    network = python_data.get("network_code")  
    currency = python_data.get("currency", "XOF")

    result = APIDTSClient.cash_in(amount, phone, network, currency)

    res={
        'data': result
    }
    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def payment_callback(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))
    context = python_data.get('context')
    txn_id = python_data.get('txnId')

    # print(python_data, 'status')
    result = APIDTSClient.check_status(txn_id)
    status = result["transaction"]["status"]
    reference_id = txn_id
    now = datetime.now()
    date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
    print(status, 'statusstatus')
    if status == 'completed':
        get_transaction = models.OrderTransaction.objects.get(reference_id = reference_id)
        get_transaction.status = status
        get_transaction.save()

        get_order = models.OrderDetail.objects.get(id = get_transaction.order.id)
        get_order.status = status
        get_order.save()

        order_id = get_transaction.order.id
        get_customer = get_transaction.order.customer.id
        if get_transaction.order.promocode != None:
            get_promocode = get_transaction.order.promocode.id
            create_tracking = models.PromocodeTracking.objects.create(
                order_id = order_id,
                promocode_id = get_promocode,
                customer_id = get_customer,
                created_at = date_time
            ).save()

        order_id = context['order_id']
        order = models.OrderDetail.objects.get(id = order_id)
        order_number = order.order_id
        html_string = render_to_string("order_invoice.html", context)

        pdf_bytes = HTML(string=html_string).write_pdf()
        order.invoice.save(f"{order_number}.pdf",ContentFile(pdf_bytes),save=True)

        get_email = context['get_email']
        # print(order_id, get_email)
        if get_email != None and get_email != "null" and get_email != '':
            try:
                htmlgen = get_template("order_confirm.html").render(context)
                # print(htmlgen, 'htmlgen')

                send_mail(
                    subject='Order Confirmation',
                    message='Your order has been confirmed successfully.',
                    from_email=settings.DEFAULT_FROM_EMAIL,  # or EMAIL_HOST_USER
                    recipient_list=[get_email],
                    fail_silently=False,
                    html_message=htmlgen
                )

            except Exception as e:
                print("error:..............",e)
        

        
        # print(get_transaction, 'get_transaction')
        cart_data = models.CartDetail.objects.filter(customer = get_transaction.customer.id)
        cart_data.delete()

        track_user_activity(
            action_type='ORDER_PLACED',
            customer_id=get_customer,
            payment_method=get_transaction.payment_type,
            payment_gateway='apidts',
            metadata={
                'order_id': order.id,
                'order_number': order_number,
                'reference_id': reference_id,
                'api': 'payment_callback',
            },
            ip_address=_get_client_ip(request),
        )

        res={
            'status': status,
            'message':"Transaction Create Successfully.",
            
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
    else:
        # try:
        #     get_transaction = models.OrderTransaction.objects.get(reference_id = reference_id)
        #     get_order = models.OrderDetail.objects.filter(id = get_transaction.order.id)
        #     print(get_order, 'get_order')
        #     get_order.delete()
        # except: 
        #     pass
        
        if status == "pending":
            status = "failed" 

        get_transaction = models.OrderTransaction.objects.get(reference_id = reference_id)
        get_transaction.status = status
        get_transaction.save()

        get_order = models.OrderDetail.objects.get(id = get_transaction.order.id)
        get_order.order_status = status
        get_order.status = status
        get_order.save()



        res={
            'status': status,
            'message':"Transaction failed.",
            
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

@csrf_exempt
def status_view(request, txn_id):
    result = APIDTSClient.check_status(txn_id)
    res={
        'data': result
    }
    return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def create_wave_checkout(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        print(python_data, 'python_data')
        amount = python_data.get('amount')
        # amount = 1000
        currency = python_data.get('currency', 'XOF')
        success_url = python_data.get('success_url') or "https://diaba.store/payment-success/"
        error_url = python_data.get('error_url') or "https://diaba.store/payment-failed/"
        
        if currency != "XOF" and currency != "XAF":
                                
                    return HttpResponse(JSONRenderer().render({
                            "success": False,
                            "message":
                                "Accepted only XOF and XAF currenncy.",
                            
                        }
                        ),
                        content_type="application/json",
                status=404)

        url = "https://api.wave.com/v1/checkout/sessions"

        payload = {
            "amount": amount,
            "currency": currency,
            "error_url": error_url,
            "success_url": success_url
        }

        timestamp = str(int(time.time()))

        body_str = json.dumps(payload, separators=(',', ':'))  # IMPORTANT
        message = f"{timestamp}{body_str}"

        signature = hmac.new(
            settings.WAVE_SIGNING_SECRET.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()

        headers = {
            "Authorization": f"Bearer {settings.WAVE_API_KEY}",
            "Wave-Signature": f"t={timestamp},v1={signature}",
            "Content-Type": "application/json"
        }

        response = requests.post(url, data=body_str, headers=headers)
        wave_data = response.json() if response.content else {}

        res = {
            'data': wave_data
        }
        order_payload = python_data.get('order_payload')
        wave_session_id = wave_data.get('id') if isinstance(wave_data, dict) else None
        pending_order = None
        if response.status_code in (200, 201) and isinstance(order_payload, dict) and wave_session_id:
            from diabaApp.services.order_payment_service import create_pending_order
            pending_order = create_pending_order(order_payload, wave_session_id, payment_type='wave')
            if pending_order:
                res['order_id'] = f"#{pending_order.order_id}"
                res['id'] = pending_order.id
                res['payment_reference'] = wave_session_id

        if response.status_code in (200, 201):
            _track_payment_activity(
                request,
                action_type='PAYMENT_METHOD_SELECT',
                payment_gateway='wave',
                payment_method='wave',
                python_data=python_data,
                order=pending_order,
                metadata={
                    'payment_reference': wave_session_id,
                    'amount': amount,
                    'currency': currency,
                    'order_id': pending_order.id if pending_order else None,
                    'order_number': pending_order.order_id if pending_order else None,
                    'api': 'create_wave_checkout',
                },
            )

        return HttpResponse(JSONRenderer().render(res),content_type='application/json',status=response.status_code)


@csrf_exempt
def get_wave_checkout_session(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        url = f"https://api.wave.com/v1/checkout/sessions/{id}"

        timestamp = str(int(time.time()))
        body_str = ""   # VERY IMPORTANT
        message = f"{timestamp}{body_str}"

        signature = hmac.new(
            settings.WAVE_SIGNING_SECRET.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()

        headers = {
            "Authorization": f"Bearer {settings.WAVE_API_KEY}",
            "Wave-Signature": f"t={timestamp},v1={signature}",
        }

        try:
            response = requests.get(url, headers=headers)
            res = {
                "data": response.json()
            }
            return HttpResponse(JSONRenderer().render(res),content_type='application/json',status=response.status_code)

        except Exception as e:
            return HttpResponse(JSONRenderer().render({"error": str(e)}),content_type='application/json',status=500)


def get_access_token():
    url = "https://api.orange.com/oauth/v3/token"

    try:
        response = requests.post(
            url,
            auth=(settings.ORANGE_CLIENT_ID, settings.ORANGE_CLIENT_SECRET),
            data={"grant_type": "client_credentials"},
            timeout=10
        )

        print("STATUS:", response.status_code)
        print("RESPONSE:", response.text)

        response.raise_for_status()
        return response.json().get("access_token")

    except requests.RequestException as e:
        print("FULL ERROR:", str(e))
        return None



@csrf_exempt
def initiate_payment(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))
    amount = python_data.get('amount')
    # amount = request.data.get("amount")

    if not amount:
        res={
            "error": "Amount is required"
            }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=400)
    token = get_access_token()
    
    if not token:
        res={
            "error": "Failed to get access token"
            }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=400)

    order_id = str(uuid.uuid4())

    # Save initial payment record
    # payment = Payment.objects.create(
    #     order_id=order_id,
    #     amount=amount,
    #     status="PENDING"
    # )

    url = "https://api.orange.com/orange-money-webpay/dev/v1/webpayment"

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }

    payload = {
        "merchant_key": settings.ORANGE_MERCHANT_KEY,
        "currency": "XOF",
        "order_id": order_id,
        "amount": amount,
        "return_url": "https://diaba.store/payment-failed/",
        "cancel_url": "https://diaba.store/payment-failed/",
        # success_url = "https://diaba.store/payment-success/"
        # error_url = "https://diaba.store/payment-failed/"
        "notif_url": "https://api.diaba.store.com/api/orange/callback",
        "lang": "en"
    }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()

        # return Response({
        #     "payment_url": data.get("payment_url"),
        #     "order_id": order_id
        # })

        res={
            "payment_url": data.get("payment_url"),
            "order_id": order_id
        }
        _track_payment_activity(
            request,
            action_type='PAYMENT_METHOD_SELECT',
            payment_gateway='orange_money',
            payment_method='orange_money',
            python_data=python_data,
            metadata={
                'order_id': order_id,
                'amount': amount,
                'currency': 'XOF',
                'api': 'initiate_payment',
            },
        )
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=200)

    except requests.RequestException as e:
        # payment.status = "FAILED"
        # payment.save()

        # return Response(
        #     {"error": "Payment initiation failed", "details": str(e)},
        #     status=status.HTTP_500_INTERNAL_SERVER_ERROR
        # )
        res={
            "error": "Payment initiation failed", 
            "details": str(e)
        }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=500)




PIX_BASE_URL = "https://api.pixprovider.com"
PIX_API_KEY = 'PIX_560e8b6f-6038-41f8-8469-89c54f3611dd'

@csrf_exempt
def pay_pix_test(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))
    amount = python_data.get("amount")
    txid = str(uuid.uuid4())
    print(txid, 'txidtxid')
    payload = {
        "txid": txid,
        "amount": float(amount),
        "description": "PIX Payment"
    }

    headers = {
        "Authorization": f"Bearer {PIX_API_KEY}",
        "Content-Type": "application/json",
    }
    print('try')
    try:
        response = requests.post(
            f"{PIX_BASE_URL}/pix/charges",
            json=payload,
            headers=headers,
            timeout=1,
        )
        response.raise_for_status()
    except requests.RequestException as e:
        res = {
            "error": "PIX provider error", "details": str(e)
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=502)


    data = response.json()
    return render(request, "error_url.html")


def success_url(request):
    reference = request.GET.get("reference", "").strip()
    already_completed = False
    order_id = ""

    if reference:
        # Check if an order has already been created/completed with this payment reference
        order = models.OrderDetail.objects.filter(payment_id=reference).first()
        txn = models.OrderTransaction.objects.filter(reference_id=reference).order_by("-id").first()
        txn_used = models.OrderTransaction.objects.filter(
            reference_id=reference,
            order__isnull=False
        ).first()

        if order or txn_used:
            already_completed = True
            order_id = order.order_id if order else (txn_used.order.order_id if txn_used and txn_used.order else "")
        elif txn:
            if txn.order_id or txn.cash_status in ["used", "paid"]:
                already_completed = True
                order_id = str(txn.order_id or "")

    return render(
        request,
        "success_url.html",
        {
            "reference": reference,
            "already_completed": already_completed,
            "order_id": order_id
        }
    )

def error_url(request):
    reference = request.GET.get("reference", "")
    return render(request, "error_url.html", {"reference": reference})


@csrf_exempt
def send_otp_whatsapp(request):
    if request.method =="POST":
        url = "https://api.verifyway.com/api/v1/"
        headers = {
            "Authorization": "Bearer 1515$iwLeuAjYrEcHnD8Rs2GymuXAefPF8M5fx7wV",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        code = 986987
        payload = {
            "recipient": "+919265096459",
            "type": "otp",
            "channel": "whatsapp",
            "fallback": "no",
            "code": code,
            "lang": "en",
            "message": f"Hello! Your Secure Login Code for Diaba app is {code}. Do not share this with anyone."
        }
        response = requests.post(url, json=payload, headers=headers)
        print(response, 'responseresponse')
        res={
        "status_code": response.status_code,
        "response": response.json()
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def initiate_bictorys_payment(request):
    
    try:
 
        # -----------------------------------------
        # Validate request method
        # -----------------------------------------
        is_web_view = True
        if request.method != "POST":
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "POST method required"
                }),
                content_type="application/json",
                status=405
            )
 
        # -----------------------------------------
        # Parse request
        # -----------------------------------------
 
        try:
 
            python_data = JSONParser().parse(
                io.BytesIO(request.body)
            )
 
        except Exception as e:
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid JSON payload",
                    "details": str(e)
                }),
                content_type="application/json",
                status=400
            )
 
        amount = python_data.get("amount")
        currency = (
            python_data.get("currency")
            or python_data.get("currencyCode")
            or python_data.get("currency_code")
            or "XOF"
        )
        currency = str(currency).strip().upper()
        
        if amount is None:
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Amount is required"
                }),
                content_type="application/json",
                status=400
            )


        countryCode = python_data.get("countryCode")

        country_map = {
            '+221': 'SN',  # Senegal
            '+225': 'CI',  # Côte d'Ivoire
            '+226': 'BF',  # Burkina Faso
            '+223': 'ML',  # Mali
            '+228': 'TG',  # Togo
            '+229': 'BJ',  # Benin
        }

        country = country_map.get(countryCode) 
        # -----------------------------------------
        # Validate amount
        # -----------------------------------------
 
        try:
 
            amount = float(amount)
 
        except (ValueError, TypeError):
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid amount"
                }),
                content_type="application/json",
                status=400
            )
 
        if amount <= 0:
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Amount must be greater than zero"
                }),
                content_type="application/json",
                status=400
            )
 
        # -----------------------------------------
        # Generate payment reference
        # -----------------------------------------
 
        payment_reference = (
            f"BICT-"
            f"{uuid.uuid4().hex[:12].upper()}"
        )
 
        # Example:
        # BICT-83CD18D2A728
 
        # -----------------------------------------
        # Bictorys API
        # -----------------------------------------
 
        url = (
            f"{settings.BICTORYS_API_URL}"
            f"/pay/v1/charges"
        )
 
        # IMPORTANT:
        # Do NOT send payment_type here.
        #
        # Without payment_type, Bictorys Checkout
        # allows the customer to select the available
        # payment method from the hosted checkout page.
        #
        # Examples:
        # - Card
        # - Mobile Money
        # - Wave
        # - Orange Money
        # - Other available methods
        #
        # Therefore there is intentionally NO:
        #
        # params = {
        #     "payment_type": "card"
        # }
 
        headers = {
 
            "X-Api-Key":
                settings.BICTORYS_API_KEY,
 
            "Content-Type":
                "application/json",
 
            "Accept":
                "application/json"
        }
 
        # -----------------------------------------
        # Payload
        # -----------------------------------------
 
        payload = {
 
            "amount": amount,
            # "amount": 10,
 
            "currency": currency,
 
            "country": country,
 
            "paymentReference":
                payment_reference,

            # Dynamic Deep Link / Redirect URLs
            # Defaults to HTTPS Web Bridge: https://api.diaba.store/payment-success/
            "successRedirectUrl":
                python_data.get("success_url")
                or python_data.get("successRedirectUrl")
                or f"https://api.diaba.store/payment-success/?reference={payment_reference}",

            # Dynamic Failure Redirect URL
            "errorRedirectUrl":
                python_data.get("error_url")
                or python_data.get("errorRedirectUrl")
                or f"https://api.diaba.store/payment-failed/?reference={payment_reference}"
        }
 
        print(
            "BICTORYS REQUEST:",
            payload
        )
 
        # -----------------------------------------
        # Request
        # -----------------------------------------
 
        response = requests.post(
 
            url,
 
            json=payload,
 
            headers=headers,
 
            timeout=30
        )
 
        # -----------------------------------------
        # Parse Bictorys response
        # -----------------------------------------
 
        try:
 
            data = response.json()
 
        except ValueError:
 
            data = {
                "message":
                    response.text
            }
 
        print(
            "BICTORYS RESPONSE:",
            data
        )
 
        # -----------------------------------------
        # Handle Bictorys API error
        # -----------------------------------------
 
        if response.status_code not in [
            200,
            201,
            202
        ]:
 
            return HttpResponse(
                JSONRenderer().render({
 
                    "success": False,
 
                    "error":
                        "Payment initiation failed",
 
                    "status_code":
                        response.status_code,
 
                    "details":
                        data
                }),
                content_type="application/json",
                status=response.status_code
            )
 
        # -----------------------------------------
        # Extract Checkout URL
        # -----------------------------------------
 
        payment_url = (
 
            data.get("link")
 
            or data.get("checkoutUrl")
 
            or data.get("checkout_url")
 
            or data.get("payment_url")
        )
 
        if not payment_url:
 
            return HttpResponse(
                JSONRenderer().render({
 
                    "success": False,
 
                    "error":
                        "Payment URL not received",
 
                    "details":
                        data
                }),
                content_type="application/json",
                status=502
            )
 
        # -----------------------------------------
        # Extract Bictorys transaction / charge ID
        # -----------------------------------------
 
        charge_id = (
 
            data.get("id")
 
            or data.get("transactionId")
 
            or data.get("transaction_id")
 
            or data.get("charge_id")
        )
 
        # -----------------------------------------
        # Extract charge ID from Checkout URL
        # -----------------------------------------
 
        if not charge_id:
 
            try:
 
                parsed_url = urlparse(
                    payment_url
                )
 
                query_params = parse_qs(
                    parsed_url.query
                )
 
                charge_id = (
                    query_params
                    .get(
                        "charge_id",
                        [None]
                    )[0]
                )
 
            except Exception as e:
 
                print(
                    "Charge ID extraction error:",
                    e
                )
 
        print(
            "Bictorys Charge ID:",
            charge_id
        )
 
        # -----------------------------------------
        # Create local pending transaction
        # -----------------------------------------
 
        transaction = (
            models.OrderTransaction.objects.create(
 
                order=None,
 
                customer=None,
 
                # IMPORTANT:
                # Do not store "card" here because
                # the customer has not selected a
                # payment method yet.
                #
                # Bictorys Checkout will allow the
                # customer to choose the payment method.
                payment_type="bictorys",
 
                cash_status="pending",
 
                payment_id=charge_id,
 
                reference_id=payment_reference,
 
                fee_amount="0",
 
                net_amount=str(amount),
 
                total_amount=str(amount),
 
                tax_price="0",
 
                currency=currency,
 
                status="PENDING"
            )
        )
 
        order_payload = python_data.get("order_payload")
        pending_order = None
        if isinstance(order_payload, dict):
            from diabaApp.services.order_payment_service import create_pending_order
            pending_order = create_pending_order(order_payload, payment_reference, payment_type="bictorys")
            if pending_order and not transaction.order_id:
                transaction.order = pending_order
                transaction.save(update_fields=["order"])

        _track_payment_activity(
            request,
            action_type="PAYMENT_METHOD_SELECT",
            payment_gateway="bictorys",
            payment_method=python_data.get("payment_method") or python_data.get("payment_type") or "bictorys",
            python_data=python_data,
            order=pending_order,
            metadata={
                "payment_reference": payment_reference,
                "bictorys_transaction_id": charge_id,
                "transaction_id": transaction.id,
                "amount": amount,
                "currency": currency,
                "order_id": pending_order.id if pending_order else None,
                "order_number": pending_order.order_id if pending_order else None,
                "api": "initiate_bictorys_payment",
            },
        )

        # -----------------------------------------
        # Response to React Native
        # -----------------------------------------
        resp_body = {
            "success": True,
            "message": "Payment initiated successfully",
            "transaction_id": transaction.id,
            "payment_reference": payment_reference,
            "bictorys_transaction_id": charge_id,
            "payment_url": payment_url,
            "amount": amount,
            "currency": currency,
            "is_web_view": is_web_view,
            "status": "PENDING",
        }
        if pending_order:
            resp_body["order_id"] = f"#{pending_order.order_id}"
            resp_body["id"] = pending_order.id

        return HttpResponse(
            JSONRenderer().render(resp_body),
            content_type="application/json",
            status=200
        )
 
    # ---------------------------------------------
    # Bictorys / Requests exception
    # ---------------------------------------------
 
    except requests.RequestException as e:
 
        print(
            "BICTORYS REQUEST ERROR:",
            str(e)
        )
 
        return HttpResponse(
            JSONRenderer().render({
 
                "success": False,
 
                "error":
                    "Bictorys API request failed",
 
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )
 
    # ---------------------------------------------
    # Generic exception
    # ---------------------------------------------
 
    except Exception as e:
 
        print(
            "BICTORYS PAYMENT ERROR:",
            str(e)
        )
 
        return HttpResponse(
            JSONRenderer().render({
 
                "success": False,
 
                "error":
                    "Payment initiation failed",
 
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )



@csrf_exempt
def bictorys_payment_status(request):

    try:

        if request.method != "POST":

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "POST method required"
                }),
                content_type="application/json",
                status=405
            )

        # -----------------------------------------
        # Parse
        # -----------------------------------------

        data = JSONParser().parse(
            io.BytesIO(request.body)
        )

        payment_reference = data.get(
            "payment_reference"
        )

        if not payment_reference:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error":
                        "payment_reference is required"
                }),
                content_type="application/json",
                status=400
            )

        # -----------------------------------------
        # Find transaction
        # -----------------------------------------

        transaction = (
            models.OrderTransaction.objects
            .filter(
                reference_id=payment_reference
            )
            .order_by("-id")
            .first()
        )

        if not transaction:

            return HttpResponse(
                JSONRenderer().render({

                    "success": False,

                    "error":
                        "Payment transaction not found"
                }),
                content_type="application/json",
                status=404
            )

        # =================================================
        # IMPORTANT
        #
        # If webhook already confirmed it,
        # don't downgrade it.
        # =================================================

        # -------------------------------------------------
        # Security Check: Prevent Reusing an Already Processed Payment
        # -------------------------------------------------
        already_used_order = models.OrderDetail.objects.filter(payment_id=payment_reference).first()
        linked_order = transaction.order or already_used_order
        if linked_order and linked_order.status != "pending_payment":
            linked_order_id = transaction.order_id or (already_used_order.order_id if already_used_order else "")
            print(f"FRAUD/REUSE BLOCKED in payment_status: {payment_reference} already used for order {linked_order_id}")
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "This payment reference has already been used for another order.",
                    "already_used": True,
                    "order_id": linked_order_id
                }),
                content_type="application/json",
                status=400
            )

        if transaction.status == "SUCCEEDED":

            return HttpResponse(
                JSONRenderer().render({

                    "success": True,

                    "payment_reference":
                        payment_reference,

                    "transaction_id":
                        transaction.id,

                    "bictorys_transaction_id":
                        transaction.payment_id,

                    "payment_status":
                        "SUCCEEDED",

                    "cash_status":
                        "paid",

                    "amount":
                        transaction.total_amount,

                    "currency":
                        transaction.currency,

                    "is_already_used":
                        bool(transaction.order_id),

                    "order_id":
                        transaction.order_id,

                    "message":
                        "Payment already confirmed"
                }),
                content_type="application/json",
                status=200
            )

        # -----------------------------------------
        # Charge ID
        # -----------------------------------------

        charge_id = transaction.payment_id

        if not charge_id:

            return HttpResponse(
                JSONRenderer().render({

                    "success": False,

                    "error":
                        "Bictorys transaction ID not found"
                }),
                content_type="application/json",
                status=400
            )

        # -----------------------------------------
        # Bictorys status URL
        # -----------------------------------------

        url = (
            f"{settings.BICTORYS_API_URL}"
            f"/pay/v1/transactions/"
            f"{charge_id}/status"
        )

        headers = {

            "X-Api-Key":
                settings.BICTORYS_API_KEY,

            "Accept":
                "application/json"
        }

        response = requests.get(

            url,

            headers=headers,

            timeout=30
        )

        try:

            bictorys_data = response.json()

        except ValueError:

            bictorys_data = {
                "message":
                    response.text
            }

        print(
            "Bictorys status:",
            bictorys_data
        )

        if response.status_code != 200:

            return HttpResponse(
                JSONRenderer().render({

                    "success": False,

                    "error":
                        "Unable to check payment status",

                    "status_code":
                        response.status_code,

                    "details":
                        bictorys_data
                }),
                content_type="application/json",
                status=response.status_code
            )

        # -----------------------------------------
        # Get verified status
        # -----------------------------------------

        bictorys_status = str(
            bictorys_data.get("status")
            or "pending"
        ).lower()

        # -----------------------------------------
        # SUCCESS
        # -----------------------------------------

        if bictorys_status in [

            "success",
            "succeeded",
            "successful",
            "paid",
            "completed"

        ]:

            transaction.status = "SUCCEEDED"

            transaction.cash_status = "paid"

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

        # -----------------------------------------
        # FAILED
        # -----------------------------------------

        elif bictorys_status in [

            "failed",
            "cancelled",
            "canceled",
            "reversed"

        ]:

            transaction.status = (
                bictorys_status.upper()
            )

            transaction.cash_status = (
                bictorys_status
            )

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

        # -----------------------------------------
        # PENDING
        # -----------------------------------------

        else:

            transaction.status = "PENDING"

            transaction.cash_status = "pending"

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

        # -----------------------------------------
        # Response
        # -----------------------------------------

        return HttpResponse(
            JSONRenderer().render({

                "success": True,

                "payment_reference":
                    payment_reference,

                "transaction_id":
                    transaction.id,

                "bictorys_transaction_id":
                    transaction.payment_id,

                "payment_status":
                    transaction.status,

                "cash_status":
                    transaction.cash_status,

                "amount":
                    transaction.total_amount,

                "currency":
                    transaction.currency,

                "bictorys_response":
                    bictorys_data
            }),
            content_type="application/json",
            status=200
        )

    except requests.RequestException as e:

        return HttpResponse(
            JSONRenderer().render({

                "success": False,

                "error":
                    "Bictorys request failed",

                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )

    except Exception as e:

        return HttpResponse(
            JSONRenderer().render({

                "success": False,

                "error":
                    "Payment status failed",

                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )


import secrets
@csrf_exempt
def bictorys_webhook(request):

    try:

        # -----------------------------------------
        # Only POST is allowed
        # -----------------------------------------

        if request.method != "POST":

            return JsonResponse(
                {
                    "success": False,
                    "error": "POST method required"
                },
                status=405
            )

        # -----------------------------------------
        # Verify Bictorys webhook secret
        # -----------------------------------------

        received_secret = request.headers.get(
            "X-Secret-Key"
        )

        expected_secret = getattr(
            settings,
            "BICTORYS_WEBHOOK_SECRET",
            None
        )

        if not expected_secret:

            print(
                "BICTORYS WEBHOOK ERROR: "
                "BICTORYS_WEBHOOK_SECRET is not configured"
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "Webhook secret not configured"
                },
                status=500
            )

        if not received_secret:

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Missing X-Secret-Key"
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "Unauthorized"
                },
                status=401
            )

        if not secrets.compare_digest(
            received_secret,
            expected_secret
        ):

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Invalid X-Secret-Key"
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "Unauthorized"
                },
                status=401
            )

        # -----------------------------------------
        # Parse webhook payload
        # -----------------------------------------

        try:

            data = json.loads(
                request.body.decode("utf-8")
            )

        except (json.JSONDecodeError, UnicodeDecodeError) as e:

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Invalid JSON",
                str(e)
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "Invalid JSON payload"
                },
                status=400
            )

        print(
            "BICTORYS WEBHOOK RECEIVED:",
            data
        )

        # -----------------------------------------
        # Extract required fields
        # -----------------------------------------

        payment_reference = data.get(
            "paymentReference"
        )

        status = str(
            data.get("status", "")
        ).lower()

        transaction_id = data.get(
            "id"
        )

        payment_type = data.get(
            "pspName"
        )

        amount = data.get(
            "amount"
        )

        currency = data.get(
            "currency"
        )

        settled_amount = data.get(
            "settledAmount"
        )

        settled_currency = data.get(
            "settledCurrency"
        )

        # -----------------------------------------
        # Validate required fields
        # -----------------------------------------

        if not payment_reference:

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Missing paymentReference"
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "paymentReference is required"
                },
                status=400
            )

        if not status:

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Missing status"
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "status is required"
                },
                status=400
            )

        # -----------------------------------------
        # Find local transaction
        # -----------------------------------------

        transaction = (
            models.OrderTransaction.objects
            .filter(
                reference_id=payment_reference
            )
            .first()
        )

        if not transaction:

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Transaction not found:",
                payment_reference
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "Transaction not found"
                },
                status=404
            )

        # -----------------------------------------
        # Idempotency
        # -----------------------------------------
        #
        # Bictorys may send the webhook more than once.
        # Do not process an already completed transaction
        # again.
        # -----------------------------------------

        if str(transaction.status).upper() in [
            "SUCCESS",
            "SUCCEEDED",
            "COMPLETED"
        ]:

            print(
                "BICTORYS WEBHOOK: "
                "Transaction already processed:",
                payment_reference
            )

            return JsonResponse(
                {
                    "success": True,
                    "message": "Transaction already processed"
                },
                status=200
            )

        # -----------------------------------------
        # Validate amount
        # -----------------------------------------

        try:

            webhook_amount = float(
                amount
            )

            local_amount = float(
                transaction.total_amount
            )

        except (ValueError, TypeError):

            print(
                "BICTORYS WEBHOOK ERROR: "
                "Invalid amount"
            )

            return JsonResponse(
                {
                    "success": False,
                    "error": "Invalid transaction amount"
                },
                status=400
            )

        # -----------------------------------------
        # Extract and account for customer fees
        # (e.g. Wave/Orange Money adds 1 XOF customer fee, so amount becomes 3.0 instead of 2.0)
        # -----------------------------------------
        customer_fees = 0.0
        try:
            customer_fees = float(data.get("customerFees") or 0)
        except (ValueError, TypeError):
            customer_fees = 0.0

        webhook_base_amount = round(webhook_amount - customer_fees, 2)

        # -----------------------------------------
        # Validate currency
        # -----------------------------------------

        local_currency = str(
            transaction.currency or ""
        ).upper()

        webhook_currency = str(
            currency or ""
        ).upper()

        # -----------------------------------------
        # Handle successful payment
        # -----------------------------------------

        if status in [
            "succeeded",
            "authorized"
        ]:

            # -------------------------------------
            # Validate amount
            # Accepts exact total amount OR base amount (total - customer fees)
            # -------------------------------------

            if local_amount != webhook_amount and local_amount != webhook_base_amount:

                print(
                    "BICTORYS WEBHOOK ERROR: "
                    "Amount mismatch",
                    {
                        "payment_reference":
                            payment_reference,
                        "webhook_amount":
                            webhook_amount,
                        "customer_fees":
                            customer_fees,
                        "webhook_base_amount":
                            webhook_base_amount,
                        "local_amount":
                            local_amount
                    }
                )

                transaction.status = "FAILED"
                transaction.cash_status = "failed"
                transaction.save(
                    update_fields=[
                        "status",
                        "cash_status"
                    ]
                )

                return JsonResponse(
                    {
                        "success": False,
                        "error": "Amount mismatch"
                    },
                    status=400
                )

            # -------------------------------------
            # Validate currency
            # -------------------------------------

            if (
                local_currency
                and webhook_currency
                and local_currency != webhook_currency
            ):

                print(
                    "BICTORYS WEBHOOK ERROR: "
                    "Currency mismatch",
                    {
                        "payment_reference":
                            payment_reference,
                        "webhook_currency":
                            webhook_currency,
                        "local_currency":
                            local_currency
                    }
                )

                transaction.status = "FAILED"
                transaction.cash_status = "failed"
                transaction.save(
                    update_fields=[
                        "status",
                        "cash_status"
                    ]
                )

                return JsonResponse(
                    {
                        "success": False,
                        "error": "Currency mismatch"
                    },
                    status=400
                )

            # -------------------------------------
            # Update payment method
            # -------------------------------------

            if payment_type:

                transaction.payment_type = (
                    payment_type
                )

            # -------------------------------------
            # Update transaction information
            # -------------------------------------

            if transaction_id:

                transaction.payment_id = (
                    transaction_id
                )

            transaction.status = "SUCCESS"
            transaction.cash_status = "success"

            transaction.save()

            print(
                "BICTORYS PAYMENT SUCCESS:",
                {
                    "payment_reference":
                        payment_reference,
                    "transaction_id":
                        transaction_id,
                    "payment_type":
                        payment_type,
                    "amount":
                        webhook_amount,
                    "currency":
                        webhook_currency
                }
            )

            from diabaApp.services.order_payment_service import finalize_pending_order
            finalize_pending_order(
                payment_reference,
                gateway_txn_id=transaction_id,
                payment_type=payment_type or "bictorys",
            )

            return JsonResponse(
                {
                    "success": True,
                    "message":
                        "Payment webhook processed",
                    "status":
                        "SUCCESS"
                },
                status=200
            )

        # -----------------------------------------
        # Failed / cancelled payment
        # -----------------------------------------

        if status in [
            "failed",
            "cancelled",
            "canceled",
            "declined",
            "expired"
        ]:

            transaction.status = "FAILED"
            transaction.cash_status = "failed"

            if payment_type:

                transaction.payment_type = (
                    payment_type
                )

            if transaction_id:

                transaction.payment_id = (
                    transaction_id
                )

            transaction.save()
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(payment_reference)

            print(
                "BICTORYS PAYMENT FAILED:",
                {
                    "payment_reference":
                        payment_reference,
                    "transaction_id":
                        transaction_id,
                    "status":
                        status
                }
            )

            return JsonResponse(
                {
                    "success": True,
                    "message":
                        "Payment failure webhook processed",
                    "status":
                        "FAILED"
                },
                status=200
            )

        # -----------------------------------------
        # Pending / other status
        # -----------------------------------------

        transaction.status = "PENDING"

        if payment_type:

            transaction.payment_type = (
                payment_type
            )

        if transaction_id:

            transaction.payment_id = (
                transaction_id
            )

        transaction.save()

        print(
            "BICTORYS PAYMENT STATUS:",
            {
                "payment_reference":
                    payment_reference,
                "status":
                    status
            }
        )

        return JsonResponse(
            {
                "success": True,
                "message":
                    "Webhook received",
                "status":
                    status
            },
            status=200
        )

    # ---------------------------------------------
    # Generic exception
    # ---------------------------------------------

    except Exception as e:

        print(
            "BICTORYS WEBHOOK ERROR:",
            str(e)
        )

        return JsonResponse(
            {
                "success": False,
                "error":
                    "Webhook processing failed",
                "details":
                    str(e)
            },
            status=500
        )



class ShipsGoClient:

    BASE_URL = "https://api.shipsgo.com/v2"

    @staticmethod
    def get_container_status(container_number):

        try:
            url = f"{ShipsGoClient.BASE_URL}/ocean/shipments"

            headers = {
                "X-Shipsgo-User-Token": settings.SHIPSGO_API_KEY,
                "Accept": "application/json",
                "Content-Type": "application/json",
            }

            response = requests.get(
                url,
                headers=headers,
                timeout=30
            )

            # Raise exception for 4xx / 5xx
            response.raise_for_status()

            result = response.json()

            # Get shipments from ShipsGo response
            shipments = result.get("shipments", [])

            # Exact container number matching
            matched_shipments = []

            for shipment in shipments:

                shipsgo_container_number = shipment.get(
                    "container_number"
                )

                if (
                    shipsgo_container_number
                    and shipsgo_container_number.upper()
                    == container_number.upper()
                ):
                    matched_shipments.append(shipment)

            # Container not found
            if not matched_shipments:

                return {
                    "success": False,
                    "message": "Container not found",
                    "container_number": container_number,
                    "shipment": None
                }

            # First matching shipment
            shipment = matched_shipments[0]
            print(shipment, 'shipment', flush=True)
            # Extract route information
            route = shipment.get("route", {})

            port_of_loading = route.get(
                "port_of_loading", {}
            )

            port_of_discharge = route.get(
                "port_of_discharge", {}
            )

            loading_location = port_of_loading.get(
                "location", {}
            )

            discharge_location = port_of_discharge.get(
                "location", {}
            )

            # Return simplified response
            return {
                "success": True,
                "message": "Container found",

                "container_number": shipment.get(
                    "container_number"
                ),

                "status": shipment.get(
                    "status"
                ),

                "shipment": {
                    "id": shipment.get("id"),

                    "reference": shipment.get(
                        "reference"
                    ),

                    "booking_number": shipment.get(
                        "booking_number"
                    ),

                    "container_number": shipment.get(
                        "container_number"
                    ),

                    "container_count": shipment.get(
                        "container_count"
                    ),

                    "carrier": shipment.get(
                        "carrier"
                    ),

                    "status": shipment.get(
                        "status"
                    ),

                    "port_of_loading": {
                        "code": loading_location.get(
                            "code"
                        ),
                        "name": loading_location.get(
                            "name"
                        ),
                        "country": loading_location.get(
                            "country"
                        ),
                        "date_of_loading":
                            port_of_loading.get(
                                "date_of_loading"
                            )
                    },

                    "port_of_discharge": {
                        "code": discharge_location.get(
                            "code"
                        ),
                        "name": discharge_location.get(
                            "name"
                        ),
                        "country": discharge_location.get(
                            "country"
                        ),
                        "date_of_discharge":
                            port_of_discharge.get(
                                "date_of_discharge"
                            ),
                        "date_of_discharge_predicted":
                            port_of_discharge.get(
                                "date_of_discharge_predicted"
                            )
                    },

                    "transit_time": route.get(
                        "transit_time"
                    ),

                    "transit_percentage": route.get(
                        "transit_percentage"
                    ),

                    "co2_emission": route.get(
                        "co2_emission"
                    ),

                    "created_at": shipment.get(
                        "created_at"
                    ),

                    "updated_at": shipment.get(
                        "updated_at"
                    ),

                    "checked_at": shipment.get(
                        "checked_at"
                    )
                }
            }

        except requests.exceptions.Timeout:

            return {
                "success": False,
                "message": "ShipsGo API request timed out"
            }

        except requests.exceptions.HTTPError as e:

            return {
                "success": False,
                "message": "ShipsGo API returned an error",
                "error": str(e)
            }

        except requests.exceptions.RequestException as e:

            return {
                "success": False,
                "message": "Unable to connect to ShipsGo",
                "error": str(e)
            }

        except Exception as e:

            return {
                "success": False,
                "message": "Something went wrong",
                "error": str(e)
            }




@csrf_exempt
def container_status_view(request):

    # Only allow POST
    if request.method != "POST":

        res = {
            "data": {
                "success": False,
                "message": "Only POST method is allowed"
            }
        }

        return HttpResponse(
            JSONRenderer().render(res),
            content_type="application/json",
            status=405
        )

    try:

        # Parse request body
        python_data = JSONParser().parse(
            io.BytesIO(request.body)
        )

        # Get container number
        container_id = python_data.get(
            "container_id"
        )

        # Validate container number
        if not container_id:

            res = {
                "data": {
                    "success": False,
                    "message": "container_id is required"
                }
            }

            return HttpResponse(
                JSONRenderer().render(res),
                content_type="application/json",
                status=400
            )

        # Remove spaces
        container_id = container_id.strip()

        # Call ShipsGo
        result = ShipsGoClient.get_container_status(
            container_id
        )

        # Return response
        res = {
            "data": result
        }

        return HttpResponse(
            JSONRenderer().render(res),
            content_type="application/json",
            status=200
        )

    except Exception as e:

        res = {
            "data": {
                "success": False,
                "message": "Invalid request",
                "error": str(e)
            }
        }

        return HttpResponse(
            JSONRenderer().render(res),
            content_type="application/json",
            status=400
        )



# @csrf_exempt
# def container_status_view(request):

#     python_data = JSONParser().parse(
#         io.BytesIO(request.body)
#     )

#     container_number = python_data.get("container_number")

#     if not container_number:
#         res = {
#             "success": False,
#             "message": "container_number is required"
#         }

#         return HttpResponse(
#             JSONRenderer().render(res),
#             content_type="application/json",
#             status=400
#         )

#     result = ShipsGoClient.get_container_status(
#         container_number
#     )

#     res = {
#         "data": result
#     }

#     return HttpResponse(
#         JSONRenderer().render(res),
#         content_type="application/json",
#         status=200
#     )




@csrf_exempt
def initiate_bictorys_payment_for_inquiry(request):
 
    try:
        is_web_view = True
 
        # -----------------------------------------
        # Validate request method
        # -----------------------------------------
 
        if request.method != "POST":
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "POST method required"
                }),
                content_type="application/json",
                status=405
            )
 
        # -----------------------------------------
        # Parse request
        # -----------------------------------------
 
        try:
 
            python_data = JSONParser().parse(
                io.BytesIO(request.body)
            )
 
        except Exception as e:
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid JSON payload",
                    "details": str(e)
                }),
                content_type="application/json",
                status=400
            )
 
        # Check dynamic setting for free inquiry and price from InquirySetting model
        setting = models.InquirySetting.objects.all().first()
        is_free_inquiry = setting.free_inquiry if setting else False
        configured_price = float(setting.inquiry_price) if (setting and setting.inquiry_price is not None) else 0.0
        setting_currency = (setting.inquiry_currency if (setting and setting.inquiry_currency) else "XOF").strip().upper()

        req_currency = (
            python_data.get("currency")
            or python_data.get("currencyCode")
            or python_data.get("currency_code")
        )
        currency = str(req_currency).strip().upper() if req_currency else setting_currency

        if is_free_inquiry or configured_price <= 0:
            return HttpResponse(
                JSONRenderer().render({
                    "success": True,
                    "free_inquiry": True,
                    "is_free": True,
                    "is_free_inquiry": True,
                    "message": "Inquiry is currently free. No payment required.",
                    "amount": 0,
                    "currency": currency
                }),
                content_type="application/json",
                status=200
            )

        # Always take the exact price from InquirySetting table
        rates = get_all_currency_rates()
        if configured_price > 0:
            if currency != setting_currency:
                usd_val = convert_to_usd(configured_price, setting_currency, rates)
                amount = round(usd_val, 2) if currency == "USD" else round(usd_val * rates.get(currency, 1.0), 2)
            else:
                amount = configured_price
        else:
            amount = python_data.get("amount")

        if amount is None:
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Amount is required"
                }),
                content_type="application/json",
                status=400
            )
        countryCode = python_data.get("countryCode")
        
        country_map = {
            '+221': 'SN',  # Senegal
            '+225': 'CI',  # Côte d'Ivoire
            '+226': 'BF',  # Burkina Faso
            '+223': 'ML',  # Mali
            '+228': 'TG',  # Togo
            '+229': 'BJ',  # Benin
        }

        country = country_map.get(countryCode) 
        # -----------------------------------------
        # Validate amount
        # -----------------------------------------
 
        try:
 
            amount = float(amount)
 
        except (ValueError, TypeError):
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid amount"
                }),
                content_type="application/json",
                status=400
            )
 
        if amount <= 0:
 
            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Amount must be greater than zero"
                }),
                content_type="application/json",
                status=400
            )
 
        # -----------------------------------------
        # Generate payment reference
        # -----------------------------------------
 
        payment_reference = (
            f"BICT-"
            f"{uuid.uuid4().hex[:12].upper()}"
        )
 
        # Example:
        # BICT-83CD18D2A728
 
        # -----------------------------------------
        # Bictorys API
        # -----------------------------------------
 
        url = (
            f"{settings.BICTORYS_API_URL}"
            f"/pay/v1/charges"
        )
 
        # IMPORTANT:
        # Do NOT send payment_type here.
        #
        # Without payment_type, Bictorys Checkout
        # allows the customer to select the available
        # payment method from the hosted checkout page.
        #
        # Examples:
        # - Card
        # - Mobile Money
        # - Wave
        # - Orange Money
        # - Other available methods
        #
        # Therefore there is intentionally NO:
        #
        # params = {
        #     "payment_type": "card"
        # }
 
        headers = {
 
            "X-Api-Key":
                settings.BICTORYS_API_KEY,
 
            "Content-Type":
                "application/json",
 
            "Accept":
                "application/json"
        }
 
        # -----------------------------------------
        # Payload
        # -----------------------------------------
 
        payload = {
 
            "amount": amount,
            # "amount": 10,
 
            "currency": currency,
 
            "country": country,
 
            "paymentReference":
                payment_reference,

            # Dynamic Deep Link / Redirect URLs
            # Defaults to HTTPS Web Bridge: https://api.diaba.store/inquiry-success/
            "successRedirectUrl":
                python_data.get("success_url")
                or python_data.get("successRedirectUrl")
                or f"https://api.diaba.store/inquiry-success/?reference={payment_reference}",

            # Dynamic Failure Redirect URL
            "errorRedirectUrl":
                python_data.get("error_url")
                or python_data.get("errorRedirectUrl")
                or f"https://api.diaba.store/inquiry-failed/?reference={payment_reference}"
        }
 
        print(
            "BICTORYS REQUEST:",
            payload
        )
 
        # -----------------------------------------
        # Request
        # -----------------------------------------
 
        response = requests.post(
 
            url,
 
            json=payload,
 
            headers=headers,
 
            timeout=30
        )
 
        # -----------------------------------------
        # Parse Bictorys response
        # -----------------------------------------
 
        try:
 
            data = response.json()
 
        except ValueError:
 
            data = {
                "message":
                    response.text
            }
 
        print(
            "BICTORYS RESPONSE:",
            data
        )
 
        # -----------------------------------------
        # Handle Bictorys API error
        # -----------------------------------------
 
        if response.status_code not in [
            200,
            201,
            202
        ]:
 
            return HttpResponse(
                JSONRenderer().render({
 
                    "success": False,
 
                    "error":
                        "Payment initiation failed",
 
                    "status_code":
                        response.status_code,
 
                    "details":
                        data
                }),
                content_type="application/json",
                status=response.status_code
            )
 
        # -----------------------------------------
        # Extract Checkout URL
        # -----------------------------------------
 
        payment_url = (
 
            data.get("link")
 
            or data.get("checkoutUrl")
 
            or data.get("checkout_url")
 
            or data.get("payment_url")
        )
 
        if not payment_url:
 
            return HttpResponse(
                JSONRenderer().render({
 
                    "success": False,
 
                    "error":
                        "Payment URL not received",
 
                    "details":
                        data
                }),
                content_type="application/json",
                status=502
            )
 
        # -----------------------------------------
        # Extract Bictorys transaction / charge ID
        # -----------------------------------------
 
        charge_id = (
 
            data.get("id")
 
            or data.get("transactionId")
 
            or data.get("transaction_id")
 
            or data.get("charge_id")
        )
 
        # -----------------------------------------
        # Extract charge ID from Checkout URL
        # -----------------------------------------
 
        if not charge_id:
 
            try:
 
                parsed_url = urlparse(
                    payment_url
                )
 
                query_params = parse_qs(
                    parsed_url.query
                )
 
                charge_id = (
                    query_params
                    .get(
                        "charge_id",
                        [None]
                    )[0]
                )
 
            except Exception as e:
 
                print(
                    "Charge ID extraction error:",
                    e
                )
 
        print(
            "Bictorys Charge ID:",
            charge_id
        )
 
        # -----------------------------------------
        # Create local pending transaction
        # -----------------------------------------
 
        transaction = (
            models.OrderTransaction.objects.create(
 
                order=None,
 
                customer=None,
 
                # IMPORTANT:
                # Do not store "card" here because
                # the customer has not selected a
                # payment method yet.
                #
                # Bictorys Checkout will allow the
                # customer to choose the payment method.
                payment_type="bictorys",
 
                cash_status="pending",
 
                payment_id=charge_id,
 
                reference_id=payment_reference,
 
                fee_amount="0",
 
                net_amount=str(amount),
 
                total_amount=str(amount),
 
                tax_price="0",
 
                currency=currency,
 
                status="PENDING"
            )
        )

        _track_payment_activity(
            request,
            action_type="PAYMENT_METHOD_SELECT",
            payment_gateway="bictorys",
            payment_method=python_data.get("payment_method") or python_data.get("payment_type") or "bictorys",
            python_data=python_data,
            metadata={
                "payment_reference": payment_reference,
                "bictorys_transaction_id": charge_id,
                "transaction_id": transaction.id,
                "inquiry_id": python_data.get("inquiry_id"),
                "amount": amount,
                "currency": currency,
                "api": "initiate_bictorys_payment_for_inquiry",
            },
        )

        # -----------------------------------------
        # Response to React Native
        # -----------------------------------------
 
        return HttpResponse(
            JSONRenderer().render({
 
                "success": True,
 
                "message":
                    "Payment initiated successfully",
 
                "transaction_id":
                    transaction.id,
 
                "payment_reference":
                    payment_reference,
 
                "bictorys_transaction_id":
                    charge_id,
 
                "payment_url":
                    payment_url,
 
                "amount":
                    amount,
 
                "currency":
                    currency,

                "is_web_view":is_web_view,

 
                "status":
                    "PENDING"
            }),
            content_type="application/json",
            status=200
        )
 
    # ---------------------------------------------
    # Bictorys / Requests exception
    # ---------------------------------------------
 
    except requests.RequestException as e:
 
        print(
            "BICTORYS REQUEST ERROR:",
            str(e)
        )
 
        return HttpResponse(
            JSONRenderer().render({
 
                "success": False,
 
                "error":
                    "Bictorys API request failed",
 
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )
 
    # ---------------------------------------------
    # Generic exception
    # ---------------------------------------------
 
    except Exception as e:
 
        print(
            "BICTORYS PAYMENT ERROR:",
            str(e)
        )
 
        return HttpResponse(
            JSONRenderer().render({
 
                "success": False,
 
                "error":
                    "Payment initiation failed",
 
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )



@csrf_exempt
def initiate_stripe_payment(request):

    try:

        # -----------------------------------------
        # Validate request method
        # -----------------------------------------

        if request.method != "POST":

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "POST method required"
                }),
                content_type="application/json",
                status=405
            )

        # -----------------------------------------
        # Parse request
        # -----------------------------------------

        try:

            python_data = JSONParser().parse(
                io.BytesIO(request.body)
            )

        except Exception as e:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid JSON payload",
                    "details": str(e)
                }),
                content_type="application/json",
                status=400
            )

        # -----------------------------------------
        # Get amount and currency
        # -----------------------------------------

        amount = python_data.get("amount")
        currency = (
            python_data.get("currency")
            or python_data.get("currencyCode")
            or python_data.get("currency_code")
            or "XOF"
        )
        currency = str(currency).strip().upper()

        # -----------------------------------------
        # Validate amount
        # -----------------------------------------

        if amount is None:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Amount is required"
                }),
                content_type="application/json",
                status=400
            )

        try:

            amount = float(amount)

        except (ValueError, TypeError):

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid amount"
                }),
                content_type="application/json",
                status=400
            )

        if amount <= 0:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Amount must be greater than zero"
                }),
                content_type="application/json",
                status=400
            )

        # -----------------------------------------
        # Validate currency
        # -----------------------------------------

        if not currency:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Currency is required"
                }),
                content_type="application/json",
                status=400
            )

        currency = str(currency).strip().lower()

        # -----------------------------------------
        # Supported currencies
        # -----------------------------------------

        allowed_currencies = [
            "xof",
            "usd",
            "eur",
            "gbp",
            "cad",
            "aud",
            "inr",
            "jpy",
            "krw",
            "vnd"
        ]

        if currency not in allowed_currencies:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": f"Unsupported currency: {currency}",
                    "supported_currencies": allowed_currencies
                }),
                content_type="application/json",
                status=400
            )

        # -----------------------------------------
        # Convert amount to Stripe smallest unit
        # -----------------------------------------

        # Stripe uses the smallest currency unit.
        #
        # Example:
        #
        # USD 10.00 -> 1000 cents
        # EUR 10.00 -> 1000 cents
        #
        # XOF 100 -> 100
        # JPY 100 -> 100
        #
        # XOF, JPY, KRW and VND are zero-decimal
        # currencies.

        zero_decimal_currencies = [
            "xof",
            "jpy",
            "krw",
            "vnd"
        ]

        if currency in zero_decimal_currencies:

            stripe_amount = int(round(amount))

        else:

            stripe_amount = int(round(amount * 100))

        # -----------------------------------------
        # Generate payment reference
        # -----------------------------------------

        payment_reference = (
            f"STRIPE-"
            f"{uuid.uuid4().hex[:12].upper()}"
        )

        # Example:
        #
        # STRIPE-83CD18D2A728

        # -----------------------------------------
        # Stripe configuration
        # -----------------------------------------

        stripe.api_key = settings.STRIPE_SECRET_KEY

        # -----------------------------------------
        # Create Stripe PaymentIntent
        # -----------------------------------------

        payment_intent = stripe.PaymentIntent.create(

            amount=stripe_amount,

            currency=currency,

            automatic_payment_methods={
                "enabled": True
            },

            metadata={
                "payment_reference": payment_reference,
                "currency": currency,
                "original_amount": str(amount)
            }
        )

        # print(
        #     "STRIPE PAYMENT INTENT:",
        #     payment_intent
        # )

        # -----------------------------------------
        # Extract Stripe transaction ID
        # -----------------------------------------

        payment_intent_id = payment_intent.id

        # -----------------------------------------
        # Client secret
        # -----------------------------------------

        client_secret = payment_intent.client_secret

        if not client_secret:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error":
                        "Stripe client secret not received"
                }),
                content_type="application/json",
                status=502
            )

        # -----------------------------------------
        # Create local pending transaction
        # -----------------------------------------

        transaction = (
            models.OrderTransaction.objects.create(

                order=None,

                customer=None,

                payment_type="stripe",

                cash_status="pending",

                payment_id=payment_intent_id,

                reference_id=payment_reference,

                fee_amount="0",

                net_amount=str(amount),

                total_amount=str(amount),

                tax_price="0",

                # Save exact currency
                currency=currency.upper(),

                status="PENDING"
            )
        )

        order_payload = python_data.get("order_payload")
        pending_order = None
        if isinstance(order_payload, dict):
            from diabaApp.services.order_payment_service import create_pending_order
            pending_order = create_pending_order(
                order_payload,
                payment_intent_id or payment_reference,
                payment_type="stripe",
            )
            if pending_order and not transaction.order_id:
                transaction.order = pending_order
                transaction.save(update_fields=["order"])

        _track_payment_activity(
            request,
            action_type="PAYMENT_METHOD_SELECT",
            payment_gateway="stripe",
            payment_method=python_data.get("payment_method") or python_data.get("payment_type") or "stripe",
            python_data=python_data,
            order=pending_order,
            metadata={
                "payment_reference": payment_reference,
                "stripe_payment_intent_id": payment_intent_id,
                "transaction_id": transaction.id,
                "amount": amount,
                "currency": currency.upper(),
                "order_id": pending_order.id if pending_order else None,
                "order_number": pending_order.order_id if pending_order else None,
                "api": "initiate_stripe_payment",
            },
        )

        # -----------------------------------------
        # Response to React Native
        # -----------------------------------------
        stripe_resp = {
            "success": True,
            "message": "Stripe payment initiated successfully",
            "transaction_id": transaction.id,
            "payment_reference": payment_reference,
            "stripe_payment_intent_id": payment_intent_id,
            "client_secret": client_secret,
            "amount": amount,
            "currency": currency.upper(),
            "stripe_amount": stripe_amount,
            "status": "PENDING",
        }
        if pending_order:
            stripe_resp["order_id"] = f"#{pending_order.order_id}"
            stripe_resp["id"] = pending_order.id

        return HttpResponse(
            JSONRenderer().render(stripe_resp),
            content_type="application/json",
            status=200
        )

    # ---------------------------------------------
    # Stripe exception
    # ---------------------------------------------

    except stripe.error.StripeError as e:

        # print(
        #     "STRIPE PAYMENT ERROR:",
        #     str(e)
        # )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Stripe payment initiation failed",
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )

    # ---------------------------------------------
    # Generic exception
    # ---------------------------------------------

    except Exception as e:

        # print(
        #     "STRIPE PAYMENT ERROR:",
        #     str(e)
        # )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Payment initiation failed",
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )


# =========================================================
# STRIPE WEBHOOK
# =========================================================

@csrf_exempt
def stripe_webhook(request):

    # ---------------------------------------------
    # Validate request method
    # ---------------------------------------------

    if request.method != "POST":

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error": "POST method required"
            }),
            content_type="application/json",
            status=405
        )

    # ---------------------------------------------
    # Get Stripe webhook secret
    # ---------------------------------------------

    webhook_secret = settings.STRIPE_WEBHOOK_SECRET

    if not webhook_secret:

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Stripe webhook secret is not configured"
            }),
            content_type="application/json",
            status=500
        )

    # ---------------------------------------------
    # Get Stripe signature
    # ---------------------------------------------

    stripe_signature = request.META.get(
        "HTTP_STRIPE_SIGNATURE"
    )

    if not stripe_signature:

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Stripe signature is missing"
            }),
            content_type="application/json",
            status=400
        )

    # ---------------------------------------------
    # Verify Stripe webhook
    # ---------------------------------------------

    try:

        event = stripe.Webhook.construct_event(
            request.body,
            stripe_signature,
            webhook_secret
        )

    except ValueError as e:

        # print(
        #     "STRIPE WEBHOOK INVALID PAYLOAD:",
        #     str(e)
        # )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Invalid Stripe webhook payload"
            }),
            content_type="application/json",
            status=400
        )

    except stripe.error.SignatureVerificationError as e:

        # print(
        #     "STRIPE WEBHOOK SIGNATURE ERROR:",
        #     str(e)
        # )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Invalid Stripe webhook signature"
            }),
            content_type="application/json",
            status=400
        )

    # ---------------------------------------------
    # Get event information
    # ---------------------------------------------

    event_type = event["type"]

    payment_intent = event["data"]["object"]

    # print(
    #     "STRIPE WEBHOOK EVENT:",
    #     event_type
    # )

    # print(
    #     "STRIPE PAYMENT INTENT:",
    #     payment_intent
    # )

    # =================================================
    # PAYMENT SUCCESSFUL
    # =================================================

    if event_type == "payment_intent.succeeded":

        payment_intent_id = payment_intent.get("id")

        payment_status = payment_intent.get("status")

        amount_received = payment_intent.get(
            "amount_received",
            0
        )

        # Stripe currency
        stripe_currency = payment_intent.get(
            "currency"
        )

        # print(
        #     "STRIPE PAYMENT SUCCESS:",
        #     payment_intent_id
        # )

        # print(
        #     "STRIPE CURRENCY:",
        #     stripe_currency
        # )

        # ---------------------------------------------
        # Find local transaction
        # ---------------------------------------------

        try:

            transaction = (
                models.OrderTransaction.objects.get(
                    payment_id=payment_intent_id
                )
            )

        except models.OrderTransaction.DoesNotExist:

            # print(
            #     "Stripe transaction not found:",
            #     payment_intent_id
            # )

            return HttpResponse(
                JSONRenderer().render({
                    "success": True,
                    "message":
                        "Payment received but transaction not found",
                    "payment_intent_id":
                        payment_intent_id
                }),
                content_type="application/json",
                status=200
            )

        # =================================================
        # VALIDATE CURRENCY
        # =================================================

        expected_currency = str(
            transaction.currency
        ).strip().lower()

        received_currency = str(
            stripe_currency
        ).strip().lower()

        # print(
        #     "EXPECTED CURRENCY:",
        #     expected_currency
        # )

        # print(
        #     "RECEIVED CURRENCY:",
        #     received_currency
        # )

        if expected_currency != received_currency:

            # print(
            #     "STRIPE CURRENCY MISMATCH:",
            #     "Expected:",
            #     expected_currency,
            #     "Received:",
            #     received_currency
            # )

            transaction.status = "FAILED"

            transaction.cash_status = "failed"

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error":
                        "Stripe payment currency mismatch",
                    "expected_currency":
                        expected_currency.upper(),
                    "received_currency":
                        received_currency.upper(),
                    "payment_intent_id":
                        payment_intent_id
                }),
                content_type="application/json",
                status=400
            )

        # ---------------------------------------------
        # Validate payment amount
        # ---------------------------------------------

        zero_decimal_currencies = [
            "xof",
            "jpy",
            "krw",
            "vnd"
        ]

        if received_currency in zero_decimal_currencies:

            expected_amount = int(
                round(
                    float(transaction.total_amount)
                )
            )

        else:

            expected_amount = int(
                round(
                    float(transaction.total_amount) * 100
                )
            )

        # ---------------------------------------------
        # Compare Stripe amount
        # ---------------------------------------------

        if amount_received != expected_amount:

            # print(
            #     "STRIPE AMOUNT MISMATCH:",
            #     "Expected:",
            #     expected_amount,
            #     "Received:",
            #     amount_received
            # )

            transaction.status = "FAILED"

            transaction.cash_status = "failed"

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error":
                        "Stripe payment amount mismatch",
                    "expected_amount":
                        expected_amount,
                    "received_amount":
                        amount_received,
                    "currency":
                        received_currency.upper(),
                    "payment_intent_id":
                        payment_intent_id
                }),
                content_type="application/json",
                status=400
            )

        # =================================================
        # UPDATE TRANSACTION
        # =================================================

        transaction.status = "PAID"

        transaction.cash_status = "success"

        # Keep Stripe currency
        transaction.currency = received_currency.upper()

        transaction.save(
            update_fields=[
                "status",
                "cash_status",
                "currency"
            ]
        )

        from diabaApp.services.order_payment_service import finalize_pending_order
        finalize_pending_order(
            transaction.payment_id or transaction.reference_id,
            gateway_txn_id=payment_intent_id,
            payment_type="stripe",
        )

        # print(
        #     "Stripe transaction marked as PAID:",
        #     transaction.id
        # )

        # print(
        #     "Paid currency:",
        #     transaction.currency
        # )

    # =================================================
    # PAYMENT FAILED
    # =================================================

    elif event_type == "payment_intent.payment_failed":

        payment_intent_id = payment_intent.get("id")

        # print(
        #     "STRIPE PAYMENT FAILED:",
        #     payment_intent_id
        # )

        try:

            transaction = (
                models.OrderTransaction.objects.get(
                    payment_id=payment_intent_id
                )
            )

            transaction.status = "FAILED"

            transaction.cash_status = "failed"

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

        except models.OrderTransaction.DoesNotExist:

            print(
                "Stripe failed transaction not found:",
                payment_intent_id
            )

    # =================================================
    # PAYMENT CANCELLED
    # =================================================

    elif event_type == "payment_intent.canceled":

        payment_intent_id = payment_intent.get("id")

        # print(
        #     "STRIPE PAYMENT CANCELLED:",
        #     payment_intent_id
        # )

        try:

            transaction = (
                models.OrderTransaction.objects.get(
                    payment_id=payment_intent_id
                )
            )

            transaction.status = "CANCELLED"

            transaction.cash_status = "cancelled"

            transaction.save(
                update_fields=[
                    "status",
                    "cash_status"
                ]
            )
            from diabaApp.services.order_payment_service import fail_pending_order
            fail_pending_order(transaction.payment_id or transaction.reference_id)

        except models.OrderTransaction.DoesNotExist:

            print(
                "Stripe cancelled transaction not found:",
                payment_intent_id
            )

    # =================================================
    # OTHER STRIPE EVENTS
    # =================================================

    else:

        print(
            "Unhandled Stripe event:",
            event_type
        )

    # ---------------------------------------------
    # Response to Stripe
    # ---------------------------------------------

    return HttpResponse(
        JSONRenderer().render({
            "success": True,
            "message":
                "Stripe webhook received",
            "event":
                event_type
        }),
        content_type="application/json",
        status=200
    )


@csrf_exempt
def stripe_payment_status(request):

    try:

        # -----------------------------------------
        # Validate request method
        # -----------------------------------------

        if request.method != "POST":

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "POST method required"
                }),
                content_type="application/json",
                status=405
            )

        # -----------------------------------------
        # Parse request
        # -----------------------------------------

        try:

            python_data = JSONParser().parse(
                io.BytesIO(request.body)
            )

        except Exception as e:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "Invalid JSON payload",
                    "details": str(e)
                }),
                content_type="application/json",
                status=400
            )

        # -----------------------------------------
        # Get payment ID
        # -----------------------------------------

        payment_id = python_data.get("payment_id")

        if not payment_id:

            return HttpResponse(
                JSONRenderer().render({
                    "success": False,
                    "error": "payment_id is required"
                }),
                content_type="application/json",
                status=400
            )

        payment_id = str(payment_id).strip()

        # -----------------------------------------
        # Stripe configuration
        # -----------------------------------------

        stripe.api_key = settings.STRIPE_SECRET_KEY

        # -----------------------------------------
        # Retrieve PaymentIntent from Stripe
        # -----------------------------------------

        payment_intent = stripe.PaymentIntent.retrieve(
            payment_id
        )

        # -----------------------------------------
        # Get Stripe information
        # -----------------------------------------

        payment_intent_id = payment_intent.id

        stripe_status = payment_intent.status

        stripe_amount = payment_intent.amount

        stripe_amount_received = (
            payment_intent.amount_received
        )

        stripe_currency = payment_intent.currency

        # -----------------------------------------
        # Convert Stripe amount to normal amount
        # -----------------------------------------

        zero_decimal_currencies = [
            "xof",
            "jpy",
            "krw",
            "vnd"
        ]

        if stripe_currency in zero_decimal_currencies:

            actual_amount = stripe_amount

            actual_amount_received = (
                stripe_amount_received
            )

        else:

            actual_amount = stripe_amount / 100

            actual_amount_received = (
                stripe_amount_received / 100
            )

        # -----------------------------------------
        # Find local transaction
        # -----------------------------------------

        transaction = None

        try:

            transaction = (
                models.OrderTransaction.objects.get(
                    payment_id=payment_intent_id
                )
            )

        except models.OrderTransaction.DoesNotExist:

            transaction = None

        # -----------------------------------------
        # Determine payment status
        # -----------------------------------------

        if stripe_status == "succeeded":

            payment_status = "PAID"

        elif stripe_status == "processing":

            payment_status = "PROCESSING"

        elif stripe_status == "requires_payment_method":

            payment_status = "PENDING"

        elif stripe_status == "requires_action":

            payment_status = "ACTION_REQUIRED"

        elif stripe_status == "canceled":

            payment_status = "CANCELLED"

        else:

            payment_status = stripe_status.upper()

        # -----------------------------------------
        # Update local transaction
        # -----------------------------------------

        if transaction:

            if stripe_status == "succeeded":

                transaction.status = "PAID"

                transaction.cash_status = "success"

                transaction.currency = (
                    stripe_currency.upper()
                )

                transaction.save(
                    update_fields=[
                        "status",
                        "cash_status",
                        "currency"
                    ]
                )

            elif stripe_status == "canceled":

                transaction.status = "CANCELLED"

                transaction.cash_status = "cancelled"

                transaction.save(
                    update_fields=[
                        "status",
                        "cash_status"
                    ]
                )

            elif stripe_status == "requires_payment_method":

                transaction.status = "PENDING"

                transaction.cash_status = "pending"

                transaction.save(
                    update_fields=[
                        "status",
                        "cash_status"
                    ]
                )

        # -----------------------------------------
        # Response
        # -----------------------------------------

        return HttpResponse(
            JSONRenderer().render({

                "success": True,

                "payment_found": True,

                "payment_id":
                    payment_intent_id,

                "stripe_status":
                    stripe_status,

                "payment_status":
                    payment_status,

                "amount":
                    actual_amount,

                "amount_received":
                    actual_amount_received,

                "currency":
                    stripe_currency.upper(),

                "transaction_id":
                    transaction.id
                    if transaction else None,

                "local_transaction_status":
                    transaction.status
                    if transaction else None,

                "payment_initiated":
                    True,

                "payment_completed":
                    stripe_status == "succeeded"

            }),
            content_type="application/json",
            status=200
        )

    # ---------------------------------------------
    # Stripe exception
    # ---------------------------------------------

    except stripe.error.InvalidRequestError as e:

        print(
            "STRIPE PAYMENT NOT FOUND:",
            str(e)
        )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "payment_found": False,
                "payment_initiated": False,
                "error":
                    "Payment not found in Stripe",
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=404
        )

    except stripe.error.StripeError as e:

        print(
            "STRIPE PAYMENT STATUS ERROR:",
            str(e)
        )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Unable to check Stripe payment",
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )

    # ---------------------------------------------
    # Generic exception
    # ---------------------------------------------

    except Exception as e:

        print(
            "PAYMENT STATUS ERROR:",
            str(e)
        )

        return HttpResponse(
            JSONRenderer().render({
                "success": False,
                "error":
                    "Payment status check failed",
                "details":
                    str(e)
            }),
            content_type="application/json",
            status=500
        )


@csrf_exempt
def wave_webhook(request):
    """
    POST /api/wave_webhook/
    Server-to-server Wave Checkout webhook handler with Wave-Signature HMAC verification.
    Finalizes or fails pending_payment orders idempotently.
    """
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "POST method required"}, status=405)

    signing_secret = getattr(settings, "WAVE_SIGNING_SECRET", None)
    sig_header = request.headers.get("Wave-Signature") or request.META.get("HTTP_WAVE_SIGNATURE")
    if signing_secret and sig_header:
        try:
            parts = dict(item.split("=", 1) for item in sig_header.split(",") if "=" in item)
            ts = parts.get("t", "")
            v1 = parts.get("v1", "")
            body_str = request.body.decode("utf-8")
            expected = hmac.new(
                signing_secret.encode(),
                f"{ts}{body_str}".encode(),
                hashlib.sha256,
            ).hexdigest()
            if not secrets.compare_digest(v1, expected):
                return JsonResponse({"success": False, "error": "Invalid Wave signature"}, status=401)
        except Exception:
            return JsonResponse({"success": False, "error": "Invalid Wave-Signature header"}, status=400)

    try:
        payload = json.loads(request.body.decode("utf-8")) if request.body else {}
    except Exception:
        return JsonResponse({"success": False, "error": "Invalid JSON payload"}, status=400)

    event_type = str(payload.get("type") or "").lower()
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    session_id = data.get("id") or data.get("checkout_id") or data.get("client_reference")
    payment_status = str(data.get("payment_status") or "").lower()
    checkout_status = str(data.get("checkout_status") or "").lower()

    if not session_id:
        return JsonResponse({"success": False, "error": "Missing Wave session id"}, status=400)

    from diabaApp.services.order_payment_service import finalize_pending_order, fail_pending_order
    if event_type == "checkout.session.completed" or payment_status == "succeeded" or checkout_status == "complete":
        finalize_pending_order(session_id, gateway_txn_id=data.get("transaction_id"), payment_type="wave")
        return JsonResponse({"success": True, "status": "SUCCESS"}, status=200)

    if event_type in ("checkout.session.payment_failed", "checkout.session.expired") or payment_status in ("failed", "cancelled") or checkout_status == "expired":
        fail_pending_order(session_id)
        return JsonResponse({"success": True, "status": "FAILED"}, status=200)

    return JsonResponse({"success": True, "status": "PENDING"}, status=200)


@csrf_exempt
def payment_status_view(request):
    """
    GET / POST /api/payment_status/
    Unified payment & order status endpoint for app callback & cold-start recovery.
    Accepts { reference, order_id } and returns { status: 'paid' | 'pending' | 'failed', order_id, order_status }.
    """
    if request.method not in ("GET", "POST"):
        return HttpResponse(
            JSONRenderer().render({"status": False, "message": "Method not allowed"}),
            content_type="application/json",
            status=405,
        )

    params = {}
    if request.method == "POST" and request.body:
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
    print(params, 'params')
    reference = params.get("reference") or params.get("payment_reference") or params.get("payment_id")
    order_id = params.get("order_id") or params.get("id")

    if not reference and not order_id:
        return HttpResponse(
            JSONRenderer().render({"status": "pending", "error": "reference or order_id is required"}),
            content_type="application/json",
            status=400,
        )

    from diabaApp.services.order_payment_service import check_and_reconcile_payment_status
    result = check_and_reconcile_payment_status(reference=reference, order_id=order_id)
    return HttpResponse(JSONRenderer().render(result), content_type="application/json", status=200)


# ==============================================================================
# WEB PAYMENT GATEWAY ENDPOINTS (JWT-authenticated, mirrors mobile gateways)
# ==============================================================================

from diabaApp.auth_helper import strict_customer_token_required


def _prepare_web_payment_request(request, default_success_url=None, default_error_url=None):
    """
    Inject authenticated customer context and web defaults into request body
    before delegating to the standard payment gateway handler.
    """
    if request.method == "POST":
        try:
            data = JSONParser().parse(io.BytesIO(request.body)) if request.body else {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}

        customer_id = request.customer.id
        data.setdefault("customer", customer_id)
        data.setdefault("customer_id", customer_id)

        order_payload = data.get("order_payload")
        if not isinstance(order_payload, dict) and isinstance(data.get("products"), list) and data.get("products"):
            order_payload = {
                "customer": customer_id,
                "customer_address": data.get("customer_address"),
                "cargo": data.get("cargo"),
                "products": data.get("products"),
                "payment_type": data.get("payment_type"),
                "currency": data.get("currency") or "XOF",
                "currency_name": data.get("currency_name") or data.get("currency") or "XOF",
                "total_price": data.get("total_price") or data.get("amount") or 0,
                "original_total_amount": data.get("original_total_amount") or data.get("total_price") or data.get("amount") or 0,
                "original_amount_paid": data.get("original_amount_paid") or data.get("total_price") or data.get("amount") or 0,
                "discount_price": data.get("discount_price") or 0,
                "tax_price": data.get("tax_price") or 0,
                "air_shipping_price": data.get("air_shipping_price") or 0,
                "ship_shipping_price": data.get("ship_shipping_price") or 0,
                "express_shipping_price": data.get("express_shipping_price") or 0,
                "promocodes": data.get("promocodes") or data.get("promocode"),
                "is_wallet_used": data.get("is_wallet_used", False),
                "wallet_amount_used": data.get("wallet_amount_used", 0),
                "order_from": "Web",
            }
            data["order_payload"] = order_payload
        elif isinstance(order_payload, dict):
            order_payload.setdefault("customer", customer_id)
            order_payload.setdefault("order_from", "Web")

        if default_success_url and not data.get("success_url") and not data.get("successRedirectUrl"):
            data["success_url"] = default_success_url
        if default_error_url and not data.get("error_url") and not data.get("errorRedirectUrl"):
            data["error_url"] = default_error_url

        request._body = json.dumps(data).encode("utf-8")
    return request


def _link_web_transaction_customer(response, customer_id):
    """Best-effort link of OrderTransaction.customer_id from web JWT user."""
    try:
        if getattr(response, "status_code", None) in (200, 201) and getattr(response, "content", None):
            payload = json.loads(response.content.decode("utf-8"))
            txn_id = payload.get("transaction_id")
            if txn_id:
                models.OrderTransaction.objects.filter(id=txn_id, customer__isnull=True).update(customer_id=customer_id)
    except Exception:
        pass
    return response


@csrf_exempt
@strict_customer_token_required
def web_create_wave_checkout(request):
    """POST /api/web_create_wave_checkout/ - Create Wave Checkout session for web."""
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({"success": False, "error": "POST method required"}), content_type="application/json", status=405)
    _prepare_web_payment_request(
        request,
        default_success_url="https://diaba.store/payment-success/",
        default_error_url="https://diaba.store/payment-failed/",
    )
    return create_wave_checkout(request)


@csrf_exempt
@strict_customer_token_required
def web_get_wave_checkout_session(request):
    """POST /api/web_get_wave_checkout_session/ - Retrieve Wave Checkout session status for web."""
    return get_wave_checkout_session(request)


@csrf_exempt
@strict_customer_token_required
def web_initiate_bictorys_payment(request):
    """POST /api/web_initiate_bictorys_payment/ - Initiate Bictorys checkout for web."""
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({"success": False, "error": "POST method required"}), content_type="application/json", status=405)
    _prepare_web_payment_request(
        request,
        default_success_url="https://diaba.store/payment-success/",
        default_error_url="https://diaba.store/payment-failed/",
    )
    resp = initiate_bictorys_payment(request)
    return _link_web_transaction_customer(resp, request.customer.id)


@csrf_exempt
@strict_customer_token_required
def web_bictorys_payment_status(request):
    """POST /api/web_bictorys_payment_status/ - Check Bictorys payment status for web."""
    return bictorys_payment_status(request)


@csrf_exempt
@strict_customer_token_required
def web_initiate_bictorys_payment_for_inquiry(request):
    """POST /api/web_initiate_bictorys_payment_for_inquiry/ - Initiate Bictorys checkout for web inquiry."""
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({"success": False, "error": "POST method required"}), content_type="application/json", status=405)
    _prepare_web_payment_request(
        request,
        default_success_url="https://diaba.store/inquiry-success/",
        default_error_url="https://diaba.store/inquiry-failed/",
    )
    resp = initiate_bictorys_payment_for_inquiry(request)
    return _link_web_transaction_customer(resp, request.customer.id)


@csrf_exempt
@strict_customer_token_required
def web_initiate_stripe_payment(request):
    """POST /api/web_initiate_stripe_payment/ - Initiate Stripe PaymentIntent for web."""
    if request.method != "POST":
        return HttpResponse(JSONRenderer().render({"success": False, "error": "POST method required"}), content_type="application/json", status=405)
    _prepare_web_payment_request(request)
    resp = initiate_stripe_payment(request)
    return _link_web_transaction_customer(resp, request.customer.id)


@csrf_exempt
@strict_customer_token_required
def web_stripe_payment_status(request):
    """POST /api/web_stripe_payment_status/ - Check Stripe payment status for web."""
    return stripe_payment_status(request)


@csrf_exempt
@strict_customer_token_required
def web_payment_status(request):
    """GET / POST /api/web_payment_status/ - Unified payment & order status lookup for web."""
    return payment_status_view(request)
