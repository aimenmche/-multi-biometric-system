#!/usr/bin/env python3
"""
Multi-Biometric Identity Verification System
Startup script - installs dependencies, seeds database and launches the server.

Environment variables (optional):
  HOST    Bind address (default: 127.0.0.1). Use 0.0.0.0 only if remote access is intended.
  PORT    Port number (default: 8000).
  RELOAD  Set to "1"/"true" to enable uvicorn auto-reload (development only).
"""

import subprocess
import sys
import os
import threading
import webbrowser


def main():
    backend_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend")
    host = os.getenv("HOST", "127.0.0.1")
    port = os.getenv("PORT", "8000")
    reload_enabled = os.getenv("RELOAD", "").strip().lower() in ("1", "true", "yes")
    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{browser_host}:{port}/static/index.html"

    print("=" * 60)
    print("  Multi-Biometric Identity Verification System")
    print("=" * 60)
    print()

    os.chdir(backend_dir)

    print("[1/3] Installing dependencies...")
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: Failed to install dependencies (exit code {exc.returncode}).")
        sys.exit(exc.returncode or 1)

    print()
    print("[2/3] Seeding database...")
    seed_result = subprocess.run(
        [sys.executable, "seed.py"],
        capture_output=True,
        text=True,
    )
    print(seed_result.stdout)
    if seed_result.stderr:
        print(seed_result.stderr)
    if seed_result.returncode != 0:
        print("ERROR: Database seeding failed. Aborting startup.")
        sys.exit(seed_result.returncode or 1)

    print()
    print("[3/3] Starting server...")
    print()
    print(f"  Server: http://{browser_host}:{port}")
    print(f"  Frontend: {url}")
    if reload_enabled:
        print("  Mode: development (auto-reload enabled)")
    print()
    print("  Default credentials:")
    print("    Admin:   admin / admin123")
    print("    Student: student1 / student123")
    print("  (Change default passwords before deploying.)")
    print()
    print("  Press Ctrl+C to stop the server.")
    print()

    timer = threading.Timer(1.5, lambda: webbrowser.open(url))
    timer.daemon = True
    timer.start()

    cmd = [
        sys.executable, "-m", "uvicorn", "main:app",
        "--host", host, "--port", str(port),
    ]
    if reload_enabled:
        cmd.append("--reload")

    try:
        subprocess.run(cmd)
    except KeyboardInterrupt:
        print("\nServer stopped.")


if __name__ == "__main__":
    main()
