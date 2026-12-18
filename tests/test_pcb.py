import unittest
from copy import deepcopy
from unittest.mock import patch

from forge import pcb, placement
from test_sensor_design import SensorFixtures


BOARD = dict(width_mm=20, height_mm=15)


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.parts = []
        self.source = dict(components={})
        for ref in ("U3","C1"):
            pads = [dict(number=str(i), net=n, x=i*5, y=0)
                    for i,n in enumerate(["VDD","GND",""],1)]
            self.parts.append(dict(ref=ref,foot=dict(uuid="pkg"),mpn="TEST",code="C1",
                                   layer=1,rotation=0,locked=False,x=0,y=0,pads=pads))
            props = {"Designator":ref,"Footprint":"pkg","Manufacturer Part":"TEST","Supplier Part":"C1"}
            self.source["components"][ref] = dict(props=props,pinInfoMap=dict(enumerate(deepcopy(pads))))
        self.geometry = dict(pkg=dict(uuid="pkg",fullBBox=dict(minX=-24,maxX=20,minY=-10,maxY=10)))
        self.sheet = dict(core="U3",rails=dict(VDD="Power",GND="Ground"))
        self.board = dict(BOARD,fixed={"U3":[10,7]},near={"C1":["U3","1"]})

    def plan(self, **changes):
        return placement.place(self.parts,self.geometry,[],self.sheet,dict(self.board,**changes))

    def test_distance_and_keepout(self):
        first,second = self.plan()
        self.assertAlmostEqual(first["x"]/placement.MM,10,places=3)
        self.assertEqual(first["rx"],24)
        self.assertEqual(second["target"],["U3","1"])
        self.assertLess(second["pad_distance_mm"],2)
        with self.assertRaises(ValueError):
            self.plan(keepouts=[[8,5,4,4]])
        with self.assertRaises(ValueError):
            self.plan(near={},fixed={"U3":[10,7],"C1":[10,7]})

    def test_bad_constraints(self):
        for change in [dict(width_mm=True),dict(height_mm=float("nan")),dict(keepouts=[[9,9,12,2]]),
                       dict(fixed={"U3":[0,0]}),dict(near={"C1":["U3","2"]}),
                       dict(near={"U4":["U3","1"]}),dict(fixed={},near={"U3":["C1","1"],"C1":["U3","1"]})]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.plan(**change)

    def test_readback_mismatch(self):
        for key,value in [("foot",{"uuid":"wrong"}),("code","C2"),("mpn","other"),("layer",2),
                          ("pads",self.parts[0]["pads"][:-1]),("locked",True)]:
            parts = deepcopy(self.parts)
            parts[0][key] = value
            with self.assertRaises(ValueError):
                placement.verify_parts(self.source,parts)
        self.parts[0]["pads"][0]["net"] = "GND"
        with self.assertRaises(ValueError):
            placement.verify_parts(self.source,self.parts)

    def test_reopened_outline_and_rotation(self):
        plan = self.plan()
        for row,part in zip(plan,self.parts):
            part.update(row)
        w,h = placement.validate_config(self.board)
        outline = [[0,0,"L",0,h,w,h,w,0,0,0]]
        def check():
            return pcb.check_result(self.board,self.source,plan,self.parts,outline)
        self.assertEqual(check(),6)
        self.parts[0]["rotation"] = 180
        with self.assertRaises(ValueError):
            check()
        self.parts[0]["rotation"] = 0
        outline[0][4] -= 1
        with self.assertRaises(ValueError):
            check()


class BoardReviewTests(SensorFixtures, unittest.TestCase):
    @patch("forge.pcb.generate",return_value=dict(ratlines=3,routed=False))
    def test_review_cache_and_changed_sources(self, generate):
        with patch("forge.engine.make_provider", return_value=self.provider()):
            rid = self.create()["id"]
            args = self.engine,"demo",rid,0,BOARD
            for _ in range(3):
                self.engine.advance(rid)
                with self.assertRaises(ValueError):
                    pcb.create(*args)
                self.engine.approve(rid)
            self.engine.advance(rid)
        generate.assert_not_called()
        with self.assertRaises(ValueError):
            pcb.create(self.engine,"demo",rid,1,BOARD)
        result = pcb.create(*args)
        self.assertEqual(result,pcb.create(*args))
        (self.project/"sources/M.txt").write_text("changed")
        with self.assertRaises(ValueError):
            pcb.create(*args)
        generate.assert_called_once()
