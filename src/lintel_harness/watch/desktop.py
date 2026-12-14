"""Start the ordinary watch server for the lifetime of an Electron parent."""
import errno
import sys
import threading

from . import data, server


def main() -> None:
    from ..cli import load_env_file

    load_env_file()
    # A stable origin preserves IndexedDB drafts and device preferences across launches.
    try:
        http = server.serve(data.root(), port=18787)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        http = server.serve(data.root(), port=0)
    with http:
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        print(f"http://127.0.0.1:{http.server_port}", flush=True)
        try:
            # EOF also arrives if Electron crashes.
            sys.stdin.buffer.read()
        finally:
            http.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
