import io
import math
from django.db.models import Q
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework.parsers import JSONParser
from rest_framework.renderers import JSONRenderer

from diabaApp import models
from diabaApp.serializer import ContactUsSerializer


def _parse_request_data(request):
    data = {}
    if request.method == 'POST' and request.body:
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
def web_contactus_create(request):
    """
    Website Contact Us submission API.
    Endpoint: /api/web_contactus_create/
    Supports POST with: name, phonenumber, email, message.
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_request_data(request)
    name = str(data.get('name') or '').strip()
    phonenumber = str(data.get('phonenumber') or data.get('phone_number') or data.get('mobileNumber') or '').strip()
    email = str(data.get('email') or '').strip()
    message = str(data.get('message') or '').strip()

    if not name:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Name is required'}),
            content_type='application/json',
            status=400,
        )
    if not email and not phonenumber:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Email or phonenumber is required'}),
            content_type='application/json',
            status=400,
        )
    if not message:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Message is required'}),
            content_type='application/json',
            status=400,
        )

    obj = models.ContactUs.objects.create(
        name=name,
        phonenumber=phonenumber or None,
        email=email or None,
        message=message,
        status='Pending',
    )

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Contact request submitted successfully',
            'data': ContactUsSerializer(obj).data,
        }),
        content_type='application/json',
        status=201,
    )


@csrf_exempt
def web_contactus_list(request):
    """
    Website/Admin Contact Us listing API.
    Endpoint: /api/web_contactus_list/
    Supports GET and POST with optional: status, search, page_number, row_data.
    """
    if request.method not in ['GET', 'POST']:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_request_data(request)
    try:
        page_number = max(int(data.get('page_number') or data.get('page') or 1), 1)
    except (ValueError, TypeError):
        page_number = 1

    try:
        row_size = max(int(data.get('row_data') or data.get('row_size') or data.get('page_size') or 20), 1)
    except (ValueError, TypeError):
        row_size = 20

    qs = models.ContactUs.objects.all().order_by('-id')

    status_val = str(data.get('status') or '').strip()
    if status_val and status_val.lower() != 'null':
        qs = qs.filter(status__iexact=status_val)

    search = str(data.get('search') or '').strip()
    if search and search.lower() != 'null':
        qs = qs.filter(
            Q(name__icontains=search)
            | Q(email__icontains=search)
            | Q(phonenumber__icontains=search)
            | Q(message__icontains=search)
        )

    total_records = qs.count()
    total_pages = int(math.ceil(total_records / row_size)) if total_records > 0 else 1
    first_row = (page_number - 1) * row_size
    last_row = first_row + row_size

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Contact Us list retrieved successfully',
            'data': ContactUsSerializer(qs[first_row:last_row], many=True).data,
            'total_records': total_records,
            'current_page': page_number,
            'total_pages': total_pages,
        }),
        content_type='application/json',
        status=200,
    )


@csrf_exempt
def web_contactus_status_update(request):
    """
    Update status of a Contact Us submission.
    Endpoint: /api/web_contactus_status_update/
    Supports POST with: id, status (Pending, In Progress, Resolved, Closed).
    """
    if request.method != 'POST':
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Method not allowed'}),
            content_type='application/json',
            status=405,
        )

    data = _parse_request_data(request)
    contact_id = data.get('id')
    new_status = str(data.get('status') or '').strip()

    if not contact_id or not new_status:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'id and status are required'}),
            content_type='application/json',
            status=400,
        )

    obj = models.ContactUs.objects.filter(id=contact_id).first()
    if not obj:
        return HttpResponse(
            JSONRenderer().render({'status': False, 'message': 'Contact Us record not found'}),
            content_type='application/json',
            status=404,
        )

    obj.status = new_status
    obj.save(update_fields=['status'])

    return HttpResponse(
        JSONRenderer().render({
            'status': True,
            'message': 'Status updated successfully',
            'data': ContactUsSerializer(obj).data,
        }),
        content_type='application/json',
        status=200,
    )
