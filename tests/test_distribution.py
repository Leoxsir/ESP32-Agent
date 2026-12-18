import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch
from forge.runtime import prepare_workspace, run_task_script, user_workspace
from forge.projects import Projects
from forge.chat import ChatSession, terminal_chat
from forge.server import create_server
from forge.settings import update_provider, public_settings

ROOT = Path(__file__).resolve().parent.parent


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = prepare_workspace(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_launch_creates_seed_and_preserves_user_config(self):
        path = self.root / 'config/providers.json'
        config = json.loads(path.read_text())
        config['deepseek']['model'] = 'my-model'
        path.write_text(json.dumps(config))
        prepare_workspace(self.root)
        self.assertEqual(json.loads(path.read_text())['deepseek']['model'], 'my-model')
        self.assertTrue((self.root / 'projects/demo/host/check_contract.py').is_file())
        self.assertFalse((self.root / 'projects/demo/artifacts').exists())

    def test_custom_workspace_env(self):
        with patch.dict(os.environ, FORGE_HOME=str(self.root)):
            self.assertEqual(user_workspace(), self.root)

    def test_terminal_conversation_runs_complete_workflow(self):
        commands = iter(['设计 ESP32 调试工具', '/run', '/approve', '/approve', '/status', '/exit'])
        output = []
        terminal_chat(self.root, input_fn=lambda _: next(commands), output_fn=output.append)
        self.assertTrue(any('completed' in line for line in output))
        self.assertTrue(any('待审核的具体动作' in line for line in output))
        self.assertEqual(len(list((self.root / '.forge/chats').glob('*.json'))), 1)

    def test_chat_history_resume_and_command_validation(self):
        chat = ChatSession(self.root)
        chat.send('hello')
        resumed = ChatSession(self.root, session_id=chat.id)
        self.assertEqual(resumed.last_goal, 'hello')
        self.assertEqual(len(resumed.messages), 2)
        with self.assertRaises(ValueError):
            resumed.send('/provider does-not-exist')
        self.assertEqual(resumed.provider, 'mock')
        with self.assertRaises(ValueError):
            ChatSession(self.root, session_id='../escape')

    def test_chat_cannot_select_or_change_another_projects_run(self):
        project = Projects(self.root).create('Second')['id']
        chat = ChatSession(self.root, project=project)
        foreign = ChatSession(self.root).send('/run first')['run_id']
        own = chat.send('/run second')['run_id']
        self.assertIn(own, chat.send('/runs')['text'])
        self.assertNotIn(foreign, chat.send('/runs')['text'])
        for cmd in ('/use', '/status', '/approve', '/reject', '/resume'):
            with self.subTest(cmd=cmd), self.assertRaisesRegex(ValueError, '当前项目'):
                chat.send(cmd + ' ' + foreign)
            self.assertEqual(chat.run_id, own)
        chat.run_id = foreign
        chat.save()
        resumed = ChatSession(self.root, project=project, session_id=chat.id)
        self.assertIsNone(resumed.run_id)
        self.assertEqual(chat.engine.store.get(foreign)['status'], 'waiting_approval')

    def test_packaged_task_dispatch_without_external_interpreter(self):
        output = self.root / 'task-output.txt'
        old_path = list(__import__('sys').path)
        old_args = list(__import__('sys').argv)
        try:
            with patch.dict(os.environ, FORGE_TASK_OUTPUT=str(output)):
                run_task_script([str(self.root / 'projects/demo/host/check_contract.py')])
        finally:
            __import__('sys').path[:] = old_path
            __import__('sys').argv[:] = old_args
        self.assertTrue(json.loads(output.read_text())['passed'])

    def test_settings_never_write_key_to_config_or_return_it(self):
        with patch.dict(os.environ):
            update_provider(self.root, 'deepseek', 'test-model', api_key='private-test-key')
            self.assertEqual(os.environ['DEEPSEEK_API_KEY'], 'private-test-key')
            self.assertNotIn('private-test-key', (self.root / 'config/providers.json').read_text())
            public = json.dumps(public_settings(self.root))
            self.assertNotIn('private-test-key', public)
            self.assertTrue(next(p for p in public_settings(self.root) if p['id']=='deepseek')['key_ready'])
        with self.assertRaises(ValueError):
            update_provider(self.root, 'deepseek', 'test', 'http://remote.example/v1')

    def test_server_token_chat_settings_and_cross_origin(self):
        server = create_server(self.root, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        def request(path, body=None, token=True, origin=None):
            headers = {'X-Forge-Token': server.app_token} if token else {}
            if origin:
                headers['Origin'] = origin
            if body is not None:
                headers['Content-Type'] = 'application/json'
            req = urllib.request.Request(base+path, None if body is None else json.dumps(body).encode(), headers)
            with urllib.request.urlopen(req) as response:
                return response.read().decode()
        try:
            html = request('/', token=False)
            self.assertIn(server.app_token, html)
            self.assertNotIn('{{FORGE_TOKEN}}', html)
            with self.assertRaises(urllib.error.HTTPError):
                request('/api/settings', token=False)
            with self.assertRaises(urllib.error.HTTPError):
                request('/api/chat', {'text':'test'}, origin='https://foreign.example')
            chat = json.loads(request('/api/chat', {'text':'offline requirement'}))
            self.assertIn('Mock', chat['text'])
            foreign = ChatSession(self.root).send('/run first')['run_id']
            project = Projects(self.root).create('Second')['id']
            url = '/api/runs/' + foreign + '/reject'
            with self.assertRaises(urllib.error.HTTPError):
                request(url, {'project': project})
            self.assertEqual(server.engine.store.get(foreign)['status'], 'waiting_approval')
            request(url, {'project': 'demo'})
            self.assertEqual(server.engine.store.get(foreign)['status'], 'rejected')
            with patch("forge.engine.make_provider") as factory:
                factory.return_value.complete.side_effect = [
                    TimeoutError("timeout"), ('{"calls":[],"deliverable":{}}', {}),
                    ('{"calls":[],"deliverable":{}}', {})]
                rid = json.loads(request('/api/chat', {'text':'/run timeout'}))['run_id']
                url = '/api/runs/' + rid + '/retry'
                with self.assertRaises(urllib.error.HTTPError):
                    request(url, {'project': project})
                request(url, {'project':'demo'})
                deadline = time.monotonic() + 3
                while server.has_active_jobs() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(server.engine.store.get(rid)['status'], 'waiting_approval')
                with self.assertRaises(urllib.error.HTTPError):
                    request(url, {'project':'demo'})
            config = json.loads(request('/api/config'))
            self.assertEqual(config['workspace'], str(self.root))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == '__main__':
    unittest.main()
