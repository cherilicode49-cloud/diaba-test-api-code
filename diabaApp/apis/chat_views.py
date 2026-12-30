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
from django.db.models import Max, Min
from django.db.models.functions import Replace, Lower, Greatest
from django.db.models import Value
from django.utils import timezone
from django.core.cache import cache

import numpy as np
from django.contrib.postgres.search import TrigramSimilarity

from django.template.loader import get_template
from django.core.mail import send_mail
from django.contrib.auth.hashers import check_password, make_password
from django.utils.crypto import get_random_string
from diabaApp.auth_helper import get_token_from_request, decode_token, agent_token_required, admin_token_required
from diabaApp.utils import track_user_activity
from diabaApp.serializer import ChatConversionSerializer, ChatRoomSerializer, AgentInChatRoomHistorySerializer, ChatCustomerDetailSerializer, \
    AdminChatAgentDetailSerializer, ChatAgentProductDetailSerializer, UserActivitySerializer

BASE_URL = settings.BASE_URL
IMAGE_URL = settings.IMAGE_URL


@csrf_exempt
def chat_history(request):
    if request.method in ["POST", "GET"]:
        python_data = {}
        if request.body:
            try:
                python_data = JSONParser().parse(io.BytesIO(request.body))
            except Exception:
                pass

        try:
            page_number = max(int(python_data.get('page_number', 1) or request.GET.get('page_number', 1)), 1)
        except (ValueError, TypeError):
            page_number = 1

        try:
            row_size = max(int(python_data.get('row_data', 10) or request.GET.get('row_data', 10)), 1)
        except (ValueError, TypeError):
            row_size = 10

        last_row = row_size * page_number
        first_row = last_row - row_size

        room = python_data.get('room') or request.GET.get('room')
        user_type = python_data.get('user_type') or python_data.get('sender') or python_data.get('send_by') or python_data.get('role') or request.GET.get('user_type')
        user_id = python_data.get('user_id') or request.GET.get('user_id')
        agent_id = python_data.get('agent_id') or request.GET.get('agent_id')
        admin_id = python_data.get('admin_id') or request.GET.get('admin_id')

        if not user_type:
            if admin_id:
                user_type = "Admin"
            elif agent_id:
                user_type = "Agent"
            elif user_id:
                user_type = "User"

        messages_qs = models.ChatConversion.objects.filter(room__room=room).order_by("-create_at", "-id")
        total_records = messages_qs.count()

        messages = messages_qs[first_row:last_row]
        messages_serializer = ChatConversionSerializer(
            messages, 
            many=True, 
            context={
                'user_type': user_type,
                'user_id': user_id,
                'agent_id': agent_id,
                'admin_id': admin_id
            }
        ).data

        # Update Unseen Message toooo Seen
        user_type_str = str(user_type).lower() if user_type else ""
        if user_type_str in ["agent", "admin"]:
            models.ChatConversion.objects.filter(room__room=room, status="Unseen").exclude(send_by__in=["Agent", "Admin", "agent", "admin"]).update(status="Seen")
        else:
            models.ChatConversion.objects.filter(room__room=room, status="Unseen").exclude(send_by__in=["User", "user", "Customer", "customer"]).update(status="Seen")

        res = {
            'chat_data': messages_serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': int(np.ceil(total_records / row_size)) if total_records > 0 else 1
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    res = {'status': False, 'message': 'Invalid request method.'}
    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


@csrf_exempt
def chat_room_list(request):
    if request.method in ["POST", "GET"]:
        python_data = {}
        if request.body:
            try:
                python_data = JSONParser().parse(io.BytesIO(request.body))
            except Exception:
                pass

        try:
            page_number = max(int(python_data.get('page_number', 1) or request.GET.get('page_number', 1)), 1)
        except (ValueError, TypeError):
            page_number = 1

        try:
            row_size = max(int(python_data.get('row_data', 10) or request.GET.get('row_data', 10)), 1)
        except (ValueError, TypeError):
            row_size = 10

        last_row = row_size * page_number
        first_row = last_row - row_size

        room_status = python_data.get("room_status") or request.GET.get("room_status")
        search_key = python_data.get("search_key", None) or request.GET.get("search_key", None)

        filter_query = Q()
        if search_key not in [None, '', 'null']:
            filter_query = Q(user__name__icontains=search_key) | Q(user__email__icontains=search_key) | Q(user__mobileNumber__icontains=search_key)

        if room_status == "open":
            rooms = models.ChatRoom.objects.filter(filter_query, is_resolved__in=["false", "False"]).order_by("-updated_at")
        elif room_status == "unread":
            last_message_subquery = models.ChatConversion.objects.filter(
                room=OuterRef('id')
            ).order_by('-create_at')

            rooms = models.ChatRoom.objects.annotate(
                last_message_sender=Subquery(last_message_subquery.values('send_by')[:1])
            ).filter(
                filter_query,
                last_message_sender__in=["user", "User"]
            ).order_by("-updated_at")
        elif room_status == "resolved":
            rooms = models.ChatRoom.objects.filter(filter_query, is_resolved__in=["true", "True"]).order_by("-updated_at")
        else:
            rooms = models.ChatRoom.objects.filter(filter_query).order_by("-updated_at")

        total_records = rooms.count()
        rooms = rooms[first_row:last_row]
        messages_serializer = ChatRoomSerializer(rooms, many=True).data

        res = {
            'chat_data': messages_serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': int(np.ceil(total_records / row_size)) if total_records > 0 else 1
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


@csrf_exempt
def create_message(request):
    if request.method == "POST":
        python_data={}
        for i,j in request.FILES.items():
            python_data.update({i:j})
        
        for i,j in request.POST.items():
            python_data.update({i:j})

        print("python_data----crate_message--->", python_data)
        user_id = python_data.get('user_id',None)
        admin_id = python_data.get('admin_id',None)
        agent_id = python_data.get('agent_id',None)
        room = python_data.get('room',None)
        message = python_data.get('message',None)
        message_french = python_data.get('message_french',None)
        message_type = python_data.get('message_type',None)
        file = python_data.get('file',None)
        file_type = python_data.get('file_type',None)
        product_id = python_data.get('product_id',None)
        
        if user_id not in [None,'','null']:
            send_by = "User"
        elif admin_id not in [None,'','null']:
            send_by = "Admin"
        else:
            send_by = "Agent"

        # print("file linl-=-=-=-->",file)
        # print("file linl-=-=-=-->",type(file))

        if file not in [None,'','null']:
            # print("here--1")
            if isinstance(file,str):
                # print("here--2",file)
                if file and file.startswith("https://diaba-live.s3.amazonaws.com/"):
                    # print("here--3",file)
                    file = file.replace("https://diaba-live.s3.amazonaws.com/", "", 1)

                if file and file.startswith("/media/"):
                    file = file.replace("/media/","",1)
                    # print("here--4",file)

        # print("file-----------------------=====================>",file)
        
        if models.ChatRoom.objects.filter(room = room).exists():

                
            room = models.ChatRoom.objects.get(room = room)
            room_id = room.id

            room.updated_at = datetime.now()
            room.save()

            if room.chat_agent not in [None,'','null',False]:
                agent_id = room.chat_agent.id

                if message_type != "resolved":
                    room.is_resolved = False
                    room.save()
            
            else:

                #Assigning Chat Agent Automatically
                
                all_agent = models.ChatAgentDetail.objects.filter(status="Active")

                unassigned_agent_found = False
                for check_already_assigned_agent in all_agent:
                    if models.ChatRoom.objects.filter(chat_agent = check_already_assigned_agent.id).exists():
                        pass
                    else:
                        agent_id = check_already_assigned_agent.id
                        unassigned_agent_found = True
                        break

                if not unassigned_agent_found:
                    chat_room_agent = (
                        models.ChatAgentDetail.objects.annotate(
                        assigned_rooms=Count('chatroom', filter=Q(chatroom__status="Active"))
                        ).order_by('assigned_rooms').first()
                    )
                    
                    agent_id = chat_room_agent.id
                room.chat_agent_id = agent_id
                if message_type != "resolved":
                    room.is_resolved = False
                    room.save()

        else:

            if not models.ChatAgentDetail.objects.filter(status="Active").exists():
                res={
                    'message':'Agent Not Found'
                }
                return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)
            
            #Assigning Chat Agent Automatically
            
            all_agent = models.ChatAgentDetail.objects.filter(status="Active")

            unassigned_agent_found = False
            for check_already_assigned_agent in all_agent:
                if models.ChatRoom.objects.filter(chat_agent = check_already_assigned_agent.id).exists():
                    pass
                else:
                    agent_id = check_already_assigned_agent.id
                    unassigned_agent_found = True
                    break

            if not unassigned_agent_found:
                chat_room_agent = (
                    models.ChatAgentDetail.objects.annotate(
                    assigned_rooms=Count('chatroom', filter=Q(chatroom__status="Active"))
                    ).order_by('assigned_rooms').first()
                )
                print("chat_room_agent=====>",chat_room_agent)
                agent_id = chat_room_agent.id

            create_room = models.ChatRoom.objects.create(
                user_id = user_id,
                admin_id = admin_id,
                room = room,
                chat_agent_id = agent_id,
                created_at = datetime.now(),
                updated_at = datetime.now(),
            )
            create_room.save()
            room_id = create_room.id

            models.AgentInChatRoomHistory.objects.create(
                room_id = room_id,
                agent_id = agent_id,
                assigned_date = datetime.now(),
            )
        
        # print("file--==-=-=-=-=-=-=", file)

        conversation = models.ChatConversion.objects.create(
            admin_id=admin_id,
            user_id=user_id,
            chat_agent_id = agent_id,
            room_id=room_id,
            send_by=send_by,
            message = message,
            message_french = message_french,
            message_type = message_type,
            product_id = product_id,
            file = file,
            file_type = file_type,
            create_at=datetime.now(),
        )
        conversation.save()

        FCMToken = conversation.room.user.FCMToken

        if file_type in ["Audio", "audio","photo","Photo"]:
            notification_message = "*New Message"
        else:
            notification_message = message

        notification_title = "Diaba Support"

        if send_by in ["Admin","Agent"]:
            try:
                message = messaging.Message(
                notification=messaging.Notification(
                        title=notification_title,
                        body=notification_message,
                    ),
                    data={
                        "room": room,
                        "notification_type": "support",
                        "sender": send_by
                    },
                    token=FCMToken
                )
                try:
                    response = messaging.send(message)

                    print("Notification Sent Successfully")

                except Exception as e:
                    print(f"An error occurred while sending multicast message: {e}")
            except Exception as e:
                print('Error---->',e)


        # if isinstance(file, str):
        #     print("file=====>",file)
        #     if file and os.path.exists(file):
        #         print("file_name=====>",file_name)
        #         file_name = os.path.basename(file)
        #         with open(file, "rb") as f:
        #             conversation.file.save(file_name, File(f), save=True)

        # file = conversation.file.url if conversation.file not in [None,'','null'] else None

        print("file--2---->",file)
        audio_path = ""
        if file_type in ["Audio", "audio","photo","Photo"]:
            audio_path = "chat/files/"

        res={
            'room': conversation.room.id,
            'message': conversation.message,
            'message_type': conversation.message_type,
            # 'file': 'https://diaba-live.s3.amazonaws.com/'+ f'{audio_path}{file}',
            'file': f'{audio_path}{file}',
            'file_type': conversation.file_type,
            'conversation_id': conversation.id
        }

        # print("MESSGAE-=-=-=-=-REs-=-=-=-=--->",res)
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)


@csrf_exempt
def chat_room_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        print("Python_data--chat_room_update--=-->",python_data)
        id = python_data.get('id')

        if models.ChatRoom.objects.filter(id = id).exists():

            is_resolved = python_data.get('is_resolved', None)


            get_room = models.ChatRoom.objects.get(id = id)
            get_room.priority = python_data.get('priority', get_room.priority)
            if is_resolved in [True,'true']:
                get_room.is_resolved = is_resolved
            else:
                get_room.is_resolved = False

            get_room.save()

            if get_room.is_resolved in [True,'true']:
                get_room.chat_agent = None
                get_room.save()

            res = {
                'message':'ChatRoom Updated'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        
        else:
            res = {
                'message':'ChatRoom not Found'
            }
            return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=406)



@csrf_exempt
def agent_chat_room_list(request):
    if request.method in ["POST", "GET"]:
        python_data = {}
        if request.body:
            try:
                python_data = JSONParser().parse(io.BytesIO(request.body))
            except Exception:
                pass

        try:
            page_number = max(int(python_data.get('page_number', 1) or request.GET.get('page_number', 1)), 1)
        except (ValueError, TypeError):
            page_number = 1

        try:
            row_size = max(int(python_data.get('row_data', 10) or request.GET.get('row_data', 10)), 1)
        except (ValueError, TypeError):
            row_size = 10

        last_row = row_size * page_number
        first_row = last_row - row_size

        room_status = python_data.get("room_status") or request.GET.get("room_status")
        agent_id = python_data.get('agent_id', None) or request.GET.get('agent_id', None)
        search_key = python_data.get('search_key', None) or request.GET.get('search_key', None)

        print("python_data-=-agent_chat_room_list-=-->", python_data)

        filter_query = Q()
        if search_key not in [None, '', 'null']:
            filter_query = Q(user__name__icontains=search_key) | Q(user__email__icontains=search_key) | Q(user__mobileNumber__icontains=search_key)

        agent_filter = Q()
        if agent_id not in [None, '', 'null']:
            agent_filter = Q(chat_agent=agent_id)

        if room_status == "open":
            rooms = models.ChatRoom.objects.filter(filter_query, agent_filter, is_resolved__in=["false", "False"]).order_by("-updated_at")
        elif room_status == "unread":
            last_message_subquery = models.ChatConversion.objects.filter(
                room=OuterRef('id')
            ).order_by('-create_at')

            rooms = models.ChatRoom.objects.annotate(
                last_message_sender=Subquery(last_message_subquery.values('send_by')[:1])
            ).filter(
                filter_query,
                agent_filter,
                last_message_sender__in=["user", "User"]
            ).order_by("-updated_at")
        elif room_status == "resolved":
            rooms = models.ChatRoom.objects.filter(filter_query, agent_filter, is_resolved__in=["true", "True"]).order_by("-updated_at")
        else:
            rooms = models.ChatRoom.objects.filter(filter_query, agent_filter).order_by("-updated_at")

        total_records = rooms.count()
        rooms = rooms[first_row:last_row]
        messages_serializer = ChatRoomSerializer(rooms, many=True).data

        res = {
            'chat_data': messages_serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': int(np.ceil(total_records / row_size)) if total_records > 0 else 1
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)


@csrf_exempt
def chat_room_and_agent_history(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        # print("python_data-=--chat_room_and_agent_history-=-==->",python_data)

        room_id = python_data.get('room_id',None)
        previous_agents = models.AgentInChatRoomHistory.objects.filter(room__room = room_id).order_by('-assigned_date')
        previous_agents_serializer = AgentInChatRoomHistorySerializer(previous_agents, many=True).data

        res = {
            'data': previous_agents_serializer
        }
        return HttpResponse(JSONRenderer().render(res), content_type = 'application/json', status=200)
        

@csrf_exempt
def chat_assign_to_agent(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        # print("python_data-=----chat_assign_to_agent=--->", python_data)

        room_id = python_data.get('room_id',None)
        agent_id = python_data.get('agent_id',None)
        note = python_data.get('note',None)

        if models.ChatRoom.objects.filter(room = room_id).exists():
            assign_agent = models.ChatRoom.objects.get(room = room_id)

            if models.AgentInChatRoomHistory.objects.filter(agent = assign_agent.chat_agent.id, room = assign_agent.id):
                current_assigned_agent = models.AgentInChatRoomHistory.objects.filter(agent = assign_agent.chat_agent.id, room = assign_agent.id).first()
                current_assigned_agent.unassigned_date = datetime.now()
                current_assigned_agent.save()


            assign_agent.note = note
            assign_agent.chat_agent_id = agent_id
            assign_agent.save()

            models.AgentInChatRoomHistory.objects.create(
                room_id = assign_agent.id,
                agent_id = agent_id,
                assigned_date = datetime.now(),
            )

            res={
                'message':'New Agent to Chat'
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        else:
            res={
                'message':'Chat Room not found'
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
 
@csrf_exempt
def user_new_message_count(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        customer = python_data.get('customer')
        if not customer or customer in ['null', 'None']:
            res = {
                'message_count': 0,
                'cart_count': 0
            }
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

        cache_key = f"user_msg_cart_count_{customer}"
        cached_res = cache.get(cache_key)
        if cached_res is not None:
            return HttpResponse(JSONRenderer().render(cached_res), content_type='application/json', status=200)

        message_count = models.ChatConversion.objects.filter(user=customer, status="Unseen").exclude(send_by="User").count()
        
        cart_count = sum(
            int(qty) if qty not in [None, '', 'null'] else 0
            for qty in models.CartDetail.objects.filter(
                customer=customer,
                product__status='Active'
            ).values_list('quantity', flat=True)
        )

        res = {
            'message_count': message_count,
            'cart_count': cart_count
        }
        cache.set(cache_key, res, 3)
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)       


@csrf_exempt
def user_assigned_agent_list(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        # print("python_data-=-=--->",python_data)

        agent_id = python_data.get('agent_id', None)

        if agent_id not in [None,'','null']:
            user_id_list = models.ChatRoom.objects.filter(chat_agent = agent_id).values_list('user', flat=True)
            user_list = models.CustomerDetail.objects.filter(id__in=user_id_list)
            user_list_serializer = ChatCustomerDetailSerializer(user_list, many = True).data

            res={
                'data':user_list_serializer,
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
            
        else:
            res={
                'message':'Agent Not Found',
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)



@csrf_exempt
def chat_agent_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        # print("python_data-=-=-=-chat_agent_update-=-=-=->", python_data)

        id = python_data.get('id')

        email = python_data.get('email')
        countryCode = python_data.get('countryCode')
        mobileNumber = python_data.get('mobileNumber')
        agent_type = python_data.get('agent_type')
        name = python_data.get('name')

        if models.ChatAgentDetail.objects.filter(id = id):
            get_agent = models.ChatAgentDetail.objects.get(id = id)
            get_agent.email = email
            get_agent.countryCode = countryCode
            get_agent.mobileNumber = mobileNumber
            get_agent.agent_type = agent_type
            get_agent.mobileNumber = mobileNumber
            get_agent.name = name
            get_agent.save()

            res={
                'message':'Chat Agent Updated'
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        
        else:
            res={
                'message':'Chat Agent not Found'
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)


@csrf_exempt
def chat_agent_list(request):
    if request.method == "POST":
        agent_list = models.ChatAgentDetail.objects.all().order_by('-id')
        agent_list_serializer = AdminChatAgentDetailSerializer(agent_list, many=True).data

        res={
            'data':agent_list_serializer
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt     
def chat_agent_status_update(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))
        
        # print("python_data-=-=-=- chat_agent_update-=-=-=->", python_data)

        id = python_data.get('id')
        status = python_data.get('status')

        if models.ChatAgentDetail.objects.filter(id = id):
            get_agent = models.ChatAgentDetail.objects.get(id = id)
            get_agent.status = status
            get_agent.save()

            res={
                'message':f'Agent {status}'
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=200)
        else:
            res={
                'message':'Chat Agent not Found'
            }
            json_data = JSONRenderer().render(res)
            return HttpResponse(json_data, content_type= 'application/json', status=406)      


@csrf_exempt
def chat_agent_password_change(request):
    if request.method == "POST":
        python_data = JSONParser().parse(io.BytesIO(request.body))

        is_agent_token = False
        agent_id = python_data.get('agent_id', None)
        token = get_token_from_request(request)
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
            if decoded.get('role') == 'chat_agent' and decoded.get('agent_id'):
                agent_id = decoded['agent_id']
                is_agent_token = True

        new_password = python_data.get('new_password', None)
        old_password = python_data.get('old_password', None) or python_data.get('current_password', None)
        confirm_password = python_data.get('confirm_password', None)

        if not new_password or len(str(new_password)) < 6:
            return HttpResponse(
                JSONRenderer().render({'message': 'new_password must be at least 6 characters.'}),
                content_type='application/json',
                status=400,
            )

        if confirm_password is not None and str(confirm_password) != str(new_password):
            return HttpResponse(
                JSONRenderer().render({'message': 'new_password and confirm_password do not match.'}),
                content_type='application/json',
                status=400,
            )

        get_agent = models.ChatAgentDetail.objects.filter(id=agent_id).first()
        if not get_agent:
            return HttpResponse(
                JSONRenderer().render({'message': 'Agent Not Exist'}),
                content_type='application/json',
                status=406,
            )

        if old_password is not None and str(old_password) != '':
            if new_password == old_password:
                return HttpResponse(
                    JSONRenderer().render({'message': 'Old Password and New Password Cannot be same'}),
                    content_type='application/json',
                    status=406,
                )
            is_old_valid = bool(
                get_agent.password
                and (check_password(str(old_password), get_agent.password) or str(old_password) == get_agent.password)
            )
            if not is_old_valid:
                return HttpResponse(
                    JSONRenderer().render({'message': 'Incorrect Current Password'}),
                    content_type='application/json',
                    status=406,
                )
        elif not is_agent_token:
            return HttpResponse(
                JSONRenderer().render({'message': 'old_password is required.'}),
                content_type='application/json',
                status=400,
            )

        get_agent.password = make_password(str(new_password))
        get_agent.is_verified = True
        get_agent.save(update_fields=['password', 'is_verified'])

        track_user_activity(
            action_type='CHAT_AGENT_PASSWORD_UPDATE',
            metadata={
                'role': 'chat_agent',
                'agent_id': get_agent.id,
                'agent_email': get_agent.email,
                'agent_name': get_agent.name,
            },
            ip_address=request.META.get('REMOTE_ADDR'),
        )

        return HttpResponse(
            JSONRenderer().render({'status': True, 'message': 'Password Updated Successfully'}),
            content_type='application/json',
            status=200,
        )


@csrf_exempt
def chat_agent_credentials_resend(request):
    if request.method == 'POST':
        token = get_token_from_request(request)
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

        python_data = JSONParser().parse(io.BytesIO(request.body))
        id = python_data.get('id') or python_data.get('agent_id')
        agent = models.ChatAgentDetail.objects.filter(id=id).first()
        if not agent:
            return HttpResponse(
                JSONRenderer().render({'message': 'Chat Agent Not Found'}),
                content_type='application/json',
                status=406,
            )

        # Stored agent.password is a one-way PBKDF2 hash; generate a fresh password,
        # email it, and update the stored hash only if email succeeds.
        new_password = get_random_string(10)
        try:
            context = {
                'agent_email': agent.email,
                'agent_password': new_password,
                'agent_name': agent.name,
                'current_year': datetime.now().year,
            }
            htmlgen = get_template("resend_agent_creds.html").render(context)
            send_mail(
                subject='Diaba - Team Onboarding',
                message=f'Email: {agent.email}\nPassword: {new_password}',
                from_email=settings.EMAIL_HOST_USER,
                recipient_list=[agent.email],
                fail_silently=False,
                html_message=htmlgen,
            )
            agent.password = make_password(new_password)
            agent.save(update_fields=['password'])
        except Exception as e:
            return HttpResponse(
                JSONRenderer().render({'status': False, 'message': f'Failed to send credentials email: {e}'}),
                content_type='application/json',
                status=500,
            )

        return HttpResponse(
            JSONRenderer().render({'status': True, 'message': 'Chat Agent credentials resent successfully.'}),
            content_type='application/json',
            status=200,
        )


@csrf_exempt
def senior_chat_agent_list(request):
    if request.method in ["POST", "GET"]:
        python_data = {}
        if request.body:
            try:
                python_data = JSONParser().parse(io.BytesIO(request.body))
            except Exception:
                pass

        try:
            page_number = max(int(python_data.get('page_number', 1) or request.GET.get('page_number', 1)), 1)
        except (ValueError, TypeError):
            page_number = 1

        try:
            row_size = max(int(python_data.get('row_data', 10) or request.GET.get('row_data', 10)), 1)
        except (ValueError, TypeError):
            row_size = 10

        last_row = row_size * page_number
        first_row = last_row - row_size

        search_key = python_data.get('search_key', None) or request.GET.get('search_key', None)
        filter_query = Q(agent_type='senior')
        if search_key not in [None, '', 'null']:
            filter_query &= (Q(name__icontains=search_key) | Q(email__icontains=search_key) | Q(mobileNumber__icontains=search_key))

        total_records = models.ChatAgentDetail.objects.filter(filter_query).count()
        agent_list = models.ChatAgentDetail.objects.filter(filter_query).order_by('-id')[first_row:last_row]
        agent_list_serializer = AdminChatAgentDetailSerializer(agent_list, many=True).data

        res = {
            'data': agent_list_serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': int(np.ceil(total_records / row_size)) if total_records > 0 else 1
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type='application/json', status=200)



@csrf_exempt
def chat_agent_product_list(request):
    python_data = JSONParser().parse(io.BytesIO(request.body))
    
    print("python_data--chat_agent_product_list--->", python_data)

    today = timezone.now()

    page_number = int(python_data.get('page_number', 1))
    row_size = int(python_data.get('row_data', 10))
    last_row = row_size * page_number
    first_row = last_row - row_size

    


    category_name = python_data.get('category_name', None)
    search_key = python_data.get('search_key', None)
    subcategory_name = python_data.get('subcategory_name', None)
    status = python_data.get('status', None)

    filter_condition = Q()

    if search_key == '':
        res = {
            'data': []
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)
    else:

        if category_name not in [None, '', 'null']:

            filter_condition &= Q(
                category__category=category_name
            )

        if subcategory_name not in [None, '', 'null']:

            filter_condition &= Q(
                subcategory__subcategory=subcategory_name
            )

        if status not in [None, '', 'null']:

            filter_condition &= Q(
                status=status
            )

        products = models.ProductDetail.objects.annotate(

            clean_product_name=Lower(
                Replace(
                    'product_name',
                    Value(' '),
                    Value('')
                )
            ),

            clean_product_name_french=Lower(
                Replace(
                    'product_name_french',
                    Value(' '),
                    Value('')
                )
            ),

            clean_refpro=Lower(
                Replace(
                    'refpro',
                    Value(' '),
                    Value('')
                )
            ),

            clean_product_code=Lower(
                Replace(
                    'product_code',
                    Value(' '),
                    Value('')
                )
            ),
        )

        # -----------------------------------
        # SMART SEARCH
        # -----------------------------------
        search_clean = ""

        if search_key not in [None, '', 'null']:

            search_clean = search_key.strip().replace(" ", "").lower()

            products = products.annotate(

                similarity=Greatest(

                    TrigramSimilarity(
                        'clean_product_name',
                        search_clean
                    ),

                    TrigramSimilarity(
                        'clean_product_name_french',
                        search_clean
                    ),

                    TrigramSimilarity(
                        'clean_refpro',
                        search_clean
                    ),

                    TrigramSimilarity(
                        'clean_product_code',
                        search_clean
                    ),
                )

            ).filter(
                similarity__gt=0.1
            )

        # -----------------------------------
        # TOTAL RECORDS
        # -----------------------------------
        total_records = (
            products
            .filter(
                filter_condition,
                product_verification='Approved'
            )
            .exclude(status='bulk')
            .count()
        )

        # -----------------------------------
        # TOTAL PENDING
        # -----------------------------------
        total_pending_records = models.ProductDetail.objects.filter(
            product_verification='Pending'
        ).count()

        # -----------------------------------
        # FINAL PRODUCT QUERY
        # -----------------------------------
        all_product = (
            products
            .filter(
                filter_condition,
                product_verification='Approved'
            )
            .exclude(status='bulk')
            .distinct()
        )

        # -----------------------------------
        # ORDERING
        # -----------------------------------
        if search_clean:

            all_product = all_product.order_by(
                '-similarity',
                '-id'
            )

        else:

            all_product = all_product.order_by(
                '-id'
            )

        # -----------------------------------
        # PAGINATION
        # -----------------------------------
        all_product = all_product[first_row:last_row]

        # -----------------------------------
        # SERIALIZER DATA
        # -----------------------------------
        list_data = []

        for product in all_product:

            price_data = models.ProductModelVariant.objects.filter(
                product=product
            ).aggregate(
                max_price=Max('price'),
                min_price=Min('price')
            )

            serializer = ChatAgentProductDetailSerializer(
                product
            ).data

            serializer.update({
                'max_price': price_data['max_price'],
                'min_price': price_data['min_price']
            })

            list_data.append(serializer)
        print(filter_condition, 'filter_conditionfilter_condition')
        res = {
            'data': list_data ,
            'total_records':total_records,
            'current_page':page_number,
            'total_pages': int(np.ceil(total_records/row_size)),
        }
        json_data = JSONRenderer().render(res)
        return HttpResponse(json_data, content_type= 'application/json', status=200)


@csrf_exempt
def delete_chat_message(request):
    if request.method == "POST":
        try:
            python_data = JSONParser().parse(io.BytesIO(request.body))
            message_id = python_data.get('message_id') or python_data.get('id') or python_data.get('conversation_id')
            user_type = python_data.get('user_type') or python_data.get('sender')
            user_id = python_data.get('user_id')
            agent_id = python_data.get('agent_id')

            if not message_id:
                res = {'status': 'error', 'message': 'message_id is required'}
                return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

            msg = models.ChatConversion.objects.filter(id=message_id).first()
            if not msg:
                res = {'status': 'error', 'message': 'Message not found'}
                return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=404)

            if msg.is_deleted:
                res = {'status': 'error', 'message': 'Message is already deleted'}
                return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

            # Check 24 hour limit
            if msg.create_at:
                diff = timezone.now() - msg.create_at
                if diff.total_seconds() > 24 * 3600:
                    res = {'status': 'error', 'message': 'Message cannot be deleted after 24 hours.'}
                    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=400)

            # Permission check
            role_lower = str(user_type).lower() if user_type else ""
            msg_sender_lower = str(msg.send_by).lower() if msg.send_by else ""

            if role_lower in ["user", "customer"]:
                if msg_sender_lower not in ["user", "customer"]:
                    res = {'status': 'error', 'message': 'You can only delete your own messages.'}
                    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=403)
                if user_id and str(msg.user_id) != str(user_id):
                    res = {'status': 'error', 'message': 'Unauthorized to delete this message.'}
                    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=403)
            elif role_lower in ["agent", "chat_agent"]:
                if msg_sender_lower not in ["agent", "chat_agent"]:
                    res = {'status': 'error', 'message': 'You can only delete messages sent by agent.'}
                    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=403)
                if agent_id and str(msg.chat_agent_id) != str(agent_id):
                    res = {'status': 'error', 'message': 'Unauthorized to delete this message.'}
                    return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=403)

            msg.is_deleted = True
            msg.deleted_at = timezone.now()
            msg.deleted_by = user_type if user_type else msg.send_by
            msg.save()

            res = {
                'status': 'success',
                'message': 'Message deleted successfully',
                'data': {
                    'id': msg.id,
                    'room': msg.room.room if msg.room else None,
                    'is_deleted': True,
                    'deleted_at': msg.deleted_at.strftime('%Y-%m-%d %H:%M:%S') if msg.deleted_at else "",
                    'deleted_by': msg.deleted_by
                }
            }
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

        except Exception as e:
            res = {'status': 'error', 'message': str(e)}
            return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=500)
    else:
        res = {'status': 'error', 'message': 'Method not allowed'}
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=405)


def _extract_chat_agent_params(request):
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
@agent_token_required
def chat_agent_activity_track(request):
    """
    POST /api/chat_agent_activity_track/
    JWT-authenticated endpoint to track chat agent activity (login, password change, room/message actions).
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'POST method required'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_chat_agent_params(request)
    action_type = str(params.get('action_type') or '').strip()
    if not action_type:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'action_type is required.'}),
            content_type='application/json',
            status=400,
        )

    agent = request.agent
    extra_meta = params.get('metadata') if isinstance(params.get('metadata'), dict) else {}
    merged_meta = {
        **extra_meta,
        'role': 'chat_agent',
        'agent_id': agent.id,
        'agent_email': agent.email,
        'agent_name': agent.name,
    }

    activity = track_user_activity(
        action_type=action_type[:50],
        product_id=params.get('product_id') or params.get('product'),
        product_name=params.get('product_name'),
        search_keyword=params.get('search_keyword') or params.get('search'),
        category_name=params.get('category_name'),
        metadata=merged_meta,
        device_id=params.get('device_id'),
        device_type=params.get('device_type'),
        ip_address=params.get('ip_address') or request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0].strip() or request.META.get('REMOTE_ADDR'),
        country=params.get('country'),
    )

    if not activity:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Failed to record chat agent activity.'}),
            content_type='application/json',
            status=500,
        )

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Chat agent activity tracked successfully.',
            'activity_id': activity.id,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
@admin_token_required
def chat_agent_activity_list(request):
    """
    GET / POST /api/chat_agent_activity_list/
    Admin JWT-authenticated endpoint to list tracked chat agent activities.
    """
    if request.method not in ('GET', 'POST'):
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    params = _extract_chat_agent_params(request)
    try:
        page_number = max(int(params.get('page_number') or params.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1
    try:
        row_size = max(int(params.get('row_data') or params.get('row_size') or params.get('page_size') or 20), 1)
    except (ValueError, TypeError):
        row_size = 20

    qs = models.UserActivity.objects.filter(metadata__role='chat_agent').order_by('-id')
    agent_id = params.get('agent_id') or params.get('id')
    if agent_id not in [None, '', 'null']:
        try:
            qs = qs.filter(metadata__agent_id=int(agent_id))
        except (ValueError, TypeError):
            pass

    action_type = str(params.get('action_type') or '').strip()
    if action_type:
        qs = qs.filter(action_type__iexact=action_type)

    total_records = qs.count()
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 0
    last_row = row_size * page_number
    first_row = last_row - row_size

    data = UserActivitySerializer(qs[first_row:last_row], many=True).data
    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'data': data,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


def _get_or_create_web_customer_room(customer):
    """Get or create ChatRoom (`room_<customer_id>`) and auto-assign an active agent if unassigned."""
    room_name = f"room_{customer.id}"
    room_obj = models.ChatRoom.objects.filter(room=room_name).select_related('chat_agent').first()
    if room_obj:
        return room_obj, False

    agent_id = None
    all_agents = models.ChatAgentDetail.objects.filter(status="Active")
    for ag in all_agents:
        if not models.ChatRoom.objects.filter(chat_agent=ag.id).exists():
            agent_id = ag.id
            break
    if agent_id is None:
        least_busy = (
            models.ChatAgentDetail.objects.filter(status="Active")
            .annotate(assigned_rooms=Count('chatroom', filter=Q(chatroom__status="Active")))
            .order_by('assigned_rooms')
            .first()
        )
        if least_busy:
            agent_id = least_busy.id

    room_obj = models.ChatRoom.objects.create(
        user_id=customer.id,
        chat_agent_id=agent_id,
        room=room_name,
        status="Active",
    )
    return room_obj, True


@csrf_exempt
def web_chat_room(request):
    """
    GET / POST /api/web_chat_room/
    Strictly requires Authorization: Bearer <access_token>.
    Returns (or initializes) the web customer's chat room (`room_<customer_id>`) and assigned agent info.
    """
    if request.method not in ["GET", "POST"]:
        return JsonResponse({'status': False, 'message': 'Method not allowed'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        customer = req.customer
        room_obj, created = _get_or_create_web_customer_room(customer)
        agent = room_obj.chat_agent
        unseen_count = models.ChatConversion.objects.filter(
            room=room_obj, status="Unseen"
        ).exclude(send_by__in=["User", "user", "Customer", "customer"]).count()

        res = {
            'status': True,
            'message': 'Chat room ready',
            'data': {
                'id': room_obj.id,
                'room': room_obj.room,
                'user_id': customer.id,
                'is_resolved': bool(room_obj.is_resolved),
                'status': room_obj.status,
                'unseen_count': unseen_count,
                'created': created,
                'agent': {
                    'id': agent.id,
                    'name': agent.name,
                    'email': agent.email,
                    'mobileNumber': agent.mobileNumber,
                } if agent else None,
            },
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    return _inner(request)


@csrf_exempt
def web_chat_history(request):
    """
    GET / POST /api/web_chat_history/
    Strictly requires Authorization: Bearer <access_token>.
    Returns paginated chat history for the authenticated web customer and marks unseen agent/admin messages as Seen.
    """
    if request.method not in ["GET", "POST"]:
        return JsonResponse({'status': False, 'message': 'Method not allowed'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        data = _extract_chat_agent_params(req)
        try:
            page_number = max(int(data.get('page_number') or 1), 1)
        except (ValueError, TypeError):
            page_number = 1
        try:
            row_size = max(int(data.get('row_data') or 20), 1)
        except (ValueError, TypeError):
            row_size = 20

        customer = req.customer
        room_name = f"room_{customer.id}"
        messages_qs = models.ChatConversion.objects.filter(room__room=room_name).order_by("-create_at", "-id")
        total_records = messages_qs.count()
        first_row = (page_number - 1) * row_size
        last_row = first_row + row_size

        messages_serializer = ChatConversionSerializer(
            messages_qs[first_row:last_row],
            many=True,
            context={'user_type': 'User', 'user_id': customer.id},
        ).data

        models.ChatConversion.objects.filter(
            room__room=room_name, status="Unseen"
        ).exclude(send_by__in=["User", "user", "Customer", "customer"]).update(status="Seen")

        res = {
            'status': True,
            'room': room_name,
            'chat_data': messages_serializer,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': int(math.ceil(total_records / row_size)) if total_records > 0 else 1,
        }
        return HttpResponse(JSONRenderer().render(res), content_type='application/json', status=200)

    return _inner(request)


@csrf_exempt
def web_chat_send_message(request):
    """
    POST /api/web_chat_send_message/
    Strictly requires Authorization: Bearer <access_token>.
    Sends a text, file, or product message as the logged-in web customer.
    """
    if request.method != "POST":
        return JsonResponse({'status': False, 'message': 'Method not allowed'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        customer = req.customer
        data = _extract_chat_agent_params(req)
        message = data.get('message')
        message_french = data.get('message_french')
        message_type = data.get('message_type') or 'text'
        file = req.FILES.get('file') or data.get('file')
        file_type = data.get('file_type')
        product_id = data.get('product_id')

        if message in [None, '', 'null'] and file in [None, '', 'null'] and product_id in [None, '', 'null']:
            return JsonResponse({'status': False, 'message': 'message, file, or product_id is required'}, status=400)

        if isinstance(file, str):
            if file.startswith("https://diaba-live.s3.amazonaws.com/"):
                file = file.replace("https://diaba-live.s3.amazonaws.com/", "", 1)
            if file.startswith("/media/"):
                file = file.replace("/media/", "", 1)

        room_obj, _ = _get_or_create_web_customer_room(customer)
        room_obj.updated_at = datetime.now()
        if message_type != "resolved":
            room_obj.is_resolved = False
        room_obj.save()

        chat_msg = models.ChatConversion.objects.create(
            user_id=customer.id,
            chat_agent_id=room_obj.chat_agent_id,
            room_id=room_obj.id,
            send_by="User",
            message=None if message in [None, '', 'null'] else str(message),
            message_french=None if message_french in [None, '', 'null'] else str(message_french),
            message_type=message_type,
            file=None if file in [None, '', 'null'] else file,
            file_type=None if file_type in [None, '', 'null'] else file_type,
            product_id=int(product_id) if product_id not in [None, '', 'null'] else None,
            status="Unseen",
            create_at=timezone.now(),
        )

        serialized = ChatConversionSerializer(chat_msg, context={'user_type': 'User', 'user_id': customer.id}).data
        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Message sent successfully',
                'room': room_obj.room,
                'data': serialized,
            }),
            content_type='application/json',
            status=201,
        )

    return _inner(request)


@csrf_exempt
def web_chat_delete_message(request):
    """
    POST /api/web_chat_delete_message/
    Strictly requires Authorization: Bearer <access_token>.
    Soft-deletes a message sent by the logged-in web customer within 24 hours.
    """
    if request.method != "POST":
        return JsonResponse({'status': False, 'message': 'Method not allowed'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        customer = req.customer
        data = _extract_chat_agent_params(req)
        message_id = data.get('message_id') or data.get('id') or data.get('conversation_id')
        if not message_id:
            return JsonResponse({'status': False, 'message': 'message_id is required'}, status=400)

        msg = models.ChatConversion.objects.filter(id=message_id).first()
        if not msg:
            return JsonResponse({'status': False, 'message': 'Message not found'}, status=404)
        if msg.is_deleted:
            return JsonResponse({'status': False, 'message': 'Message is already deleted'}, status=400)
        if str(msg.send_by or '').lower() not in ['user', 'customer'] or str(msg.user_id) != str(customer.id):
            return JsonResponse({'status': False, 'message': 'You can only delete your own messages.'}, status=403)
        if msg.create_at and (timezone.now() - msg.create_at).total_seconds() > 24 * 3600:
            return JsonResponse({'status': False, 'message': 'Message cannot be deleted after 24 hours.'}, status=400)

        msg.is_deleted = True
        msg.deleted_at = timezone.now()
        msg.deleted_by = 'User'
        msg.save(update_fields=['is_deleted', 'deleted_at', 'deleted_by'])

        return HttpResponse(
            JSONRenderer().render({
                'status': True,
                'message': 'Message deleted successfully',
                'data': {
                    'id': msg.id,
                    'room': msg.room.room if msg.room else None,
                    'is_deleted': True,
                    'deleted_at': msg.deleted_at.strftime('%Y-%m-%d %H:%M:%S'),
                    'deleted_by': msg.deleted_by,
                },
            }),
            content_type='application/json',
            status=200,
        )

    return _inner(request)


@csrf_exempt
def web_chat_unseen_count(request):
    """
    GET / POST /api/web_chat_unseen_count/
    Strictly requires Authorization: Bearer <access_token>.
    Returns unseen message count for the logged-in web customer.
    """
    if request.method not in ["GET", "POST"]:
        return JsonResponse({'status': False, 'message': 'Method not allowed'}, status=405)

    from diabaApp.auth_helper import strict_customer_token_required

    @strict_customer_token_required
    def _inner(req):
        customer = req.customer
        unseen = models.ChatConversion.objects.filter(
            user=customer.id, status="Unseen"
        ).exclude(send_by__in=["User", "user", "Customer", "customer"]).count()
        return HttpResponse(
            JSONRenderer().render({'status': True, 'message_count': unseen}),
            content_type='application/json',
            status=200,
        )

    return _inner(request)



