"""CLI: python -m data_plumber ask "Your business question?" """

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")

# Ensure src is on path when run as python -m data_plumber from project root
_src = Path(__file__).resolve().parent.parent.parent / "src"
if _src.exists() and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

from data_plumber.agent import ask


def main() -> None:
    parser = argparse.ArgumentParser(description="Agentic analytics: ask a question, get metrics and analysis.")
    parser.add_argument("question", nargs="+", help="Business question in natural language")
    args = parser.parse_args()
    user_question = " ".join(args.question)

    result = ask(user_question)

    if result["query"]:
        print("--- Query ---")
        print(result["query"])
        print()
    if not result["metrics_df"].empty:
        print("--- Metrics (preview) ---")
        print(result["metrics_df"].head(20).to_string())
        print()
    print("--- Analysis ---")
    print(result["analysis"])

    if result["error"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
