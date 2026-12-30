from django.views.decorators.csrf import csrf_exempt
from diabaApp import models
from rest_framework.renderers import JSONRenderer
from rest_framework.parsers import JSONParser
from django.http import HttpResponse
import io
import math, random 
from datetime import datetime, timedelta
from django.template.loader import get_template
from django.core.mail import send_mail
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils.crypto import get_random_string
import json
from django.http import JsonResponse

import  requests
from diabaApp.serializer import AdminDetailSerializer, AdminModuleRightsDetailSerializer, CustomerDetailSerializer, VendorDetailSerializer, \
    ChatAgentDetailSerializer
from diabaApp.utils import get_country_from_ip, resolve_customer_country


@csrf_exempt
def admin_login(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        email = python_data.get('email')
        password = python_data.get('password') 
        check_email = models.AdminDetail.objects.filter(email = email, status='Active').count()

        if check_email == 1:
            get_user = models.AdminDetail.objects.filter(email=email, status='Active').first()
            is_valid_password = False
            if get_user and get_user.password and password:
                if check_password(password, get_user.password):
                    is_valid_password = True
                elif get_user.password == password:
                    # Auto-upgrade legacy plain-text password to hashed password
                    is_valid_password = True
                    get_user.password = make_password(password)

            if is_valid_password:
                get_user.lastLoginDate = date_time
                get_user.save()
                user_serialiser = AdminDetailSerializer(get_user).data

                admin_rights = models.AdminModuleRightsDetail.objects.filter(admin = get_user.id)
                rights_serialiser = AdminModuleRightsDetailSerializer(admin_rights, many=True).data


                from diabaApp.auth_helper import generate_tokens_for_admin
                tokens = generate_tokens_for_admin(get_user)

                res = {
                    'data':user_serialiser,
                    'rights':rights_serialiser,
                    'token': tokens['access_token'],
                    'access_token': tokens['access_token'],
                    'refresh_token': tokens['refresh_token'],
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=200)
            else:
                res = {
                    'message':'Enter Valid Password'        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=406)
        else:
            res = {
                    'message':'Enter Valid email or your account is inactive.'
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)

@csrf_exempt
def customer_login(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        mobileNumber = python_data.get('mobileNumber')
        countryCode = python_data.get('countryCode')
        FCMToken = python_data.get('FCMToken')
        ip_address = python_data.get('ip_address')
        country = python_data.get('country')

        # print("0-=-=----->",python_data)
        
                
        digits = '123456789' 
        OTP = ""
        for i in range(4):
            OTP += digits[math.floor(random.random() * 9)]

        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        print(OTP, 'OTP')
        


        check_email = models.CustomerDetail.objects.filter(countryCode= countryCode, mobileNumber = mobileNumber).count()
        # print(check_email, 'check_email')
        if check_email == 1:
            if mobileNumber == '777888999':
                # print('Client')
                customer = models.CustomerDetail.objects.get(countryCode=countryCode, mobileNumber = mobileNumber)
                customer.OTP = '1234'
                customer.lastLoginDate = date_time
                customer.FCMToken = FCMToken
                # customer.countryCode = countryCode
                customer.save()
                
                res={
                    'message':"OTP Send Successfully.", 
                    'OTP':OTP
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

            else:
                # print('else Client')

                customer = models.CustomerDetail.objects.get(mobileNumber = mobileNumber, countryCode= countryCode)
                
                if countryCode not in [None,'','null']:
                    country = resolve_customer_country(
                        country_calling_code=countryCode,
                        country=country,
                        ip_address=ip_address,
                        default_country=None,
                    )

                if customer.country != country and country not in [None,'','null']:
                    customer.country = country

                customer.OTP = OTP
                customer.lastLoginDate = date_time
                customer.FCMToken = FCMToken
                customer.countryCode = countryCode
                customer.save()
                
                recipient = str(countryCode) + str(customer.mobileNumber)
                # content = f'Your Diaba verification code is {OTP}. It will expire in 5 minutes. Do not share this code with anyone.'
                # result = send_sms(LOGIN, API_KEY, TOKEN, SUBJECT, SIGNATURE, recipient, content)
                
                url = "https://api.verifyway.com/api/v1/"
                headers = {
                    "Authorization": "Bearer 1515$iwLeuAjYrEcHnD8Rs2GymuXAefPF8M5fx7wV",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                }
                payload = {
                    "recipient": recipient,
                    "type": "otp",
                    "channel": "whatsapp",
                    "fallback": "no",
                    "code": OTP,
                    "lang": "en",
                }
                response = requests.post(url, json=payload, headers=headers)
                print(response, 'responseresponse')


                res={
                    'message':"Verification code sent successfully.", 
                    'OTP':OTP
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)

        else:
            res = {
                'message':"This mobile number is not registered with us."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def customer_register(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        mobileNumber = python_data.get('mobileNumber')
        countryCode = python_data.get('countryCode')
        
        name = python_data.get('name')
        FCMToken = python_data.get('FCMToken')
        deviceId = python_data.get('deviceId')
        deviceType = python_data.get('deviceType')

        ip_address = python_data.get('ip_address')
        country = python_data.get('country',None)

        if countryCode not in [None,'','null']:
            country = resolve_customer_country(
                country_calling_code=countryCode,
                country=None,
                ip_address=ip_address,
                default_country=None,
            )
        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        
        digits = '123456789' 
        OTP = ""
        for i in range(4):
            OTP += digits[math.floor(random.random() * 9)]
        
        check_email = models.CustomerDetail.objects.filter(countryCode = countryCode, mobileNumber = mobileNumber).count()
        print(check_email, 'check_email')
        if check_email == 0:
            create_customer = models.CustomerDetail.objects.create(
                mobileNumber = mobileNumber,
                countryCode = countryCode,
                OTP = OTP,
                FCMToken = FCMToken,
                deviceId = deviceId,
                deviceType = deviceType,
                country = country,
                name = name,
                created_at = date_time
            )
            create_customer.save()

            # try:
            #     content = f'Your Diaba verification code is {OTP}. It will expire in 5 minutes. Do not share this code with anyone.'
            #     result = send_sms(LOGIN, API_KEY, TOKEN, SUBJECT, SIGNATURE, recipient, content)
            # except:
            #     pass

            
            recipient = f'{countryCode}'+ create_customer.mobileNumber
            
            url = "https://api.verifyway.com/api/v1/"
            headers = {
                "Authorization": "Bearer 1515$iwLeuAjYrEcHnD8Rs2GymuXAefPF8M5fx7wV",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            payload = {
                "recipient": recipient,
                "type": "otp",
                "channel": "whatsapp",
                "fallback": "no",
                "code": OTP,
                "lang": "en",
            }
            response = requests.post(url, json=payload, headers=headers)
            # print(response, 'responseresponse')



            res={
                'message':"You're successfully registerd.",
                'OTP':OTP
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res = {
                'message':"This mobile number is already linked to an existing account. Please use another one."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def customer_verify(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        mobileNumber = python_data.get('mobileNumber')
        countryCode = python_data.get('countryCode')
        otp = python_data.get('otp')
        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        
        print(python_data, 'python_data')

        check_email = models.CustomerDetail.objects.filter(countryCode = countryCode, mobileNumber = mobileNumber).count()
        print(check_email, 'check_email')
        if check_email == 1:

            check_password = models.CustomerDetail.objects.filter(countryCode= countryCode, mobileNumber = mobileNumber, OTP=otp).count()
            # print(check_password, 'check_password')
            
            if check_password == 1:
                customer = models.CustomerDetail.objects.get(countryCode= countryCode, mobileNumber = mobileNumber)
                customer.lastLoginDate = date_time
                customer.save()

                serializer = CustomerDetailSerializer(customer).data
                
                check_login = models.CustomerLogin.objects.filter(customer_id = customer.id).count()
                if check_login == 0:
                    login = models.CustomerLogin.objects.create(
                        customer_id = customer.id,
                        login_time = date_time,
                    ).save()
                
                if check_login == 1:
                    login_update = models.CustomerLogin.objects.get(customer_id = customer.id)
                    login_update.login_time = date_time
                    login_update.save()
                    

                login_history = models.CustomerLoginHistory.objects.create(
                    email = mobileNumber,
                    login_time = date_time,
                ).save()
                 
                from diabaApp.auth_helper import generate_tokens_for_customer
                tokens = generate_tokens_for_customer(customer)
                res={
                    'message':"Verification completed successfully.", 
                    'data':serializer,
                    'token': tokens['access_token'],
                    'access_token': tokens['access_token'],
                    'refresh_token': tokens['refresh_token'],
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
            else:
                res = {
                    'message':"Invalid OTP. Please try again."        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=406)

        else:
            res = {
                'message':"Invalid mobile number. Please try again."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)

@csrf_exempt
def customer_logout(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
 
        # print("python_data----=-=->",python_data)
        customer = python_data.get('customer')
   
        
        get_login_id = models.CustomerLogin.objects.filter(customer = customer)
        get_login_id.delete()
        res={
            'message':"Logged out successfully.",
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)



@csrf_exempt
def customer_update_password(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        email = python_data.get('email')
        old_password = python_data.get('old_password')
        new_password = python_data.get('new_password')
        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        
        check_email = models.CustomerDetail.objects.filter(email = email).count()
        if check_email == 1:
            check_password = models.CustomerDetail.objects.filter(email = email, password=old_password).count()
            if check_password == 1:
                customer = models.CustomerDetail.objects.get(email = email)
                customer.password = new_password
                customer.save()
                res={
                    'message':"Your password has been updated successfully."
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
            else:
                res = {
                    'message':"Invalid password. Please try again."        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=406)

        else:
            res = {
                'message':"Invalid email. Please try again."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def social_login(request):
    if request.method == "POST":
    
        python_data = JSONParser().parse(io.BytesIO(request.body))
        print("python_data---social_login-->",python_data)
        
        email = python_data.get('email')

        deviceId = python_data.get('deviceId')
        deviceType = python_data.get('deviceType')
        socialType = python_data.get('socialType')
        social_token = python_data.get('social_token')    
        fcm_token = python_data.get('FCMToken')
        name = python_data.get('name', None)

        ip_address = python_data.get('ip_address',None)
        country = python_data.get('country')

        # print("ip_address----social_login--->",ip_address)

        new_user = False

        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        
        email_verify = models.CustomerDetail.objects.filter(email = email).count()

        if email_verify == 0:
            if country in [None,'','null']:
                country = get_country_from_ip(ip_address, default=None)

            customer = models.CustomerDetail.objects.create(
                email=email, 
                name = name,
                social_token=social_token,
                deviceId=deviceId,
                socialType=socialType,
                deviceType=deviceType,
                FCMToken = fcm_token,
                lastLoginDate = date_time,
                country = country,
                ip_address = ip_address,
                created_at = date_time
            )
            customer.save()

            serializer = CustomerDetailSerializer(customer).data
                
            check_login = models.CustomerLogin.objects.filter(customer_id = customer.id).count()
            if check_login == 0:
                login = models.CustomerLogin.objects.create(
                    customer_id = customer.id,
                    login_time = date_time,
                ).save()
            
            if check_login == 1:
                login_update = models.CustomerLogin.objects.get(customer_id = customer.id)
                login_update.login_time = date_time
                login_update.save()
                

            login_history = models.CustomerLoginHistory.objects.create(
                email = email,
                login_time = date_time,
            ).save()

            
            from diabaApp.auth_helper import generate_tokens_for_customer
            tokens = generate_tokens_for_customer(customer)
            res={
                'message':"You're successfully registerd.",
                'data':serializer,
                'new_user':True,
                'token': tokens['access_token'],
                'access_token': tokens['access_token'],
                'refresh_token': tokens['refresh_token'],
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        
        elif email_verify == 1:
            customer = models.CustomerDetail.objects.get(email=email) 

            if customer.mobileNumber in [None,'','null']:
                new_user = True

            if customer.ip_address != ip_address:
                if country in [None,'','null']:
                    country = get_country_from_ip(ip_address, default=None)
                    if country not in [None,'','null']:
                        customer.country = country
                        customer.ip_address = ip_address

            # customer.name= python_data.get('name', customer.name) 
            customer.social_token= python_data.get('social_token', customer.social_token) 
            customer.deviceId= python_data.get('deviceId', customer.deviceId) 
            customer.socialType= python_data.get('socialType', customer.socialType) 
            customer.deviceType= python_data.get('deviceType', customer.deviceType) 
            customer.FCMToken =  python_data.get('fcm_token', customer.FCMToken) 
            customer.lastLoginDate =  date_time
    
            customer.save()

            serializer = CustomerDetailSerializer(customer).data
                
            check_login = models.CustomerLogin.objects.filter(customer_id = customer.id).count()
            if check_login == 0:
                login = models.CustomerLogin.objects.create(
                    customer_id = customer.id,
                    login_time = date_time,
                ).save()
            
            if check_login == 1:
                login_update = models.CustomerLogin.objects.get(customer_id = customer.id)
                login_update.login_time = date_time
                login_update.save()
                

            login_history = models.CustomerLoginHistory.objects.create(
                email = email,
                login_time = date_time,
            ).save()

            
            from diabaApp.auth_helper import generate_tokens_for_customer
            tokens = generate_tokens_for_customer(customer)
            res={
                'message':"You're successfully login.",
                'data':serializer,
                'new_user':new_user,
                'token': tokens['access_token'],
                'access_token': tokens['access_token'],
                'refresh_token': tokens['refresh_token'],
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res={
                'message':'Something went wrong.',
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)


@csrf_exempt
def vendor_login(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        email = python_data.get('email')
        password = python_data.get('password') 
        check_email = models.VendorDetail.objects.filter(email = email).count()

        if check_email == 1:
            check_activation = models.VendorDetail.objects.filter(email = email, status = 'Active').count()
            if check_activation == 1:
                get_user = models.VendorDetail.objects.filter(email=email, status='Active').first()
                is_valid = False
                if get_user and get_user.password and password:
                    if check_password(password, get_user.password):
                        is_valid = True
                    elif get_user.password == password:
                        is_valid = True
                        get_user.password = make_password(password)

                if is_valid:
                    get_user.lastLoginDate = date_time
                    get_user.save()
                    user_serialiser = VendorDetailSerializer(get_user).data

                    check_login_data = models.VendorLoginHistory.objects.filter(email__iexact=get_user.email).count()
                    if check_login_data == 0:
                        first_time_login = True
                        login = models.VendorLoginHistory.objects.create(
                            email = get_user.email,
                            login_time = date_time
                        )
                    else:
                        first_time_login = False
                        login = models.VendorLoginHistory.objects.create(
                            email = get_user.email,
                            login_time = date_time
                        )

                    from diabaApp.auth_helper import generate_tokens_for_vendor
                    from diabaApp.utils import track_user_activity
                    tokens = generate_tokens_for_vendor(get_user)
                    track_user_activity(
                        action_type='VENDOR_LOGIN',
                        metadata={
                            'role': 'vendor',
                            'vendor_id': get_user.id,
                            'vendor_email': get_user.email,
                            'vendor_name': get_user.vendor_name,
                            'company_name': get_user.company_name,
                            'is_first_time': first_time_login,
                        },
                        ip_address=request.META.get('REMOTE_ADDR'),
                    )
                    res = {
                        'data':user_serialiser,
                        "first_time_login":first_time_login,
                        "is_first_time": first_time_login,
                        'role':'vendor',
                        'token': tokens['access_token'],
                        'access_token': tokens['access_token'],
                        'refresh_token': tokens['refresh_token'],
                        }
                    json_data = JSONRenderer().render(res)
                    return HttpResponse(json_data, content_type= 'application/json', status=200)
                res = {
                    'message':'Enter Valid Password'        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=406)
            res = {
                'message':'Enter account is inactive'        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)

        res = {
                'message':'Enter Valid email'        
            }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def vendor_register(request):
    if request.method == 'POST':
        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})
        
        for i,j in request.POST.items():
            python_data.update({i:j})
        
        # print(python_data, 'python_datapython_data')
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')
        
        raw_password = get_random_string(10)

        email = python_data.get('email')
        address_raw = python_data.get('address', None)
        if isinstance(address_raw, str) and address_raw.strip():
            address = json.loads(address_raw)
        elif isinstance(address_raw, list):
            address = address_raw
        else:
            address = []
        phone_number = python_data.get('phone_number', None)
        
        check_email = models.VendorDetail.objects.filter(email = email).count()

        if check_email == 0:
            check_phone_number = models.VendorDetail.objects.filter(phone_number = phone_number).count()
            if check_phone_number == 0:
                vendor = models.VendorDetail.objects.create(
                    category_id = python_data.get('category'),
                    subcategory_id = python_data.get('subcategory'),
                    company_name = python_data.get('company_name'),
                    business_type = python_data.get('business_type'),
                    legal_form = python_data.get('legal_form'),
                    city = python_data.get('city'),
                    country = python_data.get('country'),
                    company_start_date = python_data.get('company_start_date'),
                    office_address = python_data.get('office_address'),
                    total_employee = python_data.get('total_employee'),
                    production_capacity = python_data.get('production_capacity'),
                    vendor_name = python_data.get('vendor_name'),
                    phone_number = python_data.get('phone_number'),
                    email = python_data.get('email'),
                    document_type = python_data.get('document_type', None),
                    document = python_data.get('document', None),
                    website = python_data.get('website'),
                    password = make_password(raw_password),
                    status = 'Active',
                    is_verify = 'pending',
                    created_at = date_time
                )
                vendor.save()
                if email:
                    models.VendorLoginHistory.objects.filter(email__iexact=email).delete()
 
                if address != None and address != []:
                    for single in address:
                        # print(single, 'single')
                        create = models.VendorAddress.objects.create(
                            vendor_id = vendor.id,
                            location_type = single.get('location_type'),
                            description = single.get('description'),
                            office_address = single.get('office_address'),
                            created_at = date_time
                        ).save()

                try:
                    context = {
                        'vendor_email':email,
                        'vendor_password': raw_password, 
                        'vendor_name':python_data.get('vendor_name'),
                        'current_year':datetime.now().year
                        }
                    htmlgen = get_template("new_vendor_register.html").render(context)
                    # send_mail('Diaba - Team Onboarding',"password",'settings.EMAIL_HOST_USER',[email], fail_silently=False, html_message=htmlgen)

                    send_mail(
                        subject='Diaba - Team Onboarding',
                        message=f'Email: {email}\nPassword: {raw_password}',
                        from_email=settings.EMAIL_HOST_USER,
                        recipient_list=[email],
                        fail_silently=False,
                        html_message=htmlgen
                    )
                    
                    # print("MAIL SENT SUCCESSFULLY-=-=-=-=-=-=-=-")
                except Exception as e:
                    print("print------>",e)

                res = {
                    'message':"Registerd successfully."        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=200)
            else:
                res = {
                    'message':'Enter Mobile number is already registerd.'        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=406)
        else:
            res = {
                    'message':'Enter Email is already registerd.'        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def chat_agent_login(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        email = str(python_data.get('email') or '').strip()
        raw_pw = python_data.get('password')
        password = str(raw_pw) if raw_pw is not None else ''
        get_user = models.ChatAgentDetail.objects.filter(email__iexact=email).first() if email else None

        if get_user:
            is_valid = False
            if get_user.password and password:
                candidates = [password]
                if password.strip() and password.strip() != password:
                    candidates.append(password.strip())
                for cand in candidates:
                    if check_password(cand, get_user.password):
                        is_valid = True
                        break
                    elif get_user.password == cand:
                        is_valid = True
                        get_user.password = make_password(cand)
                        break

            if is_valid:
                from diabaApp.auth_helper import generate_tokens_for_agent
                from diabaApp.utils import track_user_activity

                has_logged_in = (
                    get_user.lastLoginDate is not None
                    or models.UserActivity.objects.filter(
                        action_type='CHAT_AGENT_LOGIN',
                        metadata__agent_id=get_user.id,
                    ).exists()
                )
                is_first_time = not has_logged_in

                get_user.lastLoginDate = datetime.now()
                get_user.save()
                user_serialiser = ChatAgentDetailSerializer(get_user).data

                track_user_activity(
                    action_type='CHAT_AGENT_LOGIN',
                    metadata={
                        'role': 'chat_agent',
                        'agent_id': get_user.id,
                        'agent_email': get_user.email,
                        'agent_name': get_user.name,
                        'is_first_time': is_first_time,
                    },
                    ip_address=request.META.get('REMOTE_ADDR'),
                )

                tokens = generate_tokens_for_agent(get_user)
                res = {
                    'data':user_serialiser,
                    'first_time_login': is_first_time,
                    'is_first_time': is_first_time,
                    'role':'chat_agent',
                    'token': tokens['access_token'],
                    'access_token': tokens['access_token'],
                    'refresh_token': tokens['refresh_token'],
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=200)
            else:
                res = {
                    'message':'Enter Valid Password'        
                    }
                json_data = JSONRenderer().render(res)
                return HttpResponse(json_data, content_type= 'application/json', status=406)
        else:
            res = {
                    'message':'Enter Valid email'
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def chat_agent_register(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        email = python_data.get('email')
        countryCode = python_data.get('countryCode')
        mobileNumber = python_data.get('mobileNumber')
        name = python_data.get('name')
        agent_type = python_data.get('agent_type','junior')
        # password = python_data.get('password')

        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        raw_password = get_random_string(10)

        role_id = models.Role.objects.filter(roleName = "chatagent").first().id
        
        check_email = models.ChatAgentDetail.objects.filter(email = email).count()
        if check_email == 0:
            create_customer = models.ChatAgentDetail.objects.create(
                email = email,
                countryCode = countryCode,
                mobileNumber = mobileNumber,
                name = name,
                userType_id = role_id,
                agent_type = agent_type,
                password = make_password(raw_password),
                is_verified = False,
                status = 'Active',
                created_at = datetime.now()
            ).save()

            try:
                context = {
                    'agent_email':email,
                    'agent_password': raw_password, 
                    'agent_name':name,
                    'current_year':datetime.now().year
                    }
                htmlgen = get_template("new_agent_register.html").render(context)
                # send_mail('Diaba - Team Onboarding',"password",'settings.EMAIL_HOST_USER',[email], fail_silently=False, html_message=htmlgen)

                send_mail(
                    subject='Diaba - Team Onboarding',
                    message=f'Email: {email}\nPassword: {raw_password}',
                    from_email=settings.EMAIL_HOST_USER,
                    recipient_list=[email],
                    fail_silently=False,
                    html_message=htmlgen
                )
                
                # print("MAIL SENT SUCCESSFULLY-=-=-=-=-=-=-=-")
            except Exception as e:
                print("print------>",e)
                
        
            res={
                'message':"Welcome aboard! You've successfully registered."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res = {
                'message':"This email is already linked to an existing account. Please use another one."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def influencer_login(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        print(python_data, 'python_data')
        email = python_data.get('email')
        password = python_data.get('password')
        
        if models.InfluencerDetail.objects.filter(email = email).exists():
            user = models.InfluencerDetail.objects.filter(email=email).first()
            is_valid = False
            if user and user.password and password:
                if check_password(password, user.password):
                    is_valid = True
                elif user.password == password:
                    is_valid = True
                    user.password = make_password(password)
                    user.save(update_fields=['password'])

            if is_valid:
                from diabaApp.auth_helper import generate_tokens_for_influencer
                tokens = generate_tokens_for_influencer(user)
                user_id = user.id
                res={
                    'message':'Login Successfully.',
                    'influencer_id':user_id,
                    'role':'influencer',
                    'token': tokens['access_token'],
                    'access_token': tokens['access_token'],
                    'refresh_token': tokens['refresh_token'],
                }
                return JsonResponse(res, content_type= 'application/json', status=200)
            else:
                res={
                    'message':'Enter valid password.'
                }
                return JsonResponse(res, content_type= 'application/json', status=406)


        else:
            res={
                'message':'Influencer Not Found Contact Admin '
            }
            return JsonResponse(res, content_type= 'application/json', status=406)


@csrf_exempt
def influencer_register(request):
    if request.method == 'POST':
        python_data = JSONParser().parse(io.BytesIO(request.body))

        email = python_data.get('email')
        countryCode = python_data.get('countryCode')
        mobileNumber = python_data.get('mobileNumber')
        name = python_data.get('name')
        commission = python_data.get('commission')
        country = python_data.get('country')

 
        digits = "abcdefghjiklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        password = ""
        for i in range(8) :
            password += digits[math.floor(random.random() * 52)]

        now = datetime.now()
        date_time = now.strftime('%Y-%m-%d, %H:%M:%S')

        check_email = models.InfluencerDetail.objects.filter(email = email).count()
        if check_email == 0:
        
            create_influencer = models.InfluencerDetail.objects.create(
                email = email,
                countryCode = countryCode,
                mobileNumber = mobileNumber,
                name = name,
                password = make_password(password),
                commission = commission,
                country = country,
                status = 'Active',
                created_at = datetime.now()
            ).save()

            res={
                'message':"Influencer registerd successfully."
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        else:
            res = {
                'message':"This email is already linked to an existing account. Please use another one."        
                }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


# ==============================================================================
# WEBSITE AUTHENTICATION FLOW (Register / Login with OTP / Verify / Profile)
# ==============================================================================
def _check_web_otp_rate_limit(scope, identifier, limit=5, window_seconds=60):
    """Cache-based rate limiter to prevent OTP spam & brute force."""
    from django.core.cache import cache
    key = f"web_auth_rl:{scope}:{identifier}"
    count = cache.get(key, 0)
    if count >= limit:
        return False
    cache.set(key, count + 1, window_seconds)
    return True


def _send_verifyway_otp(country_code, mobile_number, otp_code):
    """Sends a 4-digit OTP via VerifyWay WhatsApp with a short timeout."""
    recipient = f"{str(country_code).strip()}{str(mobile_number).strip()}"
    url = "https://api.verifyway.com/api/v1/"
    headers = {
        "Authorization": "Bearer 1515$iwLeuAjYrEcHnD8Rs2GymuXAefPF8M5fx7wV",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "recipient": recipient,
        "type": "otp",
        "channel": "whatsapp",
        "fallback": "no",
        "code": otp_code,
        "lang": "en",
    }
    try:
        requests.post(url, json=payload, headers=headers, timeout=5)
    except Exception as e:
        print("VerifyWay OTP send error:", e)


@csrf_exempt
def web_register(request):
    """
    POST /api/web_register/
    Registers a new web customer and sends a 4-digit OTP (never returns OTP in JSON).
    """
    if request.method != "POST":
        return JsonResponse({'status': False, 'message': 'POST method required'}, status=405)

    python_data = JSONParser().parse(io.BytesIO(request.body))
    mobileNumber = str(python_data.get('mobileNumber') or '').strip()
    countryCode = str(python_data.get('countryCode') or '').strip()
    name = str(python_data.get('name') or '').strip()
    email = python_data.get('email')
    ip_address = python_data.get('ip_address') or request.META.get('REMOTE_ADDR')

    if not countryCode or not mobileNumber:
        return JsonResponse({'status': False, 'message': 'countryCode and mobileNumber are required.'}, status=400)

    if not _check_web_otp_rate_limit('register', f"{countryCode}{mobileNumber}:{ip_address}"):
        return JsonResponse({'status': False, 'message': 'Too many OTP requests. Please wait a minute.'}, status=429)

    if models.CustomerDetail.objects.filter(countryCode=countryCode, mobileNumber=mobileNumber).exists():
        return JsonResponse({
            'status': False,
            'message': 'This mobile number is already linked to an existing account. Please use another one.'
        }, status=406)

    country = resolve_customer_country(
        country_calling_code=countryCode,
        country=python_data.get('country'),
        ip_address=ip_address,
        default_country=None,
    )

    from django.utils import timezone
    date_time = timezone.now().strftime('%Y-%m-%d, %H:%M:%S')
    import secrets
    otp = ''.join(secrets.choice('123456789') for _ in range(4))
    otp = 1234 ## for testing purpose 

    models.CustomerDetail.objects.create(
        mobileNumber=mobileNumber,
        countryCode=countryCode,
        OTP=otp,
        name=name or None,
        email=email or None,
        country=country,
        deviceType='Web',
        created_at=date_time,
    )

    _send_verifyway_otp(countryCode, mobileNumber, otp)

    return JsonResponse({
        'status': True,
        'message': "You're successfully registered. Verification code sent.",
    }, status=200)


@csrf_exempt
def web_login(request):
    """
    POST /api/web_login/
    Sends a fresh 4-digit OTP to an existing web customer (never returns OTP in JSON).
    """
    if request.method != "POST":
        return JsonResponse({'status': False, 'message': 'POST method required'}, status=405)

    python_data = JSONParser().parse(io.BytesIO(request.body))
    mobileNumber = str(python_data.get('mobileNumber') or '').strip()
    countryCode = str(python_data.get('countryCode') or '').strip()
    ip_address = python_data.get('ip_address') or request.META.get('REMOTE_ADDR')

    if not countryCode or not mobileNumber:
        return JsonResponse({'status': False, 'message': 'countryCode and mobileNumber are required.'}, status=400)

    if not _check_web_otp_rate_limit('login', f"{countryCode}{mobileNumber}:{ip_address}"):
        return JsonResponse({'status': False, 'message': 'Too many OTP requests. Please wait a minute.'}, status=429)

    customer = models.CustomerDetail.objects.filter(countryCode=countryCode, mobileNumber=mobileNumber).first()
    if not customer:
        return JsonResponse({'status': False, 'message': 'This mobile number is not registered with us.'}, status=406)

    if customer.status != 'Active':
        return JsonResponse({'status': False, 'message': 'Account is inactive.'}, status=406)

    from django.utils import timezone
    date_time = timezone.now().strftime('%Y-%m-%d, %H:%M:%S')
    import secrets
    otp = ''.join(secrets.choice('123456789') for _ in range(4))
    otp = 1234 ## for testing purpose 
    
    if not customer.country:
        resolved_country = resolve_customer_country(
            country_calling_code=countryCode,
            ip_address=ip_address,
            default_country=None,
        )
        if resolved_country:
            customer.country = resolved_country

    customer.OTP = otp
    customer.lastLoginDate = date_time
    customer.save(update_fields=['OTP', 'lastLoginDate', 'country'])

    _send_verifyway_otp(countryCode, mobileNumber, otp)

    return JsonResponse({
        'status': True,
        'message': 'Verification code sent successfully.',
    }, status=200)


@csrf_exempt
def web_verify_otp(request):
    """
    POST /api/web_verify_otp/
    Verifies OTP, invalidates it (one-time use), and issues JWT access_token & refresh_token.
    """
    if request.method != "POST":
        return JsonResponse({'status': False, 'message': 'POST method required'}, status=405)

    python_data = JSONParser().parse(io.BytesIO(request.body))
    mobileNumber = str(python_data.get('mobileNumber') or '').strip()
    countryCode = str(python_data.get('countryCode') or '').strip()
    otp = str(python_data.get('otp') or '').strip()
    ip_address = request.META.get('REMOTE_ADDR')

    if not countryCode or not mobileNumber or not otp:
        return JsonResponse({'status': False, 'message': 'countryCode, mobileNumber, and otp are required.'}, status=400)

    if not _check_web_otp_rate_limit('verify', f"{countryCode}{mobileNumber}:{ip_address}", limit=10, window_seconds=60):
        return JsonResponse({'status': False, 'message': 'Too many verification attempts. Please wait a minute.'}, status=429)

    customer = models.CustomerDetail.objects.filter(countryCode=countryCode, mobileNumber=mobileNumber).first()
    if not customer:
        return JsonResponse({'status': False, 'message': 'Invalid details.'}, status=406)

    if not customer.OTP or str(customer.OTP) != otp:
        return JsonResponse({'status': False, 'message': 'Invalid OTP. Please try again.'}, status=406)

    from django.utils import timezone
    date_time = timezone.now().strftime('%Y-%m-%d, %H:%M:%S')

    # Invalidate OTP immediately so it cannot be replayed
    customer.OTP = None
    customer.lastLoginDate = date_time
    customer.save(update_fields=['OTP', 'lastLoginDate'])

    login_rec = models.CustomerLogin.objects.filter(customer_id=customer.id).first()
    if login_rec:
        login_rec.login_time = date_time
        login_rec.save(update_fields=['login_time'])
    else:
        models.CustomerLogin.objects.create(customer_id=customer.id, login_time=date_time)

    models.CustomerLoginHistory.objects.create(email=mobileNumber, login_time=date_time)

    from diabaApp.auth_helper import generate_tokens_for_customer
    tokens = generate_tokens_for_customer(customer)
    serializer = CustomerDetailSerializer(customer).data

    return HttpResponse(JSONRenderer().render({
        'status': True,
        'message': 'Verification completed successfully.',
        'data': serializer,
        'token': tokens['access_token'],
        'access_token': tokens['access_token'],
        'refresh_token': tokens['refresh_token'],
        'expires_in': tokens['expires_in'],
    }), content_type='application/json', status=200)


@csrf_exempt
def web_profile(request):
    """
    GET / POST /api/web_profile/
    Strictly requires Authorization: Bearer <access_token> and returns the logged-in customer profile.
    """
    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        serializer = CustomerDetailSerializer(req.customer).data
        return HttpResponse(JSONRenderer().render({
            'status': True,
            'message': 'Profile retrieved successfully.',
            'data': serializer,
        }), content_type='application/json', status=200)

    return _inner(request)


@csrf_exempt
def web_profile_update(request):
    """
    POST / PUT / PATCH /api/web_profile_update/
    Strictly requires Authorization: Bearer <access_token> and updates the logged-in customer profile.
    """
    if request.method not in ("POST", "PUT", "PATCH"):
        return JsonResponse({'status': False, 'message': 'POST, PUT, or PATCH method required'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        data = {}
        if req.body:
            try:
                parsed = JSONParser().parse(io.BytesIO(req.body))
                if isinstance(parsed, dict):
                    data.update(parsed)
            except Exception:
                pass
        if not data and req.POST:
            data = req.POST.dict()

        customer = req.customer
        updated_fields = []

        def _clean(val):
            if val in [None, 'null', 'None', 'undefined']:
                return None
            return str(val).strip()

        if 'name' in data:
            val = _clean(data.get('name'))
            if val is not None:
                customer.name = val
                updated_fields.append('name')

        if 'gender' in data:
            val = _clean(data.get('gender'))
            if val is not None:
                customer.gender = val
                updated_fields.append('gender')

        if 'country' in data:
            val = _clean(data.get('country'))
            if val is not None:
                customer.country = val
                updated_fields.append('country')

        if 'countryCode' in data:
            val = _clean(data.get('countryCode'))
            if val is not None:
                customer.countryCode = val
                updated_fields.append('countryCode')

        if 'email' in data:
            val = _clean(data.get('email'))
            if val is not None:
                if val and models.CustomerDetail.objects.filter(
                    email__iexact=val, is_deleted=False
                ).exclude(id=customer.id).exists():
                    return JsonResponse({'status': False, 'message': 'Email is already in use by another account.'}, status=409)
                customer.email = val
                updated_fields.append('email')

        if 'mobileNumber' in data:
            val = _clean(data.get('mobileNumber'))
            if val is not None:
                if val and models.CustomerDetail.objects.filter(
                    mobileNumber=val, is_deleted=False
                ).exclude(id=customer.id).exists():
                    return JsonResponse({'status': False, 'message': 'Mobile number is already in use by another account.'}, status=409)
                customer.mobileNumber = val
                updated_fields.append('mobileNumber')

        if updated_fields:
            customer.save(update_fields=list(dict.fromkeys(updated_fields)))

        serializer = CustomerDetailSerializer(customer).data
        return HttpResponse(JSONRenderer().render({
            'status': True,
            'message': 'Profile updated successfully.',
            'data': serializer,
        }), content_type='application/json', status=200)

    return _inner(request)


@csrf_exempt
def web_logout(request):
    """
    POST /api/web_logout/
    Logs out the authenticated web customer (clears CustomerLogin record).
    """
    if request.method != "POST":
        return JsonResponse({'status': False, 'message': 'POST method required'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        models.CustomerLogin.objects.filter(customer=req.customer.id).delete()
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Logged out successfully.',
            }),
            content_type='application/json',
            status=200,
        )

    return _inner(request)

