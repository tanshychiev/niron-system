from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import TestCase, RequestFactory

from inventory.models import InventoryItem, InventoryBatchItem, Size, Color
from . import views
from .models import ProductionProject, FabricReceipt, BoribStock, SewingPartner


class ProductionFlowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username="flowtester", is_superuser=True)
        self.a = SewingPartner.objects.create(name="A")
        self.b = SewingPartner.objects.create(name="B")
        self.s, self.m = [Size.objects.get_or_create(code=x, defaults={"name":x})[0] for x in ("S","M")]
        item = InventoryItem.objects.create(name="Test shirt", item_type="SHIRT")
        self.p = ProductionProject.objects.create(finished_item=item, expected_qty=100)
        self.pc, self.roll = self.colour("Z1")
        self.rib = BoribStock.objects.create(color=self.pc.color, quantity_kg=Decimal("0.75"))

    def colour(self, name):
        c = Color.objects.create(name=name, code=name)
        pc = self.p.project_colors.create(color=c)
        for size in (self.s,self.m):
            pc.plan_sizes.create(project=self.p, size=size, planned_qty=50)
        rec = FabricReceipt.objects.create(supplier="test", total_goods_cost=250, fabric_name=name, color=c)
        return pc, rec.rolls.create(roll_code=name, original_qty=25, remaining_qty=25)

    def post(self, action, data, *args):
        r = RequestFactory().post("/",data)
        r.user = self.user
        r.session = {}
        r._messages = FallbackStorage(r)
        response = getattr(views,"project_"+action)(r,self.p.pk,*args)
        self.assertEqual(response.status_code,302)
        for obj in (self.p,self.roll,self.rib):
            obj.refresh_from_db()

    def add(self):
        self.post("add_roll",dict(project_color_id=self.pc.pk,roll_ids=[self.roll.pk]))

    def counts(self,s,m,prefix="cut"):
        return {f"{prefix}_{self.pc.pk}_{size.pk}":n for size,n in [(self.s,s),(self.m,m)]}

    def send(self,n,partner):
        self.post("send_sewing_inline",dict(partner_id=partner,**self.counts(n,0,"send")))

    def finish(self,s,m,left=5,rib="0.5"):
        u = self.pc.roll_usages.order_by("-pk").first()
        self.post("confirm_cutting",{**self.counts(s,m),f"remaining_{u.pk}":left,f"borib_kg_{self.pc.pk}":rib})

    def test_missing_roll_and_removal(self):
        self.post("save_cut_sizes",self.counts(10,0))
        self.assertEqual(self.p.cut_total,0)
        self.add()
        self.post("save_cut_sizes",self.counts(10,0))
        self.send(5,self.b.pk)
        self.post("remove_roll",{},self.p.roll_usages.first().pk)
        self.assertEqual(self.roll.reserved_qty,25)

    def test_sewer_and_send_limits(self):
        self.add()
        self.post("save_cut_sizes",self.counts(30,0))
        self.send(10,"")
        self.send(10,self.b.pk)
        self.send(25,self.a.pk)
        self.assertEqual(self.p.sent_total,10)
        self.assertEqual(self.p.sewing_jobs.get().partner,self.b)
        self.send(20,self.a.pk)
        self.assertEqual(self.p.sent_total,30)

    def test_same_total_and_final_edits(self):
        self.add()
        self.post("save_cut_sizes",self.counts(20,10))
        self.post("save_cut_sizes",self.counts(10,20))
        self.assertEqual(self.pc.cut_sizes.get(size=self.m).cut_qty,20)
        self.finish(40,30)
        self.assertEqual(self.p.cut_total,70)
        self.assertTrue(self.p.cutting_is_complete)
        self.finish(50,50,0,"0.75")
        self.assertEqual((self.p.cut_total,self.roll.remaining_qty,self.rib.quantity_kg),(70,5,Decimal("0.25")))

    def test_rollback_on_invalid_borib(self):
        self.add()
        self.post("save_cut_sizes",self.counts(20,0))
        self.finish(40,0,0,1)
        self.assertEqual((self.p.cut_total,self.roll.remaining_qty,self.roll.reserved_qty),(20,25,25))

    def test_unused_colour(self):
        self.add()
        pc,roll=self.colour("Z2")
        self.post("add_roll",dict(project_color_id=pc.pk,roll_ids=[roll.pk]))
        self.finish(20,0)
        roll.refresh_from_db()
        self.assertEqual((roll.remaining_qty,roll.reserved_qty),(25,0))
        self.assertTrue(self.p.cutting_is_complete)

    def test_reopen_and_reuse_partial_roll(self):
        self.add()
        self.finish(50,50)
        self.post("reopen_cutting",{})
        self.p=views._recalculate_project_status(self.p)
        self.assertFalse(self.p.cutting_is_complete)
        self.add()
        self.finish(55,50,2,"0.75")
        self.assertEqual((self.p.cut_total,self.roll.remaining_qty,self.rib.quantity_kg),(105,2,0))

    def test_early_return_and_cost(self):
        self.add()
        self.post("save_cut_sizes",self.counts(100,0))
        self.send(100,self.b.pk)
        j=self.p.sewing_jobs.get()
        self.post("receive_selected_jobs",{"selected_jobs":[j.pk],f"good_{j.pk}_{self.s.pk}":100})
        self.assertEqual(self.p.status,"PARTIAL_RETURN")
        self.assertEqual(self.roll.reserved_qty,25)
        self.finish(100,0)
        self.assertEqual(self.p.status,"COMPLETED")
        self.assertEqual(self.roll.reserved_qty,0)
        self.assertEqual(InventoryBatchItem.objects.get(color=self.pc.color).final_unit_cost,2)

    def test_correct_per_roll(self):
        self.add()
        self.finish(10,0)
        u=self.pc.roll_usages.get()
        self.post("update_fabric_remaining",{"project_color_id":self.pc.pk,f"correct_remaining_{u.pk}":"3.5"})
        self.assertEqual(self.roll.remaining_qty,Decimal("3.5"))

    def test_split_roll_leftovers_and_oversend(self):
        extra = self.roll.receipt.rolls.create(roll_code="EXTRA", original_qty=15, remaining_qty=15)
        self.post("add_roll",dict(project_color_id=self.pc.pk,roll_ids=[self.roll.pk,extra.pk]))
        fields={f"remaining_{u.pk}": (4 if u.roll_id==self.roll.pk else 1) for u in self.pc.roll_usages.all()}
        self.post("confirm_cutting",{**self.counts(10,0), **fields, f"borib_kg_{self.pc.pk}":"0.5"})
        extra.refresh_from_db()
        self.assertEqual((self.roll.remaining_qty, extra.remaining_qty),(4,1))
        self.send(11,self.a.pk)
        self.assertEqual(self.p.sent_total,0)

    def test_receive_only_chosen_sewer(self):
        self.add()
        self.post("save_cut_sizes",self.counts(30,0))
        self.send(10,self.b.pk)
        self.send(20,self.a.pk)
        j = self.p.sewing_jobs.get(partner=self.b)
        self.post("receive_selected_jobs",{"selected_jobs":[j.pk],f"good_{j.pk}_{self.s.pk}":8,
                  f"damaged_{j.pk}_{self.s.pk}":1,f"missing_{j.pk}_{self.s.pk}":1})
        self.assertEqual(self.p.sewing_jobs.get(partner=self.a).pending_total,20)
        self.assertEqual(j.pending_total,0)
        self.assertEqual(InventoryBatchItem.objects.get(color=self.pc.color).qty_received,8)
