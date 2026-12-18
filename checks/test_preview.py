import unittest, subprocess, sys, json, tempfile, shutil
from pathlib import Path

class Preview(unittest.TestCase):
    def preview(self, root):
        return subprocess.run([sys.executable,'preview.py',str(root),'--start','2027-02-01','--days','59'],capture_output=True,text=True)

    def test_calendar(self):
        result = self.preview('config.example')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout),[['2027-03-02','dues'],['2027-03-10','class'],['2027-03-30','dues']])
    def test_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/'obligations'
            shutil.copytree('config.example/obligations', folder)
            shutil.copy(folder/'items.yaml',folder/'duplicate.yaml')
            self.assertNotEqual(self.preview(tmp).returncode,0)
