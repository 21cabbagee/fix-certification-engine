"""Convenience entrypoint for launching the FIX 4.4 / 5.0 Certification Engine Live Demo."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run("api.app:app", host="127.0.0.1", port=8000, reload=False)
