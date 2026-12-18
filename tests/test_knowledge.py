"""Local-only design references, with synthetic records."""
import hashlib
import json
import sqlite3
import unittest
from unittest.mock import patch

from forge import knowledge
from forge.chat import ChatSession
from forge.projects import Projects
from test_sensor_design import SensorFixtures


class KnowledgeTests(SensorFixtures, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.home=self.root/"fixture"
        self.home.mkdir()
        self.projects=Projects(self.root)
        self.session=ChatSession(self.root,project="demo")

    def approved(self):
        with patch("forge.engine.make_provider",return_value=self.provider()):
            rid=self.create()["id"]
            for _ in range(3):
                self.engine.advance(rid)
                self.engine.approve(rid)
            return self.engine.advance(rid)

    def search(self,q="",**kw):
        return knowledge.search(self.engine,"demo",q,home=self.home,**kw)

    def archive(self,name,data):
        return self.projects.archive("demo",self.session.id,"outputs",name,data)

    def test_approved_and_invalidated(self):
        run=self.approved()
        rows=self.search("TEST-SENSOR")["items"]
        self.assertTrue(any(row["kind"]=="器件" and "SDA" in str(row) for row in rows))
        circuit=next(row for row in rows if row["kind"]=="电路")
        self.assertIn("C902",str(circuit))
        marker="[[kb:"+circuit["key"]+"]]"
        self.assertEqual(knowledge.resolve(self.engine,"demo",marker),[
            {k:v for k,v in circuit.items() if k!="matched"}])
        (self.project/run["artifacts"]["circuit"]["path"]).write_text("changed")
        self.assertFalse(self.search("TEST-SENSOR")["items"])
        with self.assertRaises(ValueError):
            knowledge.resolve(self.engine,"demo",marker)

    def test_exclude_unreviewed(self):
        self.create()
        data=self.search(kind="电路")
        self.assertEqual(data["skipped"],1)
        self.assertFalse(data["items"])

    def test_catalog_and_sources(self):
        rows=self.search("esp32s3",kind="芯片")["items"]
        self.assertTrue(rows)
        self.assertFalse(any("S31" in row["title"] for row in rows))
        self.assertTrue(all(not row["usable"] for row in rows))
        source=self.project/"sources"/"example.txt"
        source.write_bytes(b"ABC1234 secret text")
        index=[dict(path="sources/example.txt",id="m1",title="fixture",locator="page 1",
                    sha256=hashlib.sha256(source.read_bytes()).hexdigest())]
        (source.parent/"index.json").write_text(json.dumps(index))
        data=self.search("ABC1234")
        self.assertEqual(data["total"],1)
        self.assertNotIn("secret",str(data))
        source.write_text("changed")
        self.assertEqual(self.search("ABC1234")["total"],0)

    def test_fault_and_repair_filtering(self):
        self.archive("diagnosis.json",json.dumps(dict(chip="ESP32-C3",port="SECRET",
            events=dict(i2c=4),findings=["SECRET"])))
        self.archive("repair.md","invalid")
        record=dict(target="esp32c3",events={"gpio":2},same_test=False,status="passed",
                    changes=[dict(net="BUS_SDA",actual=1,expected=4)],command="SECRET")
        self.archive("regression.md","SECRET\n```json\n"+json.dumps(record)+"\n```\n")
        data=self.search("esp32-c3")
        self.assertNotIn("SECRET",str(data))
        self.assertIn("无法比较",str(data))
        self.assertEqual(self.search("I2C",kind="故障")["total"],1)
        self.assertIn("GPIO4",self.session.command("/knowledge BUS_SDA"))

    def test_production_requires_plan(self):
        database=self.home/"factory.sqlite"
        with sqlite3.connect(database) as db:
            db.executescript("CREATE TABLE batches(batch,plan); CREATE TABLE results(batch,body);")
            for plan_id in ["a"*20,"b"*20]:
                plan=dict(build=dict(plan=plan_id,target="esp32c3"),limits={"0":{"temperature_c":[20,30]}})
                db.execute("INSERT INTO batches VALUES(?,?)",(plan_id,json.dumps(plan)))
                for status in ["不合格","待复核"]:
                    unit=dict(status=status,mac="SECRET",sn="SECRET",readings={"0":{"temperature_c":40}})
                    db.execute("INSERT INTO results VALUES(?,?)",(plan_id,json.dumps(unit)))
        self.assertFalse(self.search(kind="生产")["items"])
        self.archive("idf-build.json",json.dumps(dict(ok=True,kind="product",product_id="a"*20,target="esp32c3")))
        data=self.search("温度",kind="生产")
        self.assertEqual(data["total"],1)
        self.assertIn("超限 1 次",str(data))
        self.assertNotIn("SECRET",str(data))

    def test_historical_build_requires_all_images(self):
        files={"0x0":"a"*64,"0x1000":"b"*64,"0x3000":"c"*64}
        self.archive("idf-build.json",json.dumps(dict(ok=True,kind="product",target="esp32s3",
            files={k:dict(sha256=v) for k,v in files.items()})))
        with sqlite3.connect(self.home/"factory.sqlite") as db:
            db.executescript("CREATE TABLE batches(batch,plan); CREATE TABLE results(batch,body);")
            for name,images in [("correct",files),("different",dict(files,**{"0x0":"d"*64}))]:
                plan=dict(build=dict(plan="e"*20,target="esp32s3",files=images))
                db.execute("INSERT INTO batches VALUES(?,?)",(name,json.dumps(plan)))
                db.execute("INSERT INTO results VALUES(?,?)",(name,json.dumps(dict(status="待复核"))))
        result=self.search(kind="生产")
        self.assertEqual(result["total"],1)
        self.assertIn("correct",result["items"][0]["source"])

    def test_explicit_cross_project_and_context(self):
        self.approved()
        other=self.projects.create("另一个项目")["id"]
        self.assertFalse(knowledge.search(self.engine,other,kind="器件")["items"])
        row=knowledge.search(self.engine,other,kind="器件",others=True)["items"][0]
        with self.assertRaises(ValueError):
            knowledge.resolve(self.engine,other,"[[kb:"+row["key"]+"]]")
        self.assertTrue(knowledge.resolve(self.engine,other,"[[kb:demo:"+row["key"]+"]]"))
        goal="check [[kb:"+row["key"]+"]]"
        with patch("forge.engine.make_provider") as provider:
            provider.return_value.complete.side_effect=self.provider().complete
            run=self.engine.create(goal,workflow="esp32-sensor-design")
            self.engine.advance(run["id"])
            context=json.loads(provider.return_value.complete.call_args.args[0][1]["content"])
            self.assertEqual(context["historical_references"][0]["key"],row["key"])
            self.assertEqual(self.engine.store.get(run["id"])["status"],"waiting_approval")
