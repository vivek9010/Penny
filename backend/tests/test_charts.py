import unittest
from app.charts import render_chart

class ChartTests(unittest.TestCase):
    def test_render_formats_and_edge_cases(self):
        for kind in ('pie', 'bar', 'horizontal'):
            for dark in (False, True):
                for values in ([], [0, 0], [120, 50], [-40, 20]):
                    with self.subTest(kind=kind, dark=dark, values=values):
                        png = render_chart(kind, ['Food', 'Refund'][:len(values)], values, 'INR', dark)
                        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
                        self.assertGreater(len(png), 1000)
