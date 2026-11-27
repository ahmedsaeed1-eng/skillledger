"""Deterministic review of supplied skill text. Nothing is executed."""
from __future__ import annotations
import hashlib
import re
import difflib
import yaml
from yaml.nodes import MappingNode, ScalarNode
from yaml.tokens import AliasToken, AnchorToken, TagToken
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_TEXT = 256_000
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


class ReviewError(ValueError):
    """Invalid catalog input, distinct from a failed review."""


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    source: str = Field(default="", max_length=1024)
    revision: str = Field(default="", max_length=128)

    @field_validator("text", "source", "revision")
    @classmethod
    def valid_unicode(cls, value):
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise ValueError("Input must contain valid Unicode") from exc
        return value

    @field_validator("source", "revision")
    @classmethod
    def plain(cls, value):
        if any(ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029" for c in value):
            raise ValueError("Provenance fields must be single-line text")
        return value


def canonical(text: str) -> str:
    """Normalize line endings only, preserving all other characters."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def digest(text: str) -> str:
    try:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeEncodeError as exc:
        raise ReviewError("Skill text must contain valid Unicode") from exc


def read_frontmatter(text: str) -> tuple[dict, str]:
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise ReviewError("First line must open YAML frontmatter with ---")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise ReviewError("Missing closing frontmatter delimiter") from exc
    raw = "\n".join(lines[1:end])
    if len(raw) > 16_384:
        raise ReviewError("Frontmatter exceeds 16 Ki characters")
    try:
        tokens = list(yaml.scan(raw, Loader=yaml.SafeLoader))
        if len(tokens) > 1024:
            raise ReviewError("Frontmatter has too many tokens")
        if any(isinstance(t, (AliasToken, AnchorToken, TagToken)) for t in tokens):
            raise ReviewError("Explicit YAML tags, anchors and aliases are not accepted")
        # Reject deep/malicious inputs before composing nodes. No constructors are invoked.
        depth = 0
        from yaml.tokens import BlockMappingStartToken, BlockSequenceStartToken, FlowMappingStartToken, FlowSequenceStartToken, BlockEndToken, FlowMappingEndToken, FlowSequenceEndToken
        for t in tokens:
            if isinstance(t,(BlockMappingStartToken,BlockSequenceStartToken,FlowMappingStartToken,FlowSequenceStartToken)):
                depth += 1
                if depth > 3:
                    raise ReviewError("Frontmatter nesting is limited to three levels")
            elif isinstance(t,(BlockEndToken,FlowMappingEndToken,FlowSequenceEndToken)):
                depth -= 1
        root = yaml.compose(raw, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        raise ReviewError("Malformed YAML frontmatter") from exc
    if not isinstance(root, MappingNode):
        raise ReviewError("Frontmatter must be a YAML mapping")

    # Only mapping and scalar string tags; avoid implicit timestamps, booleans and numbers.
    def mapping(node: MappingNode, metadata: bool = False) -> dict:
        result = {}
        for key, val in node.value:
            if not isinstance(key, ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                raise ReviewError("Metadata keys must be strings")
            if key.value in result:
                raise ReviewError("Duplicate frontmatter key")
            if not metadata and key.value == "metadata":
                if not isinstance(val, MappingNode):
                    raise ReviewError("metadata must be a string-to-string mapping")
                result[key.value] = mapping(val, True)
            else:
                if not isinstance(val, ScalarNode) or val.tag != "tag:yaml.org,2002:str":
                    raise ReviewError("Frontmatter values must be strings; quote numbers and booleans")
                result[key.value] = val.value
        return result

    return mapping(root), "\n".join(lines[end+1:])


def inspect_submission(submission: Submission) -> tuple[dict, str | None]:
    text = canonical(submission.text)
    issues: list[dict[str, str]] = []
    def issue(severity, code, detail):
        issues.append(dict(severity=severity,code=code,detail=detail))
    body = None
    fields = {}
    try:
        fields, body = read_frontmatter(text)
    except ReviewError as exc:
        issue("error","frontmatter",str(exc))
    if body is not None:
        unknown = set(fields)-FIELDS
        for key in sorted(unknown):
            issue("warning","unknown_field",f"Unrecognized field: {key[:100]}")
        name = fields.get("name", "")
        if len(name)>64 or not NAME.fullmatch(name):
            issue("error","name","Name must be 1–64 lowercase alphanumeric/hyphen characters, without leading, trailing or consecutive hyphens")
        description = fields.get("description","")
        if not description.strip() or len(description)>1024:
            issue("error","description","Description must contain 1–1024 characters and not be blank")
        if len(fields.get("compatibility",""))>500:
            issue("error","compatibility","Compatibility must be at most 500 characters")
        if not body.strip():
            issue("warning","empty_body","Skill instruction body is empty")
        if len(body.splitlines())>500:
            issue("warning","long_body","Body exceeds 500 lines; consider separate reference material")
    report = {
        "name":fields.get("name",""),
        "description":fields.get("description",""),
        "frontmatter":fields,
        "sha256":digest(text),
        "body_sha256":digest(body) if body is not None else None,
        "body_lines":len(body.splitlines()) if body is not None else None,
        "provenance":{"source":submission.source,"revision":submission.revision,"verified":False},
        "valid":not any(i["severity"]=="error" for i in issues),
        "issues":issues,
    }
    return report, body


def review(submission: Submission) -> dict:
    return inspect_submission(submission)[0]


def compare(before: Submission, after: Submission) -> dict:
    old, a = inspect_submission(before)
    new, b = inspect_submission(after)
    field_names = sorted(set(old["frontmatter"])|set(new["frontmatter"]))
    metadata = [{"field":k,"before":old["frontmatter"].get(k),"after":new["frontmatter"].get(k)}
                for k in field_names if old["frontmatter"].get(k)!=new["frontmatter"].get(k)]
    counts = None
    if a is not None and b is not None:
        # SequenceMatcher can become pathological on large nonrepeating texts;
        # cap line count before attempting review, report digest-only instead.
        oldlines = a.splitlines(keepends=True)
        newlines = b.splitlines(keepends=True)
        if len(oldlines)<=2000 and len(newlines)<=2000:
            added=removed=0
            for tag,i,j,k,l in difflib.SequenceMatcher(None,oldlines,newlines,autojunk=True).get_opcodes():
                if tag!="equal":
                    removed += j-i
                    added += l-k
            counts={"added":added,"removed":removed}
    return {"same_content":old["sha256"]==new["sha256"],
            "body_changed":None if a is None or b is None else old["body_sha256"]!=new["body_sha256"],
            "changed_frontmatter":metadata,"changed_body_lines":counts,
            "provenance_changed":old["provenance"]!=new["provenance"],
            "before":old,"after":new,"review_required":old["sha256"]!=new["sha256"] or not old["valid"] or not new["valid"]}


def inventory(submissions: list[Submission]) -> dict:
    if len(submissions)>128:
        raise ReviewError("Inventory is limited to 128 submissions")
    if sum(len(s.text) for s in submissions)>2_000_000:
        raise ReviewError("Inventory total text cannot exceed 2,000,000 characters")
    entries = [review(s) for s in submissions]
    by_name: dict[str,list[int]] = {}
    by_digest: dict[str,list[int]] = {}
    for idx,entry in enumerate(entries):
        if entry["name"]:
            by_name.setdefault(entry["name"],[]).append(idx)
        by_digest.setdefault(entry["sha256"],[]).append(idx)
    collisions=[{"name":name,"indices":indices,"distinct_content":len({entries[i]["sha256"] for i in indices})}
                for name,indices in sorted(by_name.items()) if len(indices)>1]
    duplicates=[{"sha256":sha,"indices":indices} for sha,indices in sorted(by_digest.items()) if len(indices)>1]
    return {"count":len(entries),"valid_count":sum(e["valid"] for e in entries),
            "invalid_count":sum(not e["valid"] for e in entries),"name_collisions":collisions,
            "duplicate_content":duplicates,"entries":entries,
            "provenance_note":"Source and revision are user assertions, not verified origin or authorship."}
