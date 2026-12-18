"""Isolated fixtures for the cloud trial refinement. No EDA or network."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forge import refinement as repair, schematic_api as api, part_review
from forge.projects import Projects, write_json
from test_sensor_design import SensorFixtures


class NameChecks(unittest.TestCase):
    def setUp(self):
        self.circuit = dict(bom=[dict(ref="C1", lcsc="C100", mpn="PART")],
                            components=[dict(ref="C1", pins=[dict(number="1", net="A")])],
                            library=[dict(LCSC="C100")])
        self.props = {"Designator":"C1", "Name":"PART", "Value":"10uF",
                      "Supplier Part":"C100", "Manufacturer Part":"PART"}
        self.net = dict(projectId="test", components=dict(x=dict(props=self.props,
                        pinInfoMap=dict(x=dict(number="1",net="A")))))
        self.issue = dict(type="warn", rule="ATTRMATCHCODE", primitives=[
            dict(name="C1($1I4)", sheet="page", primitiveId="component")])
        self.drc = dict(status="review", issues=[self.issue])
        self.source = dict(name="PART", template="={Value}", value="10uF")

    @patch("forge.drawing.time.sleep")
    def test_retry_only_temporary_reopen_failure(self, sleep):
        from unittest.mock import Mock
        invoke = Mock(side_effect=[RuntimeError("新工程打开失败"), True])
        self.assertTrue(repair.drawing.reopen_saved(invoke, "p"))
        self.assertEqual(invoke.call_count, 2)
        sleep.assert_called_once_with(1)
        invoke = Mock(side_effect=RuntimeError("unexpected session"))
        with self.assertRaises(RuntimeError):
            repair.drawing.reopen_saved(invoke, "p")
        invoke.assert_called_once_with(api.OPEN,"p")

    def test_rule_scope(self):
        self.assertEqual(repair.targets(self.drc,"page"), {"C1":"component"})
        for overrides in (dict(type="error"), dict(rule="FLOAT"), dict(primitives=[]),
                          dict(primitives=self.issue["primitives"]*2)):
            with self.assertRaises(ValueError):
                repair.targets(dict(self.drc, issues=[dict(self.issue,**overrides)]), "page")
        with self.assertRaises(ValueError):
            repair.targets(self.drc,"other")

    def test_never_overwrite_custom_name_or_changed_ratings(self):
        def plan():
            return repair.plan(self.circuit,self.net,{"C1":"id"},lambda op,data:self.source)
        changes = plan()
        self.assertEqual(repair.corrected(self.net, changes)["components"]["x"]["props"]["Name"],"={Value}")
        self.assertEqual(self.props["Name"],"PART")
        for key,value in (("Name","custom"),("Value","1uF"),("Supplier Part","C101")):
            with patch.dict(self.props,{key:value}), self.assertRaises(ValueError):
                plan()
        with patch.dict(self.source,template="={arbitrary}"), self.assertRaises(ValueError):
            plan()

    @patch("forge.refinement.eda.executable", return_value="offline-fixture")
    @patch("forge.refinement.eda.doctor", return_value={"mode":"ONLINE"})
    @patch("forge.refinement.drawing.editor")
    @patch("forge.refinement.drawing.read_cloud")
    def test_recover_after_save_without_writing_twice(self, read_cloud, editor, *_):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            out = base/"revision"
            write_json(base/"drc.json", self.drc)
            write_json(base/"reopened.json", self.net)
            calls = []
            live = copy.deepcopy(self.net)
            def invoke(op,data):
                calls.append(op)
                if op == api.SET_NAMES:
                    live.update(repair.corrected(live,data["changes"]))
                    return True
                return {api.OPEN:True,api.TRIAL_PAGE:dict(doc="page"),api.EXPORT:live,
                        api.DRC:[self.issue],api.NAME_SOURCE:self.source}[op]
            editor.return_value.__enter__.return_value = invoke
            def execute():
                return repair.repair(self.circuit,base,out,dict(projectId="test",manifest="fixture"))
            read_cloud.side_effect = RuntimeError("connection lost")
            with self.assertRaises(RuntimeError):
                execute()
            read_cloud.side_effect = None
            read_cloud.return_value = dict(matched=True,drc=dict(status="clean"))
            write_json(out/"reopened.json",live)
            self.assertTrue(execute()["verified"])
            live["components"]["x"]["props"]["Name"]="changed"
            with self.assertRaises(ValueError):
                execute()
            self.assertEqual(calls.count(api.SET_NAMES),1)


class PartChecks(SensorFixtures,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.mpn = "CL10A106MA8NRNC"
        self.html = ("<li>"+self.mpn+"</li>"+"".join(
            '<th scope="row">'+k+'</th><td>'+v+'</td>' for k,v in
            [("Capacitance","10.0uF"),("Tolerance","±20%"),("Rated Voltage","25.0Vdc"),
             ("Size Code","0603 (1608)"),("Temperature Characteristic","X5R(-55 ~ +85)")])).encode()
        a,b,c = self.docs
        c["library"] = [dict(LCSC="C903",Maker="SAMSUNG(三星)",MPN=self.mpn)]
        self.item = next(x for x in c["bom"] if x["ref"]=="C1")
        self.item.update(mpn=self.mpn,source_ids=["L"],footprint="0603",value="10uF",
                         ratings=dict(catalog="容值:10uF;精度:±20%;额定电压:25V;温度系数:X5R"))
        self.results = dict(sensors=dict(deliverable=a),mcu_pins=dict(deliverable=b),circuit=dict(deliverable=c))

    def test_package_suffix_and_rating_must_match(self):
        with self.assertRaises(ValueError):
            part_review.samsung_specs(self.html,self.mpn[:-1]+"D")
        for key,value in (("value","1uF"),("footprint","0805")):
            with self.assertRaises(ValueError):
                part_review.verify_specs(part_review.samsung_specs(self.html,self.mpn),dict(self.item,**{key:value}))

    @patch("forge.part_review.product_page")
    def test_archive_source_separately_and_preserve_baseline(self, fetch):
        fetch.return_value = self.html
        result = part_review.supplement(self.project,self.results,self.project)
        self.assertEqual(result["missing_refs"],0)
        self.assertFalse(result["production_ready"])
        self.assertEqual(self.item["source_ids"],["L"])
        doc = json.loads((self.project/"supplemented.json").read_text())
        source = doc["deliverable"]["sources"][-1]
        self.assertEqual(source["provenance"],"publisher_html")
        self.assertEqual((self.project/source["original"]).read_bytes(), self.html)
        part_review.check_archive(Projects(self.root), "demo", doc)
        (self.project/source["original"]).write_bytes(b"modified")
        with self.assertRaises(ValueError):
            part_review.check_archive(Projects(self.root), "demo", doc)

    @patch("forge.part_review.product_page", side_effect=TimeoutError("timeout"))
    def test_unavailable_page_retains_gap(self, fetch):
        result = part_review.supplement(self.project,self.results,self.project)
        self.assertEqual(result["missing_refs"],1)
        self.assertFalse(result["added"])
