import logging
import uuid
from datetime import datetime
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from diabaApp import models

logger = logging.getLogger(__name__)


def _to_int_amount(val, default=0):
    try:
        return int(round(float(str(val).replace(',', '').strip())))
    except (ValueError, TypeError):
        return default


def create_pending_order(order_payload, payment_reference, payment_type="online"):
    """
    Create a pending_payment OrderDetail + ProductOrderDetail rows BEFORE opening
    the payment gateway. Does NOT clear cart or deduct wallet until confirmed.
    Returns the created (or existing) OrderDetail instance, or None if payload invalid.
    """
    if not isinstance(order_payload, dict) or not payment_reference:
        return None

    payment_ref = str(payment_reference).strip()
    existing = models.OrderDetail.objects.filter(payment_id=payment_ref, is_deleted=False).first()
    if existing:
        return existing

    customer_id = order_payload.get("customer") or order_payload.get("customer_id")
    products = order_payload.get("products") or []
    if not customer_id or not isinstance(products, list) or not products:
        return None

    customer = models.CustomerDetail.objects.filter(id=customer_id, is_deleted=False).first()
    if not customer:
        return None

    currency = str(order_payload.get("currency") or order_payload.get("currency_name") or "XOF").strip().upper()
    currency_name = str(order_payload.get("currency_name") or currency).strip()
    order_code = f"ORD-{uuid.uuid4().hex[:8].upper()}"

    with transaction.atomic():
        order = models.OrderDetail.objects.create(
            customer_id=customer.id,
            customer_address_id=order_payload.get("customer_address") or None,
            cargo_id=order_payload.get("cargo") or None,
            order_id=order_code,
            payment_type=(order_payload.get("payment_type") or payment_type or "online").lower(),
            payment_id=payment_ref,
            order_status="pending_payment",
            air_shipping_price=str(order_payload.get("air_shipping_price") or 0),
            ship_shipping_price=str(order_payload.get("ship_shipping_price") or 0),
            express_shipping_price=str(order_payload.get("express_shipping_price") or 0),
            total_price=_to_int_amount(order_payload.get("total_price"), 0),
            original_total_amount=str(order_payload.get("original_total_amount") or order_payload.get("total_price") or 0),
            original_amount_paid=str(order_payload.get("original_amount_paid") or order_payload.get("total_price") or 0),
            discount_price=str(order_payload.get("discount_price") or 0),
            tax_price=str(order_payload.get("tax_price") or 0),
            currency=currency,
            currency_name=currency_name,
            status="pending_payment",
            order_from=str(order_payload.get("order_from") or "App"),
            is_order_track=bool(order_payload.get("is_order_track", True)),
        )

        cart_pairs = []
        for item in products:
            if not isinstance(item, dict):
                continue
            prod_id = item.get("product") or item.get("product_id")
            var_id = item.get("variant") or item.get("variant_id")
            try:
                qty = max(int(item.get("quantity") or 1), 1)
            except (ValueError, TypeError):
                qty = 1

            pod = models.ProductOrderDetail.objects.create(
                order_id=order.id,
                product_id=prod_id,
                variant_id=var_id,
                quantity=qty,
                price=str(item.get("price") or 0),
                total_price=str(item.get("total_price") or 0),
                currency=currency,
                currency_name=currency_name,
                product_shipping_price=str(item.get("product_shipping_price") or 0),
                shipping_via=item.get("shipping_via") or "By Air",
                status="pending_payment",
            )
            if prod_id:
                cart_pairs.append((prod_id, var_id))
                prod_obj = models.ProductDetail.objects.filter(id=prod_id).only("vendor_id").first()
                if prod_obj and prod_obj.vendor_id:
                    models.VendorOrderDetail.objects.create(
                        order_id=order.id,
                        variant_id=pod.id,
                        vendor_id=prod_obj.vendor_id,
                    )

        meta = {
            "promocodes": order_payload.get("promocodes") or order_payload.get("promocode"),
            "is_wallet_used": order_payload.get("is_wallet_used", False),
            "wallet_amount_used": order_payload.get("wallet_amount_used", 0),
            "currency_name": currency_name,
            "original_total_amount": order.original_total_amount,
            "original_amount_paid": order.original_amount_paid,
            "cart_pairs": cart_pairs,
        }
        cache.set(f"pending_order_meta:{order.id}", meta, 86400)
        return order


def _send_order_confirmed_push(order):
    """Best-effort FCM notification when an order is confirmed via webhook/reconciliation."""
    try:
        customer = order.customer
        if not customer or not getattr(customer, "FCMToken", None):
            return
        from firebase_admin import messaging
        msg = messaging.Message(
            notification=messaging.Notification(
                title="Order Confirmed",
                body=f"Your order #{order.order_id} has been confirmed!",
            ),
            data={"order_id": str(order.id), "order_code": str(order.order_id), "type": "order_confirmed"},
            token=customer.FCMToken,
        )
        messaging.send(msg)
    except Exception as exc:
        logger.warning("Push notification skipped for order %s: %s", order.id, exc)


def finalize_pending_order(payment_reference, gateway_txn_id=None, payment_type=None):
    """
    Idempotently confirm a pending_payment OrderDetail when payment succeeds.
    Returns None if no OrderDetail is linked (old app flow), or the confirmed OrderDetail.
    """
    if not payment_reference:
        return None
    ref = str(payment_reference).strip()

    with transaction.atomic():
        order = (
            models.OrderDetail.objects.select_for_update()
            .filter(Q(payment_id=ref) | Q(order_id=ref), is_deleted=False)
            .first()
        )
        if not order:
            txn = models.OrderTransaction.objects.filter(reference_id=ref, order__isnull=False).first()
            if txn:
                order = models.OrderDetail.objects.select_for_update().filter(id=txn.order_id, is_deleted=False).first()
        if not order:
            return None

        if order.status == "completed" and order.order_status != "pending_payment":
            return order

        order.status = "completed"
        order.order_status = "pending"
        if payment_type and not order.payment_type:
            order.payment_type = str(payment_type).lower()
        order.save(update_fields=["status", "order_status", "payment_type"])

        models.ProductOrderDetail.objects.filter(
            order_id=order.id, status="pending_payment"
        ).update(status="pending")

        models.OrderTransaction.objects.filter(
            Q(order_id=order.id) | Q(reference_id=ref)
        ).exclude(status="SUCCEEDED").update(status="SUCCEEDED", cash_status="paid")

        meta = cache.get(f"pending_order_meta:{order.id}") or {}
        if meta:
            from diabaApp.apis.order_views import (
                _handle_order_promocodes_and_commissions,
                process_order_wallet_redemption,
            )
            now_str = datetime.now().strftime("%Y-%m-%d, %H:%M:%S")
            try:
                if meta.get("promocodes"):
                    _handle_order_promocodes_and_commissions(
                        order,
                        meta.get("promocodes"),
                        meta.get("currency_name") or order.currency_name or "XOF",
                        meta.get("original_total_amount") or order.original_total_amount,
                        meta.get("original_amount_paid") or order.original_amount_paid,
                        date_time=now_str,
                    )
            except Exception as exc:
                logger.warning("Promo/commission error on order %s: %s", order.id, exc)

            try:
                if meta.get("is_wallet_used") or _to_int_amount(meta.get("wallet_amount_used"), 0) > 0:
                    process_order_wallet_redemption(
                        order,
                        meta,
                        meta.get("currency_name") or order.currency_name or "XOF",
                        now=timezone.now(),
                    )
            except Exception as exc:
                logger.warning("Wallet redemption error on order %s: %s", order.id, exc)

            cache.delete(f"pending_order_meta:{order.id}")

        if order.customer_id:
            models.CartDetail.objects.filter(customer_id=order.customer_id).delete()

        _send_order_confirmed_push(order)

        from diabaApp.utils import track_user_activity
        gateway = payment_type or order.payment_type or "online"
        track_user_activity(
            action_type="ORDER_PLACED",
            customer_id=order.customer_id,
            payment_method=order.payment_type or str(gateway),
            payment_gateway=str(gateway),
            metadata={
                "order_id": order.id,
                "order_number": order.order_id,
                "total_price": float(order.total_price) if order.total_price else 0,
                "currency": str(order.currency or ""),
                "payment_reference": ref,
                "gateway_txn_id": gateway_txn_id,
                "source": "finalize_pending_order",
            },
        )
        return order


def fail_pending_order(payment_reference):
    """Mark a pending_payment OrderDetail as failed without touching cart or wallet."""
    if not payment_reference:
        return None
    ref = str(payment_reference).strip()
    with transaction.atomic():
        order = (
            models.OrderDetail.objects.select_for_update()
            .filter(Q(payment_id=ref) | Q(order_id=ref), is_deleted=False)
            .first()
        )
        if not order or order.status == "completed":
            return order
        order.status = "failed"
        order.order_status = "failed"
        order.save(update_fields=["status", "order_status"])
        models.ProductOrderDetail.objects.filter(
            order_id=order.id, status="pending_payment"
        ).update(status="failed")
        models.OrderTransaction.objects.filter(
            Q(order_id=order.id) | Q(reference_id=ref)
        ).update(status="FAILED", cash_status="failed")
        cache.delete(f"pending_order_meta:{order.id}")
        return order


def _query_gateway_status(order, reference):
    """Fallback live check against Bictorys / Wave / Stripe when order is still pending_payment."""
    import requests
    from django.conf import settings

    ptype = str((order.payment_type if order else "") or "").lower()
    ref = str(reference or (order.payment_id if order else "") or "").strip()
    if not ref:
        return "pending"

    txn = None
    if order:
        txn = models.OrderTransaction.objects.filter(order_id=order.id).order_by("-id").first()
    if not txn and ref:
        txn = models.OrderTransaction.objects.filter(reference_id=ref).order_by("-id").first()
    gateway_id = str((txn.payment_id if txn and txn.payment_id else None) or ref).strip()

    try:
        if "wave" in ptype or ref.startswith("cos-") or gateway_id.startswith("cos-"):
            api_key = getattr(settings, "WAVE_API_KEY", None)
            if api_key and gateway_id:
                headers = {"Authorization": f"Bearer {api_key}"}
                signing_secret = getattr(settings, "WAVE_SIGNING_SECRET", None)
                if signing_secret:
                    import hmac, hashlib, time
                    ts = str(int(time.time()))
                    sig = hmac.new(signing_secret.encode(), ts.encode(), hashlib.sha256).hexdigest()
                    headers["Wave-Signature"] = f"t={ts},v1={sig}"
                resp = requests.get(
                    f"https://api.wave.com/v1/checkout/sessions/{gateway_id}",
                    headers=headers,
                    timeout=15,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    p_stat = str(data.get("payment_status") or "").lower()
                    c_stat = str(data.get("checkout_status") or "").lower()
                    if p_stat in ("succeeded", "success", "completed", "paid") or c_stat in ("complete", "completed"):
                        return "paid"
                    if p_stat in ("failed", "cancelled", "canceled") or c_stat == "expired":
                        return "failed"
        elif "stripe" in ptype or ref.startswith(("cs_", "pi_")) or gateway_id.startswith(("cs_", "pi_")):
            import stripe
            stripe.api_key = getattr(settings, "STRIPE_SECRET_KEY", None)
            stripe_id = gateway_id if gateway_id.startswith(("cs_", "pi_")) else ref
            if stripe.api_key:
                if stripe_id.startswith("cs_"):
                    sess = stripe.checkout.Session.retrieve(stripe_id)
                    if sess.payment_status == "paid":
                        return "paid"
                    if sess.status == "expired":
                        return "failed"
                elif stripe_id.startswith("pi_"):
                    pi = stripe.PaymentIntent.retrieve(stripe_id)
                    if pi.status == "succeeded":
                        return "paid"
                    if pi.status == "canceled":
                        return "failed"
        else:
            # Bictorys status check
            secret_key = getattr(settings, "BICTORYS_API_KEY", None) or getattr(settings, "BICTORYS_SECRET_KEY", None)
            base_url = getattr(settings, "BICTORYS_API_URL", None) or getattr(settings, "BICTORYS_BASE_URL", "https://api.bictorys.com")
            headers = {"X-Api-Key": secret_key, "Accept": "application/json"} if secret_key else {}
            if secret_key and ref:
                # Primary lookup: /pay/v1/charges returns a chargeId, whereas /pay/v1/transactions/{id}/status expects a transactionId.
                # Querying /pay/v1/transactions?payment_reference=<ref> returns the actual transaction(s) and their real status.
                list_resp = requests.get(
                    f"{base_url.rstrip('/')}/pay/v1/transactions",
                    params={"payment_reference": ref},
                    headers=headers,
                    timeout=15,
                )
                if list_resp.status_code == 200:
                    txns = list_resp.json()
                    if isinstance(txns, dict):
                        txns = txns.get("data") or txns.get("transactions") or []
                    if isinstance(txns, list) and txns:
                        statuses = [str(item.get("status") or "").lower() for item in txns if isinstance(item, dict)]
                        if any(st in ("succeeded", "success", "successful", "completed", "paid") for st in statuses):
                            return "paid"
                        if statuses and all(st in ("failed", "cancelled", "canceled", "expired", "rejected", "reversed") for st in statuses):
                            return "failed"

            if secret_key and gateway_id:
                resp = requests.get(
                    f"{base_url.rstrip('/')}/pay/v1/transactions/{gateway_id}/status",
                    headers=headers,
                    timeout=15,
                )
                if resp.status_code == 200:
                    st = str(resp.json().get("status") or "").lower()
                    if st in ("succeeded", "success", "successful", "completed", "paid"):
                        return "paid"
                    if st in ("failed", "cancelled", "canceled", "expired", "rejected", "reversed"):
                        return "failed"
    except Exception as exc:
        logger.warning("Gateway status lookup error for ref=%s: %s", ref, exc)
    return "pending"


def check_and_reconcile_payment_status(reference=None, order_id=None):
    """
    Unified payment_status lookup used by app callback & cold-start recovery.
    Returns { status: 'paid'|'pending'|'failed', order_id, order_status, payment_reference }.
    """
    print("payment ref", reference, order_id)
    order = None
    if order_id not in [None, "", "null"]:
        if str(order_id).isdigit():
            order = models.OrderDetail.objects.filter(id=int(order_id), is_deleted=False).first()
        if not order:
            clean_code = str(order_id).lstrip("#").strip()
            order = models.OrderDetail.objects.filter(order_id=clean_code, is_deleted=False).first()

    if not order and reference:
        ref_str = str(reference).strip()
        order = models.OrderDetail.objects.filter(payment_id=ref_str, is_deleted=False).first()

    txn = None
    if reference:
        txn = models.OrderTransaction.objects.filter(reference_id=str(reference).strip()).first()

    print("order", order, order.status if order else None)
    if order:
        if order.status == "completed" and order.order_status != "pending_payment":
            return {
                "success": True,
                "status": "paid",
                "order_id": f"#{order.order_id}",
                "id": order.id,
                "order_status": order.order_status,
                "payment_reference": order.payment_id,
            }
        if order.status == "failed":
            return {
                "success": True,
                "status": "failed",
                "order_id": f"#{order.order_id}",
                "id": order.id,
                "order_status": order.order_status,
                "payment_reference": order.payment_id,
            }
        if order.status == "pending_payment":
            if txn and str(txn.status or "").lower() in ("success", "succeeded", "successful", "completed", "paid"):
                order = finalize_pending_order(reference or order.payment_id)
                return {
                    "success": True,
                    "status": "paid",
                    "order_id": f"#{order.order_id}",
                    "id": order.id,
                    "order_status": order.order_status,
                    "payment_reference": order.payment_id,
                }
            gw_status = _query_gateway_status(order, reference or order.payment_id)
            if gw_status == "paid":
                order = finalize_pending_order(reference or order.payment_id)
                return {
                    "success": True,
                    "status": "paid",
                    "order_id": f"#{order.order_id}",
                    "id": order.id,
                    "order_status": order.order_status,
                    "payment_reference": order.payment_id,
                }
            if gw_status == "failed":
                order = fail_pending_order(reference or order.payment_id)
                return {
                    "success": True,
                    "status": "failed",
                    "order_id": f"#{order.order_id}",
                    "id": order.id,
                    "order_status": order.order_status,
                    "payment_reference": order.payment_id,
                }
            return {
                "success": True,
                "status": "pending",
                "order_id": f"#{order.order_id}",
                "id": order.id,
                "order_status": order.order_status,
                "payment_reference": order.payment_id,
            }

    if txn:
        t_stat = str(txn.status or "").lower()
        if t_stat in ("success", "succeeded", "completed", "paid"):
            return {"success": True, "status": "paid", "order_id": None, "order_status": "completed", "payment_reference": txn.reference_id}
        if t_stat in ("failed", "cancelled", "expired"):
            return {"success": True, "status": "failed", "order_id": None, "order_status": "failed", "payment_reference": txn.reference_id}

    return {"success": True, "status": "pending", "order_id": None, "order_status": "pending", "payment_reference": reference}
