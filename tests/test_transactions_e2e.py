import importlib
import io
import json
import os
import random
import re
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in os.sys.path:
    os.sys.path.insert(0, str(SRC))


def _build_transactions_csv_bytes() -> bytes:
    rows = [
        {"Transaction Id": "t1", "Date": "01-Mar-2026 09:10", "Type": "charge", "Payment Method": "card", "Amount": 100, "Status": "success", "Gateway": "stripe", "Currency": "USD"},
        {"Transaction Id": "t2", "Date": "02-Mar-2026 11:25", "Type": "charge", "Payment Method": "card", "Amount": 250, "Status": "success", "Gateway": "stripe", "Currency": "USD"},
        {"Transaction Id": "t3", "Date": "03-Mar-2026 14:05", "Type": "refund", "Payment Method": "paypal", "Amount": 40, "Status": "refunded", "Gateway": "paypal", "Currency": "USD"},
        {"Transaction Id": "t4", "Date": "10-Mar-2026 17:40", "Type": "charge", "Payment Method": "bank_transfer", "Amount": 300, "Status": "pending", "Gateway": "adyen", "Currency": "EUR"},
        {"Transaction Id": "t5", "Date": "25-Feb-2026 08:00", "Type": "charge", "Payment Method": "card", "Amount": 150, "Status": "failed", "Gateway": "stripe", "Currency": "USD"},
        {"Transaction Id": "t6", "Date": "15-Mar-2026 12:20", "Type": "charge", "Payment Method": "paypal", "Amount": 180, "Status": "success", "Gateway": "paypal", "Currency": "USD"},
    ]
    df = pd.DataFrame(rows)
    return df.to_csv(index=False).encode("utf-8")


def _transactions_semantic_yaml() -> str:
    return """sources:
  - id: csv
    type: csv
    description: Transactions data from uploaded CSV.
tables:
  - source: csv
    name: transactions
    description: Financial transactions.
    columns:
      - name: Transaction Id
        description: Unique id for each transaction.
      - name: Date
        description: Transaction timestamp.
      - name: Type
        description: Transaction type.
      - name: Payment Method
        description: Payment method used.
      - name: Amount
        description: Transaction amount.
      - name: Status
        description: Transaction status.
        enum: [success, pending, failed, refunded]
      - name: Gateway
        description: Payment gateway name.
      - name: Currency
        description: Transaction currency.
        enum: [USD, EUR]
"""


def _extract_user_question(user_prompt: str) -> str:
    match = re.search(r"User question:\s*(.*?)\s*Respond with exactly one JSON object:", user_prompt, re.DOTALL)
    return (match.group(1).strip() if match else "").lower()


def _plan_for_question(question: str) -> dict[str, str]:
    if "total revenue for this month" in question:
        query = "SELECT SUM(Amount) AS total_revenue FROM transactions WHERE DATE(Date) >= DATE_TRUNC('month', CURRENT_DATE)"
    elif "total revenue for last month" in question:
        query = (
            "SELECT SUM(Amount) AS total_revenue_last_month FROM transactions "
            "WHERE DATE(Date) >= DATE_TRUNC('month', CURRENT_DATE - INTERVAL '1 month') "
            "AND DATE(Date) < DATE_TRUNC('month', CURRENT_DATE)"
        )
    elif "count transactions by payment method" in question:
        query = "SELECT \"Payment Method\" AS payment_method, COUNT(*) AS tx_count FROM transactions GROUP BY 1 ORDER BY tx_count DESC"
    elif "revenue by status" in question:
        query = "SELECT Status AS status, SUM(Amount) AS revenue FROM transactions GROUP BY 1 ORDER BY revenue DESC"
    elif "failed and pending by gateway in last 60 days" in question:
        query = (
            "SELECT Gateway AS gateway, Status AS status, COUNT(*) AS tx_count, SUM(Amount) AS amount_total "
            "FROM transactions WHERE lower(Status) IN ('failed', 'pending') "
            "AND DATE(Date) >= CURRENT_DATE - INTERVAL '60 days' "
            "GROUP BY 1, 2 ORDER BY amount_total DESC"
        )
    elif "hourly transaction count for last 7 days" in question:
        query = (
            "SELECT date_trunc('hour', Date) AS hour_bucket, COUNT(*) AS tx_count "
            "FROM transactions WHERE DATE(Date) >= CURRENT_DATE - INTERVAL '7 days' "
            "GROUP BY 1 ORDER BY 1"
        )
    elif "which payment method has the highest average ticket size" in question:
        query = (
            "SELECT Payment_Method AS payment_method, AVG(Amount) AS avg_amount "
            "FROM transactions GROUP BY 1 ORDER BY avg_amount DESC LIMIT 1"
        )
    elif "chargeback-like pattern" in question:
        query = (
            "SELECT Gateway AS gateway, COUNT(*) AS refunded_count, SUM(Amount) AS refunded_amount "
            "FROM transactions WHERE lower(Type) = 'refund' OR lower(Status) = 'refunded' "
            "GROUP BY 1 ORDER BY refunded_amount DESC"
        )
    elif "high-risk transactions" in question:
        query = (
            "SELECT Transaction_Id, Date, Amount, Status, Gateway FROM transactions "
            "WHERE Amount >= 200 OR lower(Status) IN ('failed', 'pending') "
            "ORDER BY Amount DESC LIMIT 20"
        )
    elif "top" in question and "gateway" in question and "revenue" in question:
        n_match = re.search(r"top\s+(\d+)", question)
        limit_n = int(n_match.group(1)) if n_match else 3
        query = f"SELECT Gateway AS gateway, SUM(Amount) AS revenue FROM transactions GROUP BY 1 ORDER BY revenue DESC LIMIT {limit_n}"
    elif "average amount by currency" in question:
        query = "SELECT Currency AS currency, AVG(Amount) AS avg_amount FROM transactions GROUP BY 1 ORDER BY avg_amount DESC"
    elif "payment success rate by gateway" in question:
        query = (
            "SELECT Gateway AS gateway, "
            "SUM(CASE WHEN lower(Status) = 'success' THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS success_rate, "
            "COUNT(*) AS total_tx "
            "FROM transactions GROUP BY 1 ORDER BY success_rate DESC"
        )
    elif "rolling 7 day revenue trend" in question:
        query = (
            "WITH daily AS ("
            "  SELECT DATE(Date) AS d, SUM(Amount) AS daily_revenue "
            "  FROM transactions GROUP BY 1"
            ") "
            "SELECT d, daily_revenue, "
            "SUM(daily_revenue) OVER (ORDER BY d ROWS BETWEEN 6 PRECEDING AND CURRENT ROW) AS rolling_7d_revenue "
            "FROM daily ORDER BY d"
        )
    elif "currencies where refunds exceed 10 percent" in question:
        query = (
            "SELECT Currency AS currency, "
            "SUM(CASE WHEN lower(Type) = 'refund' OR lower(Status) = 'refunded' THEN Amount ELSE 0 END) AS refunded_amount, "
            "SUM(Amount) AS gross_amount, "
            "SUM(CASE WHEN lower(Type) = 'refund' OR lower(Status) = 'refunded' THEN Amount ELSE 0 END) * 1.0 / NULLIF(SUM(Amount), 0) AS refund_ratio "
            "FROM transactions GROUP BY 1 "
            "HAVING refund_ratio > 0.10 "
            "ORDER BY refund_ratio DESC"
        )
    elif "payment method in highest amount bucket" in question:
        # Intentionally uses unquoted spaced identifier to ensure connector auto-fix.
        query = (
            "SELECT * FROM transactions WHERE Payment Method IN ("
            "SELECT \"Payment Method\" FROM transactions ORDER BY Amount DESC LIMIT 1)"
        )
    elif "how many refunded transactions" in question:
        query = "SELECT COUNT(*) AS refunded_count FROM transactions WHERE lower(Status) = 'refunded'"
    else:
        # Safe fallback in case a random question misses all templates.
        query = "SELECT COUNT(*) AS total_transactions FROM transactions"
    return {"source": "csv", "query": query}


def _fake_llm(system: str, user: str, model: str = "gpt-4o-mini") -> str:
    if "respond with exactly one json object" in user.lower():
        q = _extract_user_question(user)
        return json.dumps(_plan_for_question(q))
    if "you are an analytics expert" in system.lower():
        return "Metrics:\n- Generated in test\n\nDeep-dive analysis:\n- Test analysis."
    return "{}"


def _random_questions(seed: int = 13, count: int = 8) -> list[str]:
    rng = random.Random(seed)
    templates = [
        "total revenue for this month",
        "count transactions by payment method",
        "revenue by status",
        "top {n} gateways by revenue",
        "average amount by currency",
        "how many refunded transactions",
    ]
    questions: list[str] = []
    for _ in range(count):
        t = rng.choice(templates)
        if "{n}" in t:
            t = t.format(n=rng.randint(2, 5))
        questions.append(t)
    return questions


def _random_hard_questions(seed: int = 31, count: int = 60) -> list[str]:
    rng = random.Random(seed)
    templates = [
        "failed and pending by gateway in last 60 days",
        "hourly transaction count for last 7 days",
        "which payment method has the highest average ticket size",
        "detect chargeback-like pattern by gateway and amount",
        "list potential high-risk transactions by amount and status",
        "payment success rate by gateway",
        "rolling 7 day revenue trend",
        "currencies where refunds exceed 10 percent of gross amount",
        "top {n} gateways by revenue",
        "average amount by currency",
        "how many refunded transactions",
        "count transactions by payment method",
        "revenue by status",
        "total revenue for this month",
        "total revenue for last month",
    ]
    hard_questions: list[str] = []
    for _ in range(count):
        t = rng.choice(templates)
        if "{n}" in t:
            t = t.format(n=rng.randint(2, 8))
        hard_questions.append(t)
    return hard_questions


class TransactionsCsvE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory(prefix="data_plumber_test_")
        os.environ["DATA_DIR"] = cls.tmpdir.name

        api = importlib.import_module("data_plumber.api")
        agent = importlib.import_module("data_plumber.agent")

        # Keep original function so we can restore it after tests.
        cls._orig_call_llm = agent._call_llm
        agent._call_llm = _fake_llm

        cls.client = TestClient(api.app)

        files = {"file": ("transactions.csv", _build_transactions_csv_bytes(), "text/csv")}
        upload_res = cls.client.post("/api/connections/upload-csv", files=files)
        assert upload_res.status_code == 200, upload_res.text
        payload = upload_res.json()
        cls.connection_id = payload["id"]

        validate_res = cls.client.post(
            f"/api/connections/{cls.connection_id}/definitions/validate",
            json={"yaml": _transactions_semantic_yaml(), "max_cases": 6},
        )
        assert validate_res.status_code == 200, validate_res.text
        assert validate_res.json().get("status") == "passed", validate_res.text

        save_res = cls.client.put(
            f"/api/connections/{cls.connection_id}/definitions",
            json={"yaml": _transactions_semantic_yaml()},
        )
        assert save_res.status_code == 200, save_res.text

    @classmethod
    def tearDownClass(cls) -> None:
        agent = importlib.import_module("data_plumber.agent")
        agent._call_llm = cls._orig_call_llm
        cls.tmpdir.cleanup()

    def test_random_nlp_questions_end_to_end(self) -> None:
        questions = _random_questions(seed=21, count=10)
        for question in questions:
            with self.subTest(question=question):
                expected_plan = _plan_for_question(question.lower())
                res = self.client.post(
                    f"/api/connections/{self.connection_id}/ask",
                    json={"question": question},
                )
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertEqual(body.get("error"), None, body)
                self.assertEqual(body.get("query"), expected_plan["query"])
                self.assertIn("analysis", body)
                self.assertIsInstance(body.get("metrics"), list)

    def test_monthly_revenue_question_handles_non_iso_dates(self) -> None:
        question = "total revenue for this month"
        res = self.client.post(
            f"/api/connections/{self.connection_id}/ask",
            json={"question": question},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body.get("error"), None, body)
        self.assertEqual(body.get("query"), _plan_for_question(question)["query"])
        self.assertGreaterEqual(len(body.get("metrics", [])), 1)
        self.assertIn("total_revenue", body.get("columns", []))

    def test_hardcore_randomized_nlp_scenarios(self) -> None:
        questions = _random_hard_questions(seed=77, count=120)
        failures: list[str] = []
        for idx, question in enumerate(questions):
            with self.subTest(i=idx, question=question):
                expected_plan = _plan_for_question(question.lower())
                res = self.client.post(
                    f"/api/connections/{self.connection_id}/ask",
                    json={"question": question},
                )
                if res.status_code != 200:
                    failures.append(f"{idx}:{question}:status={res.status_code}")
                    continue
                body = res.json()
                if body.get("error") is not None:
                    failures.append(f"{idx}:{question}:error={body.get('error')}")
                    continue
                self.assertEqual(body.get("query"), expected_plan["query"])
                self.assertIsInstance(body.get("metrics"), list)
                self.assertIsInstance(body.get("columns"), list)
                self.assertIn("analysis", body)
        self.assertEqual(failures, [], f"Hard scenarios failed: {failures[:5]}")

    def test_history_persistence_after_many_hard_questions(self) -> None:
        questions = _random_hard_questions(seed=99, count=40)
        before = self.client.get("/api/history")
        self.assertEqual(before.status_code, 200)
        baseline_count = len(before.json())

        for question in questions:
            res = self.client.post(
                f"/api/connections/{self.connection_id}/ask",
                json={"question": question},
            )
            self.assertEqual(res.status_code, 200, res.text)
            self.assertIsNone(res.json().get("error"), res.json())

        after = self.client.get("/api/history")
        self.assertEqual(after.status_code, 200)
        self.assertGreaterEqual(len(after.json()), baseline_count + len(questions))

        api = importlib.import_module("data_plumber.api")
        api._save_persistence()
        api._connections.clear()
        api._csv_dataframes.clear()
        api._history.clear()
        api._load_persistence()

        self.assertIn(self.connection_id, api._connections)
        self.assertIn(self.connection_id, api._csv_dataframes)
        self.assertGreaterEqual(len(api._history), baseline_count + len(questions))

    def test_dashboard_pin_persistence(self) -> None:
        ask_res = self.client.post(
            f"/api/connections/{self.connection_id}/ask",
            json={"question": "revenue by status"},
        )
        self.assertEqual(ask_res.status_code, 200, ask_res.text)
        ask_body = ask_res.json()
        self.assertIsNone(ask_body.get("error"), ask_body)

        create_dash = self.client.post(
            "/api/dashboards",
            json={"name": "Revenue Dashboard", "connection_id": self.connection_id, "description": "Pinned KPI charts"},
        )
        self.assertEqual(create_dash.status_code, 200, create_dash.text)
        dash_id = create_dash.json()["id"]

        add_widget = self.client.post(
            f"/api/dashboards/{dash_id}/widgets",
            json={
                "connection_id": self.connection_id,
                "question": ask_body.get("question"),
                "query": ask_body.get("query"),
                "analysis": ask_body.get("analysis"),
                "columns": ask_body.get("columns"),
                "metrics": ask_body.get("metrics"),
                "chart_type": "bar",
                "title": "Revenue by status",
            },
        )
        self.assertEqual(add_widget.status_code, 200, add_widget.text)
        widget_id = add_widget.json()["id"]

        listed = self.client.get("/api/dashboards")
        self.assertEqual(listed.status_code, 200, listed.text)
        items = listed.json()
        self.assertEqual(len(items), 1)
        self.assertEqual(len(items[0].get("widgets", [])), 1)

        api = importlib.import_module("data_plumber.api")
        api._save_persistence()
        api._dashboards.clear()
        api._load_persistence()
        self.assertEqual(len(api._dashboards), 1)
        self.assertEqual(len(api._dashboards[0].get("widgets", [])), 1)

        refreshed = self.client.post(f"/api/dashboards/{dash_id}/refresh")
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json().get("ok"), True)

        refreshed_widget = self.client.post(f"/api/dashboards/{dash_id}/widgets/{widget_id}/refresh")
        self.assertEqual(refreshed_widget.status_code, 200, refreshed_widget.text)

        reorder = self.client.put(
            f"/api/dashboards/{dash_id}/widgets/reorder",
            json={"widget_ids": [widget_id]},
        )
        self.assertEqual(reorder.status_code, 200, reorder.text)

        resized = self.client.put(
            f"/api/dashboards/{dash_id}/widgets/{widget_id}",
            json={"size": "large"},
        )
        self.assertEqual(resized.status_code, 200, resized.text)
        self.assertEqual(resized.json().get("size"), "large")

    def test_definitions_validation_suite_endpoint(self) -> None:
        res = self.client.post(
            f"/api/connections/{self.connection_id}/definitions/validate",
            json={"max_cases": 8},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertIn("total", body)
        self.assertIn("passed", body)
        self.assertIn("failed", body)
        self.assertIsInstance(body.get("results"), list)
        self.assertGreaterEqual(body.get("total", 0), 1)
        for item in body["results"]:
            self.assertIn("name", item)
            self.assertIn("question", item)
            self.assertIn("status", item)
            self.assertIn("assertions", item)
            self.assertIsInstance(item.get("assertions"), list)

    def test_save_definitions_without_validation_is_allowed(self) -> None:
        draft_yaml = _transactions_semantic_yaml() + "\n# tweak"
        save_without_validation = self.client.put(
            f"/api/connections/{self.connection_id}/definitions",
            json={"yaml": draft_yaml},
        )
        self.assertEqual(save_without_validation.status_code, 200, save_without_validation.text)

        validated = self.client.post(
            f"/api/connections/{self.connection_id}/definitions/validate",
            json={"yaml": draft_yaml, "max_cases": 6},
        )
        self.assertEqual(validated.status_code, 200, validated.text)
        self.assertEqual(validated.json().get("status"), "passed")

        save_after_validation = self.client.put(
            f"/api/connections/{self.connection_id}/definitions",
            json={"yaml": draft_yaml},
        )
        self.assertEqual(save_after_validation.status_code, 200, save_after_validation.text)

    def test_unquoted_spaced_identifier_is_auto_quoted(self) -> None:
        question = "show payment method in highest amount bucket"
        res = self.client.post(
            f"/api/connections/{self.connection_id}/ask",
            json={"question": question},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertIsNone(body.get("error"), body)
        self.assertIsInstance(body.get("metrics"), list)


if __name__ == "__main__":
    unittest.main()
