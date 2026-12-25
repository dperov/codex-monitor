import json
import tempfile
import unittest
from pathlib import Path
from codex_monitor import latest_thread

class ThreadTests(unittest.TestCase):
    def test_latest_and_lifetime(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root / 'sessions'
            folder.mkdir()
            def write(name, day):
                ts = f'2026-12-{day}T12:00:00Z'
                u = dict(input_tokens=100,cached_input_tokens=80,output_tokens=10,reasoning_output_tokens=2)
                records = [
                    ('session_meta',dict(id=name,cwd=r'C:\Projects\App')),
                    ('event_msg',dict(type='user_message',message='first')),
                    ('turn_context',dict(model='test',effort='high',cwd=r'C:\Projects\App')),
                    ('event_msg',dict(type='token_count',info=dict(total_token_usage=u,last_token_usage=u,model_context_window=1000))),
                    ('event_msg',dict(type='user_message',message='last')),
                ]
                (folder/(name+'.jsonl')).write_text(''.join(json.dumps(dict(timestamp=ts,type=t,payload=p))+'\n' for t,p in records))
            write('older',20)
            write('newer',24)
            result = latest_thread([root],r'c:\projects\app',{'test':[2,1,10]})
            self.assertEqual(result['thread_id'],'newer')
            self.assertEqual(result['first_prompt'],'first')
            self.assertEqual(result['last_prompt'],'last')
            self.assertEqual(result['last_context_tokens'],100)
            self.assertEqual(result['last_cached_tokens'],80)
            self.assertEqual(result['lifetime']['total_tokens'],110)
            self.assertAlmostEqual(result['lifetime']['usd'],0.00022)
            self.assertIsNone(latest_thread([root],'/missing',{}))
