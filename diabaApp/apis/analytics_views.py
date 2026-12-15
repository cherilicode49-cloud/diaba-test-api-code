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
from django.db.models import Sum, Count, F, Q, ExpressionWrapper
from django.db.models.functions import Cast, TruncMonth, Coalesce, ExtractMonth, Round, TruncDate
from django.db.models.fields import FloatField
from django.contrib.postgres.aggregates import ArrayAgg
from django.db.models import Q, F, Count, Case, Sum, When, IntegerField, Value, OuterRef, Subquery, ExpressionWrapper, CharField, FloatField
from diabaApp.auth_helper import admin_token_required
logger = logging.getLogger(__name__)



BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL


@csrf_exempt
def dashboard_overview(request):
    if request.method == "POST":
        total_vendors = models.VendorDetail.objects.all().count()
        total_orders = models.OrderDetail.objects.all().count()
        confirmed_orders = models.OrderDetail.objects.filter(Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"]), order_status="pending").count()
        total_products = models.ProductDetail.objects.all().count()
        active_customer = models.CustomerDetail.objects.filter(status = "Active").count()
        chat_agents_count = models.ChatAgentDetail.objects.all().count()
        influencers_count = models.InfluencerDetail.objects.all().count()
        warehouses_count = models.WarehouseDetail.objects.all().count()

        res={
            "total_vendors" : total_vendors,
            "total_orders" : total_orders,
            "confirmed_orders" : confirmed_orders,
            "total_products" : total_products,
            "active_customer" : active_customer,
            "chat_agents_count" : chat_agents_count,
            "influencers_count" : influencers_count,
            "warehouses_count" : warehouses_count,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def dashboard_order_status_graph(request):
    if request.method == "POST":

        try:
            json_data = request.body
            stream = io.BytesIO(json_data)
            python_data = JSONParser().parse(stream)
        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            res={
                "message":"Send Me atleast last_record with value None/null in Payload"
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

        last_record = python_data.get('last_record',7)

        if last_record in [None,'','null']:
            last_record = 7

        last_days = datetime.now() - timedelta(days=last_record)

        print("python_data===>",python_data)
        print("last_days===>",last_days)

        order_status_data = (
            models.OrderDetail.objects
            .filter(created_at__gte=last_days)
            .annotate(day=TruncDate('created_at'))
            .values('day')
            .annotate(

                # Raw Counts
                confirmed_count=Count(
                    'id',
                    filter=Q(
                        status="completed",
                        order_status="pending"
                    )
                ),

                pending_count=Count(
                    'id',
                    filter=Q(
                        status="pending",
                        payment_type__in=["cash", "bank transfer"],
                        order_status="pending"
                    )
                ),

                in_progress_count=Count(
                    'id',
                    filter=Q(order_status="In Progress")
                ),

                failed_count=Count(
                    'id',
                    filter=Q(order_status="failed")
                ),

                inquiry_count=Count(
                    'id',
                    filter=Q(order_status="inquiry")
                ),

                completed_count=Count(
                    'id',
                    filter=Q(order_status="Completed")
                ),

                total_orders=Count('id')
            )

            # Percentages
            .annotate(

                confirmed=ExpressionWrapper(
                    (F('confirmed_count') * 100.0) / F('total_orders'),
                    output_field=FloatField()
                ),

                pending=ExpressionWrapper(
                    (F('pending_count') * 100.0) / F('total_orders'),
                    output_field=FloatField()
                ),

                in_progress=ExpressionWrapper(
                    (F('in_progress_count') * 100.0) / F('total_orders'),
                    output_field=FloatField()
                ),

                failed=ExpressionWrapper(
                    (F('failed_count') * 100.0) / F('total_orders'),
                    output_field=FloatField()
                ),

                inquiry=ExpressionWrapper(
                    (F('inquiry_count') * 100.0) / F('total_orders'),
                    output_field=FloatField()
                ),

                completed=ExpressionWrapper(
                    (F('completed_count') * 100.0) / F('total_orders'),
                    output_field=FloatField()
                ),
            )

            .values(
                'day',
                'confirmed',
                'pending',
                'in_progress',
                'failed',
                'inquiry',
                'completed',
                'total_orders'
            )

            .order_by('day')
        )
    
        res={
            "order_status_data":order_status_data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def monthly_dashboard_revenue_graph(request):
    if request.method == "POST":
        try:
            python_data = JSONParser().parse(io.BytesIO(request.body))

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
        revenue_data = (
            models.OrderDetail.objects.filter(
                Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"], ordertransaction__cash_status = "True"),
                created_at__gt = start, 
                created_at__lt = end,
            )
            .annotate(month = ExtractMonth('created_at'))
            .values('month')
            .annotate(total_revenue=Sum('total_price'))
            .order_by('month')
        )
        result = {calendar.month_abbr[i].upper(): 0 for i in range(1, 13)}
        
        for item in revenue_data:
            month_abbr = calendar.month_abbr[item['month']].upper()
            result[month_abbr] = item['total_revenue'] or 0
        
        res = {
            "year": year,
            "revenue_data": result,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def dashboard_platform_module_count(request):
    if request.method == "POST":
        modules_list = []

        agent_count = models.ChatAgentDetail.objects.filter(status="Active").count()
        currency_converter_count = models.CurrencyConverter.objects.count() + 1
        total_bank_details_count = models.CountryWiseBankDetail.objects.count()
        category_count = models.CategoryDetail.objects.filter(status="Active").count()
        subcategory_count = models.SubCategoryDetail.objects.filter(status="Active").count()
        super_subcategory_count = models.SuperSubCategoryDetail.objects.filter(status="Active").count()
        vendor_count = models.VendorDetail.objects.filter(status="Active").count()
        cargo_count = models.CargoDetail.objects.filter(status="Active").count()
        chat_room_count = models.ChatRoom.objects.filter(status="Active").count()

        
        modules_list.extend([
            {
                "module_name":"Chat Agent",
                "count":agent_count
            },
            {
                "module_name":"Currency Converter",
                "count":currency_converter_count
            },
            {
                "module_name":"Total Bank Details",
                "count":total_bank_details_count
            },
            {
                "module_name":"Category",
                "count":category_count
            },
            {
                "module_name":"Subcategory",
                "count":subcategory_count
            },
            {
                "module_name":"Super Subcategory",
                "count":super_subcategory_count
            },
            {
                "module_name":"Vendor",
                "count":vendor_count
            },
            {
                "module_name":"Cargo",
                "count":cargo_count
            },
            {
                "module_name":"Chat Room",
                "count":chat_room_count
            },
        ])

        res={
            "modules_list":modules_list
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def dashboard_currencry_exchange_rate_base(request):
    if request.method == "POST":
        try:
            python_data = JSONParser().parse(io.BytesIO(request.body))

        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            res={
                "message":"Send Me atleast base_currency with value None/null in Payload"
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)
        
        base_currency = python_data.get('base_currency')
        if base_currency in [None,'','null']:
            base_currency = 'XOF'

        all_currency = models.CurrencyConverter.objects.all().exclude(currency_code=base_currency).values('currency_code', 'system_rate')

        get_base_rate = 0
        try:
            get_base_rate = models.CurrencyConverter.objects.filter(currency_code=base_currency).values_list('system_rate', flat=True).first()
        except Exception as e:
            logger.exception("Unhandled exception: %s", e)
            res={
                "message":"Base currency not found"
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

        for currency in all_currency:
            currency['system_rate'] = round(currency['system_rate'] / get_base_rate if currency['system_rate'] else 0, 2)

        res={
            "base_currency":base_currency,
            "all_currency":all_currency,
            "get_base_rate":get_base_rate,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
@admin_token_required
def app_admin_counts(request):
    if request.method == "POST":
        total_vendors = models.VendorDetail.objects.all().count()
        total_orders = models.OrderDetail.objects.all().count()
        total_customer = models.CustomerDetail.objects.all().count()
        
        res={
            "total_vendors":total_vendors,
            "total_orders":total_orders,
            "total_customer":total_customer,
            "total_revenue":0,
        }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=200)

        
@csrf_exempt
def product_analytics_count(request):
    if request.method == "POST":
        active_products = models.ProductDetail.objects.filter(status = 'Active').count()
        inactive_products = models.ProductDetail.objects.filter(status = 'Inactive').count()
        total_products = models.ProductDetail.objects.all().count()
        check_total_products = active_products + inactive_products

        total_product_inquiries = models.ProductInquiry.objects.all().count()
        pending_inquiries = models.ProductInquiry.objects.filter(status = 'Pending').count()

        res={
            'active_products':active_products,
            'inactive_products':inactive_products,
            'total_products':total_products,
            'check_total_products':check_total_products,
            'total_product_inquiries':total_product_inquiries,
            'pending_inquiries':pending_inquiries,
        }
        return HttpResponse(JSONRenderer().render(res), content_type="application/json", status=200)

    
@csrf_exempt
def product_monthly_addition_graph(request):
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

        product_qs = models.ProductDetail.objects.filter(
            created_at__gt = start, 
            created_at__lt = end
        )
        monthly_data = (
            product_qs.annotate(month = ExtractMonth('created_at')).values('month').annotate(count=Count('id')).order_by('month')
        )
        total_product_count = product_qs.count()

        result = {calendar.month_abbr[i].upper(): 0 for i in range(1, 13)}

        result.update({
            calendar.month_abbr[item['month']].upper(): item['count']
            for item in monthly_data
        })

        res = {
            "year": year,
            "data": result,
            "total_product_count":total_product_count
        }

        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def product_category_based_analysis(request):
    if request.method == "POST":
        total_products = models.ProductDetail.objects.count()
        category_data = (
            models.ProductDetail.objects
            .values(
                category_name=F('category__category')
            )
            .annotate(
                total_product=Count('id')
            )
            .annotate(
                percentage=Cast(
                    (F('total_product') * 100.0) / total_products,
                    output_field=FloatField()
                )
            ).order_by('-total_product')
        )

        res={
            "category_data":category_data,
            "total_products":total_products
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def product_top_selling_variants(request):
    if request.method == "POST":
        top_variants = (
            models.ProductOrderDetail.objects.values(
                variantId=F('variant__id'),
                product_name=F('variant__product__product_name'),
                orderId=F('order__order_id'),
            )
            .annotate(
                total_sold=Sum('quantity')
            )
            .order_by('-total_sold')[:10]
        )
        res={
            "top_variants":top_variants
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def product_top_add_to_cart_analysis(request):
    if request.method == "POST":
        top_carted_products = (
            models.CartDetail.objects.values(
                product_name=F('product__product_name'),
                productId=F('product__id'),
            )
            .annotate(
                total_carted=Count('id')
            )
            .order_by('-total_carted')[:10]
        )
        res={
            "top_carted_products":top_carted_products
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def product_wishlist_analysis(request):
    if request.method == "POST":
        top_wishlisted_products = (
            models.WishlistDetail.objects.values(
                product_name=F('product__product_name'),
                productId=F('product__id'),
            )
            .annotate(
                total_wishlisted=Count('id')
            )
            .order_by('-total_wishlisted')[:10]
        )
        res={
            "top_wishlisted_products":top_wishlisted_products
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
    

@csrf_exempt
def product_recent_inquiry_list_analysis(request):
    if request.method == "POST":
        recent_inquired_products = (
            models.ProductInquiry.objects.values(
                'id',
                'status',
                'created_at',
                'product_name',
                customer_name=F('customer__name'),
            ).order_by('-created_at')[:10])

        res={
            "recent_inquired_products":recent_inquired_products
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def order_status_analytics_count(request): 
    if request.method == "POST":
        order_qs = models.OrderDetail.objects
        
        confirmed_orders = order_qs.filter(Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"]), order_status="pending").count()
        in_progress_orders = order_qs.filter(order_status = "In Progress").count()
        completed_orders = order_qs.filter(order_status = "Completed").count()
        failed_orders = order_qs.filter(order_status = "failed").count()
        inquiry_orders = order_qs.filter(order_status = "inquiry").count()

        res={
            "confirmed_orders":confirmed_orders,
            "in_progress_orders":in_progress_orders,
            "completed_orders":completed_orders,
            "failed_orders":failed_orders,
            "inquiry_orders":inquiry_orders,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def order_monthly_analysis(request):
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
        
        if python_data.get('year') in [None,'','null']:
            year = datetime.now().year
        else:
            year = int(python_data.get('year'))

        start = datetime(year, 1, 1)
        end = datetime(year+1, 1, 1)

        order_qs = models.OrderDetail.objects.filter(
            Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"]),
            created_at__gt = start, 
            created_at__lt = end,
        )

        total_revenue = (
            order_qs.aggregate(
                total_revenue=Sum('total_price')
            )['total_revenue'] or 0
        )
        total_order_count = order_qs.count()

        avearage_order_value = total_revenue / total_order_count if total_order_count > 0 else 0

        monthly_data = (
            order_qs.annotate(month = ExtractMonth('created_at')).values('month').annotate(count=Count('id')).order_by('month')
        )

        result = {calendar.month_abbr[i].upper(): 0 for i in range(1, 13)}
        for item in monthly_data:
            month_abbr = calendar.month_abbr[item['month']].upper()
            result[month_abbr] = item['count']
            
        res = {
            "year": year,
            "data": result,
            "total_order_count":total_order_count,
            "total_revenue":total_revenue,
            "avearage_order_value":avearage_order_value,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def top_orders_analysis(request):
    if request.method == "POST":
        top_orders = (
            models.OrderDetail.objects.filter(Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"])).values(
                'order_id',
                'total_price',
                'created_at',
                customer_name = F('customer__name'),
            ).order_by('-total_price')[:10]
        )
        res={
            "top_orders":top_orders
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def order_source_and_ship_by(request):
    if request.method == "POST":
        order_qs = models.OrderDetail.objects.filter(Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"]))

        total_order = order_qs.count()

        source_data =(
            order_qs.values(
                'order_from',
        ).annotate(
            ratio=Round(
                (Count('id') * 100.0) / total_order,
                precision=2
            )
        )
        )

        res={
            "source_data":source_data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def top_order_category_based_analysis(request):
    if request.method == "POST":
        top_categories = (
            models.ProductOrderDetail.objects.filter(Q(order__status = "completed")|Q(order__status = "pending", order__payment_type__in = ["cash","bank transfer"])).values(
                category_name=F('product__category__category'),
                category_name_french=F('product__category__category_french'),
            ).annotate(
                total_order=Count('order',distinct=True)
            ).order_by('-total_order')[:10]
        )
        res={
            "top_categories":top_categories
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def order_recent_list_analysis(request):
    if request.method == "POST":
        recent_orders = (
            models.OrderDetail.objects
            .filter(
                Q(status="completed") |
                Q(status="pending", payment_type__in=["cash", "bank transfer"])
            )
            .annotate(
                customer_name=F('customer__name'),

                ship_by=ArrayAgg(
                    'productorderdetail__shipping_via',
                    distinct=True
                )
            )
            .values(
                'order_id',
                'total_price',
                'created_at',
                'status',
                'order_status',
                'customer_name',
                'ship_by',
            )
            .order_by('-created_at')[:10]
        )

        res={
            "recent_orders":recent_orders
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


@csrf_exempt
def customer_analytics_count(request):
    if request.method == "POST":

        all_customers = models.CustomerDetail.objects.all()
        total_customers = all_customers.count()
        new_last_thirty_days = all_customers.filter(created_at_datetime__gt = datetime.now()-timedelta(days=30)).count()
        customer_used_promocode = models.OrderDetail.objects.filter(promocode__isnull=False).distinct('customer').count()

        res={
            "total_customers": total_customers,
            "new_last_thirty_days": new_last_thirty_days,
            "customer_used_promocode": customer_used_promocode
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def monthly_customer_analysis(request):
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
        
        if python_data.get('year') in [None,'','null']:
            year = datetime.now().year
        else:
            year = int(python_data.get('year'))

        start = datetime(year, 1, 1)
        end = datetime(year+1, 1, 1)

        customer_qs = models.CustomerDetail.objects.filter(
            created_at_datetime__gt = start, 
            created_at_datetime__lt = end,
        )

        total_customer_qs_count = customer_qs.count()

        monthly_data = (
            customer_qs.annotate(month = ExtractMonth('created_at_datetime')).values('month').annotate(count=Count('id')).order_by('month')
        )

        result = {calendar.month_abbr[i].upper(): 0 for i in range(1, 13)}
        for item in monthly_data:
            month_abbr = calendar.month_abbr[item['month']].upper()
            result[month_abbr] = item['count']
            
        res = {
            "year": year,
            "data": result,
            "total_customer_qs_count":total_customer_qs_count,
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def customer_by_country_analysis(request):
    if request.method == "POST":
        country_data = (
            models.CustomerDetail.objects
            .exclude(
                country__isnull=True
            )
            .exclude(
                country__in=["", "null"]
            )
            .values('country')
            .annotate(
                count=Count('id')
            )
            .order_by('-count')
        )
        res={
            "country_data":country_data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def customer_top_spenders_analysis(request):
    if request.method == "POST":
        top_spenders = (
            models.OrderDetail.objects.filter(Q(status = "completed")|Q(status = "pending", payment_type__in = ["cash","bank transfer"])).values(
                customer_name=F('customer__name'),
                customerId=F('customer__id'),
            ).annotate(
                total_spent=Sum('total_price')
            ).order_by('-total_spent')[:10]
        )
        res={
            "top_spenders":top_spenders
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def customer_order_frequency_distribution_analysis(request):
    if request.method == "POST":
        order_qs = models.OrderDetail.objects.filter(
            Q(status="completed") |
            Q(status="pending", payment_type__in=["cash", "bank transfer"])
        )

      
        customer_orders = (
            order_qs
            .values('customer_id')
            .annotate(
                total_orders=Count('id')
            )
        )


        total_customers = customer_orders.count()

        frequency_rate = (
            customer_orders
            .annotate(
                frequency_rate=Case(
                    When(total_orders=1, then=Value('1 order')),
                    When(total_orders__gte=2, total_orders__lte=5, then=Value('2-5 orders')),
                    When(total_orders__gte=6, total_orders__lte=10, then=Value('6-10 orders')),
                    When(total_orders__gt=10, then=Value('10+ orders')),
                    output_field=CharField()
                )
            )
            .values('frequency_rate')
            .annotate(
                customer_count=Count('customer_id')
            )
            .annotate(
                percentage=Round(
                    (F('customer_count') * 100.0) / total_customers,
                    precision=2
                )
)
            .order_by('frequency_rate')
        )
        res={
            "frequency_rate":frequency_rate
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

@csrf_exempt
def customer_recent_registered_list_analysis(request):
    if request.method == "POST":
        recent_customers = (
            models.CustomerDetail.objects
            .annotate(
                total_orders=Count(
                    'orderdetail',
                    filter=(
                        Q(orderdetail__status="completed") |
                        Q(
                            orderdetail__status="pending",
                            orderdetail__payment_type__in=[
                                "cash",
                                "bank transfer"
                            ]
                        )
                    ),
                    distinct=True
                ),

                total_spent=Coalesce(
                    Sum(
                        'orderdetail__total_price',
                        filter=(
                            Q(orderdetail__status="completed") |
                            Q(
                                orderdetail__status="pending",
                                orderdetail__payment_type__in=[
                                    "cash",
                                    "bank transfer"
                                ]
                            )
                        )
                    ),
                    0
                ),

                promo_used=ArrayAgg(
                    'orderdetail__promocode__promocode',
                    distinct=True,
                    filter=Q(
                        orderdetail__promocode__promocode__isnull=False
                    )
                ),
            )
            .values(
                'id',
                'name',
                'email',
                'created_at_datetime',
                'country',
                'total_orders',
                'total_spent',
                'promo_used',
                'status',
            )
            .order_by('-created_at_datetime')
        )

        res = {
            "recent_customers": list(recent_customers)
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


# ==============================================================================
# ADMIN ANALYTICS DASHBOARD APIS (JWT Admin Authenticated)
# ==============================================================================

def _parse_analytics_period(request):
    """Extract period ('24h', '7d', 'month', 'year') from JSON body, POST, or GET."""
    period = '7d'
    if request.method == 'POST' and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict) and parsed.get('period'):
                period = str(parsed['period']).strip().lower()
        except Exception:
            pass
    elif request.GET.get('period'):
        period = str(request.GET.get('period')).strip().lower()
    if period not in ('24h', '7d', 'month', 'year'):
        period = '7d'
    return period


def _calc_growth_pct(current_val, previous_val):
    """Format period-over-period percentage growth string like '+24.8%'."""
    if not previous_val:
        return '+100.0%' if current_val > 0 else '+0.0%'
    pct = ((current_val - previous_val) / float(previous_val)) * 100.0
    sign = '+' if pct >= 0 else ''
    return f"{sign}{round(pct, 1)}%"


def _safe_float(val):
    try:
        return float(str(val).replace(',', '').strip())
    except (ValueError, TypeError):
        return 0.0


def _humanize_time_ago(dt, now):
    """Convert a datetime into a concise relative string like '11 mins ago'."""
    if not dt:
        return ""
    if dt.tzinfo is not None and now.tzinfo is None:
        dt = dt.replace(tzinfo=None)
    elif dt.tzinfo is None and now.tzinfo is not None:
        now = now.replace(tzinfo=None)
    diff_sec = max(int((now - dt).total_seconds()), 0)
    if diff_sec < 60:
        return f"{diff_sec} secs ago"
    mins = diff_sec // 60
    if mins < 60:
        return f"{mins} min{'s' if mins != 1 else ''} ago"
    hours = mins // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    return f"{days} day{'s' if days != 1 else ''} ago"


def _build_period_buckets(period, now):
    """Return (start_dt, ordered_labels, bucket_mapper) for 24h / 7d / month / year."""
    if period == '24h':
        start_dt = now - timedelta(hours=24)
        labels = ["00:00", "04:00", "08:00", "12:00", "16:00", "20:00"]
        def mapper(dt):
            return f"{(dt.hour // 4) * 4:02d}:00"
        return start_dt, labels, mapper

    if period == 'month':
        start_dt = now - timedelta(days=28)
        labels = ["Week 1", "Week 2", "Week 3", "Week 4"]
        def mapper(dt):
            days_ago = max((now.date() - dt.date()).days, 0)
            week_idx = min(3 - (days_ago // 7), 3)
            return f"Week {max(week_idx + 1, 1)}"
        return start_dt, labels, mapper

    if period == 'year':
        start_dt = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        labels = [calendar.month_abbr[m] for m in range(1, 13)]
        def mapper(dt):
            return calendar.month_abbr[dt.month]
        return start_dt, labels, mapper

    # Default '7d'
    start_dt = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
    labels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    def mapper(dt):
        return labels[dt.weekday()]
    return start_dt, labels, mapper


def _parse_vendor_dt(v):
    """Resolve VendorDetail creation datetime from created_at_datetime or created_at string."""
    if v.created_at_datetime:
        return v.created_at_datetime
    if v.created_at:
        for fmt in ('%Y-%m-%d, %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
            try:
                return datetime.strptime(str(v.created_at).strip()[:19], fmt)
            except Exception:
                continue
    return None


@csrf_exempt
@admin_token_required
def admin_dashboard_stats(request):
    """
    GET /api/admin/dashboard/stats/
    Powers the 5 top KPI stat cards on the admin analytics dashboard.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    from django.utils import timezone as dj_tz
    now = dj_tz.now()
    d30 = now - timedelta(days=30)
    d60 = now - timedelta(days=60)

    # 1. Revenue & YiwuGo vs Manual share
    valid_orders = models.OrderDetail.objects.filter(is_deleted=False).exclude(
        Q(order_status__iexact='failed') | Q(status='pending_payment')
    )
    rev_agg = valid_orders.aggregate(
        total_rev=Coalesce(Sum('total_price'), Value(0)),
        rev_curr_30=Coalesce(Sum('total_price', filter=Q(created_at__gte=d30)), Value(0)),
        rev_prev_30=Coalesce(Sum('total_price', filter=Q(created_at__gte=d60, created_at__lt=d30)), Value(0)),
    )
    total_revenue_val = int(rev_agg['total_rev'] or 0)
    rev_growth = _calc_growth_pct(rev_agg['rev_curr_30'] or 0, rev_agg['rev_prev_30'] or 0)

    # YiwuGo vs Manual+Bulk revenue share from ProductOrderDetail
    yiwu_prod_q = (
        Q(product__product_added_from__iexact='yuwi_go')
        | Q(product__product_added_from__iexact='yiwu_go')
        | Q(product__status__iexact='yuwi_go')
        | Q(product__status__iexact='yiwu_go')
    )
    yiwu_rev = 0.0
    manual_rev = 0.0
    for row in models.ProductOrderDetail.objects.filter(order__is_deleted=False).exclude(
        order__order_status__iexact='failed'
    ).values(
        'total_price',
        'product__product_added_from',
        'product__status',
    ):
        amt = _safe_float(row['total_price'])
        src = str(row['product__product_added_from'] or '').lower()
        st = str(row['product__status'] or '').lower()
        if src in ('yuwi_go', 'yiwu_go') or st in ('yuwi_go', 'yiwu_go'):
            yiwu_rev += amt
        else:
            manual_rev += amt
    split_total = yiwu_rev + manual_rev
    yiwugo_share = round((yiwu_rev / split_total) * 100) if split_total > 0 else 0
    manual_share = (100 - yiwugo_share) if split_total > 0 else 0

    # 2. Products
    prod_agg = models.ProductDetail.objects.filter(is_deleted=False).aggregate(
        total=Count('id'),
        yiwugo=Count('id', filter=Q(product_added_from__iexact='yuwi_go') | Q(product_added_from__iexact='yiwu_go') | Q(status__iexact='yuwi_go') | Q(status__iexact='yiwu_go')),
        bulk=Count('id', filter=Q(status__iexact='bulk') | Q(product_added_from__iexact='bulk')),
    )
    p_total = prod_agg['total'] or 0
    p_yiwugo = prod_agg['yiwugo'] or 0
    p_bulk = prod_agg['bulk'] or 0
    p_manual = max(p_total - p_yiwugo - p_bulk, 0)

    # 3. Vendors
    vend_agg = models.VendorDetail.objects.aggregate(
        total=Count('id'),
        verified=Count('id', filter=Q(is_verify__iexact='approved') | Q(is_verify__iexact='verified')),
        pending=Count('id', filter=Q(is_verify__iexact='pending')),
        curr_30=Count('id', filter=Q(created_at_datetime__gte=d30)),
        prev_30=Count('id', filter=Q(created_at_datetime__gte=d60, created_at_datetime__lt=d30)),
    )
    vend_growth = _calc_growth_pct(vend_agg['curr_30'] or 0, vend_agg['prev_30'] or 0)

    # 4. Customers
    cust_agg = models.CustomerDetail.objects.filter(is_deleted=False).aggregate(
        total=Count('id'),
        curr_30=Count('id', filter=Q(created_at_datetime__gte=d30)),
        prev_30=Count('id', filter=Q(created_at_datetime__gte=d60, created_at_datetime__lt=d30)),
    )
    active_cust_30d = models.CustomerDetail.objects.filter(
        is_deleted=False
    ).filter(
        Q(created_at_datetime__gte=d30)
        | Q(orderdetail__created_at__gte=d30, orderdetail__is_deleted=False)
        | Q(user_activities__created_at__gte=d30)
    ).distinct().count()
    cust_growth = _calc_growth_pct(cust_agg['curr_30'] or 0, cust_agg['prev_30'] or 0)

    # 5. Orders
    ord_agg = models.OrderDetail.objects.filter(is_deleted=False).exclude(status='pending_payment').aggregate(
        total=Count('id'),
        completed=Count('id', filter=Q(order_status__iexact='Completed')),
        pending=Count('id', filter=Q(order_status__iexact='pending')),
        in_progress=Count('id', filter=Q(order_status__iexact='In Progress')),
    )

    res = {
        "total_revenue": {
            "value": total_revenue_val,
            "currency": "XOF",
            "growth": rev_growth,
            "yiwugo_share": yiwugo_share,
            "manual_share": manual_share,
        },
        "total_products": {
            "total": p_total,
            "manual": p_manual,
            "bulk": p_bulk,
            "yiwugo": p_yiwugo,
        },
        "total_vendors": {
            "total": vend_agg['total'] or 0,
            "verified": vend_agg['verified'] or 0,
            "pending": vend_agg['pending'] or 0,
            "growth": vend_growth,
        },
        "total_customers": {
            "total": cust_agg['total'] or 0,
            "active_30d": active_cust_30d,
            "growth": cust_growth,
        },
        "total_orders": {
            "total": ord_agg['total'] or 0,
            "completed": ord_agg['completed'] or 0,
            "pending": ord_agg['pending'] or 0,
            "in_progress": ord_agg['in_progress'] or 0,
        },
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


@csrf_exempt
@admin_token_required
def admin_dashboard_products_graph(request):
    """
    POST /api/admin/dashboard/products-graph/
    Request: { "period": "24h" | "7d" | "month" | "year" }
    Response: [{ "label": "Mon", "yiwugo": 95, "manual_bulk": 62 }, ...]
    """
    if request.method not in ('POST', 'GET'):
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    from django.utils import timezone as dj_tz
    now = dj_tz.now()
    period = _parse_analytics_period(request)
    start_dt, labels, mapper = _build_period_buckets(period, now)

    buckets = {lbl: {"label": lbl, "yiwugo": 0, "manual_bulk": 0} for lbl in labels}
    rows = models.ProductDetail.objects.filter(
        is_deleted=False, created_at__gte=start_dt
    ).values('created_at', 'product_added_from', 'status')

    for r in rows:
        dt = r['created_at']
        if not dt:
            continue
        lbl = mapper(dt)
        if lbl not in buckets:
            continue
        src = str(r['product_added_from'] or '').lower()
        st = str(r['status'] or '').lower()
        if src in ('yuwi_go', 'yiwu_go') or st in ('yuwi_go', 'yiwu_go'):
            buckets[lbl]["yiwugo"] += 1
        else:
            buckets[lbl]["manual_bulk"] += 1

    return HttpResponse(JSONRenderer().render([buckets[lbl] for lbl in labels]), content_type='application/json', status=200)


@csrf_exempt
@admin_token_required
def admin_dashboard_orders_graph(request):
    """
    POST /api/admin/dashboard/orders-graph/
    Request: { "period": "24h" | "7d" | "month" | "year" }
    Response: [{ "label": "Mon", "orders": 240, "revenue": 1120000 }, ...]
    """
    if request.method not in ('POST', 'GET'):
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    from django.utils import timezone as dj_tz
    now = dj_tz.now()
    period = _parse_analytics_period(request)
    start_dt, labels, mapper = _build_period_buckets(period, now)

    buckets = {lbl: {"label": lbl, "orders": 0, "revenue": 0} for lbl in labels}
    rows = models.OrderDetail.objects.filter(
        is_deleted=False, created_at__gte=start_dt
    ).exclude(status='pending_payment').values('created_at', 'total_price', 'order_status')

    for r in rows:
        dt = r['created_at']
        if not dt:
            continue
        lbl = mapper(dt)
        if lbl not in buckets:
            continue
        buckets[lbl]["orders"] += 1
        if str(r['order_status'] or '').lower() != 'failed':
            buckets[lbl]["revenue"] += int(r['total_price'] or 0)

    return HttpResponse(JSONRenderer().render([buckets[lbl] for lbl in labels]), content_type='application/json', status=200)


@csrf_exempt
@admin_token_required
def admin_dashboard_customers_graph(request):
    """
    POST /api/admin/dashboard/customers-graph/
    Request: { "period": "24h" | "7d" | "month" | "year" }
    Response: [{ "label": "Mon", "customers": 48 }, ...]
    """
    if request.method not in ('POST', 'GET'):
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    from django.utils import timezone as dj_tz
    now = dj_tz.now()
    period = _parse_analytics_period(request)
    start_dt, labels, mapper = _build_period_buckets(period, now)

    buckets = {lbl: {"label": lbl, "customers": 0} for lbl in labels}
    rows = models.CustomerDetail.objects.filter(
        is_deleted=False, created_at_datetime__gte=start_dt
    ).values('created_at_datetime')

    for r in rows:
        dt = r['created_at_datetime']
        if not dt:
            continue
        lbl = mapper(dt)
        if lbl in buckets:
            buckets[lbl]["customers"] += 1

    return HttpResponse(JSONRenderer().render([buckets[lbl] for lbl in labels]), content_type='application/json', status=200)


@csrf_exempt
@admin_token_required
def admin_dashboard_vendors_graph(request):
    """
    POST /api/admin/dashboard/vendors-graph/
    Request: { "period": "24h" | "7d" | "month" | "year" }
    Response: [{ "label": "Mon", "new_vendors": 8, "active_vendors": 112 }, ...]
    """
    if request.method not in ('POST', 'GET'):
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    from django.utils import timezone as dj_tz
    now = dj_tz.now()
    period = _parse_analytics_period(request)
    start_dt, labels, mapper = _build_period_buckets(period, now)

    buckets = {lbl: {"label": lbl, "new_vendors": 0, "active_vendors": 0} for lbl in labels}
    start_naive = start_dt.replace(tzinfo=None)

    for v in models.VendorDetail.objects.all():
        dt = _parse_vendor_dt(v)
        if dt:
            dt_cmp = dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
            if dt_cmp >= start_naive:
                lbl = mapper(dt_cmp)
                if lbl in buckets:
                    buckets[lbl]["new_vendors"] += 1

        if str(v.status or '').lower() == 'active' and v.lastLoginDate:
            login_dt = None
            for fmt in ('%Y-%m-%d, %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
                try:
                    login_dt = datetime.strptime(str(v.lastLoginDate).strip()[:19], fmt)
                    break
                except Exception:
                    continue
            if login_dt and login_dt >= start_naive:
                lbl = mapper(login_dt)
                if lbl in buckets:
                    buckets[lbl]["active_vendors"] += 1

    return HttpResponse(JSONRenderer().render([buckets[lbl] for lbl in labels]), content_type='application/json', status=200)


@csrf_exempt
@admin_token_required
def admin_dashboard_overview_lists(request):
    """
    GET /api/admin/dashboard/overview-lists/
    Powers Row 3 (Top 7 Vendors, Sales Ratio Donut, Order Status Breakdown)
    and Row 4 (Top 5 Categories, Last 5 Orders, Last 5 Chat Issues).
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(JSONRenderer().render({'status': False, 'message': 'Method not allowed'}), content_type='application/json', status=405)

    from collections import defaultdict
    from django.utils import timezone as dj_tz
    now = dj_tz.now()

    # 1. Top 7 Vendors (aggregated from VendorOrderDetail + ProductDetail counts)
    prod_counts = dict(
        models.ProductDetail.objects.filter(is_deleted=False, vendor__isnull=False)
        .values('vendor_id')
        .annotate(c=Count('id'))
        .values_list('vendor_id', 'c')
    )
    vendor_stats = defaultdict(lambda: {"orders": set(), "revenue": 0.0})
    total_vendor_rev = 0.0
    for vo in models.VendorOrderDetail.objects.filter(
        vendor__isnull=False, order__is_deleted=False
    ).exclude(order__order_status__iexact='failed').values(
        'vendor_id', 'order_id', 'variant__total_price', 'variant__total_vendor_price'
    ):
        vid = vo['vendor_id']
        amt = _safe_float(vo['variant__total_price']) or _safe_float(vo['variant__total_vendor_price'])
        if vo['order_id']:
            vendor_stats[vid]["orders"].add(vo['order_id'])
        vendor_stats[vid]["revenue"] += amt
        total_vendor_rev += amt

    sorted_vids = sorted(vendor_stats.keys(), key=lambda vid: vendor_stats[vid]["revenue"], reverse=True)[:7]
    vendor_objs = {v.id: v for v in models.VendorDetail.objects.filter(id__in=sorted_vids)}
    top_vendors = []
    for idx, vid in enumerate(sorted_vids, start=1):
        v = vendor_objs.get(vid)
        rev = vendor_stats[vid]["revenue"]
        loc_parts = [p for p in [getattr(v, 'city', None), getattr(v, 'country', None)] if p]
        top_vendors.append({
            "rank": idx,
            "name": (v.company_name or v.vendor_name or f"Vendor #{vid}") if v else f"Vendor #{vid}",
            "location": ", ".join(loc_parts) if loc_parts else "N/A",
            "products": prod_counts.get(vid, 0),
            "orders": len(vendor_stats[vid]["orders"]),
            "revenue": round(rev),
            "share": round((rev / total_vendor_rev) * 100, 1) if total_vendor_rev > 0 else 0.0,
        })

    # 2. Sales Ratio Donut & Top 5 Categories (single pass over ProductOrderDetail)
    yiwu_amt = 0.0
    manual_amt = 0.0
    yiwu_orders = set()
    manual_orders = set()
    cat_stats = defaultdict(lambda: {"orders": set(), "revenue": 0.0})
    total_cat_rev = 0.0

    for item in models.ProductOrderDetail.objects.filter(
        order__is_deleted=False
    ).exclude(order__order_status__iexact='failed').values(
        'order_id',
        'total_price',
        'product__product_added_from',
        'product__status',
        'product__category__category',
    ):
        amt = _safe_float(item['total_price'])
        src = str(item['product__product_added_from'] or '').lower()
        st = str(item['product__status'] or '').lower()
        if src in ('yuwi_go', 'yiwu_go') or st in ('yuwi_go', 'yiwu_go'):
            yiwu_amt += amt
            if item['order_id']:
                yiwu_orders.add(item['order_id'])
        else:
            manual_amt += amt
            if item['order_id']:
                manual_orders.add(item['order_id'])

        cat_name = item['product__category__category'] or 'Uncategorized'
        if item['order_id']:
            cat_stats[cat_name]["orders"].add(item['order_id'])
        cat_stats[cat_name]["revenue"] += amt
        total_cat_rev += amt

    sales_total = yiwu_amt + manual_amt
    yiwu_pct = round((yiwu_amt / sales_total) * 100) if sales_total > 0 else 0
    manual_pct = (100 - yiwu_pct) if sales_total > 0 else 0
    sales_ratio = [
        {"name": "YiwuGo Products", "value": yiwu_pct, "amount": round(yiwu_amt), "orders": len(yiwu_orders)},
        {"name": "Manual + Bulk Products", "value": manual_pct, "amount": round(manual_amt), "orders": len(manual_orders)},
    ]

    sorted_cats = sorted(cat_stats.items(), key=lambda kv: kv[1]["revenue"], reverse=True)[:5]
    top_categories = [
        {
            "name": cname,
            "orders": len(cdata["orders"]),
            "revenue": round(cdata["revenue"]),
            "share": round((cdata["revenue"] / total_cat_rev) * 100) if total_cat_rev > 0 else 0,
        }
        for cname, cdata in sorted_cats
    ]

    # 3. Order Status Breakdown
    ord_qs = models.OrderDetail.objects.filter(is_deleted=False).exclude(status='pending_payment')
    status_agg = ord_qs.aggregate(
        total=Count('id'),
        completed=Count('id', filter=Q(order_status__iexact='Completed')),
        in_progress=Count('id', filter=Q(order_status__iexact='In Progress')),
        confirmed=Count('id', filter=(Q(status__iexact='completed') | Q(status__iexact='pending', payment_type__in=['cash', 'bank transfer'])) & Q(order_status__iexact='pending')),
        pending=Count('id', filter=Q(order_status__iexact='pending')),
        failed=Count('id', filter=Q(order_status__iexact='failed')),
    )
    total_ord = status_agg['total'] or 0
    raw_statuses = [
        ("Completed", status_agg['completed'] or 0),
        ("In Progress", status_agg['in_progress'] or 0),
        ("Confirmed", status_agg['confirmed'] or 0),
        ("Pending", max((status_agg['pending'] or 0) - (status_agg['confirmed'] or 0), 0)),
        ("Failed", status_agg['failed'] or 0),
    ]
    order_status_breakdown = [
        {
            "label": lbl,
            "count": cnt,
            "percentage": round((cnt / total_ord) * 100) if total_ord > 0 else 0,
        }
        for lbl, cnt in raw_statuses
    ]

    # 4. Last 5 Orders
    last_orders = []
    for o in ord_qs.select_related('customer').order_by('-id')[:5]:
        cust_name = (o.customer.name or o.customer.mobileNumber) if o.customer else "Guest"
        last_orders.append({
            "order_id": f"#{o.order_id}" if o.order_id and not str(o.order_id).startswith('#') else (o.order_id or f"#ORD-{o.id}"),
            "customer": cust_name or "Customer",
            "amount": int(o.total_price or 0),
            "currency": o.currency or "XOF",
            "status": o.order_status or o.status or "Pending",
            "time": _humanize_time_ago(o.created_at, now),
        })

    # 5. Last 5 Chat Issues
    recent_rooms = list(
        models.ChatRoom.objects.select_related('user', 'chat_agent').order_by('-updated_at', '-id')[:5]
    )
    room_ids = [r.id for r in recent_rooms]
    latest_msg_by_room = {}
    if room_ids:
        for msg in models.ChatConversion.objects.filter(
            room_id__in=room_ids, is_deleted=False
        ).order_by('room_id', '-id'):
            if msg.room_id not in latest_msg_by_room:
                latest_msg_by_room[msg.room_id] = msg.message or msg.message_french or ""

    last_chat_issues = []
    for r in recent_rooms:
        is_closed = str(r.is_resolved or '').strip().lower() in ('true', '1', 'yes', 'closed', 'resolved') or str(r.status or '').strip().lower() == 'closed'
        cust_name = (r.user.name or r.user.mobileNumber) if r.user else "Customer"
        agent_name = r.chat_agent.name if r.chat_agent else "Unassigned"
        issue_text = r.note or latest_msg_by_room.get(r.id) or "Customer inquiry"
        last_chat_issues.append({
            "id": r.id,
            "customer": cust_name or "Customer",
            "issue": issue_text[:120],
            "agent": agent_name or "Unassigned",
            "status": "Closed" if is_closed else "Open",
        })

    res = {
        "top_vendors": top_vendors,
        "sales_ratio": sales_ratio,
        "order_status_breakdown": order_status_breakdown,
        "top_categories": top_categories,
        "last_orders": last_orders,
        "last_chat_issues": last_chat_issues,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)
