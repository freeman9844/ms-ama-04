"""사용법: python -m pitchdeck SPEC [--out DIR]"""
import argparse
import sys
from pathlib import Path

from . import DeckBuildError, build


def _mmss(sec: float) -> str:
    s = round(sec)
    return f"{s // 60}분 {s % 60:02d}초"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pitchdeck")
    ap.add_argument("spec", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    try:
        result = build(args.spec, args.out)
    except DeckBuildError as exc:
        print(f"빌드 실패: {exc}", file=sys.stderr)
        return 1
    print(f"{result.slides}장 · 본편 {_mmss(result.seconds.get('main', 0))} → {result.pptx}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
