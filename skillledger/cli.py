"""JSON/stdin entry point; no filesystem discovery."""
import argparse
import json
import sys
from typing import Any
from pydantic import ValidationError
from .core import Submission, ReviewError, review, compare, inventory
from . import __version__

MAX_STDIN=12_000_000


def decode(raw: str) -> Any:
    def unique(pairs):
        d={}
        for key,value in pairs:
            if key in d:
                raise ValueError("Duplicate JSON key")
            d[key]=value
        return d
    return json.loads(raw,object_pairs_hook=unique)


def main(argv=None):
    p=argparse.ArgumentParser(prog="skillledger", description="Review supplied skill documents without executing them.")
    p.add_argument("--compact",action="store_true",help="Emit single-line JSON for CI and scripts (place before the subcommand)")
    p.add_argument("--version",action="version",version=__version__)
    sub=p.add_subparsers(dest="operation",required=True)
    r=sub.add_parser("review", help="Review one SKILL.md supplied via standard input")
    r.add_argument("--source",default="")
    r.add_argument("--revision",default="")
    sub.add_parser("compare",help="Compare two submissions in a JSON object on stdin")
    sub.add_parser("inventory",help="Review a JSON array of submissions on stdin")
    sub.add_parser("mcp",help="Start the optional local MCP stdio server")
    ns=p.parse_args(argv)
    if ns.operation=="mcp":
        try:
            from .server import main as serve
        except ModuleNotFoundError as exc:
            if exc.name != "mcp":
                raise
            print("Install SkillLedger with the [mcp] extra.",file=sys.stderr)
            return 2
        serve()
        return 0
    try:
        raw=sys.stdin.buffer.read(MAX_STDIN+1)
        if len(raw)>MAX_STDIN:
            raise ReviewError("Input too large")
        text=raw.decode("utf-8-sig")
        if ns.operation=="review":
            result=review(Submission(text=text,source=ns.source,revision=ns.revision))
            failure=not result["valid"]
        elif ns.operation=="compare":
            data=decode(text)
            if not isinstance(data,dict) or set(data)!={"before","after"}:
                raise ReviewError("Expected JSON object with before and after submissions")
            result=compare(Submission.model_validate(data["before"]),Submission.model_validate(data["after"]))
            failure=result["review_required"]
        else:
            data=decode(text)
            if not isinstance(data,list) or len(data)>128:
                raise ReviewError("Expected JSON array of up to 128 submissions")
            result=inventory([Submission.model_validate(item) for item in data])
            failure=bool(result["invalid_count"] or result["name_collisions"])
        layout = {"separators": (",", ":")} if ns.compact else {"indent": 2}
        print(json.dumps(result,ensure_ascii=True,sort_keys=True,**layout))
        return int(failure)
    except (ValueError,ValidationError,ReviewError,RecursionError) as exc:
        # Do not echo arbitrary document text in validation exception details.
        print("Invalid input: " + type(exc).__name__,file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
