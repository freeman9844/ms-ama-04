"""`python -m runtime <role>`. 역할은 Container Apps의 args로 넘긴다.

운영 작업(`outbox-pending`, `cutover [--dry-run]`)은 job-wake를 args만 바꿔 한 번 돌리고 그 종료 코드를 돌려준다(판정 R17).
"""

import logging
import sys

from journey import telemetry
from runtime import worker


def _valid(args: list[str]) -> bool:
    if len(args) == 1 and args[0] in worker.ROLES:
        return True
    if not args or args[0] not in worker.TASKS:
        return False
    extra = args[1:]
    return len(set(extra)) == len(extra) and all(a in worker.TASKS[args[0]] for a in extra)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not _valid(args):
        tasks = " | ".join(f"{t}{''.join(f' [{o}]' for o in opts)}" for t, opts in worker.TASKS.items())
        print(f"usage: python -m runtime <{'|'.join(worker.ROLES)}> | {tasks}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    telemetry.setup()
    if args[0] in worker.TASKS:
        return worker.run_task(args[0], args[1:])
    worker.serve(args[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
