# Data Plumber — Agentic Analytics

Ask business questions in natural language; get **metrics** and **deep-dive analysis** from your data.

For fastest AWS hackathon deployment, see `HACKATHON_DEPLOY_AWS.md`.

## Features

- **Data connections**: Read from **Google BigQuery**, **PostgreSQL**, and **MySQL**
- **Semantic layer**: Define columns in natural language so the agent understands your schema (e.g. "revenue_usd = total revenue in USD")
- **Agentic flow**: User query → plan → run queries → return metrics + narrative analysis

## Setup

1. **Create a virtualenv and install**

   ```bash
   python -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Environment variables** (copy `.env.example` to `.env` and fill)

   - **PostgreSQL**: `DATABASE_URL` (e.g. `postgresql://user:pass@host:5432/dbname`)
   - **MySQL** (optional for CLI/env connector mode): `MYSQL_URL` (e.g. `mysql+pymysql://user:pass@host:3306/dbname`)
   - **BigQuery**: `GOOGLE_APPLICATION_CREDENTIALS` path to service account JSON, or default ADC
   - **LLM**: `OPENAI_API_KEY` (or set your provider in code)

3. **Define your data for the agent**

   Edit `config/semantic_layer.yaml`: add your tables and, for each column, a short **natural-language description** (e.g. `revenue_usd: "Total revenue in US dollars"`). The agent uses these descriptions to understand your schema and answer questions—so you define columns in plain language instead of the agent guessing.

## Usage

### Web app (Zebra-style: bring your DB, define in NLP, then ask)

1. **Start the API** (from project root):

   ```bash
   pip install -e .
   export PYTHONPATH=src
   python run_api.py
   ```

2. **Start the frontend**:

   ```bash
   cd app && npm install && npm run dev
   ```

3. Open the app (e.g. http://localhost:5173). Then:
   - **Connect** your Postgres, MySQL, or BigQuery (URL or project + dataset).
   - **Define**: Optionally describe your data in plain language; the AI drafts a semantic layer (YAML). Review and edit, then save.
   - **Ask**: Ask questions in natural language; get metrics and analysis.

### CLI (file-based semantic layer)

```bash
export PYTHONPATH=src
python -m data_plumber ask "Why did revenue drop last month?"
```

Edit `config/semantic_layer.yaml` for table/column descriptions when using the CLI.

## Project layout

```
data_plumber/
  app/                   # Frontend (Vite + React)
  config/
    semantic_layer.yaml  # Example semantic layer (file-based flow)
  src/data_plumber/
    connectors/         # BigQuery, Postgres, MySQL
    semantic_layer.py   # Load and expose column definitions
    definition_agent.py # Agent 1: draft YAML from schema + NLP
    agent.py            # Agent 2: query → plan → execute → analyze
    api.py              # FastAPI: connect, define, ask
    __main__.py         # CLI entrypoint
  run_api.py            # Run API with uvicorn
  .env.example
```

## Adding a new data source

1. Add connection config (env or `config/connections.yaml`).
2. Implement a connector in `connectors/` that returns a pandas DataFrame.
3. Register the source and its tables in the semantic layer so the agent can use it.
