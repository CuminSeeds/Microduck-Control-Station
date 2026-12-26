# Studio gateway

Install this package in the same Python 3.12 environment as the simulator.

```powershell
python -m pip install -e .
python -m uvicorn studio_backend.main:app --host 127.0.0.1 --port 8765
```

The API is documented at `/docs`. The WebSocket endpoint is `/ws`.
