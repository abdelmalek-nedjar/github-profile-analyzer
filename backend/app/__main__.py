# the entry point a container runs: python -m app
#
# two things a bare uvicorn command line cannot do. hosts assign the port
# through $PORT rather than letting the image pick one, and an exec-form CMD
# means uvicorn itself receives SIGTERM and closes its connections, instead of
# the shell swallowing the signal and the runtime killing us after its grace
# period -- which on a streaming endpoint cuts a reader off mid-analysis.

import os

import uvicorn


def port() -> int:
    # the local default matches the one in the readme, so python -m app and the
    # uvicorn command in the docs land on the same address
    return int(os.environ.get("PORT", "8000"))


def main() -> None:
    # 0.0.0.0, because a container's loopback is not reachable from outside it
    uvicorn.run("app.main:app", host="0.0.0.0", port=port())


if __name__ == "__main__":
    main()
