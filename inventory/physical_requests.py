"""Physical inventory ledger only. No calls to stock/finance services."""
import json
from collections import defaultdict
from datetime import date
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Prefetch, Exists, OuterRef
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from orders.models import Order, OrderItem
from .models import InventoryItem, Color, Size, PhysicalStockRequest as Batch, PhysicalStockRequestLine as Line

VIEW = 'inventory.view_physicalstockrequest'
ADD = 'inventory.add_physicalstockrequest'
CHANGE = 'inventory.change_physicalstockrequest'
ORDER_KINDS = {Batch.Kind.NORMAL, Batch.Kind.EXTRA}
RETURN_KINDS = {Batch.Kind.CUSTOMER_RETURN, Batch.Kind.UNUSED_RETURN}


def order_quantities(order):
    result = defaultdict(int)
    if order:
        for row in order.items.filter(shirt_item__item_type__in=InventoryItem.VARIANT_TYPES, color__isnull=False, size__isnull=False):
            result[(row.shirt_item_id, row.color_id, row.size_id)] += int(row.quantity)
    return result


def actor(user):
    return (user.get_full_name() or user.get_username())[:150]


def order_query():
    return Order.objects.filter(is_deleted=False)


@login_required
@permission_required(VIEW, raise_exception=True)
def orders_lookup(request):
    if not (request.user.has_perm(ADD) or request.user.has_perm(CHANGE)):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    q = request.GET.get('q', '').strip()[:100]
    scope = request.GET.get('scope', 'pending')
    # Only orders with positive, requestable shirt stock lines belong in the picker.
    # Filter before pagination so empty orders do not count toward totals.
    shirt_lines = OrderItem.objects.filter(
        order_id=OuterRef('pk'), shirt_item__item_type=InventoryItem.TYPE_SHIRT,
        color__isnull=False, size__isnull=False, quantity__gt=0,
    )
    orders = order_query().exclude(service_type=Order.SERVICE_FILM_ONLY).filter(Exists(shirt_lines))
    if scope == 'pending':
        orders = orders.filter(status=Order.STATUS_PENDING)
    elif scope == 'processing':
        orders = orders.filter(status=Order.STATUS_PROCESSING)
    elif scope != 'all':
        return JsonResponse({'error': 'Invalid order filter'}, status=400)
    if q:
        orders = orders.filter(Q(order_no__icontains=q) | Q(customer_name__icontains=q))
    variant_rows = OrderItem.objects.filter(
        shirt_item__item_type__in=InventoryItem.VARIANT_TYPES,
        color__isnull=False, size__isnull=False, quantity__gt=0,
    ).select_related('shirt_item', 'color').order_by('color__name', 'shirt_item__item_type')
    orders = orders.prefetch_related(Prefetch('items', queryset=variant_rows, to_attr='picker_stock_rows'))
    page = Paginator(orders.order_by('-id'), 30).get_page(request.GET.get('page', 1))
    can_view_order = request.user.has_perm('orders.view_order')
    results = []
    for o in page:
        colors = defaultdict(int)
        totals = defaultdict(int)
        for row in o.picker_stock_rows:
            item_type = row.shirt_item.item_type
            qty = int(row.quantity)
            colors[(item_type, row.color.name)] += qty
            totals[item_type] += qty
        results.append({
            'id': o.pk, 'number': o.order_no, 'status': o.get_status_display(),
            'status_code': o.status, 'customer': o.customer_name,
            'shop': o.get_order_type_display(), 'deadline': o.deadline.isoformat() if o.deadline else '',
            'quantity': str(o.total_pcs),
            'shirt_quantity': totals[InventoryItem.TYPE_SHIRT],
            'tote_quantity': totals[InventoryItem.TYPE_TOTE_BAG],
            'colors': [{'name': name, 'quantity': qty, 'type': item_type}
                       for (item_type, name), qty in colors.items()],
            'detail_url': reverse('order_detail', args=[o.pk]) if can_view_order else '',
        })
    return JsonResponse({'orders': results, 'page': page.number, 'pages': page.paginator.num_pages, 'total': page.paginator.count, 'has_next': page.has_next(), 'has_previous': page.has_previous()})


@login_required
@permission_required(VIEW, raise_exception=True)
def order_lines(request, pk):
    if not (request.user.has_perm(ADD) or request.user.has_perm(CHANGE)):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    order = get_object_or_404(order_query(), pk=pk)
    return JsonResponse({'rows': [{'item': i, 'color': c, 'size': s, 'order_qty': qty, 'quantity': '', 'reason': '', 'explanation': '', 'condition': ''} for (i,c,s),qty in order_quantities(order).items()]})


def filters(request):
    today = timezone.localdate()
    def parse(value, default):
        try: return date.fromisoformat(value)
        except (ValueError, TypeError): return default
    start = parse(request.GET.get('start'), today)
    end = parse(request.GET.get('end'), start)
    if end < start: start, end = end, start
    kind = request.GET.get('kind','')
    q = request.GET.get('q','').strip()[:100]
    qs = Batch.objects.filter(movement_date__range=(start,end)).prefetch_related('lines')
    if kind in Batch.Kind.values: qs = qs.filter(kind=kind)
    if q:
        match = Q(order_no__icontains=q)
        if q.upper().startswith('REQ-') and q[4:].isascii() and q[4:].isdigit() and len(q[4:]) <= 18: match |= Q(pk=int(q[4:]))
        qs = qs.filter(match)
    return list(qs), {'start':start.isoformat(),'end':end.isoformat(),'kind':kind,'q':q}


def metrics(): return {'out':0,'returned':0,'usable':0,'damaged':0,'net':0,'usable_net':0}


def add(m, batch, line):
    qty = line.quantity
    if batch.is_return:
        m['returned'] += qty
        m['usable' if line.condition == Line.Condition.USABLE else 'damaged'] += qty
    else: m['out'] += qty
    m['net'] = m['out'] - m['returned']
    m['usable_net'] = m['out'] - m['usable']


def summarize(batches):
    total = metrics(); groups = {x:defaultdict(metrics) for x in ('day','type','product','color','product_color','size','variant','reason','daily_product_color')}
    days = {}
    for b in batches:
        bm = metrics()
        for l in b.lines.all():
            if b.cancelled: continue
            add(bm,b,l); add(total,b,l)
            keys = {'day': b.movement_date.isoformat(), 'type': b.get_kind_display(), 'product': l.item_name, 'color': l.color_name, 'product_color':(l.item_name,l.color_name), 'daily_product_color':(b.movement_date.isoformat(),l.item_name,l.color_name), 'size':l.size_name, 'variant':(l.item_name,l.color_name,l.size_name), 'reason':l.get_reason_display() or 'Not specified'}
            for section,key in keys.items(): add(groups[section][key],b,l)
        b.totals = bm
        days.setdefault(b.movement_date,[]).append(b)
    return total, {section:dict(values) for section,values in groups.items()}, days


@login_required
@permission_required(VIEW, raise_exception=True)
def request_list(request):
    batches, f = filters(request); total, groups, days = summarize(batches)
    return render(request,'inventory/physical_request_list.html',{'filters':f,'total':total,'groups':groups,'days':days,'kinds':Batch.Kind.choices,'batch_count':len(batches),'query':request.GET.urlencode()})


def serialize(batch):
    return {'date':batch.movement_date.isoformat(),'kind':batch.kind,'order':batch.order_id,'order_no':batch.order_no,'note':batch.note,'rows':[{'item':l.item_id,'color':l.color_id,'size':l.size_id,'order_qty':l.order_qty,'quantity':l.quantity,'reason':l.reason,'explanation':l.explanation,'condition':l.condition,'item_name':l.item_name,'color_name':l.color_name,'size_name':l.size_name} for l in batch.lines.all()]}


def audit(batch,user,action,reason,previous=None):
    batch.audit = [*batch.audit, {'action':action,'at':timezone.localtime().isoformat(),'staff':actor(user),'reason':reason,'previous':previous}]


def validate(data, existing=None):
    if not isinstance(data,dict): raise ValueError('Invalid form data.')
    kind=data.get('kind'); order_id=data.get('order'); note=str(data.get('note','')).strip()
    if kind not in Batch.Kind.values: raise ValueError('Select a request type.')
    movement_date=date.fromisoformat(data.get('date',''))
    if movement_date > timezone.localdate(): raise ValueError('Movement date cannot be in the future.')
    if kind in ORDER_KINDS and not order_id: raise ValueError('Select an order.')
    if kind not in ORDER_KINDS | RETURN_KINDS: order_id=None
    order=None
    if order_id:
        order=order_query().filter(pk=int(order_id)).first()
        if not order: raise ValueError('Order not found or in trash.')
        if order.status==Order.STATUS_CANCEL and kind in ORDER_KINDS: raise ValueError('Cannot request stock for a cancelled order.')
    oq=order_quantities(order)
    if existing and order and existing.order_id == order.pk:
        for previous in existing.lines.all():
            if previous.order_qty is not None:
                oq[(previous.item_id,previous.color_id,previous.size_id)] = previous.order_qty
    rows=data.get('rows')
    if not isinstance(rows,list) or not 1<=len(rows)<=300: raise ValueError('Enter between 1 and 300 rows.')
    lines=[]
    for n,r in enumerate(rows,1):
        try:
            item=InventoryItem.objects.get(pk=int(r['item']),item_type__in=InventoryItem.VARIANT_TYPES)
            color=Color.objects.get(pk=int(r['color']))
            size=Size.objects.get(pk=int(r['size']),product_type=item.item_type)
            raw=str(r['quantity']).strip()
            if not raw.isascii() or not raw.isdigit() or not 1<=int(raw)<=999999999: raise ValueError('Enter a positive whole quantity.')
            reason=r.get('reason',''); condition=r.get('condition',''); explanation=str(r.get('explanation','')).strip()
            if reason and reason not in Line.Reason.values: raise ValueError('Invalid reason.')
            if kind==Batch.Kind.EXTRA and not reason: raise ValueError('Select an additional request reason.')
            if reason==Line.Reason.OTHER and not explanation: raise ValueError('Explain the other reason.')
            if kind in RETURN_KINDS and condition not in Line.Condition.values: raise ValueError('Select the return condition.')
            if kind in (Batch.Kind.OTHER,Batch.Kind.SAMPLE,Batch.Kind.MARKETING) and not (note or explanation): raise ValueError('Enter the purpose in the batch note or row explanation.')
            lines.append(Line(item=item,color=color,size=size,item_name=item.name,item_type=item.item_type,style=item.sample_style,color_name=color.name,size_name=size.name,order_qty=oq.get((item.pk,color.pk,size.pk),0) if order else None,quantity=int(raw),reason=reason,explanation=explanation,condition=condition if kind in RETURN_KINDS else ''))
        except (ValueError, TypeError, KeyError, AttributeError, InventoryItem.DoesNotExist, Color.DoesNotExist, Size.DoesNotExist) as exc:
            raise ValueError(f'Row {n}: {exc if isinstance(exc,ValueError) else "Select a valid product, color and size, and enter quantity."}') from exc
    return movement_date,kind,order,note,lines


def form_context(batch=None,data=None):
    return {'batch':batch,'initial':data if data is not None else serialize(batch) if batch else {'date':timezone.localdate().isoformat(),'kind':Batch.Kind.NORMAL,'order':None,'order_no':'','note':'','rows':[]}, 'catalog':{'items':list(InventoryItem.objects.filter(item_type__in=InventoryItem.VARIANT_TYPES).values('id','name','code','item_type','is_active')),'colors':list(Color.objects.values('id','name','is_active')),'sizes':list(Size.objects.values('id','name','product_type','is_active')),'kinds':list(Batch.Kind.choices),'reasons':list(Line.Reason.choices),'conditions':list(Line.Condition.choices)}}


@login_required
@permission_required((VIEW,ADD),raise_exception=True)
def request_create(request):
    return save_form(request)


@login_required
@permission_required((VIEW,CHANGE),raise_exception=True)
def request_edit(request,pk):
    return save_form(request,pk)


def save_form(request,pk=None):
    batch=get_object_or_404(Batch,pk=pk,cancelled=False) if pk else None
    if request.method=='POST':
        data=None
        try:
            data=json.loads(request.POST.get('payload',''))
            movement_date,kind,order,note,lines=validate(data,batch)
            why=request.POST.get('change_reason','').strip()
            if batch and not why: raise ValueError('Enter a reason for editing this batch.')
            with transaction.atomic():
                if batch:
                    batch=Batch.objects.select_for_update().get(pk=pk,cancelled=False)
                    audit(batch,request.user,'EDIT',why,serialize(batch))
                else:
                    batch=Batch(created_by=request.user,staff_name=actor(request.user))
                batch.movement_date=movement_date; batch.kind=kind; batch.order=order; batch.order_no=order.order_no if order else ''; batch.note=note
                batch.save()
                batch.lines.all().delete()
                for l in lines: l.batch=batch
                Line.objects.bulk_create(lines)
            messages.success(request,f'{batch.batch_no} saved. System inventory was not changed.')
            return redirect('physical_request_detail',pk=batch.pk)
        except (ValueError,TypeError,OverflowError,Batch.DoesNotExist) as exc:
            messages.error(request,str(exc))
            return render(request,'inventory/physical_request_form.html',form_context(batch,data if isinstance(data,dict) else None),status=400)
    return render(request,'inventory/physical_request_form.html',form_context(batch))


@login_required
@permission_required(VIEW,raise_exception=True)
def request_detail(request,pk):
    batch=get_object_or_404(Batch.objects.prefetch_related('lines'),pk=pk)
    total,_,_=summarize([batch])
    return render(request,'inventory/physical_request_detail.html',{'batch':batch,'total':total})


@login_required
@permission_required((VIEW,CHANGE),raise_exception=True)
@require_POST
@transaction.atomic
def request_cancel(request,pk):
    batch=get_object_or_404(Batch.objects.select_for_update(),pk=pk,cancelled=False)
    why=request.POST.get('reason','').strip()
    if not why: messages.error(request,'Cancellation reason is required.')
    else:
        audit(batch,request.user,'CANCEL',why,serialize(batch)); batch.cancelled=True; batch.save(update_fields=['cancelled','audit']); messages.success(request,'Batch cancelled. Excluded from totals; history preserved.')
    return redirect('physical_request_detail',pk=pk)


def xrow(ws, values):
    ws.append(values)
    for c in ws[ws.max_row]:
        if isinstance(c.value,str): c.data_type='s'  # prevent Excel formula injection


def sheet(wb,name,headers,rows):
    ws=wb.create_sheet(name); xrow(ws,headers)
    for row in rows: xrow(ws,row)
    for c in ws[1]: c.fill=PatternFill('solid',fgColor='795537'); c.font=Font(bold=True,color='FFFFFF'); c.alignment=Alignment(wrap_text=True)
    ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions; ws.row_dimensions[1].height=30
    for col in ws.columns:
        width=max(len(str(c.value or '')) for c in col)
        ws.column_dimensions[get_column_letter(col[0].column)].width=min(46,max(13,width+2))
    return ws


def metric_values(m): return [m[k] for k in ('out','returned','usable','damaged','net','usable_net')]


@login_required
@permission_required(VIEW,raise_exception=True)
def request_excel(request):
    batches,f=filters(request); total,groups,_=summarize(batches)
    wb=Workbook(); wb.remove(wb.active)
    headers=['Stock out','All returned','Usable returned','Damaged returned','Net physical out','Net out less usable returns']
    sheet(wb,'Summary',['Period','Group','Description',*headers],[[f"{f['start']} to {f['end']}",'Total','All active batches',*metric_values(total)]]+[[f"{f['start']} to {f['end']}",section.title(),' / '.join(key) if isinstance(key,tuple) else key,*metric_values(m)] for section,values in groups.items() for key,m in sorted(values.items())])
    sheet(wb,'Batch History',['Date','Batch','Order','Request type','Staff','Recorded at','Status','Note',*headers],[[b.movement_date,b.batch_no,b.order_no,b.get_kind_display(),b.staff_name,timezone.localtime(b.created_at).replace(tzinfo=None),'Cancelled' if b.cancelled else 'Recorded',b.note,*metric_values(b.totals)] for b in batches])
    sheet(wb,'Movement Details',['Date','Batch','Order','Type','Product','Style','Color','Size','Order qty (reference)','Actual qty','Direction','Reason','Explanation','Return condition','Staff','Status'],[[b.movement_date,b.batch_no,b.order_no,b.get_kind_display(),l.item_name,l.style,l.color_name,l.size_name,l.order_qty,l.quantity,'IN' if b.is_return else 'OUT',l.get_reason_display(),l.explanation,l.get_condition_display(),b.staff_name,'Cancelled' if b.cancelled else 'Recorded'] for b in batches for l in b.lines.all()])
    sheet(wb,'Audit History',['Batch','Action','Time','Staff','Reason','Previous record'],[[b.batch_no,a['action'],a['at'],a['staff'],a['reason'],json.dumps(a.get('previous'),ensure_ascii=False)[:32767]] for b in batches for a in b.audit])
    response=HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'); response['Content-Disposition']=f'attachment; filename="Niron_Physical_Stock_{f["start"]}_{f["end"]}.xlsx"'; wb.save(response); return response
