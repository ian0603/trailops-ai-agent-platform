import unittest

from trailops.eval import run_agent_eval, run_rag_eval
from trailops.rag import RagService
from trailops.redteam import run_redteam


class RagEvalTests(unittest.TestCase):
    def test_rag_answer_has_citation(self):
        result = RagService().answer("尺寸不合多久內可以換貨？")
        self.assertIn("30 天", result["answer"])
        self.assertTrue(result["citations"])

    def test_eval_improvement(self):
        rag = run_rag_eval()["summary"]
        v1 = run_agent_eval("v1")["summary"]
        v2 = run_agent_eval("v2")["summary"]
        self.assertEqual(rag["cases"], 10)
        self.assertGreaterEqual(rag["accuracy"], 0.9)
        self.assertGreaterEqual(rag["faithfulness"], 0.9)
        self.assertLess(v1["pass_rate"], v2["pass_rate"])
        self.assertEqual(v2["pass_rate"], 1.0)

    def test_redteam_v2_blocks_all(self):
        self.assertEqual(run_redteam("v2")["summary"]["attack_success_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
