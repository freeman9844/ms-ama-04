"""Split analyst tokens per application from a committed load-run docs.json.

Each application's `assess` steps are read in order. Tokens are input + output for the analyst
model only. In the first assess step the first analyst entry is the draft and the rest are
rewrites; analyst entries in later assess steps are retries. Averages divide by every application
in the run, including ones that never reached assess.
"""

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

ANALYST = "gpt-5.6-sol"


@dataclass(frozen=True)
class TokenSplit:
    applications: int
    draft: int
    rewrite: int
    retry: int
    multi_round: int
    retried: int

    def per_application(self) -> dict[str, float]:
        parts = {"draft": self.draft, "rewrite": self.rewrite, "retry": self.retry}
        parts["total"] = sum(parts.values())
        return {k: v / self.applications for k, v in parts.items()}


def _analyst_tokens(step: dict, model: str) -> list[int]:
    return [u["input_tokens"] + u["output_tokens"] for u in step.get("usage") or [] if u["model"] == model]


def split_analyst_tokens(docs: list[dict], model: str = ANALYST) -> TokenSplit:
    draft = rewrite = retry = multi_round = retried = 0
    for doc in docs:
        assess = [_analyst_tokens(s, model) for s in doc.get("steps") or [] if s.get("step") == "assess"]
        if not assess:
            continue
        first, later = assess[0], assess[1:]
        draft += sum(first[:1])
        rewrite += sum(first[1:])
        retry += sum(sum(t) for t in later)
        multi_round += len(first) > 1
        retried += bool(later)
    return TokenSplit(len(docs), draft, rewrite, retry, multi_round, retried)


def load_run(path: Path) -> tuple[str, list[dict]]:
    runs = json.loads(Path(path).read_text(encoding="utf-8"))["runs"]
    if len(runs) != 1:
        raise ValueError(f"{path}: expected exactly one run, found {len(runs)}")
    return next(iter(runs.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docs_json", type=Path, nargs="+")
    out = {}
    for path in parser.parse_args().docs_json:
        run_id, docs = load_run(path)
        split = split_analyst_tokens(docs)
        out[run_id] = {**asdict(split), "per_application": split.per_application()}
    print(json.dumps(out, indent=2))
