import json
from io import BytesIO
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from orders.models import Order, OrderItem, StockConsumption
from finance.models import Expense
from .models import InventoryItem, Color, Size, InventoryBatch, InventoryBatchItem, StockLedger, PhysicalStockRequest as Batch


@override_settings(ALLOWED_HOSTS=['testserver'])
class PhysicalRequestsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user=get_user_model().objects.create_superuser('requestadmin','test@example.invalid','temporary')
        cls.item=InventoryItem.objects.create(name='Oversize test')
        cls.color=Color.objects.create(code='BLK',name='Black')
        cls.size=Size.objects.create(code='M',name='M')
        cls.day=timezone.localdate()
        cls.order=Order.objects.create(customer_name='Test',deadline=cls.day,total_pcs=30,stock_deducted=True)
        for qty in [10,20]:
            OrderItem.objects.create(order=cls.order,shirt_item=cls.item,color=cls.color,size=cls.size,quantity=qty,unit_price=3)
        purchase=InventoryBatch.objects.create(batch_no='TEST',received_date=cls.day)
        cls.stock=InventoryBatchItem.objects.create(batch=purchase,item=cls.item,color=cls.color,size=cls.size,qty_received=100,qty_arrived=100,qty_remaining=70)

    def setUp(self): self.client.force_login(self.user)

    def payload(self,kind='NORMAL',quantity=12,order=True,reason='',condition='',note=''):
        return {'kind':kind,'date':self.day.isoformat(),'order':self.order.pk if order else None,'note':note,'rows':[{'item':self.item.pk,'color':self.color.pk,'size':self.size.pk,'quantity':quantity,'order_qty':99999,'reason':reason,'condition':condition,'explanation':''}]}

    def create(self,**kwargs):
        response=self.client.post(reverse('physical_request_create'),{'payload':json.dumps(self.payload(**kwargs))})
        self.assertEqual(response.status_code,302,response.content[:300]);return Batch.objects.latest('id')

    def test_workflow_and_export_no_stock_change(self):
        before=(StockLedger.objects.count(),StockConsumption.objects.count(),Expense.objects.count())
        self.assertEqual(self.client.get(reverse('physical_request_list')).status_code,200)
        self.assertEqual(self.client.get(reverse('physical_request_create')).status_code,200)
        result=self.client.get(reverse('physical_request_order_lines',args=[self.order.pk])).json()
        self.assertEqual(result['rows'][0]['order_qty'],30)
        normal=self.create(); self.assertEqual(normal.lines.get().order_qty,30)
        extra=self.create(kind='EXTRA',quantity=3,reason='PRINT')
        self.create(kind='SAMPLE',quantity=2,order=False,note='Photo sample')
        self.create(kind='MARKETING',quantity=4,order=False,note='Campaign')
        self.create(kind='CUSTOMER_RETURN',quantity=2,condition='USABLE')
        self.create(kind='CUSTOMER_RETURN',quantity=1,condition='DAMAGED')
        response=self.client.get(reverse('physical_request_list')); self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['total'],{'out':21,'returned':3,'usable':2,'damaged':1,'net':18,'usable_net':19})
        self.assertContains(response,'Black'); self.assertContains(response,normal.batch_no)
        self.assertEqual(self.client.get(reverse('physical_request_detail',args=[normal.pk])).status_code,200)
        self.assertEqual(self.client.get(reverse('physical_request_edit',args=[normal.pk])).status_code,200)
        result=self.client.get(reverse('physical_request_excel'))
        book=load_workbook(BytesIO(result.content)); self.assertEqual(book.sheetnames,['Summary','Batch History','Movement Details','Audit History'])
        self.assertEqual(book['Summary']['D2'].value,21);self.assertEqual(book['Summary']['E2'].value,3)
        self.assertEqual(book['Movement Details'].max_row,7)
        self.assertEqual(self.client.post(reverse('physical_request_edit',args=[extra.pk]),{'payload':json.dumps(self.payload(kind='EXTRA',quantity=5,reason='PRINT')),'change_reason':'Correction'}).status_code,302)
        extra.refresh_from_db();self.assertEqual(extra.audit[0]['previous']['rows'][0]['quantity'],3)
        self.assertEqual(self.client.post(reverse('physical_request_cancel',args=[extra.pk]),{'reason':'Duplicate'}).status_code,302)
        extra.refresh_from_db();self.assertTrue(extra.cancelled);self.assertEqual(len(extra.audit),2)
        self.assertEqual(self.client.get(reverse('physical_request_list')).context['total']['out'],18)
        self.stock.refresh_from_db(); self.order.refresh_from_db()
        self.assertEqual(self.stock.qty_remaining,70);self.assertEqual(self.order.total_pcs,30); self.assertTrue(self.order.stock_deducted)
        self.assertEqual(before,(StockLedger.objects.count(),StockConsumption.objects.count(),Expense.objects.count()))

    def test_validation_and_access(self):
        for payload in [self.payload(kind='EXTRA'),self.payload(quantity=0),self.payload(kind='CUSTOMER_RETURN'),self.payload(order=False),self.payload(kind='MARKETING',order=False)]:
            self.assertEqual(self.client.post(reverse('physical_request_create'),{'payload':json.dumps(payload)}).status_code,400)
        self.assertEqual(Batch.objects.count(),0)
        self.client.force_login(get_user_model().objects.create_user('unprivileged'))
        self.assertEqual(self.client.get(reverse('physical_request_list')).status_code,403)

    def test_order_picker_filters_and_pagination(self):
        processing=Order.objects.create(customer_name='Processing customer',deadline=self.day,status=Order.STATUS_PROCESSING,total_pcs=4)
        done=Order.objects.create(customer_name='Done customer',deadline=self.day,status=Order.STATUS_DONE,total_pcs=7)
        deleted=Order.objects.create(customer_name='Deleted customer',deadline=self.day,is_deleted=True)
        for order in (processing,done,deleted):
            OrderItem.objects.create(order=order,shirt_item=self.item,color=self.color,size=self.size,quantity=4,unit_price=3)
        url=reverse('physical_request_orders')
        data=self.client.get(url).json()
        self.assertEqual([o['id'] for o in data['orders']],[self.order.pk])
        self.assertEqual(data['orders'][0]['customer'],'Test')
        self.assertEqual(data['orders'][0]['quantity'],'30.00')
        self.assertEqual([o['id'] for o in self.client.get(url,{'scope':'processing'}).json()['orders']],[processing.pk])
        all_ids={o['id'] for o in self.client.get(url,{'scope':'all'}).json()['orders']}
        self.assertEqual(all_ids,{self.order.pk,processing.pk,done.pk})
        self.assertNotIn(deleted.pk,all_ids)
        self.assertEqual([o['id'] for o in self.client.get(url,{'scope':'all','q':'Done customer'}).json()['orders']],[done.pk])
        self.assertEqual(self.client.get(url,{'scope':'invalid'}).status_code,400)
        for i in range(31):
            pending=Order.objects.create(customer_name=f'Pending {i}',deadline=self.day)
            OrderItem.objects.create(order=pending,shirt_item=self.item,color=self.color,size=self.size,quantity=1,unit_price=3)
        first=self.client.get(url).json(); second=self.client.get(url,{'page':2}).json()
        self.assertEqual(first['total'],32); self.assertEqual(len(first['orders']),30)
        self.assertTrue(first['has_next']); self.assertEqual(len(second['orders']),2)
        self.assertFalse(second['has_next']); self.assertTrue(second['has_previous'])
        self.assertContains(self.client.get(reverse('physical_request_create')),'id="pr-picker"')
        self.client.force_login(get_user_model().objects.create_user('picker-unprivileged'))
        self.assertEqual(self.client.get(url).status_code,403)

    def test_order_picker_color_counts_and_links(self):
        white = Color.objects.create(code='WHT', name='White')
        OrderItem.objects.create(order=self.order, shirt_item=self.item, color=white, size=self.size, quantity=5, unit_price=3)
        bag=InventoryItem.objects.create(name='Tote test',item_type=InventoryItem.TYPE_TOTE_BAG)
        bag_size=Size.objects.create(code='BAG',name='Bag',product_type=InventoryItem.TYPE_TOTE_BAG)
        OrderItem.objects.create(order=self.order,shirt_item=bag,color=self.color,size=bag_size,quantity=4,unit_price=3)
        url=reverse('physical_request_orders')
        row=self.client.get(url).json()['orders'][0]
        self.assertEqual(row['shirt_quantity'],35)
        self.assertEqual(row['tote_quantity'],4)
        self.assertEqual({(c['type'],c['name']):c['quantity'] for c in row['colors']},{('SHIRT','Black'):30,('SHIRT','White'):5,('TOTE_BAG','Black'):4})
        self.assertEqual(row['detail_url'],reverse('order_detail',args=[self.order.pk]))
        self.assertContains(self.client.get(reverse('physical_request_create')), 'target="_blank"')
        from django.contrib.auth.models import Permission
        limited=get_user_model().objects.create_user('picker-limited')
        limited.user_permissions.add(*Permission.objects.filter(content_type__app_label='inventory',codename__in=['view_physicalstockrequest','add_physicalstockrequest']))
        self.client.force_login(limited)
        self.assertEqual(self.client.get(url).json()['orders'][0]['detail_url'],'')

    def test_picker_excludes_orders_without_requestable_shirts(self):
        empty = Order.objects.create(customer_name='Empty', deadline=self.day, total_pcs=100)
        film = Order.objects.create(customer_name='Film only', deadline=self.day, service_type=Order.SERVICE_FILM_ONLY)
        # Simulate an old inconsistent film order to ensure service exclusion is explicit.
        OrderItem.objects.bulk_create([OrderItem(order=film, shirt_item=self.item, color=self.color, size=self.size, quantity=4)])
        printing = Order.objects.create(customer_name='Print only', deadline=self.day, service_type=Order.SERVICE_PRINT_HEATPRESS, total_pcs=20)
        zero = Order.objects.create(customer_name='Zero shirts', deadline=self.day)
        OrderItem.objects.bulk_create([OrderItem(order=zero, shirt_item=self.item, color=self.color, size=self.size, quantity=0)])
        tote = Order.objects.create(customer_name='Tote only', deadline=self.day)
        bag = InventoryItem.objects.create(name='Only tote',item_type=InventoryItem.TYPE_TOTE_BAG)
        bag_size = Size.objects.create(code='TOTE',name='Tote',product_type=InventoryItem.TYPE_TOTE_BAG)
        OrderItem.objects.create(order=tote,shirt_item=bag,color=self.color,size=bag_size,quantity=5,unit_price=3)
        url = reverse('physical_request_orders')
        for scope in ('pending','all'):
            data = self.client.get(url,{'scope':scope}).json()
            self.assertEqual(data['total'],1)
            self.assertEqual([o['id'] for o in data['orders']],[self.order.pk])
        for order in (empty,film,printing,zero,tote):
            self.assertEqual(self.client.get(url,{'scope':'all','q':order.order_no}).json()['total'],0)
        empty.status=Order.STATUS_PROCESSING
        empty.save(update_fields=['status'])
        self.assertEqual(self.client.get(url,{'scope':'processing'}).json()['total'],0)
