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
from django.db.models import Sum, Count, F, Q, OuterRef, Exists
import json
from django.http import JsonResponse
from django.db.models import Max, Min
from django.db.models.functions import Cast, TruncMonth, Coalesce, ExtractMonth, Round, TruncDate

import  requests
from diabaApp.serializer import CategoryDetailSerializer, SubCategoryListSerializer, SubCategoryDetailSerializer, SuperSubCategoryDetailSerializer, \
    ProductTypeSerializer, ProductPackagingBySerializer



@csrf_exempt
def category_create(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})

    category = python_data.get('category')
    category_french = python_data.get('category_french')
    image = python_data.get('image', None)
    check_category = models.CategoryDetail.objects.filter(category = category).count()
    if check_category == 0:
        category_create = models.CategoryDetail.objects.create(
            category = category,
            category_french = category_french,
            image = image,
            status = 'Active'
            ).save()
        res = {
            'message':'Category create successfully.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    else:
        res = {
            'message':'Category already registerd.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def category_update(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})

    id = python_data.get('id')
    category = python_data.get('category')
    category_french = python_data.get('category_french')
    image = python_data.get('image', None)
    status = python_data.get('status', None)

    check_category = models.CategoryDetail.objects.filter(id = id, category = category,category_french = category_french ).count()
    if check_category == 1:
        category_update = models.CategoryDetail.objects.get(id = id)
        category_update.category = python_data.get('category', category_update.category)
        category_update.category_french = python_data.get('category_french', category_update.category_french)
        if type(python_data.get('image')) != str:
            category_update.image = image
        category_update.status = python_data.get('status', category_update.status)
        category_update.save()
        res = {
            'message':'Category Update successfully.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    else:
        check_category = models.CategoryDetail.objects.filter(category = category,category_french = category_french ).count()
        if check_category == 0:
            category_update = models.CategoryDetail.objects.get(id = id)
            category_update.category = python_data.get('category', category_update.category)
            category_update.category_french = python_data.get('category_french', category_update.category_french)
            if type(python_data.get('image')) != str:
                category_update.image = image
            category_update.status = python_data.get('status', category_update.status)
            category_update.save()
            res = {
                'message':'Category Update successfully.'        
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        else:
            res = {
                'message':'Category already registerd.'        
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)

@csrf_exempt
def category_delete(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        category = python_data.get('id')

        check_category = models.CategoryDetail.objects.filter(id= category).count()
        if check_category == 1:
            delete_product = models.ProductDetail.objects.filter(category = category)
            delete_product.delete()
            
            delete_subcategory = models.SubCategoryDetail.objects.filter(category = category)
            delete_subcategory.delete()
            
            delete_category = models.CategoryDetail.objects.get(id = category)
            delete_category.delete()
        
            res={
                'message':'Category along with related Subcategory and Product deleted succesfully.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

        else:
            res={
                'message':'Something went wrong.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

@csrf_exempt
def category_status_update(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        category = python_data.get('id')
        status = python_data.get('status')

        check_category = models.CategoryDetail.objects.filter(id= category).count()
        if check_category == 1:
            if status == 'Active':
                update_category = models.CategoryDetail.objects.get(id= category)
                update_category.status = status
                update_category.save()

            elif status == 'Inactive':
                update_category = models.CategoryDetail.objects.get(id= category)
                update_category.status = status
                update_category.save()

                get_all_subcategory = models.SubCategoryDetail.objects.filter(category=category).update(status=status)
                get_all_product = models.ProductDetail.objects.filter(category=category).update(status=status)
          
            res={
                'message':'Category Status update Succesfully.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

        else:
            res={
                'message':'Something went wrong.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

@csrf_exempt
def _extract_request_params(request):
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


def _paginate_if_requested(qs, params):
    """
    Paginate queryset when page/row params are provided; otherwise return full list
    for backward compatibility with dropdown callers.
    """
    total_records = qs.count()
    has_pagination = any(
        params.get(k) not in [None, '', 'null']
        for k in ('page_number', 'page', 'row_data', 'row_size', 'page_size')
    )
    if not has_pagination:
        return qs, {
            'total_records': total_records,
            'current_page': 1,
            'total_pages': 1 if total_records > 0 else 0,
        }

    try:
        page_number = max(int(params.get('page_number') or params.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(params.get('row_data') or params.get('row_size') or params.get('page_size') or 10), 1)
    except (ValueError, TypeError):
        row_size = 10

    last_row = row_size * page_number
    first_row = last_row - row_size
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 0
    return qs[first_row:last_row], {
        'total_records': total_records,
        'current_page': page_number,
        'total_pages': total_pages,
    }


@csrf_exempt
def all_category_list(request):
    params = _extract_request_params(request)
    search = str(params.get('search_key') or params.get('search') or '').strip()
    if search.lower() == 'null':
        search = ''
    status_filter = str(params.get('status') or '').strip()

    all_category = models.CategoryDetail.objects.all().order_by('-id')
    if search:
        all_category = all_category.filter(
            Q(category__icontains=search) | Q(category_french__icontains=search)
        )
    if status_filter and status_filter.lower() not in ('all', 'null'):
        all_category = all_category.filter(status__iexact=status_filter)

    page_qs, meta = _paginate_if_requested(all_category, params)
    serializer = CategoryDetailSerializer(page_qs, many=True).data

    res = {
        'data': serializer,
        **meta,
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type='application/json', status=200)


@csrf_exempt
def category_with_subcategory_data(request):
    if request.method == 'POST':
        
        # all_category = models.CategoryDetail.objects.filter(status = 'Active').exclude(category='Intimate Universe and Comfort')
        all_category = models.CategoryDetail.objects.filter(status = 'Active')
        # print(all_category, 'all_category')
        list_data = []
        for category in all_category:
            subcategory_list = models.SubCategoryDetail.objects.filter(category = category.id, status = 'Active')
            if subcategory_list.exists():
                category_data = models.CategoryDetail.objects.get(id = category.id) 
                category_serializer = CategoryDetailSerializer(category_data).data
                subcategory_serializer = SubCategoryListSerializer(subcategory_list, many=True).data

                if subcategory_serializer:
                    category_serializer.update({'items':subcategory_serializer})
                    list_data.append(category_serializer)
        
        res={
            'data':list_data
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def subcategory_create(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})

    category = python_data.get('category_id')
    subcategory = python_data.get('subcategory')
    subcategory_french = python_data.get('subcategory_french')
    image = python_data.get('image', None)
    check_category = models.SubCategoryDetail.objects.filter(category = category, subcategory= subcategory).count()
    # print(check_category, 'check_category', python_data)
    if check_category == 0:
        category_create = models.SubCategoryDetail.objects.create(
            category_id = category,
            subcategory = subcategory,
            subcategory_french = subcategory_french,
            image = image,
            status = 'Active'
            ).save()
        res = {
            'message':'Sub Category create successfully.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    else:
        res = {
            'message':'Sub Category already registerd.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def subcategory_update(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})

    id = python_data.get('id')
    category = python_data.get('category')
    subcategory = python_data.get('subcategory')
    subcategory_french = python_data.get('subcategory_french')
    image = python_data.get('image', None)
    status = python_data.get('status', None)

    check_subcategory = models.SubCategoryDetail.objects.filter(id = id, category = category, subcategory = subcategory, subcategory_french = subcategory_french ).count()
    if check_subcategory == 1:
        subcategory_update = models.SubCategoryDetail.objects.get(id = id)
        subcategory_update.category_id = python_data.get('category', subcategory_update.category)
        subcategory_update.subcategory = python_data.get('subcategory', subcategory_update.subcategory)
        subcategory_update.subcategory_french = python_data.get('subcategory_french', subcategory_update.subcategory_french)
        if type(python_data.get('image')) != str:
            subcategory_update.image = image
        subcategory_update.status = python_data.get('status', subcategory_update.status)
        subcategory_update.save()
        res = {
            'message':'Subcategory Update successfully.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    else:
        check_subcategory = models.SubCategoryDetail.objects.filter(category = category, subcategory = subcategory, subcategory_french = subcategory_french).count()
        if check_subcategory == 0:
            subcategory_update = models.SubCategoryDetail.objects.get(id = id)
            subcategory_update.category_id = python_data.get('category', subcategory_update.category)
            subcategory_update.subcategory = python_data.get('subcategory', subcategory_update.subcategory)
            subcategory_update.subcategory_french = python_data.get('subcategory_french', subcategory_update.subcategory_french)
            if type(python_data.get('image')) != str:
                subcategory_update.image = image
            subcategory_update.status = python_data.get('status', subcategory_update.status)
            subcategory_update.save()
            res = {
                'message':'Subcategory Update successfully.'        
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        else:
            res = {
                'message':'Subcategory already registerd.'        
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def subcategory_delete(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        subcategory = python_data.get('id')

        check_category = models.SubCategoryDetail.objects.filter(id= subcategory).count()
        if check_category == 1:
            delete_product = models.ProductDetail.objects.filter(subcategory = subcategory)
            delete_product.delete()
            
            delete_subcategory = models.SubCategoryDetail.objects.get(id = subcategory)
            delete_subcategory.delete()
            
            res={
                'message':'Subcategory along with related Product deleted succesfully.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

        else:
            res={
                'message':'Something went wrong.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)


@csrf_exempt
def subcategory_status_update(request):
    if request.method =="POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        subcategory = python_data.get('id')
        status = python_data.get('status')

        check_category = models.SubCategoryDetail.objects.filter(id= subcategory).count()
        if check_category == 1:
            if status == 'Active':
                update_category = models.SubCategoryDetail.objects.get(id= subcategory)
                update_category.status = status
                update_category.save()

            elif status == 'Inactive':
                update_category = models.SubCategoryDetail.objects.get(id= subcategory)
                update_category.status = status
                update_category.save()

                get_all_product = models.ProductDetail.objects.filter(subcategory=subcategory).update(status=status)
          
            res={
                'message':'Subcategory Status update Succesfully.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)

        else:
            res={
                'message':'Something went wrong.' 
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)        

        
@csrf_exempt
@csrf_exempt
def all_subcategory_list(request):
    params = _extract_request_params(request)
    search = str(params.get('search_key') or params.get('search') or '').strip()
    if search.lower() == 'null':
        search = ''
    status_filter = str(params.get('status') or '').strip()
    category_id = params.get('category_id')

    all_subcategory = models.SubCategoryDetail.objects.select_related('category').all().order_by('-id')
    if category_id not in [None, '', 'null']:
        all_subcategory = all_subcategory.filter(category_id=category_id)
    if search:
        all_subcategory = all_subcategory.filter(
            Q(subcategory__icontains=search)
            | Q(subcategory_french__icontains=search)
            | Q(category__category__icontains=search)
            | Q(category__category_french__icontains=search)
        )
    if status_filter and status_filter.lower() not in ('all', 'null'):
        all_subcategory = all_subcategory.filter(status__iexact=status_filter)

    page_qs, meta = _paginate_if_requested(all_subcategory, params)
    serializer = SubCategoryDetailSerializer(page_qs, many=True).data

    res = {
        'data': serializer,
        **meta,
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type='application/json', status=200)


@csrf_exempt
def super_subcategory_create(request):
    python_data={}
    for i,j in request.FILES.items():
        python_data.update({i:j})
    
    for i,j in request.POST.items():
        python_data.update({i:j})

    category = python_data.get('category_id')
    subcategory = python_data.get('subcategory_id')
    super_subcategory = python_data.get('super_subcategory')
    image = python_data.get('image', None)
    check_category = models.SuperSubCategoryDetail.objects.filter(category = category, subcategory= subcategory, super_subcategory= super_subcategory).count()
    if check_category == 0:
        category_create = models.SuperSubCategoryDetail.objects.create(
            category_id = category,
            subcategory_id = subcategory,
            super_subcategory = super_subcategory,
            image = image,
            status = 'Active'
            ).save()
        res = {
            'message':'Super Sub Category create successfully.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    else:
        res = {
            'message':'Super Sub Category already registerd.'        
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=406)

@csrf_exempt
def all_super_subcategory_list(request):
    all_super_category = models.SuperSubCategoryDetail.objects.all()
    serializer = SuperSubCategoryDetailSerializer(all_super_category, many=True).data

    res = {
        'data': serializer 
    }
    json_data = JSONRenderer().render(res)
    return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def product_type_create(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        product_type = python_data.get('product_type')
        
        if models.ProductType.objects.filter(product_type = product_type).count() == 0:
            create = models.ProductType.objects.create(
                product_type = product_type
            ).save()
            res = {
                'message':'Product Type Added succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        else:
            res = {
                'message':'Something Went Wrong.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

@csrf_exempt
def product_type_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        product_type = python_data.get('product_type')
        
        if models.ProductType.objects.filter(product_type=product_type, id = id).count() == 1:
            res = {
                'message':'Type update succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        elif models.ProductType.objects.filter(product_type=product_type).count() != 0:
            res = {
                'message':'Type already added.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)
        else:
            type_count = models.ProductType.objects.filter(product_type=product_type).count()
            if type_count == 0:
                type_update = models.ProductType.objects.get(id = id)
                type_update.product_type = product_type 
                type_update.save()
                res = {
                    'message':'Type update succesfully.'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
            else:
                res = {
                    'message':'Something Went Wrong.'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

@csrf_exempt
def product_type_list(request):
    if request.method == "POST":

        all_type = models.ProductType.objects.all()
        serialiser = ProductTypeSerializer(all_type, many=True).data
        
        res = {
            'data':serialiser
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)



@csrf_exempt
def product_packaging_create(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        product_packaging = python_data.get('product_packaging')
        
        if models.ProductPackagingBy.objects.filter(product_packaging = product_packaging).count() == 0:
            create = models.ProductPackagingBy.objects.create(
                product_packaging = product_packaging
            ).save()
            res = {
                'message':'Product Type Added succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        else:
            res = {
                'message':'Something Went Wrong.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)


@csrf_exempt
def product_packaging_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id')
        product_packaging = python_data.get('product_packaging')
        
        if models.ProductPackagingBy.objects.filter(product_packaging=product_packaging, id = id).count() == 1:
            res = {
                'message':'Type update succesfully.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
        elif models.ProductPackagingBy.objects.filter(product_packaging=product_packaging).count() != 0:
            res = {
                'message':'Type already added.'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)
        else:
            type_count = models.ProductPackagingBy.objects.filter(product_packaging=product_packaging).count()
            if type_count == 0:
                type_update = models.ProductPackagingBy.objects.get(id = id)
                type_update.product_packaging = product_packaging 
                type_update.save()
                res = {
                    'message':'Type update succesfully.'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)
            else:
                res = {
                    'message':'Something Went Wrong.'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 406)

@csrf_exempt
def product_packaging_list(request):
    if request.method == "POST":

        all_type = models.ProductPackagingBy.objects.all()
        serialiser = ProductPackagingBySerializer(all_type, many=True).data
        
        res = {
            'data':serialiser
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status = 200)


def _parse_web_request_data(request):
    """Extract parameters from GET query params, JSON body, or form-data."""
    data = {}
    if request.method == "POST" and request.body:
        try:
            parsed = JSONParser().parse(io.BytesIO(request.body))
            if isinstance(parsed, dict):
                data.update(parsed)
        except Exception:
            pass
        for k, v in request.POST.items():
            data.setdefault(k, v)
    for k, v in request.GET.items():
        data.setdefault(k, v)
    return data


@csrf_exempt
def web_category_list(request):
    """
    Website endpoint: list all Active categories.
    Endpoint: /api/web_category_list/
    Supports GET and POST, with optional `search` parameter.
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    data = _parse_web_request_data(request)
    search = str(data.get('search') or '').strip()

    qs = models.CategoryDetail.objects.filter(
        status='Active',
        id__in=models.SubCategoryDetail.objects.filter(
            status='Active',
            id__in=models.ProductDetail.objects.filter(
                status='Active',
                is_deleted=False,
            ).values('subcategory_id'),
        ).values('category_id'),
    ).order_by('id')
    if search and search.lower() != 'null':
        qs = qs.filter(Q(category__icontains=search) | Q(category_french__icontains=search))

    serializer = CategoryDetailSerializer(qs, many=True).data
    res = {
        'status': True,
        'message': 'Category list retrieved successfully',
        'data': serializer
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


@csrf_exempt
def web_subcategory_list(request):
    """
    Website endpoint: list Active subcategories for a given category.
    Endpoint: /api/web_subcategory_list/
    Supports GET and POST; accepts `category_refcode` or `category_id` (or `category`).
    """
    if request.method not in ["GET", "POST"]:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    data = _parse_web_request_data(request)
    category_refcode = str(data.get('category_refcode') or '').strip()
    category_id = data.get('category_id') or data.get('category')

    category_obj = None
    if category_refcode and category_refcode.lower() != 'null':
        if not category_refcode.isalnum():
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Invalid category_refcode format'}),
                content_type='application/json',
                status=400
            )
        category_obj = models.CategoryDetail.objects.filter(
            category_refcode__iexact=category_refcode,
            status='Active'
        ).first()
        if not category_obj:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'Category not found'}),
                content_type='application/json',
                status=404
            )
        category_id = category_obj.id
    else:
        if category_id in [None, '', 'null']:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'category_refcode or category_id is required'}),
                content_type='application/json',
                status=400
            )
        try:
            category_id = int(category_id)
        except (ValueError, TypeError):
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': 'category_id must be a valid integer'}),
                content_type='application/json',
                status=400
            )
        category_obj = models.CategoryDetail.objects.filter(id=category_id).first()

    search = str(data.get('search') or '').strip()
    has_active_product = models.ProductDetail.objects.filter(
        subcategory_id=OuterRef('pk'),
        status='Active',
        is_deleted=False,
    )
    qs = models.SubCategoryDetail.objects.filter(
        category_id=category_id,
        status='Active'
    ).filter(Exists(has_active_product)).select_related('category').order_by('id')

    if search and search.lower() != 'null':
        qs = qs.filter(Q(subcategory__icontains=search) | Q(subcategory_french__icontains=search))

    serializer = SubCategoryDetailSerializer(qs, many=True).data
    res = {
        'status': True,
        'message': 'Subcategory list retrieved successfully',
        'category_id': category_id,
        'category_refcode': category_obj.category_refcode if category_obj else None,
        'data': serializer
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _validate_refcode_param(code, label="reference code"):
    val = str(code or '').strip()
    if not val or not val.isalnum():
        return None, HttpResponse(
            JSONRenderer().render({'status': False, 'message': f'Invalid or malformed {label}'}),
            content_type='application/json',
            status=400
        )
    return val, None


@csrf_exempt
def web_category_detail_by_refcode(request, category_refcode):
    """
    Retrieve active Category details and its active subcategories by `category_refcode`.
    Endpoint: GET /api/categories/ref/{category_refcode}/
    """
    if request.method != "GET":
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    code, err_resp = _validate_refcode_param(category_refcode, "category_refcode")
    if err_resp:
        return err_resp

    cat = models.CategoryDetail.objects.filter(category_refcode__iexact=code, status='Active').first()
    if not cat:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Category not found'}),
            content_type='application/json',
            status=404
        )

    has_active_product = models.ProductDetail.objects.filter(
        subcategory_id=OuterRef('pk'),
        status='Active',
        is_deleted=False,
    )
    sub_qs = models.SubCategoryDetail.objects.filter(
        category_id=cat.id,
        status='Active'
    ).filter(Exists(has_active_product)).select_related('category').order_by('id')

    res = {
        'status': True,
        'message': 'Category details retrieved successfully',
        'data': CategoryDetailSerializer(cat).data,
        'subcategories': SubCategoryDetailSerializer(sub_qs, many=True).data,
    }
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


def _build_subcategory_detail_response(sub_obj, cat_obj=None):
    parent_cat = cat_obj or sub_obj.category
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Subcategory details retrieved successfully',
            'data': SubCategoryDetailSerializer(sub_obj).data,
            'category': CategoryDetailSerializer(parent_cat).data if parent_cat else None,
        }),
        content_type='application/json',
        status=200
    )


@csrf_exempt
def web_subcategory_detail_by_refcode(request, category_refcode, subcategory_refcode):
    """
    Retrieve active Subcategory details by `category_refcode` and `subcategory_refcode`,
    validating that the subcategory belongs to the requested category.
    Endpoint: GET /api/categories/ref/{category_refcode}/{subcategory_refcode}/
    """
    if request.method != "GET":
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    cat_code, err_cat = _validate_refcode_param(category_refcode, "category_refcode")
    if err_cat:
        return err_cat
    sub_code, err_sub = _validate_refcode_param(subcategory_refcode, "subcategory_refcode")
    if err_sub:
        return err_sub

    cat = models.CategoryDetail.objects.filter(category_refcode__iexact=cat_code, status='Active').first()
    if not cat:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Category not found'}),
            content_type='application/json',
            status=404
        )

    sub = models.SubCategoryDetail.objects.filter(
        subcategory_refcode__iexact=sub_code,
        category_id=cat.id,
        status='Active'
    ).select_related('category').first()
    if not sub:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Subcategory not found for this category'}),
            content_type='application/json',
            status=404
        )

    return _build_subcategory_detail_response(sub, cat_obj=cat)


@csrf_exempt
def web_subcategory_only_by_refcode(request, subcategory_refcode):
    """
    Retrieve active Subcategory details by `subcategory_refcode`.
    Endpoint: GET /api/subcategories/ref/{subcategory_refcode}/
    """
    if request.method != "GET":
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405
        )

    sub_code, err_sub = _validate_refcode_param(subcategory_refcode, "subcategory_refcode")
    if err_sub:
        return err_sub

    sub = models.SubCategoryDetail.objects.filter(
        subcategory_refcode__iexact=sub_code,
        status='Active',
        category__status='Active'
    ).select_related('category').first()
    if not sub:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Subcategory not found'}),
            content_type='application/json',
            status=404
        )

    return _build_subcategory_detail_response(sub)
