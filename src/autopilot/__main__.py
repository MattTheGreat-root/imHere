import sys


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        del sys.argv[1]
        from autopilot.worker import main as run_worker
        return run_worker()
    from autopilot.gui import run
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
