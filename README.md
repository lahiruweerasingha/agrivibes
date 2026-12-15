# AgriVibe

## Documentation

- [Extension design note](docs/extension.md): case 2 (slow and broken tools) and case 3 (safety net), with
  the alternatives considered, the trade-offs and the known limitations
- [Architecture](docs/architecture.md): the deployment view and one chat turn, with the new parts marked
- [Evaluation](docs/evaluation.md): tests, golden items, the gate, judge calibration and the manual scenarios
- [Deployment guide](docs/deployment.md): EC2 with Docker Compose, cost control and teardown

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose v2
- OpenAI and Pinecone API keys
- Copernicus Data Space OAuth client credentials

## Run locally

```bash
cd fieldsat
uv sync
cp .env.example .env
uv run fieldsat --transport http --port 8001
```

```bash
cd backend
uv sync
cp .env.example .env
uv run fastapi dev
```

```bash
cd frontend
uv sync
cp .env.example .env
AGRIVIBE_BACKEND_MODE=lesson2 uv run python app.py
```

## Run with Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
```

The app runs at http://localhost:7860.

## Tests

```bash
cd backend && uv run pytest
cd frontend && uv run pytest
cd fieldsat && uv run pytest
```
