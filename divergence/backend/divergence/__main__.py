import os, uvicorn
uvicorn.run("divergence.app:app", host="127.0.0.1", port=int(os.environ.get("DIVERGENCE_API_PORT", "3901")), log_level="warning")
