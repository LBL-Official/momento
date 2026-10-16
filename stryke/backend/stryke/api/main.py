from __future__ import annotations

import uvicorn

from .. import config


def main() -> None:
    config.ensure_dirs()
    uvicorn.run("stryke.api.app:app", host=config.HOST, port=config.API_PORT, log_level="info", reload=False)


if __name__ == "__main__":
    main()
