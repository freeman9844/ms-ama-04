"""`python -m runtime <role>`. 역할은 Container Apps의 args로 넘긴다."""

import logging
import sys

from journey import telemetry
from runtime import worker


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in worker.ROLES:
        print(f"usage: python -m runtime <{'|'.join(worker.ROLES)}>", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    telemetry.setup()
    worker.serve(args[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
