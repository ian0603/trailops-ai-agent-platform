import tempfile
import unittest

from trailops.app import Application
from trailops.eval import make_orchestrator


class ApiTests(unittest.TestCase):
    def test_application_run_and_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(make_orchestrator(tmp))
            self.assertTrue(app.products())
            result = app.run({"task": "尺寸不合多久內可以換貨？", "policy_version": "v2"})
            self.assertEqual(result["status"], "done")
            self.assertIn("trailops_runs_total", app.metrics_text())


if __name__ == "__main__":
    unittest.main()
