import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge import pcb, routing
from test_sensor_design import SensorFixtures


def sample():
    return dict(sheet_input=dict(core="IC4", rails={"RET":"Ground","SUP":"Power"}),
                design_blocks=[dict(name="clock",refs=["IC4","Y2"],status="required"),
                               dict(name="memory",refs=["IC4","U6"],status="required")],
                nets=[dict(name=n,endpoints=[dict(ref="IC4"),dict(ref=r)])
                      for n,r in [("OSC","Y2"),("DATA","U6"),("SUP","U6"),("RET","Y2")]])


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.cfg = routing.strategy(sample(),{})
        self.copper = dict(lines=[dict(net="OSC",x=0,y=0,endX=30,endY=40,width=6,layer=1)],
                           vias=[],pours=[dict(id=str(i),layer=i,net="RET") for i in (1,2)],
                           fills=[dict(id=str(i),layer=i) for i in (1,2)])
        self.drc = dict(state="passed",totalCount=0,failedItems=0,violations=[])

    def test_classes_from_actual_blocks(self):
        cfg = self.cfg["engineConfig"]
        self.assertEqual([c["nets"] for c in cfg["classes"]],[["OSC"],["DATA"],["SUP"]])
        self.assertEqual([p["net"] for p in cfg["pours"]],["RET","RET"])
        self.assertEqual(routing.lengths(self.copper)["OSC"]["mm"],1.27)

    def test_unsupported_inputs(self):
        with self.assertRaises(ValueError):
            routing.strategy(sample(),dict(keepouts=[[1,1,1,1]]))
        for reason in ("ground","rf","usb","wildcard"):
            c = sample()
            if reason=="ground":
                c["sheet_input"]["rails"]["RET2"]="Ground"
            elif reason=="wildcard":
                c["nets"][0]["name"]="A*"
            else:
                c["design_blocks"][0]["name"]=reason
            with self.assertRaises(ValueError):
                routing.strategy(c,{})

    def test_no_pass_on_missing_evidence(self):
        def ok(ratlines=0):
            return routing.verify(self.cfg,self.copper,self.drc,ratlines)["routed"]
        self.assertTrue(ok())
        self.assertFalse(ok(None))
        self.assertFalse(ok(1))
        self.drc["failedItems"]=1
        self.assertFalse(ok())
        self.drc["failedItems"]=0
        self.copper["lines"][0]["layer"]=2
        self.assertFalse(ok())
        self.copper["lines"][0]["layer"]=1
        self.copper["vias"].append(dict(net="OSC"))
        self.assertFalse(ok())
        self.copper["vias"].clear()
        self.copper["fills"].pop()
        self.assertFalse(ok())

    def test_ground_reference_needs_exact_via_net(self):
        problem = dict(severity="error",code="REF_DANGLING",type="PAD_NET",value="Ve1")
        check = dict(summary=dict(error=1),problems=[problem])
        for net,expected in [("RET","ground_via_readback"),("","unresolved"),("SUP","unresolved")]:
            self.copper["vias"]=[dict(id="Ve1",net=net)]
            self.assertEqual(routing.audit(check,self.copper,"RET")[0]["kind"],expected)

    @patch("forge.routing.time.sleep")
    def test_failed_or_partial_job_never_saves(self,sleep):
        with tempfile.TemporaryDirectory() as root:
            for state in ("canceled","failed","completed"):
                def call(action,**kwargs):
                    if action==routing.START:
                        return dict(jobId="a")
                    self.assertEqual(action,routing.STATUS)
                    return dict(jobId="a",state=state,partial=True)
                with self.assertRaises(RuntimeError):
                    routing.run_job(call,self.cfg,Path(root))


class RoutingApprovalTests(SensorFixtures,unittest.TestCase):
    @patch("forge.routing.generate",return_value=dict(ratlines=0,routed=True,format_ok=False))
    @patch("forge.pcb.generate",return_value=dict(ratlines=3,routed=False))
    def test_separate_authorization_and_cache(self,place,route):
        with patch("forge.engine.make_provider",return_value=self.provider()):
            rid=self.create()["id"]
            args=self.engine,"demo",rid,0,dict(width_mm=40,height_mm=30)
            for _ in range(3):
                self.engine.advance(rid)
                with self.assertRaises(ValueError):
                    pcb.create(*args,route=True)
                self.engine.approve(rid)
            self.engine.advance(rid)
        draft=pcb.create(*args)
        route.assert_not_called()
        first=pcb.create(*args,route=True)
        self.assertNotEqual(draft["directory"],first["directory"])
        self.assertEqual(first,pcb.create(*args,route=True))
        self.engine.revise(rid,"change","circuit")
        with self.assertRaises(ValueError):
            pcb.create(*args,route=True)
        route.assert_called_once()
        place.assert_called_once()
