"""Entry point of the read-only public dashboard.  uvicorn app_public:app --host 127.0.0.1 --port 3752"""
import server, guard
app = server.app
guard.install(app, server)
