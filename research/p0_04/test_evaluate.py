import unittest

from evaluate import predict, scores
from quotes import Quote, REJECT, REVIEW


class EvaluationTests(unittest.TestCase):
    def test_amount_and_alert_decisions_have_different_denominators(self):
        cases = [
            {"id": "correct", "gold": ["transfer", 4200, "unknown"]},
            {"id": "price", "gold": ["stock", 4900, "new"]},
            {"id": "version", "gold": ["reject", None, "unknown"]},
            {"id": "pending", "gold": ["stock", 3200, "used"]},
            {"id": "discarded", "gold": ["stock", 4450, "new"]},
        ]
        out = scores(cases, {
            "correct": Quote("transfer", 4200),
            "price": Quote("stock", 4000, "new"),
            "version": Quote("stock", 300, "used"),
            "pending": REVIEW,
            "discarded": REJECT,
        })
        self.assertEqual((out["cases"], out["exact"], out["valid"]), (5, 1, 4))
        self.assertEqual((out["wrong_price"], out["false_accept"]), (1, 1))
        self.assertEqual((out["held_valid"], out["false_reject"]), (1, 1))
        self.assertEqual((out["flat_due"], out["split_due"]), (4, 3))
        self.assertEqual((out["flat_false"], out["flat_miss"], out["flat_held"]), (1, 2, 1))

    def test_missing_answer_does_not_use_gold(self):
        sample = {"id": "item", "target": "白鲸", "listed": 50, "text": "白鲸整套现货500元",
                  "gold": ["stock", 500, "new"]}
        self.assertEqual(predict([sample], {})["item"], REVIEW)
        ans = {"item": ["stock", "unknown", {"T": "n1"}]}
        self.assertEqual(predict([sample], ans)["item"], Quote("stock", 500))
