import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import threading
import urllib.request

from forge import optimize, routing
from forge.pcb import create
from forge.server import create_server
from test_routing import sample
from test_sensor_design import SensorFixtures


def candidate(name, **changes):
    row = dict(profile=name,design="one",clocks=["OSC"],coverage=.95,
               power=8,clock=10,vias=20,rejected=[],blockers=["source_format"],score=None)
    return dict(row,**changes)


class OptimizerTests(unittest.TestCase):
    def test_score_and_exclusion(self):
        good = candidate("baseline")
        short = candidate("source",clock=9,coverage=.6)
        failed = candidate("return",clock=1,vias=0,rejected=["drc"])
        self.assertEqual(optimize.rank([failed,short,good]),"baseline")
        self.assertEqual(good["score"],95.25)
        self.assertIsNone(failed["score"])
        self.assertIsNone(optimize.rank([failed,short]))

    def test_no_automatic_blockers_first_and_stable_ties(self):
        rows = [candidate("source"),candidate("baseline")]
        self.assertEqual(optimize.rank(rows),"baseline")
        rows[0].update(clock=99,blockers=[])
        self.assertEqual(optimize.rank(rows),"source")

    def test_mixed_boards_or_clock_sets_are_not_comparable(self):
        for change in (dict(design="two"),dict(clocks=["other"])):
            with self.assertRaises(ValueError):
                optimize.rank([candidate("baseline"),candidate("source",**change)])

    def test_targeted_power_stays_in_power_class(self):
        cfg = routing.strategy(sample(),{},profile="feedback",focus="SUP")["engineConfig"]
        power = [c for c in cfg["classes"] if "SUP" in c["nets"]]
        self.assertEqual(len(power),1)
        self.assertEqual(power[0]["name"],"focus_power")
        self.assertEqual(power[0]["layers"],[1])
        self.assertEqual(power[0]["widths"],[16,12,8])

    def test_focus_uses_finite_bottom_segments_excludes_ground(self):
        rows = dict(plane=dict(nets=dict(OSC=dict(missing_mm=[[2.54,2.54]]))))
        def line(net,x,layer=2):
            return dict(net=net,x=x,y=100,endX=x+100,endY=100,width=8,layer=layer)
        lines = [line("TOP",50,1),line("RET",50),line("FAR",250),line("SUP",50)]
        config = routing.strategy(sample(),{})
        with patch("forge.optimize.preflight.recheck",return_value=rows), patch(
                "forge.optimize.read",side_effect=[config,dict(lines=lines),config,dict(lines=lines[:-1])]):
            self.assertEqual(optimize.focus_net(Path(".")),"SUP")
            self.assertIsNone(optimize.focus_net(Path(".")))

    def test_failed_trials_never_recommend_and_are_not_duplicated(self):
        def interrupted(circuit,folder,board,**kwargs):
            (folder/"created.json").write_text("{}")
            raise RuntimeError("client error")
        with tempfile.TemporaryDirectory() as root, patch(
                "forge.routing.generate",side_effect=interrupted) as gen:
            out = Path(root)
            for _ in range(2):
                r = optimize.generate(sample(),out,{})
                self.assertIsNone(r["winner"])
                self.assertFalse(r["production_ready"])
            self.assertEqual(gen.call_count,3)

    def test_rejected_drc_and_unknown_format(self):
        evidence=dict(checks=dict(drc=False,source_format=False,plane_samples=False),
                      plane=dict(nets={}),diagnostics=dict(unresolved=1),
                      networks={},blockers=["drc","source_format"],metrics=dict(power_mil=dict(minimum=8)))
        data={"copper":{"vias":[]},"routing-settings":{"engineConfig":{"classes":[]}},
              "board":{},"routed-pads":[],"route-outline":{"ratlines":1},
              "route-drc":{"totalCount":1}}
        with patch("forge.optimize.preflight.recheck",return_value=evidence), patch(
                "forge.optimize.read",side_effect=lambda p,k:data[k]):
            row=optimize.evaluate(Path("baseline"))
            for key in ("drc","unknown_format_error","missing_plane"):
                self.assertIn(key,row["rejected"])


class CompareEndpointTests(SensorFixtures,unittest.TestCase):
    def test_approval_http_cache_and_stale_report(self):
        cfg=dict(width_mm=40,height_mm=30)
        with patch("forge.engine.make_provider",return_value=self.provider()):
            rid=self.create()["id"]
            for _ in range(3):
                self.engine.advance(rid)
                with self.assertRaises(ValueError):
                    create(self.engine,"demo",rid,0,cfg,optimize=True)
                self.engine.approve(rid)
            self.engine.advance(rid)
        server=create_server(self.root,0)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            url=f"http://127.0.0.1:{server.server_port}/api/runs/{rid}/optimize"
            data=json.dumps(dict(project="demo",revision=0,board=cfg)).encode()
            request=urllib.request.Request(url,data,{"X-Forge-Token":server.app_token,
                                                    "Content-Type":"application/json"})
            result=dict(winner="source",ratlines=0,production_ready=False)
            with patch("forge.optimize.generate",return_value=result) as gen:
                with urllib.request.urlopen(request,timeout=5) as response:
                    self.assertEqual(json.load(response)["winner"],"source")
                with patch("forge.optimize.compare",return_value=dict(winner="source")):
                    self.assertIn("optimize-",create(self.engine,"demo",rid,0,cfg,optimize=True)["directory"])
                with patch("forge.optimize.compare",return_value=dict(winner=None)):
                    with self.assertRaises(ValueError):
                        create(self.engine,"demo",rid,0,cfg,optimize=True)
                gen.assert_called_once()
        finally:
            server.shutdown()
            server.server_close()
            worker.join()
