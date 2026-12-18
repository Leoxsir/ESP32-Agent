import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from forge import plane_review, preflight, routing
from forge.placement import validate_config
from test_routing import sample


class PlaneReviewTests(unittest.TestCase):
    def setUp(self):
        self.board = dict(width_mm=25.4,height_mm=25.4)
        self.regions = [dict(id="b",layer=2,faces=[[
            [1,1,"L",99,1,99,99,1,99],
            [40,50,"ARC",180,60,50,"ARC",180,40,50]]])]
        self.copper = dict(pours=[dict(id="b",layer=2,net="RET")],
                           lines=[dict(net="OSC",layer=1,x=350,y=500,endX=650,endY=500,width=6)],
                           vias=[dict(net="DATA",x=500,y=500,diameter=24,hole=12)])

    def sample_plane(self):
        return plane_review.sample(self.board,self.copper,self.regions,"RET",["OSC"])

    def test_arc_cutout_and_scale(self):
        r = self.sample_plane()
        self.assertEqual(r["scale"],10)
        self.assertTrue(99<=r["nets"]["OSC"]["uncovered"]<=101)
        self.copper["lines"][0].update(y=250,endY=250)
        self.assertEqual(self.sample_plane()["nets"]["OSC"]["uncovered"],0)

    def test_bad_registration_or_unsupported_contour(self):
        self.copper["vias"][0]["x"]=200
        with self.assertRaises(ValueError):
            self.sample_plane()
        self.regions[0]["faces"][0][1][2]="C"
        with self.assertRaises(ValueError):
            self.sample_plane()

    def test_wrong_layer_or_missing_pour(self):
        self.copper["lines"][0]["layer"]=2
        with self.assertRaises(ValueError):
            self.sample_plane()
        self.copper["pours"][0]["net"]="OTHER"
        with self.assertRaises(ValueError):
            self.sample_plane()

    def test_screen_uses_actual_trace_and_drill_dimensions(self):
        result=preflight.screen(self.board,self.copper,["OSC"])
        self.assertFalse(result["power_mil"]["passed"])
        self.assertEqual(result["ring_mil"]["minimum"],6)
        self.copper["vias"][0].update(x=15,hole=18)
        result=preflight.screen(self.board,self.copper,["OSC"])
        self.assertFalse(result["ring_mil"]["passed"])
        self.assertFalse(result["edge_mil"]["passed"])

    def test_only_known_memory_nets_are_accepted(self):
        config=dict(self.board,memory_clock=["DATA"])
        validate_config(config)
        props=routing.strategy(sample(),config)
        cls=next(c for c in props["engineConfig"]["classes"] if c["name"]=="memory_clock")
        self.assertEqual(cls["layers"],[1])
        for invalid in (["OSC"],["SUP"],["MISSING"]):
            with self.assertRaises(ValueError):
                routing.strategy(sample(),dict(memory_clock=invalid))
        with self.assertRaises(ValueError):
            validate_config(dict(config,top_signals=["A","A"]))

    def test_changed_pcb_invalidates_archive(self):
        with tempfile.TemporaryDirectory() as tmp, patch("forge.preflight.review",return_value={"production_ready":False}):
            # Supply independent result objects on every recheck.
            preflight.review.side_effect=lambda out:dict(production_ready=False)
            out=Path(tmp)
            disk=out/"test.epcb2"
            disk.write_bytes(b"board")
            (out/"preflight.json").write_text(json.dumps(dict(production_ready=False,
                pcb_sha256=preflight.sha256(b"board").hexdigest())))
            self.assertFalse(preflight.recheck(out,disk)["production_ready"])
            disk.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                preflight.recheck(out,disk)
