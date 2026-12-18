import base64
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch
from forge.runtime import prepare_workspace
from forge.projects import Projects
from forge.chat import ChatSession
from forge.editor import Editor
from forge.terminal import Terminals
from forge.server import create_server
from forge.engine import Engine
from forge.tools import Tools


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=prepare_workspace(Path(self.tmp.name));self.projects=Projects(self.root)
        self.project=self.projects.create('测试设备')['id'];self.session=ChatSession(self.root,project=self.project)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_conversation_has_separate_timestamped_directories(self):
        second=ChatSession(self.root,project=self.project)
        self.assertNotEqual(self.session.directory,second.directory)
        first_dir,_=self.projects.conversation(self.project,self.session.id)
        self.assertTrue(all((first_dir/name).is_dir() for name in ('ai_outputs','uploads','outputs','terminal')))
        self.session.send('test requirement')
        self.assertEqual(len(list((first_dir/'ai_outputs').glob('*.md'))),1)
        self.assertTrue((first_dir/'dialogue.md').exists())
        self.assertEqual(self.projects.conversations(self.project)[0]['id'],second.id)
        with self.assertRaises(ValueError):
            self.projects.conversation('demo',self.session.id)

    def test_uploads_and_generated_files_are_sorted_and_readable(self):
        a=self.projects.upload(self.project,self.session.id,'资料.txt',base64.b64encode('test source'.encode()).decode())
        b=self.projects.upload(self.project,self.session.id,'资料.txt',base64.b64encode('new source'.encode()).decode())
        self.assertNotEqual(a['path'],b['path'])
        self.assertTrue(a['readable'])
        self.assertEqual(self.projects.inside(self.project,a['path']).read_text(),'test source')
        files=self.projects.files(self.project,self.session.id)
        self.assertEqual(files,sorted(files,key=lambda f:(f['modified_at'],f['path']),reverse=True))
        with self.assertRaises(ValueError):
            self.projects.inside(self.project,'../../config/providers.json')

    def test_editor_save_keeps_history_and_rejects_stale_base(self):
        editor=Editor(self.root);path='firmware/main/main.c';old=editor.read(self.project,path)
        new=editor.save(self.project,self.session.id,path,old['code']+'\n// edit\n',old['sha256'])
        self.assertNotEqual(old['sha256'],new['sha256'])
        with self.assertRaises(ValueError):
            editor.save(self.project,self.session.id,path,'stale overwrite',old['sha256'])
        outputs=[f for f in self.projects.files(self.project,self.session.id) if '/outputs/' in f['path']]
        self.assertEqual(len(outputs),2)
        with self.assertRaises(ValueError):
            editor.save(self.project,self.session.id,'contracts/protocol.json','{}',old['sha256'])

    def test_ai_draft_does_not_overwrite_source(self):
        editor=Editor(self.root);old=editor.read(self.project,'firmware/main/main.c')
        draft=editor.ai_draft(self.project,self.session.id,old['path'],old['code'],'add protocol handler','mock')
        self.assertFalse(draft['saved']);self.assertIn('MOCK',draft['code'])
        self.assertEqual(editor.read(self.project,old['path'])['sha256'],old['sha256'])

    def test_line_terminal_executes_and_archives_output(self):
        terminals=Terminals(self.root)
        # A harmless shell command that exists in both POSIX and Windows PowerShell.
        job=terminals.start(self.project,self.session.id,'echo FORGE_WORKSPACE_TEST')
        deadline=time.monotonic()+10
        try:
            while time.monotonic()<deadline:
                result=terminals.snapshot(job['id'])
                if result['status']!='running':break
                time.sleep(.03)
            self.assertEqual(result['status'],'completed')
            self.assertIn('FORGE_WORKSPACE_TEST',result['output'])
            self.assertTrue(self.projects.inside(self.project,result['archive']).exists())
        finally:
            terminals.close()

    def test_second_pin_review_writes_markdown_and_revision_invalidates_it(self):
        # Reuse synthetic data solely for structural workflow testing, not hardware verification.
        from test_sensor_design import synthetic_documents
        docs=synthetic_documents(self.projects.path(self.project));mapping=dict(zip(('sensors','pins','circuit'),docs))
        class Fake:
            def complete(self,messages):
                phase=json.loads(messages[1]['content'])['step']['design_phase']
                return json.dumps({'calls':[],'summary':'test','deliverable':mapping[phase]}),{}
        engine=Engine(self.root)
        with patch('forge.engine.make_provider',return_value=Fake()):
            run=engine.create('synthetic',self.project,workflow='esp32-sensor-design',conversation_id=self.session.id)
            engine.advance(run['id']);engine.approve(run['id']);engine.advance(run['id']);engine.approve(run['id']);run=engine.advance(run['id'])
            doc=self.projects.path(self.project)/'docs/esp32-pin-functions.md'
            self.assertIn('TEST-MCU',doc.read_text());self.assertIn('| 1 | SDA |',doc.read_text())
            self.assertTrue(any('esp32-pin-functions.md' in f['path'] for f in self.projects.files(self.project,self.session.id)))
            engine.revise(run['id'],'change pins','mcu_pins')
            self.assertTrue(doc.read_text().startswith('> 本引脚说明已失效'))

    def test_large_source_index_search_and_unicode_pages(self):
        root = self.projects.path(self.project)
        tools = Tools(root, {})
        text = '测' * 14990 + 'ESP32-S3测试'
        self.projects.import_source(self.project, root/'manual.txt', text * 170,
                                    {'url': 'https://example.org/manual'})
        index = root/'sources/index.json'
        self.assertGreater(index.stat().st_size, 64000)
        first = tools.search_sources('esp32-s3', kind='manufacturer', limit=2)
        second = tools.search_sources('esp32-s3', offset=first['next_offset'], limit=2)
        self.assertEqual(len(first['hits']), 2)
        self.assertNotEqual(first['hits'][0]['id'], second['hits'][0]['id'])
        self.assertFalse(tools.search_sources('esp32-s3', kind='lcsc')['hits'])
        hit = first['hits'][0]
        self.assertIn('ESP32-S3', hit['snippet'])
        self.assertIn('ESP32-S3', tools.read(hit['path'], offset=hit['offset'], limit=400)['content'])
        self.assertIn('ESP32-S3', self.session.send('/search esp32-s3')['text'])
        offset, pages = 0, []
        while offset is not None:
            page = tools.read('sources/index.json', offset=offset, limit=12000)
            pages.append(page['content'])
            offset = page['next_offset']
        self.assertEqual(''.join(pages), index.read_text())
        for bad in (-1, True, 1.2):
            with self.assertRaises(ValueError):
                tools.read('sources/index.json', offset=bad)

    def test_source_search_skips_changed_and_outside_files(self):
        root = self.projects.path(self.project)
        self.projects.import_source(self.project, root/'note', 'test', {'url':'https://example.org'})
        index = root/'sources/index.json'
        records = json.loads(index.read_text())
        (root/records[0]['path']).write_text('changed')
        records.append(dict(records[0], path='firmware/main/main.c'))
        index.write_text(json.dumps(records))
        result = Tools(root, {}).search_sources()
        self.assertFalse(result['hits'])
        self.assertEqual(result['skipped'], 2)

    def test_unicode_upload_excerpts_fit_agent_read_limit(self):
        from forge.tools import Tools
        text='资料测试'*9000
        encoded=base64.b64encode(text.encode('utf-8')).decode()
        self.projects.upload(self.project,self.session.id,'datasheet.txt',encoded,{'url':'https://example.org/synthetic','kind':'manufacturer'})
        root=self.projects.path(self.project)
        records=json.loads((root/'sources/index.json').read_text())
        self.assertGreater(len(records),1)
        tool=Tools(root,{})
        self.assertEqual(''.join(tool.read(record['path'])['content'] for record in records),text)

    def test_scanned_or_blank_pdf_is_not_marked_readable(self):
        try:
            from pypdf import PdfWriter
        except ImportError:
            self.skipTest('optional pypdf dependency not installed')
        import io
        writer=PdfWriter();writer.add_blank_page(width=100,height=100);buffer=io.BytesIO();writer.write(buffer)
        result=self.projects.upload(self.project,self.session.id,'blank.pdf',base64.b64encode(buffer.getvalue()).decode())
        self.assertFalse(result['readable'])
        self.assertTrue(self.projects.inside(self.project,result['path']).exists())

    def test_serial_requires_explicit_enumerated_port_and_records_text(self):
        import types
        from forge.serial_console import SerialConsoles
        class Device:
            in_waiting=1
            def __init__(self,*args,**kwargs):self.first=True;self.written=b''
            def read(self,_):
                if self.first:self.first=False;return b'hello serial\n'
                time.sleep(.01);return b''
            def write(self,data):self.written+=data
            def close(self):pass
        serials=SerialConsoles(self.root)
        with patch('forge.serial_console.list_ports',return_value={'available':True,'ports':[{'device':'COM_TEST'}]}),patch.dict(sys.modules,serial=types.SimpleNamespace(Serial=Device)):
            with self.assertRaises(ValueError):serials.connect(self.project,self.session.id,'COM_UNKNOWN')
            try:
                serials.connect(self.project,self.session.id,'COM_TEST')
                deadline=time.monotonic()+2
                while time.monotonic()<deadline:
                    data=serials.snapshot(self.project)
                    if 'hello serial' in data['output']:break
                    time.sleep(.01)
                self.assertIn('hello serial',data['output'])
                serials.send(self.project,'command\n')
                self.assertEqual(serials.connections[self.project]['device'].written,b'command\n')
            finally:serials.close()

    def test_project_and_conversation_http_endpoints(self):
        server=create_server(self.root,0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:%d'%server.server_port
        def request(path,body=None):
            headers={'X-Forge-Token':server.app_token}
            if body is not None:headers['Content-Type']='application/json'
            req=urllib.request.Request(base+path,None if body is None else json.dumps(body).encode(),headers)
            with urllib.request.urlopen(req) as response:return json.load(response)
        try:
            project=request('/api/projects',{'title':'HTTP project'})
            c=request('/api/projects/'+project['id']+'/conversations',{})
            self.assertTrue((self.projects.path(project['id'])/c['directory']).is_dir())
            data=request('/api/projects/'+project['id']+'/code')
            self.assertIn('app_main',data['code'])
            saved=request('/api/projects/'+project['id']+'/code',dict(session_id=c['id'],path=data['path'],code=data['code']+'\n',base_sha256=data['sha256']))
            self.assertNotEqual(saved['sha256'],data['sha256'])
            self.assertIn('ports',request('/api/serial/ports'))
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)


if __name__=='__main__':
    unittest.main()
