import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import date
import yaml
import preview

class Calendar(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root/'obligations').mkdir()

    def rows(self, **changes):
        item = dict(id='club', name='Club', type='bill', start=date(2028,1,31), repeat='monthly')
        item.update(changes)
        (self.root/'obligations/test.yaml').write_text(yaml.safe_dump({'obligations':[item]}))
        return preview.occurrences(self.root,date(2028,3,1), 61)

    def test_move_and_retire(self):
        rows = self.rows(exceptions={date(2028,2,29):date(2028,3,2)},until=date(2028,4,1))
        self.assertEqual([(r['cycle'],r['due']) for r in rows], [('2028-02-29','2028-03-02'),('2028-03-31','2028-03-31')])

    def test_invalid(self):
        for field,value in [('type','unknown'),('name',''),('amount',-2),('month_end','no'),('until','bad'),('repeta','weekly')]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.rows(**{field:value})
