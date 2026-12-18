"""All device/part records below are synthetic test data, never an actual circuit design."""
import copy
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from forge.engine import Engine
from forge.runtime import prepare_workspace
from forge.design_validation import validate_design
from forge.chat import ChatSession

ROOT = Path(__file__).resolve().parent.parent


def synthetic_documents(project):
    sources = []
    for sid, kind, url in [('M', 'manufacturer', 'https://example.org/synthetic-test'), ('L', 'lcsc', 'https://www.lcsc.com/synthetic-test')]:
        path = project / 'sources' / (sid + '.txt')
        path.write_text('SYNTHETIC UNIT TEST DATA. NOT A DATASHEET OR A REAL PART.\nC901 TEST-MCU\nC902 TEST-SENSOR\nC903 TEST-CAP\nC904 TEST-RES')
        sources.append(dict(id=sid, kind=kind, url=url, title='synthetic fixture only', locator='test fixture',
                            path='sources/'+path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), retrieved_at='2026-11-02T00:00:00Z'))
    def common(phase):
        return dict(phase=phase, simulated=False, report_markdown='Synthetic structural fixture only', blocking_items=[], sources=copy.deepcopy(sources))
    a = common('sensors')
    a.update(requirements=[dict(id='F1', description='Synthetic sensor', acceptance='synthetic data')],
             sensors=[dict(id='S1', function_ids=['F1'], category='synthetic', mpn='TEST-SENSOR', quantity=1, interface='I2C', voltage='3.3V',
                           signals=[dict(name='SDA', direction='bidirectional', sharing='I2C0.SDA'),dict(name='SCL',direction='in',sharing='I2C0.SCL')], source_ids=['M'])],
             other_peripherals=[], allow_module=False)
    b = common('pins')
    b.update(mcu=dict(ref='U1', mpn='TEST-MCU', package='TEST', bare_chip=True, required_blocks=["power","reset_boot"], package_pin_count=4, source_ids=['M']),
             candidates=[dict(mpn='TEST-MCU',package='TEST',decision='selected',reason='fixture',source_ids=['M'])], single_candidate_reason='unit test',
             pin_budget=dict(required_gpio=2,available_gpio=2,reserved_gpio=0,explanation='two shared lines'),
             pins=[dict(package_pin=str(i),pin_name=name,role=['io','io','supply','ground'][i-1],function='fixture',net=name,source_ids=['M']) for i,name in enumerate(['SDA','SCL','VDD','GND'],1)],
             peripheral_links=[dict(peripheral_id='S1',signal=name,package_pin=str(i),net=name) for i,name in enumerate(['SDA','SCL'],1)])
    c = common('circuit')
    c.update(mcu_mpn='TEST-MCU',peripheral_components=[dict(peripheral_id='S1',ref='S1')],design_blocks=[dict(name=name,status='required' if name in ('power','reset_boot','sensors') else 'not_applicable', refs=['U1','S1'], nets=['SDA','SCL','VDD','GND'],rationale='synthetic unit test only',source_ids=['M'])
             for name in ('power','reset_boot','usb','clock','memory','rf','debug','sensors','interfaces_protection')], bom=[],components=[],nets=[])
    mapping={'U1':['SDA','SCL','VDD','GND'],'S1':['SDA','SCL','VDD','GND'],'C1':['VDD','GND'],'R1':['SDA','VDD'],'R2':['SCL','VDD']}
    mpns={'U1':'TEST-MCU','S1':'TEST-SENSOR','C1':'TEST-CAP','R1':'TEST-RES','R2':'TEST-RES'}
    for ref,nets in mapping.items():
        c['bom'].append(dict(ref=ref,mpn=mpns[ref],value='TEST',ratings={'test':'synthetic'},footprint='TEST',lcsc={'U1':'C901','S1':'C902','C1':'C903','R1':'C904','R2':'C904'}[ref],source_ids=['M','L']))
        c['components'].append(dict(ref=ref,pin_count=len(nets),source_ids=['M'],pins=[dict(number=str(i),name=net,net=net) for i,net in enumerate(nets,1)]))
    for name in ['SDA','SCL','VDD','GND']:
        c['nets'].append(dict(name=name,endpoints=[dict(ref=ref,pin=str(i)) for ref,nets in mapping.items() for i,net in enumerate(nets,1) if net==name]))
    return a,b,c


class SensorFixtures:
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=prepare_workspace(Path(self.tmp.name))
        self.project=self.root/'projects/demo'
        self.docs=synthetic_documents(self.project)
        self.engine=Engine(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def provider(self):
        docs={k:copy.deepcopy(v) for k,v in zip(['sensors','pins','circuit'],self.docs)}
        class Fake:
            def complete(self,messages):
                context=json.loads(messages[1]['content'])
                phase=context['step']['design_phase']
                return json.dumps(dict(summary='Synthetic test only',calls=[],deliverable=docs[phase])),{}
        return Fake()

    def create(self):
        return self.engine.create('Synthetic workflow test',workflow='esp32-sensor-design')


class SensorDesignTests(SensorFixtures, unittest.TestCase):
    def test_three_gates_and_no_schematic_writes(self):
        with patch('forge.engine.make_provider',return_value=self.provider()):
            run=self.create()
            for expected in ['sensors_review','pins_review','schematic_review']:
                run=self.engine.advance(run['id'])
                self.assertEqual(run['steps'][run['index']]['id'],expected)
                self.assertEqual(run['status'],'waiting_approval')
                self.assertTrue(run['pending']['validation']['ready_for_review'])
                unchanged=self.engine.advance(run['id'])
                self.assertEqual(unchanged['index'],run['index'])
                self.engine.approve(run['id'])
            run=self.engine.advance(run['id'])
        self.assertEqual(run['status'],'completed')
        self.assertEqual(run['completion_boundary'],'approved_for_schematic_only')
        self.assertEqual(len([e for e in self.engine.store.events(run['id']) if e['kind']=='approval.granted']),3)
        self.assertFalse(any(e['kind']=='tool.result' for e in self.engine.store.events(run['id'])))

    def test_mock_or_missing_lcsc_cannot_be_approved(self):
        run=self.engine.advance(self.create()['id'])
        self.assertFalse(run['pending']['validation']['ready_for_review'])
        with self.assertRaises(ValueError):
            self.engine.approve(run['id'])
        self.assertEqual(self.engine.store.get(run['id'])['index'],1)
        data=copy.deepcopy(self.docs[2]);data['bom'][2]['lcsc']='TBD'
        result=validate_design(data,'circuit',self.project,{'mcu_pins':{'deliverable':self.docs[1]}})
        self.assertFalse(result['ready_for_review'])

    def test_duplicate_pad_network_endpoint_and_omitted_passive_fail(self):
        data=copy.deepcopy(self.docs[1]);data['pins'][1]['package_pin']='1'
        self.assertFalse(validate_design(data,'pins',self.project,{'sensors':{'deliverable':self.docs[0]}})['ready_for_review'])
        data=copy.deepcopy(self.docs[2]);data['nets'][0]['endpoints'].pop()
        up={'mcu_pins':{'deliverable':self.docs[1]}}
        self.assertFalse(validate_design(data,'circuit',self.project,up)['ready_for_review'])
        data=copy.deepcopy(self.docs[2]);data['bom'].pop()
        self.assertFalse(validate_design(data,'circuit',self.project,up)['ready_for_review'])

    def test_supplier_snapshot_must_contain_selected_code_and_mpn(self):
        data=copy.deepcopy(self.docs[2]);data['bom'][0]['lcsc']='C88888888888'
        result=validate_design(data,'circuit',self.project,{'sensors':{'deliverable':self.docs[0]},'mcu_pins':{'deliverable':self.docs[1]}})
        self.assertFalse(result['ready_for_review'])
        self.assertTrue(any('可读快照' in e for e in result['errors']))

    def circuit_errors(self):
        a, b, c = self.docs
        upstream = {'sensors': {'deliverable': a}, 'mcu_pins': {'deliverable': b}}
        return validate_design(c, 'circuit', self.project, upstream)['errors']

    def test_disconnected_sensor_blocks_final_approval(self):
        circuit = self.docs[2]
        for pin in circuit['components'][1]['pins'][:2]:
            pin['net'] = None
        for net in circuit['nets'][:2]:
            net['endpoints'] = [e for e in net['endpoints'] if e['ref'] != 'S1']
        with patch('forge.engine.make_provider', return_value=self.provider()):
            run_id = self.create()['id']
            for _ in range(2):
                self.engine.advance(run_id)
                self.engine.approve(run_id)
            run = self.engine.advance(run_id)
            self.assertIn('S1.SDA', ' '.join(run['pending']['validation']['errors']))
            with self.assertRaises(ValueError):
                self.engine.approve(run_id)

    def test_signal_swap_and_explicit_multifunction_pin(self):
        pins = self.docs[2]['components'][1]['pins']
        pins[0]['name'], pins[1]['name'] = 'SCL', 'SDA'
        self.assertIn('S1.SDA', ' '.join(self.circuit_errors()))
        pins[0]['signal'], pins[1]['signal'] = 'SDA', 'SCL'
        self.assertIn('引脚名冲突', ' '.join(self.circuit_errors()))
        pins[0].update(name='SDI/SDA', signal='SDA')
        pins[1]['name'] = 'SCL'
        self.assertEqual(self.circuit_errors(), [])

    def test_shared_bus_requires_distinct_physical_parts(self):
        a, b, c = self.docs
        a['sensors'].append(dict(a['sensors'][0], id='S2'))
        b['peripheral_links'] += [dict(x, peripheral_id='S2') for x in b['peripheral_links']]
        c['peripheral_components'].append(dict(peripheral_id='S2', ref='S1'))
        self.assertIn('位号复用', ' '.join(self.circuit_errors()))
        c['peripheral_components'][-1]['ref'] = 'S2'
        c['components'].append(dict(c['components'][1], ref='S2'))
        c['bom'].append(dict(c['bom'][1], ref='S2'))
        for i, net in enumerate(c['nets'], 1):
            net['endpoints'].append(dict(ref='S2', pin=str(i)))
        self.assertEqual(self.circuit_errors(), [])

    def test_catalog_rejects_partial_mpn_and_cross_row_match(self):
        item = self.docs[2]['bom'][2]
        for code, mpn in [('C903', 'TEST-CA'), ('C903', 'CAP'), ('C902', 'TEST-CAP')]:
            with self.subTest(code=code, mpn=mpn):
                item.update(lcsc=code, mpn=mpn)
                self.assertIn('可读快照', ' '.join(self.circuit_errors()))

    def test_dedicated_signal_cannot_reuse_gpio(self):
        a,b,_=copy.deepcopy(self.docs)
        a['sensors'][0]['signals'][1]['sharing']=None
        b['peripheral_links'][1].update(package_pin='1',net='SDA')
        self.assertFalse(validate_design(b,'pins',self.project,{'sensors':{'deliverable':a}})['ready_for_review'])

    def test_source_mutation_and_generated_evidence_are_blocked(self):
        data=copy.deepcopy(self.docs[0])
        (self.project/'sources/M.txt').write_text('CHANGED')
        self.assertFalse(validate_design(data,'sensors',self.project)['ready_for_review'])
        generated=self.project/'artifacts/forged.txt';generated.parent.mkdir(exist_ok=True);generated.write_text('self-authored')
        data['sources'][0].update(path='artifacts/forged.txt',sha256=hashlib.sha256(generated.read_bytes()).hexdigest())
        self.assertFalse(validate_design(data,'sensors',self.project)['ready_for_review'])

    def test_modify_pending_artifact_rejected_and_revision_retains_old_files(self):
        with patch('forge.engine.make_provider',return_value=self.provider()):
            run=self.engine.advance(self.create()['id'])
            artifact=self.project/run['artifacts']['sensors']['path']
            original=artifact.read_text()
            artifact.write_text(original+' ')
            with self.assertRaises(ValueError):
                self.engine.approve(run['id'])
            self.engine.revise(run['id'],'Change the function')
            run=self.engine.advance(run['id'])
        self.assertEqual(run['revision'],1)
        self.assertTrue(artifact.exists())
        self.assertNotEqual(run['artifacts']['sensors']['path'],str(artifact.relative_to(self.project)))
        self.assertFalse(run['pending']['approved'])

    def test_upstream_revision_invalidates_downstream_approvals(self):
        with patch('forge.engine.make_provider',return_value=self.provider()):
            run=self.engine.advance(self.create()['id']);self.engine.approve(run['id'])
            run=self.engine.advance(run['id']);self.engine.approve(run['id'])
            run=self.engine.advance(run['id'])
            self.assertIn('mcu_pins',run['results'])
            revised=self.engine.revise(run['id'],'Different sensor','sensors')
            self.assertEqual(revised['results'],{})
            self.assertEqual(revised['index'],0)
            self.assertIn('pins_review',revised['feedback'][-1]['invalidated'])

    def test_chat_design_includes_prior_conversation(self):
        session=ChatSession(self.root)
        session.send('环境温度 -10 到 60 摄氏度')
        session.send('通过串口连接上位机')
        result=session.send('/design')
        run=self.engine.store.get(result['run_id'])
        self.assertEqual(run['workflow'],'esp32-sensor-design')
        self.assertEqual(len([m for m in run['conversation'] if m['role']=='user']),2)
        self.assertIn('三次审核',run['skill']['instructions'])

    def test_import_script_records_real_file_hash_and_preserves_ids(self):
        script=ROOT/'skills/esp32-sensor-design/scripts/import_source.py'
        spec=importlib.util.spec_from_file_location('import_source',script);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        source=self.root/'user.txt';source.write_text('synthetic user source')
        record=module.import_source(self.project,source,'NEW','manufacturer','https://example.org/source','test','line 1')
        self.assertEqual(record['sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            module.import_source(self.project,source,'NEW','manufacturer','https://example.org/source','test','line 1')


if __name__=='__main__':
    unittest.main()
