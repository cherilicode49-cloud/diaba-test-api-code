import jwt
import datetime
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework.parsers import JSONParser
from rest_framework.renderers import JSONRenderer
from django.http import HttpResponse
import io
from diabaApp import models

JWT_ALGORITHM = 'HS256'
ACCESS_TOKEN_LIFETIME_DAYS = 30
REFRESH_TOKEN_LIFETIME_DAYS = 90

def generate_tokens_for_customer(customer):
    """Generates an access token and refresh token pair for a customer."""
    now = datetime.datetime.now(datetime.timezone.utc)
    
    access_payload = {
        'customer_id': customer.id,
        'mobileNumber': str(customer.mobileNumber),
        'countryCode': str(customer.countryCode),
        'token_type': 'access',
        'iat': now,
        'exp': now + datetime.timedelta(days=ACCESS_TOKEN_LIFETIME_DAYS)
    }
    
    refresh_payload = {
        'customer_id': customer.id,
        'token_type': 'refresh',
        'iat': now,
        'exp': now + datetime.timedelta(days=REFRESH_TOKEN_LIFETIME_DAYS)
    }
    
    access_token = jwt.encode(access_payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)
    refresh_token = jwt.encode(refresh_payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)
    
    return {
        'access_token': access_token,
        'refresh_token': refresh_token,
        'expires_in': ACCESS_TOKEN_LIFETIME_DAYS * 86400
    }

def generate_tokens_for_admin(admin):
    """Generates an access token and refresh token pair for an admin user."""
    now = datetime.datetime.now(datetime.timezone.utc)

    access_payload = {
        'admin_id': admin.id,
        'email': str(admin.email),
        'role': 'admin',
        'token_type': 'access',
        'iat': now,
        'exp': now + datetime.timedelta(days=ACCESS_TOKEN_LIFETIME_DAYS)
    }

    refresh_payload = {
        'admin_id': admin.id,
        'role': 'admin',
        'token_type': 'refresh',
        'iat': now,
        'exp': now + datetime.timedelta(days=REFRESH_TOKEN_LIFETIME_DAYS)
    }

    access_token = jwt.encode(access_payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)
    refresh_token = jwt.encode(refresh_payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)

    return {
        'access_token': access_token,
        'refresh_token': refresh_token,
        'expires_in': ACCESS_TOKEN_LIFETIME_DAYS * 86400
    }


def _generate_role_tokens(role, id_key, user_id, email=None):
    """Shared helper to generate access and refresh JWTs for non-customer roles."""
    now = datetime.datetime.now(datetime.timezone.utc)
    access_payload = {
        id_key: user_id,
        'role': role,
        'token_type': 'access',
        'iat': now,
        'exp': now + datetime.timedelta(days=ACCESS_TOKEN_LIFETIME_DAYS),
    }
    if email:
        access_payload['email'] = str(email)

    refresh_payload = {
        id_key: user_id,
        'role': role,
        'token_type': 'refresh',
        'iat': now,
        'exp': now + datetime.timedelta(days=REFRESH_TOKEN_LIFETIME_DAYS),
    }
    return {
        'access_token': jwt.encode(access_payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM),
        'refresh_token': jwt.encode(refresh_payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM),
        'expires_in': ACCESS_TOKEN_LIFETIME_DAYS * 86400,
    }


def generate_tokens_for_vendor(vendor):
    """Generates an access token and refresh token pair for a vendor."""
    return _generate_role_tokens('vendor', 'vendor_id', vendor.id, email=vendor.email)


def generate_tokens_for_agent(agent):
    """Generates an access token and refresh token pair for a chat agent."""
    return _generate_role_tokens('chat_agent', 'agent_id', agent.id, email=agent.email)


def generate_tokens_for_influencer(influencer):
    """Generates an access token and refresh token pair for an influencer."""
    return _generate_role_tokens('influencer', 'influencer_id', influencer.id, email=influencer.email)

def decode_token(token):
    """Decodes and validates a JWT token."""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        return {'error': 'token_expired', 'message': 'Token has expired'}
    except jwt.InvalidTokenError:
        return {'error': 'invalid_token', 'message': 'Invalid token signature'}

def get_token_from_request(request):
    """Extracts Bearer token from request Authorization header or GET/POST params."""
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if not auth_header:
        auth_header = request.headers.get('Authorization', '')
        
    if auth_header and auth_header.startswith('Bearer '):
        return auth_header[7:].strip()
    elif auth_header and auth_header.startswith('Token '):
        return auth_header[6:].strip()
    
    # Fallback to query parameter or body if needed
    if request.method == 'GET':
        return request.GET.get('token')
    return None

def get_authenticated_customer(request, allow_body_fallback=True):
    """
    Returns (customer, error_dict)
    - If valid Bearer token provided, returns (customer, None)
    - If token invalid/expired, returns (None, error_info)
    - If no token provided and allow_body_fallback is True, checks fallback 'customer' id in request data
    """
    token = get_token_from_request(request)
    if token:
        decoded = decode_token(token)
        if 'error' in decoded:
            return None, decoded
        
        customer_id = decoded.get('customer_id')
        try:
            customer = models.CustomerDetail.objects.filter(id=customer_id).first()
            if customer:
                return customer, None
            return None, {'error': 'customer_not_found', 'message': 'Customer account not found'}
        except Exception as e:
            return None, {'error': 'db_error', 'message': str(e)}

    if not allow_body_fallback:
        return None, None
            
    # Check backwards compatible customer ID
    cust_id = None
    if request.method == 'GET':
        cust_id = request.GET.get('customer') or request.GET.get('customer_id')
    else:
        try:
            body = request.body
            if body:
                import json
                try:
                    data = json.loads(body)
                    cust_id = data.get('customer') or data.get('customer_id')
                except Exception:
                    cust_id = request.POST.get('customer') or request.POST.get('customer_id')
        except Exception:
            pass

    if cust_id:
        try:
            customer = models.CustomerDetail.objects.filter(id=cust_id).first()
            if customer:
                return customer, None
        except Exception:
            pass
            
    return None, None

def customer_token_required(view_func):
    """Decorator to enforce that the caller has a valid Bearer token or authenticated customer."""
    def wrapped(request, *args, **kwargs):
        customer, err = get_authenticated_customer(request)
        if err:
            return JsonResponse({
                'status': False,
                'message': err.get('message', 'Authentication failed'),
                'code': err.get('error', 'unauthorized')
            }, status=401)
            
        if not customer:
            return JsonResponse({
                'status': False,
                'message': 'Authentication required. Please include Authorization: Bearer <access_token>',
                'code': 'missing_token'
            }, status=401)
            
        request.customer = customer
        request.customer_id = customer.id
        return view_func(request, *args, **kwargs)
    wrapped.__name__ = view_func.__name__
    wrapped.__doc__ = view_func.__doc__
    return wrapped

def strict_customer_token_required(view_func):
    """Decorator to strictly enforce a valid Customer Bearer access token (no body fallback)."""
    def wrapped(request, *args, **kwargs):
        customer, err = get_authenticated_customer(request, allow_body_fallback=False)
        if err:
            return JsonResponse({
                'status': False,
                'message': err.get('message', 'Authentication failed'),
                'code': err.get('error', 'unauthorized')
            }, status=401)
        if not customer:
            return JsonResponse({
                'status': False,
                'message': 'Authentication required. Please include Authorization: Bearer <access_token>',
                'code': 'missing_token'
            }, status=401)
        request.customer = customer
        request.customer_id = customer.id
        return view_func(request, *args, **kwargs)
    wrapped.__name__ = view_func.__name__
    wrapped.__doc__ = view_func.__doc__
    return wrapped


def optional_customer_token(view_func):
    """Decorator for Dual-Mode endpoints: populates request.customer if token provided, else None."""
    def wrapped(request, *args, **kwargs):
        customer, err = get_authenticated_customer(request)
        request.customer = customer
        request.customer_id = customer.id if customer else None
        return view_func(request, *args, **kwargs)
    wrapped.__name__ = view_func.__name__
    wrapped.__doc__ = view_func.__doc__
    return wrapped

def get_authenticated_admin(request, allow_body_fallback=True):
    """
    Returns (admin, error_dict)
    - If valid Bearer token with admin_id provided, returns (admin, None)
    - If token invalid/expired, returns (None, error_info)
    - If no token provided and allow_body_fallback is True, checks 'admin' / 'admin_id' in request data
    """
    token = get_token_from_request(request)
    if token:
        decoded = decode_token(token)
        if 'error' in decoded:
            return None, decoded

        admin_id = decoded.get('admin_id')
        if not admin_id:
            return None, {'error': 'invalid_token', 'message': 'Admin token required'}

        try:
            admin = models.AdminDetail.objects.filter(id=admin_id, status='Active').first()
            if admin:
                return admin, None
            return None, {'error': 'admin_not_found', 'message': 'Admin account not found or inactive'}
        except Exception as e:
            return None, {'error': 'db_error', 'message': str(e)}

    if not allow_body_fallback:
        return None, None

    adm_id = None
    if request.method == 'GET':
        adm_id = request.GET.get('admin') or request.GET.get('admin_id')
    else:
        try:
            body = request.body
            if body:
                import json
                try:
                    data = json.loads(body)
                    adm_id = data.get('admin') or data.get('admin_id')
                except Exception:
                    adm_id = request.POST.get('admin') or request.POST.get('admin_id')
        except Exception:
            pass

    if adm_id:
        try:
            admin = models.AdminDetail.objects.filter(id=adm_id, status='Active').first()
            if admin:
                return admin, None
        except Exception:
            pass

    return None, None

def admin_token_required(view_func):
    """Decorator to strictly enforce a valid Admin Bearer access token."""
    def wrapped(request, *args, **kwargs):
        admin, err = get_authenticated_admin(request, allow_body_fallback=False)
        if err:
            return JsonResponse({
                'status': False,
                'message': err.get('message', 'Authentication failed'),
                'code': err.get('error', 'unauthorized')
            }, status=401)

        if not admin:
            return JsonResponse({
                'status': False,
                'message': 'Admin authentication required. Please include Authorization: Bearer <access_token>',
                'code': 'missing_token'
            }, status=401)

        request.admin = admin
        request.admin_id = admin.id
        return view_func(request, *args, **kwargs)
    wrapped.__name__ = view_func.__name__
    wrapped.__doc__ = view_func.__doc__
    return wrapped

def optional_admin_token(view_func):
    """Decorator for Dual-Mode admin endpoints: populates request.admin if token provided, else None."""
    def wrapped(request, *args, **kwargs):
        admin, err = get_authenticated_admin(request)
        request.admin = admin
        request.admin_id = admin.id if admin else None
        return view_func(request, *args, **kwargs)
    wrapped.__name__ = view_func.__name__
    wrapped.__doc__ = view_func.__doc__
    return wrapped


def _make_role_token_required(role, id_key, model_cls, request_attr, id_attr, active_only=True):
    """Factory for strict role-based Bearer token decorators."""
    def decorator(view_func):
        def wrapped(request, *args, **kwargs):
            token = get_token_from_request(request)
            if not token:
                return JsonResponse({
                    'status': False,
                    'message': f'{role} authentication required. Please include Authorization: Bearer <access_token>',
                    'code': 'missing_token'
                }, status=401)
            decoded = decode_token(token)
            if 'error' in decoded:
                return JsonResponse({
                    'status': False,
                    'message': decoded.get('message', 'Authentication failed'),
                    'code': decoded.get('error', 'unauthorized')
                }, status=401)
            obj_id = decoded.get(id_key)
            if not obj_id or decoded.get('role') != role:
                return JsonResponse({
                    'status': False,
                    'message': f'{role} token required',
                    'code': 'invalid_token'
                }, status=401)
            qs = model_cls.objects.filter(id=obj_id)
            if active_only and hasattr(model_cls, 'status'):
                qs = qs.filter(status='Active')
            obj = qs.first()
            if not obj:
                return JsonResponse({
                    'status': False,
                    'message': f'{role} account not found or inactive',
                    'code': f'{role}_not_found'
                }, status=401)
            setattr(request, request_attr, obj)
            setattr(request, id_attr, obj.id)
            return view_func(request, *args, **kwargs)
        wrapped.__name__ = view_func.__name__
        wrapped.__doc__ = view_func.__doc__
        return wrapped
    return decorator


vendor_token_required = _make_role_token_required('vendor', 'vendor_id', models.VendorDetail, 'vendor', 'vendor_id')
agent_token_required = _make_role_token_required('chat_agent', 'agent_id', models.ChatAgentDetail, 'agent', 'agent_id')
influencer_token_required = _make_role_token_required('influencer', 'influencer_id', models.InfluencerDetail, 'influencer', 'influencer_id')

@csrf_exempt
def token_refresh_api(request):
    """
    POST /api/token_refresh/
    Body: {"refresh_token": "<refresh_token>"}
    Returns a new access_token and refresh_token pair (supports both customer and admin tokens).
    """
    if request.method != 'POST':
        return JsonResponse({'status': False, 'message': 'POST method required'}, status=405)
        
    try:
        data = JSONParser().parse(io.BytesIO(request.body))
    except Exception:
        data = request.POST
        
    refresh_token = data.get('refresh_token')
    if not refresh_token:
        # Check header
        refresh_token = get_token_from_request(request)
        
    if not refresh_token:
        return JsonResponse({
            'status': False,
            'message': 'refresh_token parameter is required in request body.',
            'code': 'missing_refresh_token'
        }, status=400)
        
    decoded = decode_token(refresh_token)
    if 'error' in decoded:
        return JsonResponse({
            'status': False,
            'message': decoded.get('message', 'Invalid refresh token'),
            'code': decoded.get('error', 'invalid_refresh_token')
        }, status=401)
        
    if decoded.get('token_type') != 'refresh':
        return JsonResponse({
            'status': False,
            'message': 'Provided token is not a refresh token.',
            'code': 'invalid_token_type'
        }, status=400)

    if decoded.get('role') == 'admin' or decoded.get('admin_id'):
        admin_id = decoded.get('admin_id')
        admin = models.AdminDetail.objects.filter(id=admin_id, status='Active').first()
        if not admin:
            return JsonResponse({
                'status': False,
                'message': 'Admin associated with refresh token not found or inactive.',
                'code': 'admin_not_found'
            }, status=404)
        tokens = generate_tokens_for_admin(admin)
        return JsonResponse({
            'status': True,
            'message': 'Access token refreshed successfully.',
            'data': tokens
        }, status=200)

    if decoded.get('role') == 'vendor' or decoded.get('vendor_id'):
        vendor = models.VendorDetail.objects.filter(id=decoded.get('vendor_id'), status='Active').first()
        if not vendor:
            return JsonResponse({'status': False, 'message': 'Vendor associated with refresh token not found or inactive.', 'code': 'vendor_not_found'}, status=404)
        return JsonResponse({'status': True, 'message': 'Access token refreshed successfully.', 'data': generate_tokens_for_vendor(vendor)}, status=200)

    if decoded.get('role') == 'chat_agent' or decoded.get('agent_id'):
        agent = models.ChatAgentDetail.objects.filter(id=decoded.get('agent_id'), status='Active').first()
        if not agent:
            return JsonResponse({'status': False, 'message': 'Chat agent associated with refresh token not found or inactive.', 'code': 'agent_not_found'}, status=404)
        return JsonResponse({'status': True, 'message': 'Access token refreshed successfully.', 'data': generate_tokens_for_agent(agent)}, status=200)

    if decoded.get('role') == 'influencer' or decoded.get('influencer_id'):
        influencer = models.InfluencerDetail.objects.filter(id=decoded.get('influencer_id')).first()
        if not influencer:
            return JsonResponse({'status': False, 'message': 'Influencer associated with refresh token not found.', 'code': 'influencer_not_found'}, status=404)
        return JsonResponse({'status': True, 'message': 'Access token refreshed successfully.', 'data': generate_tokens_for_influencer(influencer)}, status=200)
        
    customer_id = decoded.get('customer_id')
    customer = models.CustomerDetail.objects.filter(id=customer_id).first()
    if not customer:
        return JsonResponse({
            'status': False,
            'message': 'Customer associated with refresh token not found.',
            'code': 'customer_not_found'
        }, status=404)
        
    tokens = generate_tokens_for_customer(customer)
    return JsonResponse({
        'status': True,
        'message': 'Access token refreshed successfully.',
        'data': tokens
    }, status=200)
