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
