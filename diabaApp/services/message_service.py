import asyncio
from django.utils import timezone
from diabaApp.chatDBoperation.queries import create_message, update_room, get_user_details,get_message_detail

import firebase_config
from firebase_admin import messaging


async def save_message(data):

    room = data["room"]
    print("DATA SAVE=====>",data)
    print("Saving message for room:", room.chat_agent_id)
    print("Saving message for room:", room.id)

    if data.get("message_type") == "resolved":
        await update_room(room, {"is_resolved": True})
    else:
        await update_room(room, {"is_resolved": False})

    conversation_id = data.get("conversation_id")
    if conversation_id:
        get_message = await get_message_detail(conversation_id)
        if get_message:
            return get_message

    file_val = data.get("file")
    if isinstance(file_val, str):
        if file_val.startswith("https://diaba-live.s3.amazonaws.com/"):
            file_val = file_val.replace("https://diaba-live.s3.amazonaws.com/", "", 1)
        elif file_val.startswith("/media/"):
            file_val = file_val.replace("/media/", "", 1)
    if file_val in ["", "null", "None"]:
        file_val = None

    msg = await create_message({
        "user_id": data.get("user_id"),
        "admin_id": data.get("admin_id"),
        "chat_agent_id": room.chat_agent_id,
        "room_id": room.id,
        "message": data.get("message"),
        "message_french": data.get("message_french"),
        "message_type": data.get("message_type"),
        "send_by": data.get("send_by"),
        "product_id": data.get("product_id"),
        "file": file_val,
        "file_type": data.get("file_type"),
        "create_at": timezone.now(),
    })
    return msg


async def send_notification_to_customer(send_by,userID,message_body,room):
    print("send_by=-==---->",send_by)
    if send_by in ["admin","Admin","agent","Agent"]: 
        get_user = await get_user_details(userID)

        FCMToken = get_user.get("FCMToken")
        if not FCMToken:
            return

        print(" Sending FCM notification to user with token:", FCMToken)

        notification_title = "Diaba Support"
        try:
            message = messaging.Message(
            notification=messaging.Notification(
                    title = notification_title,
                    body = message_body if message_body else "New message",
                ),
                data={
                "room": str(room or ""),
                "notification_type": "support",
                "sender": str(send_by)
            },
                token=FCMToken
            )
            try:
                response = await asyncio.to_thread(messaging.send, message)

                print("Notification Sent Successfully")

            except Exception as e:
                print(f"An error occurred while sending multicast message: {e}")
        except Exception as e:
            print('Error---->',e)